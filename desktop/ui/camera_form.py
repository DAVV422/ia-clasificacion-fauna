"""El formulario de los datos de la cámara (HU-DS-21, E-04 bloque 4).

``CameraForm`` es un ``tk.Frame`` reutilizable: HU-DS-21 lo muestra en un diálogo ("Datos de la cámara…") y HU-DS-22
lo coloca como bloque plegable de la ventana. La validación y los textos están en ``desktop/camera_info.py``.
"""

import tkinter as tk
from typing import Any, Callable, Dict, Optional

from desktop import camera_info as ci
from desktop.ui import theme as t
from wwm_pipeline.package import CameraInfo

HINTS = {
    "latitude": "grados decimales, p. ej. −17,78345",
    "longitude": "p. ej. −63,18211",
    "deployed_at": "dd/mm/aaaa hh:mm",
    "retrieved_at": "dd/mm/aaaa hh:mm",
}


class CameraForm(tk.Frame):
    """Los 8 campos de E-04 (todos opcionales), con su error en rojo debajo de cada uno."""

    def __init__(self, parent, on_change: Optional[Callable[[], None]] = None, **kw):
        super().__init__(parent, bg=t.BG_DARK, **kw)
        self.on_change = on_change
        self.vars: Dict[str, Any] = {}
        self.widgets: Dict[str, tk.Widget] = {}
        self.error_labels: Dict[str, tk.Label] = {}
        self._build()

    # -- construcción ----------------------------------------------------------
    def _label(self, text, row, col):
        tk.Label(self, text=text, bg=t.BG_DARK, fg=t.TEXT_DIM, font=t.FONT_SMALL, anchor="w").grid(
            row=row, column=col, sticky="w", padx=(0, 8)
        )

    def _entry(self, key, row, col, width=24):
        var = tk.StringVar()
        var.trace_add("write", lambda *_: self._changed(key))
        entry = tk.Entry(
            self,
            textvariable=var,
            width=width,
            bg=t.BG_MID,
            fg=t.TEXT_MAIN,
            insertbackground=t.TEXT_MAIN,
            disabledbackground="#1f1f1f",
            disabledforeground="#6b6b6b",
            font=t.FONT,
            relief="flat",
            bd=0,
        )
        entry.grid(row=row + 1, column=col, sticky="ew", ipady=3, padx=(0, 12))
        self.vars[key], self.widgets[key] = var, entry
        err = tk.Label(
            self, text="", bg=t.BG_DARK, fg=t.ERROR_FG, font=t.FONT_TINY, anchor="w", justify="left", wraplength=260
        )
        err.grid(row=row + 2, column=col, sticky="w", padx=(0, 12))
        self.error_labels[key] = err
        return entry

    def _build(self):
        """Compacto, en 4 columnas, para que el bloque abierto entre en 1366×768 (HU-DS-22 CA-6)."""
        for col in range(4):
            self.columnconfigure(col, weight=1, uniform="cam")
        self._label("Código (p. ej. CAM01)", 0, 0)
        self._entry("code", 0, 0, width=14)
        self._label("Nombre del lugar", 0, 1)
        self._entry("name", 0, 1, width=14)
        self._label("Latitud (p. ej. −17,78345)", 0, 2)
        self._entry("latitude", 0, 2, width=14)
        self._label("Longitud (p. ej. −63,18211)", 0, 3)
        self._entry("longitude", 0, 3, width=14)

        self._label(f"Colocación ({HINTS['deployed_at']})", 3, 0)
        self._entry("deployed_at", 3, 0, width=14)
        self._label(f"Retiro ({HINTS['retrieved_at']})", 3, 1)
        self._entry("retrieved_at", 3, 1, width=14)
        self.vars["still_installed"] = tk.BooleanVar(value=False)
        still = tk.Checkbutton(
            self,
            text="Sigue instalada",
            variable=self.vars["still_installed"],
            command=self._still_changed,
            bg=t.BG_DARK,
            fg=t.TEXT_MAIN,
            selectcolor=t.BG_MID,
            activebackground=t.BG_DARK,
            activeforeground=t.ACCENT,
            font=t.FONT_SMALL,
        )
        still.grid(row=4, column=2, sticky="w")
        self.widgets["still_installed"] = still
        self.paste_btn = t.button(self, "📋 Pegar del GPS", self.paste_gps)
        self.paste_btn.grid(row=4, column=3, sticky="w")
        self.paste_msg = tk.Label(
            self, text="", bg=t.BG_DARK, fg=t.WARN_FG, font=t.FONT_TINY, anchor="w", justify="left", wraplength=520
        )
        self.paste_msg.grid(row=5, column=2, columnspan=2, sticky="w")

        self._label("Observaciones", 6, 0)
        obs = tk.Text(
            self,
            height=2,
            width=50,
            bg=t.BG_MID,
            fg=t.TEXT_MAIN,
            insertbackground=t.TEXT_MAIN,
            font=t.FONT,
            relief="flat",
            bd=0,
            wrap="word",
        )
        obs.grid(row=7, column=0, columnspan=4, sticky="ew", padx=(0, 12))
        obs.bind("<<Modified>>", self._obs_modified)
        obs.bind("<Tab>", lambda e: (obs.tk_focusNext().focus_set(), "break")[1])
        self.widgets["observations"] = obs
        err = tk.Label(self, text="", bg=t.BG_DARK, fg=t.ERROR_FG, font=t.FONT_TINY, anchor="w")
        err.grid(row=8, column=0, columnspan=4, sticky="w")
        self.error_labels["observations"] = err

    # -- eventos ---------------------------------------------------------------
    def _changed(self, key):
        label = self.error_labels.get(key)
        if label is not None:
            label.config(text="")
        if self.on_change:
            self.on_change()

    def _obs_modified(self, _event=None):
        obs = self.widgets["observations"]
        if obs.edit_modified():  # type: ignore[attr-defined]
            obs.edit_modified(False)  # type: ignore[attr-defined]
            self._changed("observations")

    def _still_changed(self):
        still = self.vars["still_installed"].get()
        if still:
            self.vars["retrieved_at"].set("")
        self.widgets["retrieved_at"].config(state="disabled" if still else "normal")
        self._changed("retrieved_at")

    def paste_gps(self):
        """CA-2: lee el portapapeles; si no son dos números, avisa y no cambia nada."""
        try:
            text = self.clipboard_get()
        except tk.TclError:
            text = ""
        try:
            lat, lon = ci.parse_gps_paste(text)
        except ValueError as exc:
            self.paste_msg.config(text=str(exc), fg=t.WARN_FG)
            return False
        self.vars["latitude"].set(ci.format_coordinate(lat))
        self.vars["longitude"].set(ci.format_coordinate(lon))
        self.paste_msg.config(text="")
        return True

    # -- datos -----------------------------------------------------------------
    def get_form(self) -> Dict[str, Any]:
        form: Dict[str, Any] = {k: v.get() for k, v in self.vars.items()}
        form["observations"] = self.widgets["observations"].get("1.0", "end-1c")  # type: ignore[attr-defined]
        return form

    def set_info(self, info: Optional[CameraInfo]) -> None:
        values = ci.to_form(info)
        for key, var in self.vars.items():
            var.set(values[key])
        obs = self.widgets["observations"]
        obs.delete("1.0", "end")  # type: ignore[attr-defined]
        obs.insert("1.0", values["observations"])  # type: ignore[attr-defined]
        self._still_changed()
        self.show_errors({})

    def show_errors(self, errors: Dict[str, str]) -> None:
        for key, label in self.error_labels.items():
            label.config(text=errors.get(key, ""))
        if errors:
            first = next((k for k in ci.FIELDS if k in errors), None)
            if first and first in self.widgets:
                self.widgets[first].focus_set()

    def validate(self):
        info, errors = ci.validate(self.get_form())
        self.show_errors(errors)
        return info, errors

    def set_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for key, widget in self.widgets.items():
            if key == "retrieved_at" and enabled and self.vars["still_installed"].get():
                widget.config(state="disabled")
            else:
                widget.config(state=state)
        self.paste_btn.config(state=state)


def open_camera_dialog(parent, info: Optional[CameraInfo], errors: Optional[Dict[str, str]] = None):
    """El diálogo "Datos de la cámara…". Devuelve ``(aceptado, CameraInfo o None)``; Aceptar valida antes de cerrar."""
    win = tk.Toplevel(parent)
    win.title("Datos de la cámara")
    win.configure(bg=t.BG_DARK, padx=18, pady=14)
    win.transient(parent)
    tk.Label(
        win,
        text="Todos los campos son opcionales. Con código, coordenadas, fecha de colocación y si sigue instalada, "
        "la web puede crear la cámara al importar.",
        bg=t.BG_DARK,
        fg=t.TEXT_DIM,
        font=t.FONT_SMALL,
        wraplength=760,
        justify="left",
    ).pack(anchor="w", pady=(0, 8))
    form = CameraForm(win)
    form.pack(fill="x")
    form.set_info(info)
    if errors:
        form.show_errors(errors)
    result: Dict[str, Any] = {"ok": False, "info": info}

    def accept(_event=None):
        new, errs = form.validate()
        if errs:
            return
        result.update(ok=True, info=new)
        win.destroy()

    buttons = tk.Frame(win, bg=t.BG_DARK)
    buttons.pack(anchor="e", pady=(10, 0))
    t.button(buttons, "Aceptar", accept, primary=True).pack(side="left", padx=4)
    t.button(buttons, "Cancelar", win.destroy).pack(side="left", padx=4)
    win.bind("<Escape>", lambda e: win.destroy())
    win.bind("<Return>", lambda e: accept() if not isinstance(e.widget, tk.Text) else None)
    win.form = form  # type: ignore[attr-defined]  # para los tests
    win.result = result  # type: ignore[attr-defined]
    win.accept = accept  # type: ignore[attr-defined]
    return win
