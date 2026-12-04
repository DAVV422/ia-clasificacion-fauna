"""Qué se hace en disco con cada archivo clasificado (E-06).

Todo archivo clasificado se copia o mueve a ``<destino>/<carpeta>/NOMBRE.ext`` (carpeta: ``placement.target_folder``):

- fauna → la carpeta de su taxón, de especie a clase (HU-DS-03), con ``NOMBRE_fotograma.jpg`` al lado (HU-DS-10);
- persona → ``personas`` y vehículo → ``vehiculos``, con su fotograma **solo en la carpeta local**: la línea
  no lleva ``evidence`` y la exportación no lo empaca (F2-D2, F2-D9);
- vacío (y el animal sin identificar) → ``vacio-desconocido``, sin fotograma.

Los errores de análisis (``ERROR_CODES_TO_FOLDER``) van a ``con_error`` con ``relocate_error``; el resto de los
errores (archivo bloqueado, falla al copiar) quedan en el origen.

Lo que se reubica pasa por la sección de guardado de ``transfer.save_file`` (HU-DS-30): el diario, el fotograma
primero (F2-D3), la copia verificada con ``sha256`` (o el renombre si es "mover" en el mismo disco) y el borrado
del original. La acción devuelve un ``transfer.Saved``: el archivo ya está en su lugar y quien llama escribe
``saved.line`` y llama a ``commit()``. Si algo falla, todo queda como antes y se lanza ``ActionError`` con el
código de E-11.
"""

import logging
import shutil
from pathlib import Path
from typing import Any, Callable, Optional, Union

from wwm_pipeline.enums import DesktopActionType
from wwm_pipeline.package import DesktopAction, PackageLine

from .file_ops import ERROR_FOLDER, unique_pair, write_atomic
from .placement import target_folder
from .record import LEFT_IN_PLACE, build_line, error_line
from .transfer import DISK_MARGIN_BYTES, Fault, Saved, TransferError, _no_fault, same_volume, save_file

logger = logging.getLogger("desktop.job")
ApplyAction = Callable[[object, Path], Union[DesktopAction, Saved]]
# El archivo se pudo leer pero la IA no pudo con él: se aparta en con_error. Los demás errores quedan en el origen
# (bloqueado por otro programa, o falló la copia misma: intentarla de nuevo hacia con_error fallaría igual).
ERROR_CODES_TO_FOLDER = frozenset({"IA_DECODE_FAILED", "IA_INTERNAL", "OUT_OF_MEMORY"})
# HU-DS-14: ``(nombre, sha256)`` → la ruta relativa de la copia en con_error de un análisis anterior, o ``None``.
PreviousErrorCopy = Callable[[str, str], Optional[str]]


class ActionError(Exception):
    """Una falla al reubicar un archivo, con su código de E-11. El original siempre queda en el origen."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class RelocateAction:
    """``apply_action`` para ``FolderJob``: copia (``"copy"``) o mueve (``"move"``) cada archivo a su carpeta.

    ``fault``, ``volume`` y ``disk_usage`` existen para los tests (cortes inyectados, forzar "otro volumen",
    simular el disco lleno). ``previous_error_copy`` (``JobLog.error_copy``) evita duplicar en ``con_error`` un
    archivo que ya se copió ahí en un análisis anterior y se reintenta con "Continuar".
    """

    def __init__(
        self,
        dest_root: Path,
        action: str,
        *,
        fault: Fault = _no_fault,
        volume: Optional[bool] = None,
        disk_usage: Callable[[str], Any] = shutil.disk_usage,
        previous_error_copy: Optional[PreviousErrorCopy] = None,
    ):
        if action not in ("copy", "move"):
            raise ValueError(f"acción desconocida: {action!r}")
        self.dest_root = Path(dest_root)
        self.kind = DesktopActionType.COPY if action == "copy" else DesktopActionType.MOVE
        self.fault = fault
        self.volume = volume
        self.disk_usage = disk_usage
        self.previous_error_copy = previous_error_copy

    # -- un archivo clasificado ------------------------------------------------
    def __call__(self, result, path: Path) -> Union[DesktopAction, Saved]:
        folder = target_folder(result)
        if folder is None:
            return LEFT_IN_PLACE
        jpeg = result.evidence.jpeg if result.evidence is not None else None
        if jpeg is None and result.decision.category == "animal":
            logger.warning("%s no trae fotograma de evidencia", path.name)  # no debería pasar con los presets nuevos
        line = build_line(result, DesktopAction(type=self.kind, destination_folder=folder))
        size = result.size_bytes or 0
        stale = self._previous_error_copy(Path(path), result.sha256, size)  # antes: con "mover" el original se va
        saved = self._save(Path(path), folder, line, jpeg, result.sha256, size)
        if stale is not None:
            self._drop(stale, path)
        return saved

    # -- un archivo con error de análisis --------------------------------------
    def relocate_error(self, path: Path, code: str, sha256: str, size_bytes: int) -> Union[DesktopAction, Saved]:
        """Aparta en ``con_error`` un archivo que la IA no pudo analizar. ``LEFT_IN_PLACE`` si el código no se aparta."""
        if code not in ERROR_CODES_TO_FOLDER:
            return LEFT_IN_PLACE
        path = Path(path)
        line = error_line(
            path.name, sha256, size_bytes, code, DesktopAction(type=self.kind, destination_folder=ERROR_FOLDER)
        )
        previous = self._previous_error_copy(path, sha256, size_bytes)
        if previous is not None:  # "Continuar": ya está en con_error desde el análisis anterior; no se duplica
            extra = {"source_mtime_ns": path.stat().st_mtime_ns, "destination_file": previous}
            return Saved(self.dest_root, line, self.dest_root / previous, None, extra=extra)
        return self._save(path, ERROR_FOLDER, line, None, sha256, size_bytes)

    # -- comunes ----------------------------------------------------------------
    def _save(
        self, path: Path, folder: str, line: PackageLine, jpeg: Optional[bytes], sha256: str, size_bytes: int
    ) -> Saved:
        target_dir = self.dest_root / folder
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ActionError("DESTINATION_NOT_WRITABLE", str(exc)) from exc

        move = self.kind is DesktopActionType.MOVE
        rename_only = move and (same_volume(path, target_dir) if self.volume is None else self.volume)
        needed = len(jpeg or b"") + DISK_MARGIN_BYTES + (0 if rename_only else size_bytes)
        if self.disk_usage(str(target_dir)).free < needed:  # F3-D7 · CB-92
            raise ActionError("DISK_SPACE_LOW", f"no hay espacio para {path.name}")

        target, evidence_path = unique_pair(target_dir, path.name)
        try:
            return save_file(
                dest_root=self.dest_root,
                source=path,
                target=target,
                evidence=evidence_path if jpeg is not None else None,
                evidence_jpeg=jpeg,
                sha256=sha256,
                move=move,
                line=line,
                volume=self.volume,
                fault=self.fault,
                write_evidence=write_atomic,
            )
        except TransferError as exc:
            raise ActionError(exc.code, exc.message) from exc

    def _previous_error_copy(self, path: Path, sha256: str, size_bytes: int) -> Optional[str]:
        """La copia en ``con_error`` de un análisis anterior, si sigue ahí y es de este mismo archivo."""
        if self.previous_error_copy is None:
            return None
        rel = self.previous_error_copy(path.name, sha256)
        if not rel:
            return None
        copy = self.dest_root / rel
        try:
            inside = copy.resolve().parent == (self.dest_root / ERROR_FOLDER).resolve()
            return rel if inside and copy.is_file() and copy.stat().st_size == size_bytes else None
        except OSError:
            return None

    def _drop(self, rel: str, path: Path) -> None:
        """Al reintentar con éxito, borra la copia vieja de ``con_error``: el archivo (con el mismo ``sha256``) ya
        está verificado en la carpeta que le corresponde."""
        try:
            (self.dest_root / rel).unlink()
            logger.info("Se borró la copia anterior en %s de %s: esta vez se pudo analizar", rel, path.name)
        except OSError:
            logger.warning("No se pudo borrar la copia anterior %s", rel)


def make_relocate_action(dest_root: Path, action: str, **kwargs) -> RelocateAction:
    """``apply_action`` para ``FolderJob``. Ver ``RelocateAction``."""
    return RelocateAction(dest_root, action, **kwargs)


make_species_action = make_relocate_action  # el nombre anterior (HU-DS-02), para no romper a quien lo use
