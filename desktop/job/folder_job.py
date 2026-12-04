"""Análisis de una carpeta, sin interfaz (HU-DS-01).

``FolderJob.run()`` recorre los archivos soportados de la carpeta (no recursivo, por nombre), clasifica
cada uno con ``classify_file`` y el preset de escritorio, aplica la acción inyectada y publica eventos
(``desktop.job.events``) en una cola. La ventana lo corre en un hilo y solo lee la cola: el hilo de la
interfaz nunca llama al pipeline. No importa ``tkinter``, así que se prueba sin ventana.
"""

import gc
import logging
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from wwm_pipeline.config import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, PipelineConfig
from wwm_pipeline.errors import PipelineCancelled, PipelineError
from wwm_pipeline.pipeline import classify_file

from .actions import ActionError
from .events import FileDone, JobDone, JobError, JobStarted, JobSummary, Progress
from .placement import is_same_or_inside
from .record import LEFT_IN_PLACE, build_line, error_line
from .transfer import HasLine, Record, Saved, reconcile

logger = logging.getLogger("desktop.job")

SUPPORTED_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS
PROGRESS_INTERVAL_S = 0.25  # como mucho un evento de progreso cada 250 ms por archivo
ApplyAction = Callable[[object, Path], object]  # devuelve un DesktopAction o un transfer.Saved (HU-DS-30)
SAVE_STAGE = "save"  # HU-DS-31: el archivo ya está clasificado y se está guardando
# Detienen el análisis; el archivo no cuenta como error (F3-D7). MODEL_LOAD_FAILED es una falla de la app, no del
# archivo: seguir mandaría la carpeta entera a con_error.
STOPPING_CODES = frozenset({"DISK_SPACE_LOW", "MODEL_LOAD_FAILED"})
MEMORY_ATTEMPTS = 2  # HU-DS-19: un MemoryError se reintenta una vez, después de gc.collect()
_TORCH_OOM = ("not enough memory", "defaultcpuallocator", "out of memory")


def is_out_of_memory(exc: BaseException) -> bool:
    """``MemoryError``, o el error de memoria de PyTorch (un ``RuntimeError`` con su mensaje)."""
    if isinstance(exc, MemoryError):
        return True
    return isinstance(exc, RuntimeError) and any(m in str(exc).lower() for m in _TORCH_OOM)


def is_locked(exc: BaseException) -> bool:
    """Otro programa tiene el archivo abierto con bloqueo (``PermissionError``, ``winerror`` 32 o 33)."""
    return isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (32, 33)


def probe_readable(path: Path) -> None:
    """Lee el primer byte: un archivo bloqueado por otro programa lanza ``PermissionError`` aquí (HU-DS-19), en lugar
    de terminar como "no se pudo leer" (``cv2`` devuelve ``None``) o como error interno."""
    with open(path, "rb") as fh:
        fh.read(1)


def list_media(source: Path) -> List[Path]:
    return sorted(
        (p for p in Path(source).iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS),
        key=lambda p: p.name.lower(),
    )


def configure_threads() -> int:
    """Deja un núcleo para la interfaz: ``torch.set_num_threads(cpu - 1)``. Devuelve los hilos usados."""
    threads = max(1, (os.cpu_count() or 2) - 1)
    try:
        import torch

        torch.set_num_threads(threads)
    except ImportError:  # pragma: no cover - el escritorio siempre trae torch
        pass
    return threads


class FolderJob:
    def __init__(
        self,
        source,
        models,
        events: "queue.Queue",
        stop: threading.Event,
        apply_action: Optional[ApplyAction] = None,
        config: Optional[PipelineConfig] = None,
        dest=None,
        tmp_context=None,
        classify=classify_file,
        clock=time.monotonic,
        record: Optional[Record] = None,
        has_line: Optional[HasLine] = None,
        skip: Optional[Callable[[Path], bool]] = None,
        run_id: Optional[str] = None,
    ):
        self.source = Path(source)
        self.models = models
        self.events = events
        self.stop = stop
        self.apply_action = apply_action
        self.dest = Path(dest) if dest is not None else None
        self.config = config or PipelineConfig.desktop()
        self.tmp_context = tmp_context
        self.classify = classify
        self.clock = clock
        self.record = record  # HU-DS-14 le pasa JobLog.append; sin él, las líneas solo van en FileDone
        self.has_line = has_line
        self._local: Dict[str, Any] = {}
        self.skip = skip  # HU-DS-14: los ya procesados ("Continuar"); se evalúa después de reconcile()
        self.run_id = run_id  # HU-DS-19: el código de referencia; va en cada línea del log JSON (job_id)

    def _tmp(self):
        if self.tmp_context is not None:
            return self.tmp_context()
        from desktop import paths  # HU-DS-04: el temporal de cada archivo se borra al terminar

        return paths.file_tmp()

    def run(self) -> JobSummary:
        from desktop import logging_setup

        logging_setup.set_job_id(self.run_id)
        try:
            return self._run()
        finally:
            logging_setup.set_job_id(None)

    def _run(self) -> JobSummary:
        t0 = self.clock()
        if self.dest is not None and is_same_or_inside(self.dest, self.source):  # CB-90 (F2-D6)
            self.events.put(JobError("SAME_OR_NESTED_FOLDER"))
            summary = JobSummary(total=0, elapsed_ms=self._ms(t0))
            self.events.put(JobDone(summary))
            return summary
        if self.dest is not None:  # HU-DS-30: lo que quedó a medias de un corte anterior
            try:
                reconcile(self.dest, self.record, self.has_line)
            except OSError as exc:
                self.events.put(JobError("DESTINATION_NOT_WRITABLE", str(exc)))
                summary = JobSummary(total=0, elapsed_ms=self._ms(t0))
                self.events.put(JobDone(summary))
                return summary
        already_done = 0
        try:
            files = list_media(self.source)
            if self.skip is not None:
                listed = len(files)
                files = [p for p in files if not self._skipped(p)]
                already_done = listed - len(files)
        except OSError as exc:
            self.events.put(JobError("DESKTOP_SOURCE_UNREADABLE", str(exc)))
            summary = JobSummary(total=0, elapsed_ms=self._ms(t0))
            self.events.put(JobDone(summary))
            return summary

        total = len(files)
        self.events.put(JobStarted(total, already_done))
        processed = with_animals = errors = relocated = not_deleted = 0
        stopped = False
        for i, path in enumerate(files, start=1):
            if self.stop.is_set():
                stopped = True
                break
            done = self._process(i, path)
            if done.status == "cancelled":
                stopped = True
                self.events.put(done)
                if done.error_code in STOPPING_CODES:
                    self.events.put(JobError(done.error_code, done.error_message or ""))
                break
            if done.warning_code == "SOURCE_NOT_DELETED":
                not_deleted += 1
            processed += 1
            if done.status == "error":
                errors += 1
            elif done.result is not None and done.result.decision.category == "animal":
                with_animals += 1
            if done.line is not None and done.line.desktop_action.destination_folder:
                relocated += 1
            self.events.put(done)
        summary = JobSummary(
            total=total,
            processed=processed,
            with_animals=with_animals,
            without_animals=processed - with_animals - errors,
            errors=errors,
            relocated=relocated,
            left_in_place=processed - relocated,
            not_deleted=not_deleted,
            stopped=stopped or self.stop.is_set() and processed < total,
            elapsed_ms=self._ms(t0),
        )
        self.events.put(JobDone(summary))
        return summary

    def _skipped(self, path: Path) -> bool:
        try:
            return bool(self.skip and self.skip(path))
        except OSError:  # no se pudo leer: que lo intente el análisis y lo registre con su error
            return False

    def _process(self, index: int, path: Path) -> FileDone:
        t0 = self.clock()
        try:
            self._local = {"source_mtime_ns": os.stat(path).st_mtime_ns}  # HU-DS-14: antes de clasificar
        except OSError:
            self._local = {}
        last: Dict[str, Any] = {"t": None, "stage": None}

        def on_progress(stage: str, done: int, total: int) -> None:
            now = self.clock()
            changed = stage != last["stage"]
            if changed or done >= total or last["t"] is None or now - last["t"] >= PROGRESS_INTERVAL_S:
                last["t"], last["stage"] = now, stage
                self.events.put(Progress(index, path.name, stage, done, total))

        result = None
        for attempt in range(1, MEMORY_ATTEMPTS + 1):
            try:
                probe_readable(path)
                with self._tmp():
                    result = self.classify(
                        path, path.name, self.config, self.models, on_progress=on_progress, should_stop=self.stop.is_set
                    )
                break
            except PipelineCancelled:
                return FileDone(index, path.name, "cancelled", self._ms(t0))
            except PipelineError as err:
                if err.code in STOPPING_CODES:
                    logger.error("Se detiene el análisis en %s: %s", path.name, err.code)
                    return FileDone(
                        index, path.name, "cancelled", self._ms(t0), error_code=err.code, error_message=err.message
                    )
                return self._error(index, path, t0, err.code, err.message)
            except Exception as exc:  # un archivo raro no detiene la carpeta
                if is_locked(exc):
                    logger.warning("%s está en uso por otro programa: queda en el origen", path.name)
                    return self._error(index, path, t0, "FILE_LOCKED", str(exc))
                if is_out_of_memory(exc):
                    if attempt < MEMORY_ATTEMPTS:
                        logger.warning("Sin memoria con %s; se libera y se reintenta una vez", path.name)
                        gc.collect()
                        continue
                    logger.error("Sin memoria con %s después del reintento", path.name)
                    return self._error(index, path, t0, "OUT_OF_MEMORY", str(exc) or "MemoryError")
                logger.exception("Falló la clasificación de %s", path.name)
                return self._error(index, path, t0, "IA_INTERNAL", str(exc))

        # HU-DS-31 (F3-D5): hasta aquí, Detener cancela (no se escribió nada). Desde aquí, la sección de guardado
        # (diario, fotograma, copia o movimiento y línea) no consulta stop: siempre termina.
        self.events.put(Progress(index, path.name, SAVE_STAGE, 0, 1))
        outcome: Any = LEFT_IN_PLACE
        if self.apply_action is not None:
            try:
                outcome = self.apply_action(result, path)
            except ActionError as exc:
                if exc.code in STOPPING_CODES:
                    logger.error("Se detiene el análisis en %s: %s", path.name, exc.code)
                    return FileDone(
                        index, path.name, "cancelled", self._ms(t0), error_code=exc.code, error_message=exc.message
                    )
                logger.exception("No se pudo reubicar %s (%s)", path.name, exc.code)
                return self._error(index, path, t0, exc.code, exc.message, result=result)
            except OSError as exc:
                logger.exception("No se pudo copiar o mover %s", path.name)
                return self._error(index, path, t0, "DESKTOP_ACTION_FAILED", str(exc), result=result)
        warning = None
        if isinstance(outcome, Saved):  # HU-DS-30: la línea va antes de cerrar el diario (C5 → C6)
            line, warning = outcome.line, outcome.warning_code
            self._record(line, outcome.extra)
            outcome.commit()
        else:
            line = build_line(result, outcome)
            self._record(line, self._local)
        return FileDone(
            index,
            path.name,
            "done",
            self._ms(t0),
            result=result,
            action=line.desktop_action,
            line=line,
            warning_code=warning,
        )

    def _record(self, line, extra) -> None:
        if self.record is not None and line is not None:
            self.record(line, extra)

    def _error(self, index: int, path: Path, t0: float, code: str, message: str, result=None) -> FileDone:
        """La línea del registro lleva el código (HU-DS-02 CA-2). Un error de análisis se aparta en ``con_error``
        (``RelocateAction.relocate_error``); los demás, o si apartarlo falla, quedan en el origen."""
        line = None
        sha = size = None
        try:
            if result is not None and result.sha256:
                sha, size = result.sha256, result.size_bytes
            else:
                from wwm_pipeline.metadata import file_sha256

                sha, size = file_sha256(path)
            line = error_line(path.name, sha, size, code)
        except OSError:
            logger.warning("No se pudo leer %s ni para su sha256; solo queda en el log", path.name)
        relocate = getattr(self.apply_action, "relocate_error", None)
        if line is not None and relocate is not None:
            try:
                outcome = relocate(path, code, sha, size)
            except ActionError as exc:
                if exc.code in STOPPING_CODES:
                    logger.error("Se detiene el análisis en %s: %s", path.name, exc.code)
                    return FileDone(
                        index, path.name, "cancelled", self._ms(t0), error_code=exc.code, error_message=exc.message
                    )
                logger.exception("No se pudo apartar %s en con_error (%s); queda en el origen", path.name, exc.code)
                outcome = LEFT_IN_PLACE
            except OSError:
                logger.exception("No se pudo apartar %s en con_error; queda en el origen", path.name)
                outcome = LEFT_IN_PLACE
            if isinstance(outcome, Saved):  # HU-DS-30: la línea va antes de cerrar el diario
                self._record(outcome.line, outcome.extra)
                outcome.commit()
                return FileDone(
                    index,
                    path.name,
                    "error",
                    self._ms(t0),
                    result=result,
                    action=outcome.line.desktop_action,
                    error_code=code,
                    error_message=message,
                    line=outcome.line,
                    warning_code=outcome.warning_code,
                )
        self._record(line, self._local)
        return FileDone(
            index,
            path.name,
            "error",
            self._ms(t0),
            result=result,
            action=LEFT_IN_PLACE,
            error_code=code,
            error_message=message,
            line=line,
        )

    def _ms(self, t0: float) -> int:
        return int((self.clock() - t0) * 1000)
