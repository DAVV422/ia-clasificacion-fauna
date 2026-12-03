"""HU-DS-19 · CA-3, CA-4 — el zip de diagnóstico y su anonimización."""

import json
import os
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

from desktop import diagnostics, paths
from desktop import settings as user_settings


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("WWM_DATA_DIR", str(tmp_path / "wwm"))
    paths.ensure_dirs()
    home = Path.home()
    source = home / "Documents" / "SD_CAM01"
    dest = tmp_path / "Resultados CAM01"
    (dest / "_wwm").mkdir(parents=True)
    user = diagnostics._user_name()
    computer = os.getenv("COMPUTERNAME", "") or "EQUIPO-PRUEBA"
    monkeypatch.setenv("COMPUTERNAME", computer)
    # Un log y un registro que contienen las rutas reales, el usuario y el equipo
    log_line = json.dumps(
        {"message": f"Analizando {source}\V01.mp4 hacia {dest}", "extra": f"{home} {user} en {computer}"}
    )
    (paths.logs_dir() / "wwm.log").write_text(log_line + "\n", encoding="utf-8")
    (paths.logs_dir() / "wwm.log.1").write_text(f"ruta con barras {str(dest).replace(os.sep, '/')}\n", encoding="utf-8")
    lines = [
        json.dumps({"file_name": f"V{i:02d}.mp4", "local": {"destination_file": str(dest / "x")}}) for i in range(250)
    ]
    (dest / "_wwm" / "clasificaciones.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (dest / "_wwm" / "analisis.json").write_text(json.dumps({"source": str(source)}), encoding="utf-8")
    (paths.models_dir() / "models.ok").write_text('{"ok": true}', encoding="utf-8")
    user_settings.remember_analysis(source, dest)
    return {
        "source": source,
        "dest": dest,
        "home": home,
        "user": user,
        "computer": computer,
        "out": tmp_path / "Escritorio",
    }


def read(path):
    with zipfile.ZipFile(path) as zf:
        return {n: zf.read(n).decode("utf-8") for n in zf.namelist()}


def test_diagnostics_zip_content(env):
    """CA-3"""
    path = diagnostics.export_diagnostics(env["out"], now=datetime(2026, 11, 16, 9, 12))
    assert path.name == "WWM_diagnostico_20261116-0912.zip" and path.parent == env["out"]
    files = read(path)
    assert {
        "logs/wwm.log",
        "logs/wwm.log.1",
        "sistema.json",
        "settings.json",
        "ultimo_analisis.jsonl",
        "models.ok",
        "analisis.json",
    } <= set(files)
    assert len(files["ultimo_analisis.jsonl"].splitlines()) == 200
    system = json.loads(files["sistema.json"])
    assert system["versions"]["app"] and "pipeline" in system["versions"] and "checks" in system
    assert not list(env["out"].glob("*.part"))
    again = diagnostics.export_diagnostics(env["out"], now=datetime(2026, 11, 16, 9, 12))
    assert again.name.endswith("-2.zip")


def test_diagnostics_anonymizes_paths(env):
    """CA-4: ni la carpeta del usuario, ni el usuario, ni el equipo, ni las rutas de origen y destino."""
    files = read(diagnostics.export_diagnostics(env["out"]))
    everything = "\n".join(files.values())
    for value in (str(env["home"]), str(env["dest"]), str(env["source"])):
        for form in (value, value.replace("\\", "/"), value.replace("\\", "\\\\")):
            assert form.lower() not in everything.lower(), form
    if len(env["user"]) > 2:
        assert not __import__("re").search(rf"(?i)(?<![a-z0-9]){env['user']}(?![a-z0-9])", everything)
    assert env["computer"].lower() not in everything.lower()
    assert "<destino>" in files["logs/wwm.log"] and "<origen>" in files["logs/wwm.log"]
    assert "<destino>" in files["logs/wwm.log.1"] and "<equipo>" in files["logs/wwm.log"]
    assert "V01.mp4" in files["logs/wwm.log"]  # los nombres de archivo no se tocan
    assert json.loads(files["settings.json"])["last_destination"] == "<destino>"


def test_anonymize_text_order_and_forms():
    known = {
        "source": r"C:\Users\ana\SD",
        "destination": r"C:\Users\ana\Res",
        "home": r"C:\Users\ana",
        "user": "ana",
        "computer": "PC-ANA",
    }
    text = r'C:\Users\ana\SD\a.mp4 · c:/users/ana/res · "C:\Users\ana\Downloads" · ana@PC-ANA · banana'
    out = diagnostics.anonymize_text(text, known)
    assert out == r'<origen>\a.mp4 · <destino> · "<usuario>\Downloads" · <usuario>@<equipo> · banana'


def test_desktop_dir_exists():
    assert diagnostics.desktop_dir().is_dir()


def test_show_errors_dialog_and_copy(env):
    tk = pytest.importorskip("tkinter")
    from desktop.ui import help_dialogs

    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover - sin pantalla
        pytest.skip(f"sin pantalla: {exc}")
    root.withdraw()
    try:
        win = help_dialogs.show_errors(root, [("V01.mp4", "El archivo está en uso por otro programa.")])
        win.copy()
        assert root.clipboard_get() == "V01.mp4: El archivo está en uso por otro programa."
        win.event_generate("<Escape>")
    finally:
        root.destroy()
    dest, errors = help_dialogs.last_analysis_errors()  # el registro de prueba no tiene líneas válidas
    assert dest == str(env["dest"]) and errors == []
