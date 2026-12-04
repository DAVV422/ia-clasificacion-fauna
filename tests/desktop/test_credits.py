"""Créditos de apoyo (WWF y FUNDESOC), contacto y código fuente: pie de la ventana, Acerca de y menú Ayuda."""

import contextlib
import time

import pytest

from desktop import __version__, paths
from desktop.ui import texts

tk = pytest.importorskip("tkinter")


@pytest.fixture
def root():
    try:
        r = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover - sin pantalla
        pytest.skip(f"sin pantalla: {exc}")
    r.withdraw()
    yield r
    with contextlib.suppress(tk.TclError):
        r.destroy()


def _texts(widget):
    out = []
    for child in widget.winfo_children():
        with contextlib.suppress(tk.TclError):
            out.append(str(child.cget("text")))
        out += _texts(child)
    return out


def test_logos_in_public():
    from desktop.ui import help_dialogs

    for _, file in help_dialogs.SUPPORT_LOGOS:
        assert (paths.resource_dir() / "public" / file).is_file(), file


def test_mailto_has_subject_with_version():
    url = texts.contact_mailto("1.2.3")
    assert url.startswith(f"mailto:{texts.CONTACT_EMAIL}?subject=")
    assert "v1.2.3" in url and " " not in url


def test_about_shows_credits_logos_and_links(root):
    from desktop.ui import help_dialogs

    win = help_dialogs.show_about(root)
    shown = " ".join(_texts(win))
    assert __version__ in shown and "WWF" in shown and "FUNDESOC" in shown
    for value in (texts.CONTACT_EMAIL, texts.LINKEDIN_URL, texts.REPO_URL):
        assert value in shown
    assert len(win.logos) == 2
    win.event_generate("<Escape>")


def test_about_without_logos(root, monkeypatch):
    from desktop.ui import help_dialogs

    monkeypatch.setattr(help_dialogs, "SUPPORT_LOGOS", (("WWF", "no-existe.png"),))
    win = help_dialogs.show_about(root)
    assert win.logos == [] and "FUNDESOC" in " ".join(_texts(win))
    win.destroy()


def test_contact_without_mail_program_copies_address(root, monkeypatch):
    from desktop.ui import help_dialogs

    shown = []
    monkeypatch.setattr(help_dialogs, "open_url", lambda url: False)
    monkeypatch.setattr(help_dialogs.messagebox, "showinfo", lambda *a, **k: shown.append(a))
    help_dialogs.contact(root)
    assert root.clipboard_get() == texts.CONTACT_EMAIL and shown


def test_contact_opens_mailto(root, monkeypatch):
    from desktop.ui import help_dialogs

    opened = []
    monkeypatch.setattr(help_dialogs, "open_url", lambda url: opened.append(url) or True)
    help_dialogs.contact(root)
    assert opened == [texts.contact_mailto(__version__)]


@pytest.mark.parametrize("missing", [False, True])
def test_footer_support(monkeypatch, tmp_path, missing):
    pytest.importorskip("cv2")
    from desktop.ui import help_dialogs
    from tests.desktop.fixtures import SetModels

    monkeypatch.setenv("WWM_DATA_DIR", str(tmp_path / "wwm"))
    paths.ensure_dirs()
    if missing:
        monkeypatch.setattr(help_dialogs, "SUPPORT_LOGOS", (("WWF", "no-existe.png"),))
    import desktop.ui.main_window as mw

    for attempt in range(3):
        try:
            app = mw.MainWindow(models=SetModels(), load_models=False)
            break
        except tk.TclError as exc:  # pragma: no cover - sin pantalla o falla intermitente de Tcl
            if attempt == 2:
                pytest.skip(f"sin pantalla: {exc}")
            time.sleep(0.2)
    try:
        app.withdraw()
        shown = _texts(app.footer)
        assert len(app.support_logos) == (0 if missing else 2)
        assert texts.SUPPORT_LABEL in shown and "WWF" in shown
        assert any("CETERIS404" in s for s in shown)
    finally:
        with contextlib.suppress(tk.TclError):
            app.destroy()
