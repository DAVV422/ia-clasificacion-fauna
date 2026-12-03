"""El estado LISTA de la ventana (HU-DS-22, E-04, "Pantallas"): qué dice cada bloque y cuándo se habilita Iniciar.

Sin ``tkinter``: ``main_window`` solo dibuja lo que devuelven estas funciones.
"""

import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from desktop.job.placement import is_same_or_inside
from desktop.job.transfer import DISK_MARGIN_BYTES
from desktop.messages import message_for
from wwm_pipeline.config import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS

LARGE_FOLDER_ENTRIES = 2000  # con más, el conteo corre en un hilo (una SD llena)
FORMATS_TEXT = "Formatos compatibles: " + ", ".join(sorted(e.lstrip(".") for e in IMAGE_EXTENSIONS | VIDEO_EXTENSIONS))


def plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def format_bytes(n: Optional[float]) -> str:
    if n is None:
        return "desconocido"
    gb = n / 2**30
    if gb >= 10:
        return f"{gb:.0f} GB"
    if gb >= 1:
        return f"{gb:.1f} GB".replace(".", ",")
    return f"{max(1, round(n / 2**20))} MB"


# ---------------------------------------------------------------------------
# Bloque 1 · Origen
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SourceScan:
    videos: int = 0
    images: int = 0
    ignored_files: int = 0
    subfolders: int = 0
    total_bytes: int = 0
    error: Optional[str] = None

    @property
    def total(self) -> int:
        return self.videos + self.images

    @property
    def ok(self) -> bool:
        return self.error is None and self.total > 0

    @property
    def text(self) -> str:
        """CA-2: ``4 archivos (3 videos · 1 imagen) · 2 subcarpetas se ignorarán``."""
        if self.error:
            return self.error
        if not self.total:
            return f"La carpeta no tiene imágenes ni videos compatibles. {FORMATS_TEXT}."
        parts = []
        if self.videos:
            parts.append(plural(self.videos, "video", "videos"))
        if self.images:
            parts.append(plural(self.images, "imagen", "imágenes"))
        text = f"{plural(self.total, 'archivo', 'archivos')} ({' · '.join(parts)})"
        if self.subfolders:
            text += " · " + (
                "1 subcarpeta se ignorará" if self.subfolders == 1 else f"{self.subfolders} subcarpetas se ignorarán"
            )
        return text

    @property
    def tooltip(self) -> str:
        """El ⓘ: por qué se ignoran las subcarpetas y los demás archivos."""
        notes = ["Solo se analizan los archivos de esta carpeta, no los de sus subcarpetas."]
        if self.ignored_files:
            notes.append(
                f"{plural(self.ignored_files, 'archivo no compatible', 'archivos no compatibles')} se ignoran."
            )
        notes.append(FORMATS_TEXT + ".")
        return " ".join(notes)


def count_entries(path) -> int:
    try:
        with os.scandir(path) as it:
            return sum(1 for _ in it)
    except OSError:
        return 0


def scan_source(path) -> SourceScan:
    """Cuenta por tipo, sin entrar a las subcarpetas (como ``FolderJob``)."""
    if not path:
        return SourceScan(error="Elige la carpeta con las imágenes y los videos de la cámara.")
    folder = Path(path)
    if not folder.is_dir():
        return SourceScan(error="La carpeta de origen no existe.")
    videos = images = ignored = subfolders = size = 0
    try:
        with os.scandir(folder) as it:
            for entry in it:
                try:
                    if entry.is_dir():
                        subfolders += 1
                        continue
                    ext = os.path.splitext(entry.name)[1].lower()
                    if ext in VIDEO_EXTENSIONS:
                        videos += 1
                    elif ext in IMAGE_EXTENSIONS:
                        images += 1
                    else:
                        ignored += 1
                        continue
                    size += entry.stat().st_size
                except OSError:
                    ignored += 1
    except OSError as exc:
        return SourceScan(error=f"No se puede leer la carpeta de origen: {exc.strerror or exc}")
    return SourceScan(videos, images, ignored, subfolders, size)


# ---------------------------------------------------------------------------
# Bloque 2 · Destino
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class DestCheck:
    ok: bool
    text: str
    error: Optional[str] = None
    warning: Optional[str] = None
    free_bytes: Optional[int] = None


def _existing_parent(path: Path) -> Optional[Path]:
    for candidate in (path, *path.parents):
        if candidate.is_dir():
            return candidate
    return None


def _writable(folder: Path) -> bool:
    try:
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".wwm_prueba_", delete=True):
            return True
    except OSError:
        return False


def check_destination(dest, source=None, needed_bytes: int = 0, action: str = "copy") -> DestCheck:
    """CB-90 (no es el origen ni está dentro), permisos y espacio libre; el error se muestra **al elegirla**."""
    if not dest:
        return DestCheck(False, "Elige dónde guardar los resultados.")
    target = Path(dest)
    if source and Path(source).is_dir() and is_same_or_inside(target, source):
        message = message_for("SAME_OR_NESTED_FOLDER")
        return DestCheck(False, message, error=message)
    parent = _existing_parent(target)
    if parent is None or not _writable(parent):
        message = message_for("DESTINATION_NOT_WRITABLE")
        return DestCheck(False, message, error=message)
    try:
        free: Optional[int] = shutil.disk_usage(str(parent)).free
    except OSError:
        free = None
    text = f"Espacio libre: {format_bytes(free)}"
    warning = None
    if free is not None and action == "copy" and needed_bytes and free < needed_bytes + DISK_MARGIN_BYTES:
        warning = (
            f"Puede faltar espacio: los archivos suman {format_bytes(needed_bytes)} y hay {format_bytes(free)} libres. "
            "Solo se copian los que tienen un animal identificado; si se llena, el análisis se detiene sin perder nada."
        )
    return DestCheck(True, text, warning=warning, free_bytes=free)


# ---------------------------------------------------------------------------
# Iniciar
# ---------------------------------------------------------------------------
@dataclass
class FormState:
    model_ready: bool = False
    source: SourceScan = field(default_factory=SourceScan)
    dest: DestCheck = field(default_factory=lambda: DestCheck(False, ""))
    running: bool = False
    busy: bool = False  # exportando o generando el diagnóstico
    camera_errors: bool = False


def start_blockers(state: FormState) -> List[str]:
    """Lo que falta para poder iniciar, en orden (para el texto junto al botón)."""
    out = []
    if state.running:
        out.append("Hay un análisis en curso.")
    if state.busy:
        out.append("Espera a que termine la exportación.")
    if not state.model_ready:
        out.append("El modelo todavía se está cargando.")
    if not state.source.ok:
        out.append(
            state.source.text if state.source.error or state.source.total == 0 else "Elige la carpeta de origen."
        )
    if not state.dest.ok:
        out.append(state.dest.text or "Elige la carpeta de destino.")
    return out


def start_enabled(state: FormState) -> bool:
    """CA-1: el modelo cargado, el origen con archivos válidos, el destino válido y nada corriendo."""
    return not start_blockers(state)
