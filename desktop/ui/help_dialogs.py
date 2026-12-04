"""El menú Ayuda (HU-DS-19, E-12): información del sistema, exportar diagnóstico, ver errores y acerca de."""

import os
import sys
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
    "Modelos:\n"
    "  • MegaDetector v5a — Microsoft AI for Good / Dan Morris (MIT)\n"
    "  • SpeciesNet 4.0.2a — Google (Apache 2.0)\n\n"
    "Software libre bajo la licencia AGPL-3.0. Las clasificaciones de la IA pueden tener errores: "
    "revisa los fotogramas antes de usar los datos."
)

# (nombre, logo en public/): el logo va en un cuadro blanco para que no se pierda en el tema oscuro
SUPPORT_LOGOS = (("WWF", "wwf-cuadro.png"), ("FUNDESOC", "fundesoc-cuadro.png"))


def logo_image(name: str, height: int):
    """Un logo de ``public/`` escalado a ``height`` px, o ``None`` si falta (la ventana sigue sin él)."""
    try:
        from PIL import Image, ImageTk

        from desktop import paths

        path = paths.resource_dir() / "public" / name
        if not path.is_file():
            return None
        img = Image.open(path)
        img = img.resize((max(1, round(img.size[0] * height / img.size[1])), height), Image.Resampling.LANCZOS)
        return ImageTk.PhotoImage(img)
    except Exception:
        return None


def open_url(url: str) -> bool:
    """Abre un enlace (web o ``mailto:``) con el programa del sistema. ``False`` si no hay ninguno."""
    try:
        if sys.platform == "win32":
            os.startfile(url)  # type: ignore[attr-defined]
            return True
        import webbrowser  # pragma: no cover - la app es solo para Windows

        return webbrowser.open(url)  # pragma: no cover
    except OSError:
        return False


def contact(parent) -> None:
    """Abre el correo con el asunto escrito; sin programa de correo, muestra la dirección para copiarla."""
    if open_url(texts.contact_mailto(__version__)):
        return
    parent.clipboard_clear()
    parent.clipboard_append(texts.CONTACT_EMAIL)
    messagebox.showinfo(
        "Contactar al equipo de desarrollo",
        f"No hay un programa de correo configurado en este equipo.\n\n"
        f"Escribe a {texts.CONTACT_EMAIL} (ya está copiado al portapapeles).",
        parent=parent,
    )


def _link(parent, text: str, command) -> tk.Label:
    label = tk.Label(
        parent, text=text, bg=t.BG_DARK, fg=t.INFO_FG, font=(*t.FONT_SMALL, "underline"), cursor="hand2", anchor="w"
    )
    label.bind("<Button-1>", lambda e: command())
    return label


def show_about(parent) -> tk.Toplevel:
    """Acerca de: versión, créditos con los logos de WWF y FUNDESOC, contacto y código fuente."""
    win = tk.Toplevel(parent)
    win.title("Acerca de")
    win.configure(bg=t.BG_DARK, padx=20, pady=16)
    win.transient(parent)
    win.resizable(False, False)
    tk.Label(
        win,
        text=texts.WINDOW_TITLE.format(version=__version__),
        bg=t.BG_DARK,
        fg=t.TEXT_MAIN,
        font=t.FONT_BOLD,
        anchor="w",
    ).pack(fill="x")
    tk.Label(win, text=texts.CREDITS, bg=t.BG_DARK, fg=t.TEXT_MAIN, font=t.FONT_SMALL, anchor="w", justify="left").pack(
        fill="x", pady=(8, 6)
    )

    logos = tk.Frame(win, bg=t.BG_DARK)
    logos.pack(anchor="w", pady=(0, 10))
    win.logos = []  # type: ignore[attr-defined]
    for name, file in SUPPORT_LOGOS:
        tk.Label(logos, text=name, bg=t.BG_DARK, fg=t.TEXT_MAIN, font=t.FONT_BOLD).pack(side="left", padx=(0, 6))
        img = logo_image(file, 56)
        if img:
            win.logos.append(img)  # type: ignore[attr-defined]
            tk.Label(logos, image=img, bg=t.BG_DARK).pack(side="left", padx=(0, 20))

    tk.Label(
        win,
        text=ABOUT_TEXT,
        bg=t.BG_DARK,
        fg=t.TEXT_DIM,
        font=t.FONT_SMALL,
        anchor="w",
        justify="left",
        wraplength=460,
    ).pack(fill="x")

    links = tk.Frame(win, bg=t.BG_DARK)
    links.pack(fill="x", pady=(10, 0))
    for title, text, command in (
        ("Contacto:", texts.CONTACT_EMAIL, lambda: contact(win)),
        ("LinkedIn:", texts.LINKEDIN_URL, lambda: open_url(texts.LINKEDIN_URL)),
        ("Código fuente:", texts.REPO_URL, lambda: open_url(texts.REPO_URL)),
    ):
        row = tk.Frame(links, bg=t.BG_DARK)
        row.pack(fill="x")
        tk.Label(row, text=title, bg=t.BG_DARK, fg=t.TEXT_DIM, font=t.FONT_SMALL, width=13, anchor="w").pack(
            side="left"
        )
        _link(row, text, command).pack(side="left")

    t.button(win, "Cerrar", win.destroy).pack(anchor="e", pady=(14, 0))
    win.bind("<Escape>", lambda e: win.destroy())
    return win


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
