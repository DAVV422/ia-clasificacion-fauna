"""La ventana principal (HU-DS-22, "Pantallas", E-04, E-05, E-09). Reemplaza a la ventana del prototipo.

Solo crea los widgets, los conecta y consume la cola de eventos de ``FolderJob``. Todo lo que decide algo (si se
habilita Iniciar, qué texto mostrar, cuánto falta) está en ``form_state``, ``progress``, ``summary`` y ``texts``, con
tests. El análisis corre en un hilo (HU-DS-01); la exportación y el diagnóstico también (HU-DS-17, HU-DS-19).
"""

import contextlib
import logging
import queue
import sys
import threading
import tkinter as tk
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import List, Optional

from desktop import __version__, paths
from desktop import camera_info as ci
from desktop import settings as user_settings
from desktop.job.actions import make_relocate_action
from desktop.job.events import FileDone, JobDone, JobError, JobStarted, Progress
from desktop.job.folder_job import FolderJob, configure_threads, list_media
from desktop.job.job_log import JobLog
from desktop.ui import export_flow, help_dialogs, texts
from desktop.ui import theme as t
from desktop.ui.camera_form import CameraForm
from desktop.ui.form_state import (
    LARGE_FOLDER_ENTRIES,
    DestCheck,
    FormState,
    SourceScan,
    check_destination,
    count_entries,
    scan_source,
    start_blockers,
    start_enabled,
)
from desktop.ui.progress import ProgressTracker
from desktop.ui.summary import RunSummary, build_summary
from wwm_pipeline.config import PipelineConfig

logger = logging.getLogger("desktop.ui")
MANUAL_NAME = "Manual_WWM_Clasificador.pdf"  # HU-DS-15


def make_models():
    """MegaDetector y SpeciesNet desde AppData (HU-DS-04) o la instalación (HU-DS-13); SpeciesNet de su carpeta."""
    from wwm_pipeline.models import ModelRegistry

    return ModelRegistry(paths.megadetector_path(), paths.speciesnet_dir(), md_threshold=0.30)


class ToolTip:
    """El ⓘ del origen: un texto al pasar el mouse."""

    def __init__(self, widget, text_fn):
        self.widget, self.text_fn, self.tip = widget, text_fn, None
        widget.bind("<Enter>", self.show)
        widget.bind("<Leave>", self.hide)

    def show(self, _event=None):
        text = self.text_fn()
        if not text or self.tip is not None:
            return
        x = self.widget.winfo_rootx() + 16
        y = self.widget.winfo_rooty() + 20
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(
            self.tip,
            text=text,
            bg="#333333",
            fg=t.TEXT_MAIN,
            font=t.FONT_SMALL,
            wraplength=380,
            justify="left",
            padx=8,
            pady=4,
        ).pack()

    def hide(self, _event=None):
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None


class ScrollArea(tk.Frame):
    """Un marco con scroll vertical: los bloques 1–4 se desplazan si la ventana es baja (1366×768 al 125 %), y el
    botón Iniciar, el progreso y el registro siguen a la vista (CA-6)."""

    def __init__(self, parent, **kw):
        super().__init__(parent, bg=t.BG_DARK, **kw)
        self.canvas = tk.Canvas(self, bg=t.BG_DARK, highlightthickness=0, bd=0, height=1)
        self.vbar = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=t.BG_DARK)
        self._window = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._window, width=e.width))
        self.bind_all("<MouseWheel>", self._wheel, add="+")
        self.scrollable = False

    def _wheel(self, event):
        if not self.scrollable:
            return
        widget = event.widget
        while widget is not None:  # solo si el puntero está sobre los bloques
            if widget is self.canvas:
                self.canvas.yview_scroll(int(-event.delta / 120), "units")
                return
            widget = getattr(widget, "master", None)

    def fit(self, height: int) -> None:
        """Alto visible: todo el contenido si entra; si no, ``height`` con la barra de desplazamiento."""
        need = self.inner.winfo_reqheight()
        shown = max(80, min(need, height))
        if int(float(self.canvas.cget("height"))) != shown:
            self.canvas.configure(height=shown)
        scrollable = need > shown
        if scrollable != self.scrollable:
            self.scrollable = scrollable
            if scrollable:
                self.vbar.pack(side="right", fill="y")
            else:
                self.vbar.pack_forget()
                self.canvas.yview_moveto(0)

    def show(self, widget) -> None:
        """Desplaza para que ``widget`` quede a la vista."""
        if not self.scrollable:
            return
        self.update_idletasks()
        top = widget.winfo_rooty() - self.inner.winfo_rooty()
        self.canvas.yview_moveto(max(0.0, top / max(1, self.inner.winfo_reqheight()) - 0.02))


LOG_MIN_HEIGHT = 70


class MainWindow(tk.Tk):
    def __init__(self, models=None, load_models: bool = True):
        self._closed = False
        self._poll_id: Optional[str] = None
        self._refresh_id: Optional[str] = None
        super().__init__()
        self.title(texts.WINDOW_TITLE.format(version=__version__))
        self.configure(bg=t.BG_DARK)
        self.geometry("980x700")
        self.minsize(760, 520)  # entra en 1366×768 al 100 % y al 125 % (CA-6): los bloques 1–4 se desplazan
        try:
            icon = paths.resource_dir() / "public" / "logo.ico"
            if icon.exists():
                self.iconbitmap(str(icon))
        except tk.TclError:
            pass

        self.models = models if models is not None else make_models()
        self.model_ready = False
        self.job_events: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.is_running = False
        self.busy = False
        self._close_after_job = False
        self._job_log: Optional[JobLog] = None
        self._job_thread: Optional[threading.Thread] = None
        self._done_events: List[FileDone] = []
        self._stage: Optional[str] = None
        self._current_file: Optional[str] = None
        self.tracker = ProgressTracker()
        self.source_scan = SourceScan()
        self.dest_check = DestCheck(False, "")
        self.camera_open = False
        self.lang_var = tk.StringVar(value=user_settings.get("common_name_lang", "en") or "en")
        self.last_summary: Optional[RunSummary] = None
        self.summary_window: Optional[tk.Toplevel] = None

        self._build_menu()
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Return>", self._on_return)
        self._poll()
        self.refresh()
        if load_models:
            self.after(300, self._load_models_async)
        else:
            self.model_ready = True
            self.status_dot.config(text="⬤  Listo", fg=t.OK_FG)
        self.after(10, self._close_splash)

    # =======================================================================
    # Construcción
    # =======================================================================
    def _build_menu(self):
        menubar = tk.Menu(self)
        self.file_menu = tk.Menu(menubar, tearoff=0)
        self.file_menu.add_command(label="Exportar para la web…", command=self._on_export, underline=0)
        self.file_menu.add_separator()
        self.file_menu.add_command(label="Salir", command=self._on_close, underline=0)
        menubar.add_cascade(label="Archivo", menu=self.file_menu, underline=0)  # Alt+A

        self.config_menu = tk.Menu(menubar, tearoff=0)
        names = tk.Menu(self.config_menu, tearoff=0)
        names.add_radiobutton(label="Inglés", value="en", variable=self.lang_var, command=self._on_lang)
        names.add_radiobutton(
            label=f"Español ({texts.SPANISH_COUNT} especies)", value="es", variable=self.lang_var, command=self._on_lang
        )
        self.config_menu.add_cascade(label="Nombres comunes", menu=names)
        menubar.add_cascade(label="Configuración", menu=self.config_menu, underline=0)

        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="Manual", command=self._open_manual)
        help_menu.add_command(label="Información del sistema", command=lambda: help_dialogs.show_system_info(self))
        help_menu.add_command(label="Exportar diagnóstico", command=self._on_diagnostics)
        help_menu.add_command(
            label="Ver errores del último análisis", command=lambda: help_dialogs.show_last_errors(self)
        )
        help_menu.add_separator()
        help_menu.add_command(label="Contactar al equipo de desarrollo", command=lambda: help_dialogs.contact(self))
        help_menu.add_command(label="Código fuente (GitHub)", command=lambda: help_dialogs.open_url(texts.REPO_URL))
        help_menu.add_separator()
        help_menu.add_command(label="Acerca de", command=lambda: help_dialogs.show_about(self))
        menubar.add_cascade(label="Ayuda", menu=help_menu, underline=1)
        self.config(menu=menubar)

    def _section(self, parent, text):
        tk.Label(parent, text=text, bg=t.BG_DARK, fg=t.TEXT_MAIN, font=t.FONT_BOLD, anchor="w").pack(
            fill="x", pady=(8, 2)
        )

    def _folder_row(self, parent, var, command):
        row = tk.Frame(parent, bg=t.BG_DARK)
        row.pack(fill="x")
        entry = tk.Entry(
            row,
            textvariable=var,
            bg=t.BG_MID,
            fg=t.TEXT_MAIN,
            insertbackground=t.TEXT_MAIN,
            font=t.FONT,
            relief="flat",
            bd=0,
            disabledbackground="#1f1f1f",
            disabledforeground="#6b6b6b",
        )
        entry.pack(side="left", fill="x", expand=True, ipady=4)
        button = t.button(row, "Elegir…", command)
        button.pack(side="left", padx=(6, 0))
        info = tk.Frame(parent, bg=t.BG_DARK)
        info.pack(fill="x")
        label = tk.Label(info, text="", bg=t.BG_DARK, fg=t.TEXT_DIM, font=t.FONT_SMALL, anchor="w", justify="left")
        label.pack(side="left")
        return entry, button, label, info

    def _build_ui(self):
        # ── Cabecera ─────────────────────────────────────────────────────────
        header = tk.Frame(self, bg=t.BG_PANEL, padx=18, pady=8)
        header.pack(fill="x")
        try:
            from PIL import Image, ImageTk

            logo = paths.resource_dir() / "public" / "logo.jpeg"
            if logo.exists():
                img = Image.open(logo)
                img = img.resize((int(img.size[0] * 34 / img.size[1]), 34), Image.Resampling.LANCZOS)
                self.logo_img = ImageTk.PhotoImage(img)
                tk.Label(header, image=self.logo_img, bg=t.BG_PANEL).pack(side="left", padx=(0, 12))
        except Exception:  # sin logo no pasa nada
            pass
        tk.Label(header, text="WWM Clasificador de cámaras trampa", font=t.FONT_TITLE, bg=t.BG_PANEL, fg=t.ACCENT).pack(
            side="left"
        )
        self.status_dot = tk.Label(
            header, text="⬤  Cargando el modelo…", font=t.FONT_SMALL, bg=t.BG_PANEL, fg=t.WARN_FG
        )
        self.status_dot.pack(side="right")

        self.header = header
        footer = tk.Frame(self, bg=t.BG_DARK, padx=18, pady=3)
        footer.pack(fill="x", side="bottom")
        # Créditos de apoyo: "Con el apoyo de  WWF [logo]  FUNDESOC [logo]"; sin el logo queda el nombre
        small = ("Segoe UI", 8, "italic")
        tk.Label(footer, text=texts.SUPPORT_LABEL, bg=t.BG_DARK, fg=t.TEXT_DIM, font=small).pack(
            side="left", padx=(0, 8)
        )
        self.support_logos = []
        for name, file in help_dialogs.SUPPORT_LOGOS:
            tk.Label(footer, text=name, bg=t.BG_DARK, fg=t.TEXT_MAIN, font=t.FONT_TINY).pack(side="left", padx=(0, 4))
            img = help_dialogs.logo_image(file, 26)
            if img:
                self.support_logos.append(img)
                tk.Label(footer, image=img, bg=t.BG_DARK).pack(side="left", padx=(0, 12))
        # "Desarrollado por CETERIS404 para WWF Bolivia · InnovaHack 2026", con los nombres resaltados como WWF y
        # FUNDESOC. Se empaqueta de derecha a izquierda.
        for text, strong in (
            ("InnovaHack 2026", True),
            ("para WWF Bolivia ·", False),
            ("CETERIS404", True),
            ("Desarrollado por", False),
        ):
            tk.Label(
                footer,
                text=text,
                bg=t.BG_DARK,
                fg=t.TEXT_MAIN if strong else t.TEXT_DIM,
                font=t.FONT_TINY if strong else small,
            ).pack(side="right", padx=(4, 0))
        self.footer = footer
        # Los bloques 1–4 van en un área con scroll; Iniciar, el progreso y el registro quedan siempre a la vista
        self.scroll = ScrollArea(self)
        self.scroll.pack(fill="x")
        body = tk.Frame(self.scroll.inner, bg=t.BG_DARK, padx=18)
        body.pack(fill="x", pady=(0, 4))

        # ── 1 · Origen ───────────────────────────────────────────────────────
        self._section(body, "1. Carpeta con los videos e imágenes")
        self.source_var = tk.StringVar()
        self.source_entry, self.source_btn, self.source_info, info = self._folder_row(
            body, self.source_var, self._choose_source
        )
        self.source_tip = tk.Label(
            info, text="ⓘ", bg=t.BG_DARK, fg=t.INFO_FG, font=t.FONT_SMALL, cursor="question_arrow"
        )
        ToolTip(
            self.source_tip,
            lambda: self.source_scan.tooltip if self.source_scan.total or self.source_scan.ignored_files else "",
        )
        self.source_var.trace_add("write", lambda *_: self._schedule_scan())

        # ── 2 · Destino ──────────────────────────────────────────────────────
        self._section(body, "2. Carpeta de destino")
        self.dest_var = tk.StringVar()
        self.dest_entry, self.dest_btn, self.dest_info, _ = self._folder_row(body, self.dest_var, self._choose_dest)
        self.dest_var.trace_add("write", lambda *_: self._schedule_scan())

        # ── 3 · Acción ───────────────────────────────────────────────────────
        self._section(body, "3. ¿Qué hacer con los archivos clasificados?")
        actions = tk.Frame(body, bg=t.BG_DARK)
        actions.pack(fill="x")
        self.action_var = tk.StringVar(value="copy")
        self.action_radios = []
        for text, value in (("Copiar (el original queda en su lugar)", "copy"), ("Mover", "move")):
            rb = tk.Radiobutton(
                actions,
                text=text,
                variable=self.action_var,
                value=value,
                command=self._on_action,
                bg=t.BG_DARK,
                fg=t.TEXT_MAIN,
                selectcolor=t.BG_MID,
                activebackground=t.BG_DARK,
                activeforeground=t.ACCENT,
                font=t.FONT,
                takefocus=1,
            )
            rb.pack(side="left", padx=(0, 18))
            self.action_radios.append(rb)

        # ── 4 · Datos de la cámara (plegable) ────────────────────────────────
        cam_head = tk.Frame(body, bg=t.BG_DARK)
        cam_head.pack(fill="x", pady=(10, 0))
        self.camera_toggle = tk.Button(
            cam_head,
            text="▸ 4. Datos de la cámara (opcional, para exportar a la web)",
            command=self.toggle_camera,
            bg=t.BG_DARK,
            fg=t.TEXT_MAIN,
            activebackground=t.BG_DARK,
            activeforeground=t.ACCENT,
            font=t.FONT_BOLD,
            relief="flat",
            bd=0,
            cursor="hand2",
            anchor="w",
            highlightthickness=1,
            highlightbackground=t.BG_DARK,
        )
        self.camera_toggle.pack(side="left")
        self.camera_status = tk.Label(cam_head, text="[sin datos]", bg=t.BG_DARK, fg=t.TEXT_DIM, font=t.FONT_SMALL)
        self.camera_status.pack(side="left", padx=10)
        self.camera_box = tk.Frame(body, bg=t.BG_DARK)
        self.camera_form = CameraForm(self.camera_box, on_change=self._on_camera_change)
        self.camera_form.pack(fill="x", pady=(4, 0))

        # ── Iniciar / Detener ────────────────────────────────────────────────
        self.buttons = tk.Frame(self, bg=t.BG_DARK, padx=18)
        self.buttons.pack(fill="x", pady=(6, 4))
        self.start_btn = t.button(self.buttons, "▶  Iniciar análisis", self._on_start, primary=True)
        self.start_btn.pack(side="left")
        self.stop_btn = t.button(
            self.buttons,
            "⏹  Detener",
            self._on_stop,
            bg="#7f1d1d",
            fg="white",
            activebackground=t.ERROR_FG,
            state="disabled",
        )
        self.stop_btn.pack(side="left", padx=10)
        self.blocker_label = tk.Label(self.buttons, text="", bg=t.BG_DARK, fg=t.TEXT_DIM, font=t.FONT_SMALL, anchor="w")
        self.blocker_label.pack(side="left", padx=6)

        # ── Progreso ─────────────────────────────────────────────────────────
        prog = tk.Frame(self, bg=t.BG_DARK, padx=18)
        prog.pack(fill="x")
        self.prog = prog
        self.stage_label = tk.Label(prog, text="Progreso", bg=t.BG_DARK, fg=t.TEXT_DIM, font=t.FONT_SMALL, anchor="w")
        self.stage_label.pack(fill="x")
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            "WWF.Horizontal.TProgressbar",
            background=t.ACCENT_DARK,
            troughcolor=t.BG_MID,
            bordercolor=t.BG_MID,
            lightcolor=t.ACCENT,
            darkcolor=t.ACCENT_DARK,
        )
        bar_row = tk.Frame(prog, bg=t.BG_DARK)
        bar_row.pack(fill="x")
        self.progress_var = tk.DoubleVar(value=0)
        ttk.Progressbar(bar_row, variable=self.progress_var, maximum=100, style="WWF.Horizontal.TProgressbar").pack(
            side="left", fill="x", expand=True, pady=2
        )
        self.percent_label = tk.Label(bar_row, text="0 %", bg=t.BG_DARK, fg=t.TEXT_DIM, font=t.FONT_SMALL, width=6)
        self.percent_label.pack(side="left")
        self.time_label = tk.Label(prog, text="", bg=t.BG_DARK, fg=t.TEXT_DIM, font=t.FONT_SMALL, anchor="w")
        self.time_label.pack(fill="x")
        self.counters_label = tk.Label(prog, text="", bg=t.BG_DARK, fg=t.TEXT_MAIN, font=t.FONT_SMALL, anchor="w")
        self.counters_label.pack(fill="x")

        # ── Registro ─────────────────────────────────────────────────────────
        log_head = tk.Frame(self, bg=t.BG_DARK, padx=18)
        log_head.pack(fill="x", pady=(4, 0))
        self.log_head = log_head
        tk.Label(log_head, text="Registro", bg=t.BG_DARK, fg=t.TEXT_DIM, font=t.FONT_SMALL).pack(side="left")
        t.button(log_head, "Limpiar", self._clear_log, font=t.FONT_TINY, takefocus=0).pack(side="right")
        self.log_text = scrolledtext.ScrolledText(
            self,
            height=4,
            bg=t.LOG_BG,
            fg=t.LOG_FG,
            relief="flat",
            padx=8,
            pady=6,
            wrap="word",
            takefocus=0,
            font=("Cascadia Code", 9) if sys.platform == "win32" else ("Courier", 9),
        )
        self.log_text.pack(fill="both", expand=True, padx=18, pady=(2, 6))
        self.log_text.config(state="disabled")
        for tag, color in (
            ("ok", t.ACCENT),
            ("warn", t.WARN_FG),
            ("error", t.ERROR_FG),
            ("dim", t.TEXT_DIM),
            ("head", t.INFO_FG),
        ):
            self.log_text.tag_config(tag, foreground=color)

        self.bind("<Configure>", self._fit, add="+")
        # Lo que se bloquea mientras se analiza (CA-4)
        self.lockable = [self.source_entry, self.source_btn, self.dest_entry, self.dest_btn, *self.action_radios]

    # =======================================================================
    # Registro de la ventana
    # =======================================================================
    def log(self, message: str, tag: str = "ok", when: Optional[datetime] = None) -> None:
        line = texts.timed(message, when or datetime.now())
        self.log_text.config(state="normal")
        self.log_text.insert("end", line + "\n", tag)
        self.log_text.see("end")
        self.log_text.config(state="disabled")
        level = logging.ERROR if tag == "error" else logging.WARNING if tag == "warn" else logging.INFO
        logger.log(level, message.strip())

    def _clear_log(self):
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.config(state="disabled")

    # =======================================================================
    # Estado LISTA: origen, destino, cámara e Iniciar
    # =======================================================================
    def _choose_source(self):
        folder = filedialog.askdirectory(parent=self, title="Elige la carpeta con los videos e imágenes")
        if folder:
            self.source_var.set(str(Path(folder)))

    def _choose_dest(self):
        folder = filedialog.askdirectory(parent=self, title="Elige la carpeta de destino")
        if folder:
            self.dest_var.set(str(Path(folder)))
            self.preload_camera(folder)

    def preload_camera(self, dest) -> None:
        """HU-DS-21 CA-5: si el destino ya tiene ``camara.json``, se precarga."""
        info = ci.load(dest)
        if info is not None:
            self.camera_form.set_info(info)
            self._on_camera_change()

    def _schedule_scan(self):
        if self._refresh_id is not None:
            self.after_cancel(self._refresh_id)
        self._refresh_id = self.after(250, self.update_form)

    def update_form(self) -> None:
        """Vuelve a contar el origen y revisar el destino (el conteo, en un hilo si la carpeta es enorme)."""
        self._refresh_id = None
        source = self.source_var.get().strip()
        if source and count_entries(source) > LARGE_FOLDER_ENTRIES:
            self.source_info.config(text="Contando los archivos…", fg=t.TEXT_DIM)
            box: dict = {}
            thread = threading.Thread(target=lambda: box.update(scan=scan_source(source)), daemon=True)
            thread.start()

            def wait():
                if thread.is_alive():
                    self.after(100, wait)
                elif self.source_var.get().strip() == source:
                    self._apply_scan(box["scan"])

            self.after(100, wait)
        else:
            self._apply_scan(scan_source(source))

    def _apply_scan(self, scan: SourceScan) -> None:
        self.source_scan = scan
        color = t.ERROR_FG if self.source_var.get().strip() and not scan.ok else t.TEXT_DIM
        self.source_info.config(text=scan.text, fg=color)
        if scan.subfolders or scan.ignored_files:
            self.source_tip.pack(side="left", padx=4)
        else:
            self.source_tip.pack_forget()
        self.dest_check = check_destination(
            self.dest_var.get().strip(), self.source_var.get().strip(), scan.total_bytes, self.action_var.get()
        )
        if self.dest_check.error:
            self.dest_info.config(text=self.dest_check.error, fg=t.ERROR_FG)
        elif self.dest_check.warning:
            self.dest_info.config(text=f"{self.dest_check.text} · {self.dest_check.warning}", fg=t.WARN_FG)
        else:
            self.dest_info.config(text=self.dest_check.text, fg=t.TEXT_DIM)
        self.refresh()

    def form_state(self) -> FormState:
        return FormState(
            model_ready=self.model_ready,
            source=self.source_scan,
            dest=self.dest_check,
            running=self.is_running,
            busy=self.busy,
        )

    def refresh(self) -> None:
        """Habilita o no Iniciar (CA-1) y bloquea lo que corresponde (CA-4)."""
        state = self.form_state()
        enabled = start_enabled(state)
        if self.is_running:
            self.start_btn.config(state="disabled", text="⏳  Analizando…")
        else:
            self.start_btn.config(state="normal" if enabled else "disabled", text="▶  Iniciar análisis")
        blockers = start_blockers(state)
        shown = "" if self.is_running or not blockers else blockers[0]
        self.blocker_label.config(text=shown)
        locked = self.is_running or self.busy
        for widget in self.lockable:
            widget.config(state="disabled" if locked else "normal")
        self.camera_form.set_enabled(not locked)
        self.camera_toggle.config(state="normal")
        self.file_menu.entryconfig(0, state="disabled" if locked else "normal")
        self.config_menu.entryconfig(0, state="disabled" if locked else "normal")

    def _on_return(self, event):
        if isinstance(event.widget, tk.Text):
            return None
        if str(self.start_btn.cget("state")) == "normal" and not self.is_running:
            self._on_start()
        return "break"

    def _on_action(self):
        if self.action_var.get() == "move" and not user_settings.get("move_warning_shown"):
            messagebox.showwarning(*texts.MOVE_WARNING, parent=self)  # E-04: una sola vez
            with contextlib.suppress(OSError):
                user_settings.set_value("move_warning_shown", True)
        self._schedule_scan()

    def _fit(self, _event=None) -> None:
        """Los bloques 1–4 ocupan lo que dejan la cabecera, Iniciar, el progreso, un registro mínimo y el pie."""
        if self._closed:
            return
        fixed = sum(w.winfo_reqheight() for w in (self.header, self.buttons, self.prog, self.log_head, self.footer))
        self.scroll.fit(self.winfo_height() - fixed - LOG_MIN_HEIGHT - 20)

    def toggle_camera(self):
        self.camera_open = not self.camera_open
        if self.camera_open:
            self.camera_box.pack(fill="x", after=self.camera_toggle.master)
        else:
            self.camera_box.pack_forget()
        arrow = "▾" if self.camera_open else "▸"
        self.camera_toggle.config(text=f"{arrow} 4. Datos de la cámara (opcional, para exportar a la web)")
        self.update_idletasks()
        self._fit()
        if self.camera_open:
            self.scroll.show(self.camera_toggle)

    def _on_camera_change(self):
        info, errors = ci.validate(self.camera_form.get_form())
        text = "incompleto: revisa los campos" if errors else ci.status_text(info)
        self.camera_status.config(text=f"[{text}]", fg=t.ERROR_FG if errors else t.TEXT_DIM)

    def _on_lang(self):
        lang = self.lang_var.get()
        if lang == "es":
            messagebox.showinfo(*texts.LANG_WARNING, parent=self)  # CA-9
        with contextlib.suppress(OSError):
            user_settings.set_value("common_name_lang", lang)  # CA-8: el próximo análisis lo usa

    def pipeline_config(self) -> PipelineConfig:
        lang = user_settings.get("common_name_lang", "en")
        return replace(PipelineConfig.desktop(), common_name_lang=lang if lang in ("en", "es") else "en")

    # =======================================================================
    # Modelos
    # =======================================================================
    def _close_splash(self):
        try:
            import pyi_splash  # type: ignore[import-not-found]

            if pyi_splash.is_alive():
                pyi_splash.close()
        except Exception:
            pass

    def _load_models_async(self):
        self.log("⏳  Cargando el modelo…", "warn")

        def task():
            try:
                configure_threads()  # deja un núcleo libre para la interfaz
                self.models.load()
                self.after(0, self._models_loaded, None)
            except Exception as exc:
                logger.exception("No se pudo cargar el modelo")
                self.after(0, self._models_loaded, exc)

        threading.Thread(target=task, daemon=True, name="CargarModelos").start()

    def _models_loaded(self, error):
        if self._closed:
            return
        if error is None:
            self.model_ready = True
            self.status_dot.config(text="⬤  Listo", fg=t.OK_FG)
            self.log("✅  Modelo listo. Elige las carpetas y pulsa Iniciar.", "ok")
        else:
            self.status_dot.config(text="⬤  Error en el modelo", fg=t.ERROR_FG)
            self.log(f"❌  {texts.message_for('MODEL_LOAD_FAILED')} ({error})", "error")
        self.refresh()

    # =======================================================================
    # Analizar
    # =======================================================================
    def _on_start(self):
        if self.is_running:
            return
        self.update_form()  # por si escribió la ruta a mano
        if not start_enabled(self.form_state()):
            return
        camera, errors = self.camera_form.validate()
        if errors:  # HU-DS-21 CA-5: con datos inválidos, el análisis no empieza
            if not self.camera_open:
                self.toggle_camera()
            self.camera_form.show_errors(errors)
            self.log("⚠  Revisa los datos de la cámara antes de iniciar.", "warn")
            return
        source = self.source_var.get().strip()
        dest = Path(self.dest_var.get().strip())
        action = self.action_var.get()
        log = JobLog(dest)
        try:
            if log.exists():  # HU-DS-14 · E-08: continuar o empezar de nuevo
                remaining = log.remaining_estimate(list_media(Path(source)))
                choice = messagebox.askyesnocancel(*texts.resume_prompt(log.info(), source, remaining), parent=self)
                if choice is None:
                    return
                if choice is False:
                    log.backup()
            dest.mkdir(parents=True, exist_ok=True)
            log.start(source, action)
            if camera is not None:
                ci.save(dest, camera)
        except OSError as exc:
            messagebox.showerror("Error", f"{texts.message_for('DESTINATION_NOT_WRITABLE')}\n\n{exc}", parent=self)
            return
        with contextlib.suppress(OSError):
            user_settings.remember_analysis(source, dest)  # F5-D8
        self._job_log = log
        self.is_running = True
        self._close_after_job = False
        self._done_events = []
        self.stop_event = threading.Event()
        self.tracker = ProgressTracker()
        self.progress_var.set(0)
        self.percent_label.config(text="0 %")
        self.stop_btn.config(state="normal", text="⏹  Detener")
        self.refresh()
        job = FolderJob(
            source,
            self.models,
            self.job_events,
            self.stop_event,
            apply_action=make_relocate_action(dest, action, previous_error_copy=log.error_copy),
            config=self.pipeline_config(),
            dest=dest,
            record=log.append,
            has_line=log.has_line,
            skip=log.is_processed,
            run_id=log.run_id,
        )
        # HU-DS-31: no-daemon, para que salir de Python espere el final de la sección de guardado
        self._job_thread = threading.Thread(target=job.run, daemon=False, name="FolderJob")
        self._job_thread.start()

    def _on_stop(self):
        if self.is_running and not self.stop_event.is_set():
            self.stop_event.set()
            self.stop_btn.config(state="disabled", text="⏳  Deteniendo…")
            self.log(texts.stopping_text(self._stage, self._current_file), "warn")

    def _on_close(self):
        """HU-DS-31 CA-4: con un análisis en curso, pregunta; con Sí, detiene y cierra al llegar JobDone."""
        if not self.is_running:
            self.destroy()
            return
        if self._close_after_job:
            return
        if messagebox.askyesno(*texts.CLOSE_PROMPT, parent=self):
            self._close_after_job = True
            self._on_stop()

    def destroy(self):
        """Cancela los sondeos pendientes: después de cerrar no se toca ningún widget (HU-DS-31)."""
        self._closed = True
        for attr in ("_poll_id", "_refresh_id"):
            pending = getattr(self, attr, None)
            if pending is not None:
                with contextlib.suppress(tk.TclError):
                    self.after_cancel(pending)
                setattr(self, attr, None)
        super().destroy()

    def _poll(self):
        self._poll_id = None
        while not self.job_events.empty():
            self._on_job_event(self.job_events.get_nowait())
            if self._closed:
                return
        if self.is_running:
            self.time_label.config(text=self.tracker.time_text)
        self._poll_id = self.after(100, self._poll)

    def _ref(self) -> Optional[str]:
        return self._job_log.run_id if self._job_log is not None else None

    def _on_job_event(self, event):
        self.tracker.on_event(event)
        if isinstance(event, JobStarted):
            if not event.total and event.already_done:
                self.log(f"✅  Los {event.already_done} archivos de la carpeta ya estaban analizados.", "ok")
            elif not event.total:
                self.log("⚠  No se encontraron imágenes ni videos en la carpeta.", "warn")
            else:
                extra = f" ({event.already_done} ya analizados se saltan)" if event.already_done else ""
                verb = "copiando" if self.action_var.get() == "copy" else "moviendo"
                self.log(f"▶  Analizando {event.total} archivos, {verb} los clasificados{extra}.", "head")
        elif isinstance(event, Progress):
            self._stage, self._current_file = event.stage, event.file_name
        elif isinstance(event, FileDone):
            self._stage = None
            self._done_events.append(event)
            lines = texts.file_done_lines(event, self.tracker.total, ref=self._ref())
            detail, tag = lines[1] if len(lines) > 1 else ("", "dim")
            self.log(f"{event.file_name} → {detail.strip()}", tag)
            for extra, extra_tag in lines[2:]:
                self.log(f"   {extra.strip()}", extra_tag)
        elif isinstance(event, JobError):
            self.log(f"❌  {texts.job_error_text(event, ref=self._ref())}", "error")
        elif isinstance(event, JobDone):
            self._finish(event)
            return
        self._show_progress()

    def _show_progress(self):
        self.stage_label.config(text=self.tracker.stage_text, fg=t.TEXT_MAIN)
        percent = self.tracker.percent
        self.progress_var.set(percent)
        self.percent_label.config(text=f"{percent:.0f} %")
        self.time_label.config(text=self.tracker.time_text)
        self.counters_label.config(text=self.tracker.counters_text)

    def _finish(self, event: JobDone):
        ref = self._ref()
        if self._job_log is not None:  # JobDone es el último evento: el hilo ya no escribe
            self._job_log.close()
            self._job_log = None
        summary = build_summary(self._done_events, event.summary, ref=ref)
        self.last_summary = summary
        self.is_running = False
        self._stage = self._current_file = None
        self.stop_btn.config(state="disabled", text="⏹  Detener")
        if not event.summary.stopped and event.summary.total:
            self.progress_var.set(100)
            self.percent_label.config(text="100 %")
        self.stage_label.config(text=summary.title if event.summary.total else "Progreso")
        self.log(f"{'⏹' if summary.stopped else '✅'}  {summary.title}", "head")
        self.refresh()
        if self._close_after_job:  # HU-DS-31 CA-4: "¿Detener y salir?" → Sí
            self.destroy()
            return
        if event.summary.total:
            self.show_summary(summary)

    # =======================================================================
    # Resumen (E-09)
    # =======================================================================
    def show_summary(self, summary: RunSummary) -> tk.Toplevel:
        win = tk.Toplevel(self)
        win.title(summary.title)
        win.configure(bg=t.BG_DARK, padx=22, pady=16)
        win.transient(self)
        tk.Label(win, text=summary.title, bg=t.BG_DARK, fg=t.ACCENT, font=("Segoe UI", 13, "bold")).pack(anchor="w")
        if summary.hint:
            tk.Label(win, text=summary.hint, bg=t.BG_DARK, fg=t.WARN_FG, font=t.FONT_SMALL).pack(anchor="w")
        grid = tk.Frame(win, bg=t.BG_DARK)
        grid.pack(anchor="w", pady=(10, 4))
        for row, (label, value) in enumerate(summary.rows()):
            tk.Label(grid, text=label, bg=t.BG_DARK, fg=t.TEXT_DIM, font=t.FONT, anchor="w").grid(
                row=row, column=0, sticky="w", padx=(0, 18), pady=1
            )
            tk.Label(grid, text=value, bg=t.BG_DARK, fg=t.TEXT_MAIN, font=t.FONT_BOLD, anchor="w").grid(
                row=row, column=1, sticky="w"
            )
            if label.startswith("Con error") and summary.errors:
                t.button(grid, "Ver errores", lambda: help_dialogs.show_errors(win, summary.errors)).grid(
                    row=row, column=2, padx=(12, 0)
                )
        buttons = tk.Frame(win, bg=t.BG_DARK)
        buttons.pack(anchor="e", pady=(12, 0))
        dest = Path(self.dest_var.get().strip())
        t.button(buttons, "Abrir carpeta de destino", lambda: export_flow.open_folder(dest)).pack(side="left", padx=4)

        def export_now():
            win.destroy()
            self._on_export()

        t.button(buttons, "Exportar para la web", export_now).pack(side="left", padx=4)
        close = t.button(buttons, "Cerrar", win.destroy, primary=True)
        close.pack(side="left", padx=4)
        close.focus_set()
        win.bind("<Escape>", lambda e: win.destroy())
        self.summary_window = win
        return win

    # =======================================================================
    # Exportar y diagnóstico (HU-DS-17, HU-DS-19)
    # =======================================================================
    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.busy = busy
        if busy and text:
            self.stage_label.config(text=text, fg=t.TEXT_MAIN)
            self.log(text, "dim")
        elif not busy:
            self.stage_label.config(text="Progreso", fg=t.TEXT_DIM)
        self.refresh()

    def _on_export(self):
        if self.is_running or self.busy:
            return
        current = self.dest_var.get().strip()
        dest = export_flow.choose_folder(self, current)
        if dest is None:
            return
        camera, errors = self.camera_form.validate()
        go, camera = export_flow.resolve_camera(
            self, dest, current, None if errors else camera, on_camera=self._camera_loaded
        )
        if go:
            export_flow.run_export(
                self, dest, camera, on_busy=lambda b: self._set_busy(b, "📦  Exportando para la web…")
            )

    def _camera_loaded(self, info):
        self.camera_form.set_info(info)
        self._on_camera_change()

    def _on_diagnostics(self):
        if self.busy:
            return
        help_dialogs.export_diagnostics(self, on_busy=lambda b: self._set_busy(b, "🩺  Generando el diagnóstico…"))

    def _open_manual(self):
        for folder in (paths.resource_dir(), paths.resource_dir() / "docs"):
            manual = folder / MANUAL_NAME
            if manual.is_file():
                import os

                try:
                    os.startfile(str(manual))  # type: ignore[attr-defined]
                except OSError:
                    export_flow.open_folder(manual, select=True)
                return
        messagebox.showinfo("Manual", "El manual todavía no está incluido en esta versión.", parent=self)


def set_dpi_awareness() -> None:
    """Riesgo 2 de HU-DS-22: sin esto, Tk se ve borroso al 125 %. Antes de crear la ventana."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except Exception:
        pass
