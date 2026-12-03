"""HU-DS-21 · CA-1, CA-2, CA-5 — el formulario (Tk oculta)."""

import contextlib
import time

import pytest

from desktop import camera_info as ci

tk = pytest.importorskip("tkinter")


@pytest.fixture
def root():
    for attempt in range(3):
        try:
            r = tk.Tk()
            break
        except tk.TclError as exc:  # pragma: no cover - sin pantalla o falla intermitente de Tcl
            if attempt == 2:
                pytest.skip(f"sin pantalla: {exc}")
            time.sleep(0.2)
    r.withdraw()
    yield r
    with contextlib.suppress(tk.TclError):
        r.destroy()


def test_form_fields_and_preload(root):
    from desktop.ui.camera_form import CameraForm

    form = CameraForm(root)
    assert set(form.get_form()) == set(ci.FIELDS)  # CA-1: exactamente esos campos
    info, _ = ci.validate(
        {
            "code": "CAM01",
            "latitude": "-17.5",
            "longitude": "-63.1",
            "deployed_at": "01/03/2026 08:30",
            "still_installed": True,
            "observations": "ok",
        }
    )
    form.set_info(info)
    values = form.get_form()
    assert values["code"] == "CAM01" and values["still_installed"] is True and values["observations"] == "ok"
    assert str(form.widgets["retrieved_at"].cget("state")) == "disabled"  # CA-4
    assert form.validate() == (info, {})


def test_paste_gps(root):
    from desktop.ui.camera_form import CameraForm

    form = CameraForm(root)
    root.clipboard_clear()
    root.clipboard_append("-17.78345, -63.18211")
    assert form.paste_gps()
    assert form.get_form()["latitude"] == "-17.78345" and form.get_form()["longitude"] == "-63.18211"
    root.clipboard_clear()
    root.clipboard_append("no son coordenadas")
    assert not form.paste_gps()
    assert form.get_form()["latitude"] == "-17.78345"  # no cambió nada
    assert form.paste_msg.cget("text")


def test_errors_shown_under_each_field(root):
    from desktop.ui.camera_form import CameraForm

    form = CameraForm(root)
    form.vars["latitude"].set("95")
    form.vars["longitude"].set("-63")
    info, errors = form.validate()
    assert info is None
    assert form.error_labels["latitude"].cget("text") == "La latitud va de −90 a 90"
    form.vars["latitude"].set("-17")  # al corregir, el error se borra
    assert form.error_labels["latitude"].cget("text") == ""


def test_dialog_accept_blocked_with_invalid_data(root):
    from desktop.ui.camera_form import open_camera_dialog

    win = open_camera_dialog(root, None)
    win.form.vars["latitude"].set("-17.5")  # falta la longitud
    win.accept()
    root.update()
    assert win.winfo_exists() and not win.result["ok"]
    win.form.vars["longitude"].set("-63.1")
    win.accept()
    root.update()
    assert win.result["ok"] and win.result["info"].longitude == pytest.approx(-63.1)
