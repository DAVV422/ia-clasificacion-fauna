"""El menú Ayuda (HU-DS-19, E-12): información del sistema, exportar diagnóstico, ver errores y acerca de."""

import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox
from typing import List, Optional, Tuple

from desktop import __version__
from desktop import settings as user_settings
from desktop.ui import texts
from desktop.ui import theme as t

ABOUT_TEXT = (
    "WWM Clasificador de cámaras trampa — v{version}\n\n"
    "Desarrollado por CETERIS404 para WWF Bolivia (InnovaHack 2026).\n\n"
    "Modelos:\n"
    "  • MegaDetector v5a — Microsoft AI for Good / Dan Morris (MIT)\n"
    "  • SpeciesNet 4.0.2a — Google (Apache 2.0)\n\n"
    "Software libre bajo la licencia AGPL-3.0. Las clasificaciones de la IA pueden tener errores: "
    "revisa los fotogramas antes de usar los datos."
)


def show_about(parent) -> None:
    messagebox.showinfo("Acerca de", ABOUT_TEXT.format(version=__version__), parent=parent)


def last_analysis_errors() -> Tuple[Optional[str], List[Tuple[str, str]]]:
    """``(destino, errores)`` del último análisis (``settings.last_destination``)."""
    from desktop.job.job_log import JobLog

    dest = user_settings.get("last_destination")
    if not dest or not Path(dest).is_dir():
        return None, []
    return dest, texts.error_list(JobLog(dest).read())


def show_errors(parent, errors: List[Tuple[str, str]], title: str = "Errores del último análisis") -> tk.Toplevel:
    """La lista de archivos con error y su mensaje, con "Copiar lista"."""
    win = tk.Toplevel(parent)
    win.title(title)
    win.configure(bg=t.BG_DARK, padx=16, pady=12)
    win.transient(parent)
    n = len(errors)
    head = "Sin errores." if not n else ("1 archivo con error:" if n == 1 else f"{n} archivos con error:")
    tk.Label(win, text=head, bg=t.BG_DARK, fg=t.TEXT_MAIN, font=t.FONT_BOLD).pack(anchor="w")
    box = tk.Text(
        win,
        height=min(18, max(4, n * 2)),
        width=90,
        bg=t.LOG_BG,
        fg=t.LOG_FG,
        font=t.FONT_SMALL,
        relief="flat",
        wrap="word",
    )
    box.pack(fill="both", expand=True, pady=(6, 8))
    box.tag_config("name", foreground=t.WARN_FG)
    for name, message in errors:
        box.insert("end", name + "\n", "name")
        box.insert("end", f"   {message}\n")
    box.config(state="disabled")
    buttons = tk.Frame(win, bg=t.BG_DARK)
    buttons.pack(anchor="e")

    def copy():
        win.clipboard_clear()
        win.clipboard_append(texts.error_list_text(errors))

    t.button(buttons, "Copiar lista", copy).pack(side="left", padx=4)
    t.button(buttons, "Cerrar", win.destroy).pack(side="left", padx=4)
    win.bind("<Escape>", lambda e: win.destroy())
    win.copy = copy  # type: ignore[attr-defined]  # para los tests
    return win


def show_last_errors(parent) -> None:
    dest, errors = last_analysis_errors()
    if dest is None:
        messagebox.showinfo("Ver errores", "Todavía no hay un análisis en este equipo.", parent=parent)
        return
    show_errors(parent, errors)


def export_diagnostics(parent, on_busy=None) -> threading.Thread:
    """En un hilo (lee el equipo y los logs); al terminar, el mensaje con "Abrir carpeta"."""
    from desktop import diagnostics
    from desktop.ui.export_flow import open_folder

    box: dict = {}

    def work():
        try:
            box["path"] = diagnostics.export_diagnostics()
        except Exception as exc:  # el diagnóstico no puede dejar la ventana colgada
            box["error"] = exc

    thread = threading.Thread(target=work, daemon=True, name="Diagnostico")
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
            messagebox.showerror(
                "Exportar diagnóstico", f"No se pudo generar el diagnóstico.\n\n{box['error']}", parent=parent
            )
            return
        path: Path = box["path"]
        where = "en el Escritorio" if path.parent.name.lower() in ("desktop", "escritorio") else f"en {path.parent}"
        if messagebox.askyesno(
            "Exportar diagnóstico",
            f"Se guardó {path.name} {where}.\nEnvía este archivo a soporte.\n\n¿Abrir la carpeta?",
            parent=parent,
        ):
            open_folder(path, select=True)

    parent.after(100, poll)
    return thread


def show_system_info(parent) -> tk.Toplevel:
    """La vista de HU-DS-20, con el botón Exportar diagnóstico (HU-DS-19)."""
    from desktop import requirements_check as rc
    from desktop.ui import requirements_view

    report = rc.check(rc.probe(user_settings.get("last_destination") and Path(user_settings.get("last_destination"))))
    return requirements_view.show_system_info(parent, report, on_export=lambda: export_diagnostics(parent))
