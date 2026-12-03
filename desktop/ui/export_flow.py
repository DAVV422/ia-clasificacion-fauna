"""Exportar para la web desde la ventana (HU-DS-17, E-10): elegir la carpeta, los datos de la cámara, el hilo y el
mensaje final. El paquete lo arma ``desktop/export.py``; aquí solo están los diálogos.
"""

import os
import subprocess
import sys
import threading
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Callable, Optional

from desktop import camera_info as ci
from desktop import export
from desktop.messages import message_for

NO_CAMERA_PROMPT = (
    "Datos de la cámara",
    "Este lote no tiene datos de la cámara. Puedes cargarlos ahora (recomendado) o exportar igual.\n\n"
    "   Sí  →  Cargar datos\n"
    "   No  →  Exportar igual\n"
    "   Cancelar  →  no exportar",
)


def open_folder(path: Path, select: bool = False) -> None:
    """Abre la carpeta en el Explorador (con ``select``, marcando el archivo). Nunca lanza."""
    try:
        if sys.platform == "win32":
            if select and path.is_file():
                subprocess.Popen(["explorer", "/select,", str(path)])  # noqa: S603,S607
            else:
                os.startfile(str(path if path.is_dir() else path.parent))  # type: ignore[attr-defined]
        else:  # pragma: no cover - la app es solo para Windows
            subprocess.Popen(["xdg-open", str(path if path.is_dir() else path.parent)])  # noqa: S603,S607
    except OSError:
        pass


def choose_folder(parent, candidate: Optional[str]) -> Optional[Path]:
    """El destino actual si tiene un análisis; si no, deja elegir una carpeta procesada."""
    if candidate and export.has_analysis(candidate):
        return Path(candidate)
    folder = filedialog.askdirectory(parent=parent, title="Elige la carpeta de destino de un análisis")
    if not folder:
        return None
    if not export.has_analysis(folder):
        messagebox.showerror(
            "Exportar para la web",
            "Esa carpeta no tiene resultados de un análisis.\nElige la carpeta de destino que usaste al analizar.",
            parent=parent,
        )
        return None
    return Path(folder)


def _same(a, b) -> bool:
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except (OSError, TypeError):
        return False


def resolve_camera(parent, dest: Path, current_dest=None, current_camera=None, on_camera=None):
    """``(seguir, CameraInfo o None)``: la de ``camara.json``, la del formulario si es el mismo destino, o la que se
    cargue ahora. Lo que se carga aquí se guarda en ``camara.json``."""
    camera = ci.load(dest)
    if camera is None and current_camera is not None and current_dest and _same(dest, current_dest):
        camera = current_camera
        ci.save(dest, camera)
    if camera is not None:
        return True, camera
    choice = messagebox.askyesnocancel(*NO_CAMERA_PROMPT, parent=parent)
    if choice is None:
        return False, None
    if choice is False:
        return True, None
    from desktop.ui.camera_form import open_camera_dialog

    win = open_camera_dialog(parent, None)
    parent.wait_window(win)
    if not win.result["ok"]:
        return False, None
    camera = win.result["info"]
    if camera is not None:
        ci.save(dest, camera)
        if on_camera is not None and current_dest and _same(dest, current_dest):
            on_camera(camera)
    return True, camera


def run_export(
    parent,
    dest: Path,
    camera,
    on_busy: Optional[Callable[[bool], None]] = None,
    on_done: Optional[Callable[[object], None]] = None,
    ask=messagebox.askyesno,
    show_error=messagebox.showerror,
) -> threading.Thread:
    """Exporta en un hilo (una SD lenta con cientos de fotogramas puede tardar) y muestra el resultado."""
    box: dict = {}

    def work():
        try:
            box["result"] = export.export_package(dest, camera=camera)
        except export.ExportError as exc:
            box["error"] = exc
        except Exception as exc:  # un error inesperado no deja la ventana colgada
            box["error"] = export.ExportError(str(exc))

    thread = threading.Thread(target=work, daemon=True, name="Export")
    if on_busy:
        on_busy(True)
    thread.start()

    def poll():
        if thread.is_alive():
            parent.after(100, poll)
            return
        if on_busy:
            on_busy(False)
        if "error" in box:
            err = box["error"]
            show_error("Exportar para la web", f"{message_for(err.code)}\n\n{err.message}", parent=parent)
        else:
            result = box["result"]
            if ask("Paquete listo", export.done_text(result) + "\n\n¿Abrir la carpeta?", parent=parent):
                open_folder(result.path, select=True)
        if on_done:
            on_done(box.get("result"))

    parent.after(100, poll)
    return thread
