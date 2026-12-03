"""Colores y fuentes de la app de escritorio: el tema oscuro del prototipo, que se conserva (E-D1)."""

BG_DARK = "#181818"  # fondo principal
BG_MID = "#242424"  # campos y fondo secundario
BG_PANEL = "#0a0a0a"  # cabecera y paneles
ACCENT = "#ffffff"
ACCENT_DARK = "#d4d4d4"  # botones
TEXT_MAIN = "#ffffff"
TEXT_DIM = "#a3a3a3"
LOG_BG = "#000000"
LOG_FG = "#ffffff"
ERROR_FG = "#ef4444"
WARN_FG = "#eab308"
OK_FG = "#4ade80"
INFO_FG = "#60a5fa"

FONT = ("Segoe UI", 10)
FONT_SMALL = ("Segoe UI", 9)
FONT_TINY = ("Segoe UI", 8)
FONT_BOLD = ("Segoe UI", 10, "bold")
FONT_TITLE = ("Segoe UI", 16, "bold")


def button(parent, text, command, *, primary=False, **kw):
    """Un botón plano con el estilo de la app."""
    import tkinter as tk

    opts = dict(
        text=text,
        command=command,
        bg=ACCENT_DARK if primary else BG_PANEL,
        fg="black" if primary else TEXT_MAIN,
        activebackground=ACCENT if primary else BG_MID,
        activeforeground="black" if primary else TEXT_MAIN,
        disabledforeground="#6b6b6b",
        font=("Segoe UI", 11, "bold") if primary else FONT_SMALL,
        relief="flat",
        bd=0,
        padx=14 if primary else 10,
        pady=6 if primary else 4,
        cursor="hand2",
        highlightthickness=1,
        highlightbackground=BG_DARK,
        highlightcolor=ACCENT,
        takefocus=1,
    )
    opts.update(kw)
    return tk.Button(parent, **opts)
