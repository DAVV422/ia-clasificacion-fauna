"""HU-DS-22 · CA-1, CA-4, CA-6, CA-7, CA-10 — la ventana nueva con Tk oculta y los modelos falsos."""

import contextlib
import time

import pytest

from desktop import __version__, paths
from desktop import settings as user_settings
from desktop.job.events import FileDone, JobDone
from tests.desktop.fixtures import RELOCATED, SetModels, write_f_set_sint

tk = pytest.importorskip("tkinter")
pytest.importorskip("cv2")


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("WWM_DATA_DIR", str(tmp_path / "wwm"))
    paths.ensure_dirs()


@pytest.fixture
def window(monkeypatch):
    import desktop.ui.main_window as mw

    for attempt in range(3):
        try:
            app = mw.MainWindow(models=SetModels(), load_models=False)
            break
        except tk.TclError as exc:  # pragma: no cover - sin pantalla o falla intermitente de Tcl
            if attempt == 2:
                pytest.skip(f"sin pantalla: {exc}")
            time.sleep(0.2)
    app.withdraw()
    yield app, mw
    with contextlib.suppress(tk.TclError):
        app.destroy()


def pump(app, until, timeout=60):
    deadline = time.monotonic() + timeout
    while not until():
        assert time.monotonic() < deadline, "la ventana no llegó al estado esperado"
        try:
            app.update()
        except tk.TclError:
            return
        time.sleep(0.01)


def fill(app, source, dest):
    app.source_var.set(str(source))
    app.dest_var.set(str(dest))
    app.update_form()


def test_title(window):
    """CA-7"""
    app, _ = window
    title = app.title()
    assert title == f"WWM Clasificador de cámaras trampa — v{__version__}"
    assert "Prototipo" not in title and "Wildlife Detector" not in title


def test_start_rules_and_destination_error(window, tmp_path):
    """CA-1: Iniciar solo con modelo, origen con archivos y destino válido; el error del destino se ve al elegirlo."""
    app, _ = window
    assert str(app.start_btn.cget("state")) == "disabled"
    src = tmp_path / "SD"
    write_f_set_sint(src)
    fill(app, src, src / "salida")
    assert "fuera de la carpeta de origen" in app.dest_info.cget("text")
    assert str(app.start_btn.cget("state")) == "disabled"
    fill(app, src, tmp_path / "out")
    assert app.source_info.cget("text").startswith("10 archivos (")
    assert str(app.start_btn.cget("state")) == "normal"
    app.model_ready = False
    app.refresh()
    assert str(app.start_btn.cget("state")) == "disabled"
    assert "cargando" in app.blocker_label.cget("text")


def test_main_window_tab_order_and_lock(window, tmp_path, monkeypatch):
    """CA-6 (Tab recorre los campos en orden) y CA-4 (bloqueo durante el análisis) + CA-10 (27/27 → aquí 10)."""
    app, mw = window
    app.deiconify()
    app.update()
    order = []
    widget = app.source_entry
    widget.focus_set()
    for _ in range(8):
        order.append(widget)
        widget = widget.tk_focusNext()
    assert order[:5] == [app.source_entry, app.source_btn, app.dest_entry, app.dest_btn, app.action_radios[0]]
    app.withdraw()

    src = tmp_path / "SD"
    write_f_set_sint(src)
    dest = tmp_path / "out"
    fill(app, src, dest)
    seen = []
    real = app._on_job_event

    def on_event(event):
        seen.append(event)
        if isinstance(event, FileDone) and len(seen) < 6:
            for w in app.lockable:
                assert str(w.cget("state")) == "disabled"
            assert str(app.camera_form.widgets["code"].cget("state")) == "disabled"
            assert app.file_menu.entrycget(0, "state") == "disabled"
            assert app.config_menu.entrycget(0, "state") == "disabled"
        real(event)

    app._on_job_event = on_event
    app._on_start()
    pump(app, lambda: any(isinstance(e, JobDone) for e in seen) and not app.is_running)
    app._job_thread.join(timeout=30)
    assert len([e for e in seen if isinstance(e, FileDone)]) == 10
    for name, folder in RELOCATED.items():
        assert (dest / folder / name).exists()
    assert str(app.source_entry.cget("state")) == "normal"
    assert app.summary_window is not None and app.summary_window.winfo_exists()
    assert app.last_summary.analyzed == 10 and app.last_summary.by_species == 2
    assert app.tracker.counters_text == "Clasificados 5 · Sin especie 4 · Errores 1"  # el .cr2 no se lista
    assert user_settings.get("last_destination") == str(dest)


def test_invalid_camera_blocks_start(window, tmp_path):
    """HU-DS-21 CA-5: con datos de la cámara inválidos el análisis no empieza y se abre el bloque."""
    app, _ = window
    src = tmp_path / "SD"
    write_f_set_sint(src)
    fill(app, src, tmp_path / "out")
    app.camera_form.vars["latitude"].set("95")
    app.camera_form.vars["longitude"].set("-63")
    app._on_start()
    assert not app.is_running and app.camera_open
    assert app.camera_form.error_labels["latitude"].cget("text")
    app.camera_form.vars["latitude"].set("-17")
    app.camera_form.vars["code"].set("CAM01")
    app._on_start()
    assert app.is_running
    pump(app, lambda: not app.is_running)
    assert (tmp_path / "out" / "_wwm" / "camara.json").exists()


def test_camera_preloaded_from_destination(window, tmp_path):
    from desktop import camera_info as ci

    app, _ = window
    info, _ = ci.validate({"code": "CAM07", "still_installed": True})
    ci.save(tmp_path / "out", info)
    app.preload_camera(tmp_path / "out")
    assert app.camera_form.get_form()["code"] == "CAM07"
    assert "CAM07" in app.camera_status.cget("text")


def test_language_menu_saves_and_warns(window, monkeypatch):
    """CA-8, CA-9"""
    app, mw = window
    shown = []
    monkeypatch.setattr(mw.messagebox, "showinfo", lambda title, text, parent=None: shown.append(text))
    app.lang_var.set("es")
    app._on_lang()
    assert shown and "135 especies" in shown[0]
    assert user_settings.get("common_name_lang") == "es"
    assert app.pipeline_config().common_name_lang == "es"


def test_move_warning_only_once(window, monkeypatch):
    app, mw = window
    shown = []
    monkeypatch.setattr(mw.messagebox, "showwarning", lambda *a, **k: shown.append(a))
    app.action_var.set("move")
    app._on_action()
    app.action_var.set("copy")
    app._on_action()
    app.action_var.set("move")
    app._on_action()
    assert len(shown) == 1


@pytest.mark.parametrize("size", ["1366x700", "1093x540"], ids=["100%", "125%"])
def test_fits_1366x768(window, size):
    """CA-6: a 1366×768 (al 125 % el espacio útil equivale a ~1093×540) no se corta nada: con el bloque de la cámara
    abierto, los bloques 1–4 se desplazan y Iniciar, el progreso y el registro siguen a la vista."""
    app, _ = window
    app.deiconify()
    app.geometry(size)
    app.update()
    width, height = (int(x) for x in size.split("x"))
    assert app.minsize()[0] <= width and app.minsize()[1] <= height
    app.toggle_camera()
    app.update()
    for widget in (app.start_btn, app.counters_label, app.log_text):
        assert widget.winfo_ismapped()
        bottom = widget.winfo_rooty() + widget.winfo_height() - app.winfo_rooty()
        assert bottom <= app.winfo_height(), widget
    assert app.log_text.winfo_height() >= 50
    assert app.scroll.scrollable  # el formulario abierto no entra entero: se desplaza
    app.toggle_camera()
    app.withdraw()
