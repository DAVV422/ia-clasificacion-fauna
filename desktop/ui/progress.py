"""El progreso del análisis (HU-DS-22, E-05): la etapa, el %, el tiempo y los contadores en vivo. Sin ``tkinter``.

``ProgressTracker`` consume los mismos eventos de ``FolderJob`` que la ventana y devuelve los textos.
El tiempo restante es la **mediana** de los segundos por archivo de los ya procesados × los que faltan: con una
carpeta que mezcla fotos (≈ 2 s) y videos (≈ 80 s), la mediana se mueve menos que la media. Se muestra recién
desde el **3.er** archivo (antes subestimaba, HU-DS-01 §11).
"""

import statistics
import time
from typing import Callable, List, Optional

from desktop.job.events import FileDone, JobStarted, Progress
from desktop.ui.texts import format_duration

# Peso de cada etapa dentro del avance de un archivo
STAGE_SPAN = {
    "sampling": (0.0, 0.15),
    "detection": (0.15, 0.85),
    "classification": (0.85, 0.97),
    "save": (0.97, 1.0),
}
STAGE_TEXT = {
    "sampling": "Leyendo fotogramas",
    "detection": "Analizando fotogramas",
    "classification": "Identificando la especie",
    "save": "Guardando",
}
ETA_FROM_FILE = 3


def is_fauna(event) -> bool:
    """``FileDone`` de un animal (de especie a clase), por la categoría de su resultado o de su línea."""
    result = getattr(event, "result", None)
    category = getattr(getattr(result, "decision", None), "category", None)
    if category is None:
        category = getattr(getattr(event, "line", None), "category", None)
    return getattr(category, "value", category) == "animal"


class ProgressTracker:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self.t0 = clock()
        self.total = 0
        self.already_done = 0
        self.file_index = 0
        self.file_name = ""
        self.stage: Optional[str] = None
        self.stage_done = 0
        self.stage_total = 0
        self.durations: List[float] = []
        self.classified = 0
        self.without_species = 0
        self.errors = 0

    # -- eventos ---------------------------------------------------------------
    def on_event(self, event) -> None:
        if isinstance(event, JobStarted):
            self.total, self.already_done = event.total, event.already_done
            self.t0 = self.clock()
        elif isinstance(event, Progress):
            self.file_index, self.file_name = event.file_index, event.file_name
            self.stage, self.stage_done, self.stage_total = event.stage, event.done, event.total
        elif isinstance(event, FileDone):
            self.file_index, self.file_name, self.stage = event.file_index, event.file_name, None
            if event.status == "cancelled":
                return
            self.durations.append(event.elapsed_ms / 1000)
            if event.status == "error":
                self.errors += 1
            elif is_fauna(event):  # todos van a una carpeta: cuenta la categoría, no si se reubicó
                self.classified += 1
            else:
                self.without_species += 1

    # -- textos ----------------------------------------------------------------
    @property
    def processed(self) -> int:
        return len(self.durations)

    @property
    def percent(self) -> float:
        if not self.total:
            return 0.0
        if self.stage is None:
            return min(100.0, self.processed / self.total * 100)
        lo, hi = STAGE_SPAN.get(self.stage, (0.0, 1.0))
        within = lo + (hi - lo) * (self.stage_done / self.stage_total if self.stage_total else 0)
        return min(100.0, ((self.file_index - 1) + within) / self.total * 100)

    @property
    def stage_text(self) -> str:
        """``[128/340] NOMBRE · Analizando fotogramas 42/59``."""
        if not self.file_name:
            return "Preparando…"
        head = f"[{self.file_index}/{self.total}] {self.file_name}"
        if self.stage is None:
            return head
        label = STAGE_TEXT.get(self.stage, self.stage)
        if self.stage == "save" or not self.stage_total:
            return f"{head} · {label}"
        return f"{head} · {label} {self.stage_done}/{self.stage_total}"

    def remaining_seconds(self) -> Optional[float]:
        if self.processed < ETA_FROM_FILE - 1 or not self.total:
            return None
        per_file = statistics.median(self.durations)
        return per_file * max(0, self.total - self.processed)

    @property
    def time_text(self) -> str:
        """``Transcurrido 1 h 02 min · Restante ~1 h 45 min``."""
        text = f"Transcurrido {format_duration(self.clock() - self.t0)}"
        remaining = self.remaining_seconds()
        if remaining is not None:
            text += f" · Restante ~{format_duration(remaining)}"
        return text

    @property
    def counters_text(self) -> str:
        return f"Clasificados {self.classified} · Sin especie {self.without_species} · Errores {self.errors}"
