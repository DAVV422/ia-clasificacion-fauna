"""HU-DS-22 · CA-1, CA-2 — el estado LISTA: origen, destino e Iniciar."""

import pytest

from desktop.ui.form_state import DestCheck, FormState, SourceScan, check_destination, scan_source, start_enabled


@pytest.fixture
def source(tmp_path):
    src = tmp_path / "SD"
    src.mkdir()
    for name in ("a.mp4", "b.MP4", "c.avi", "d.jpg"):
        (src / name).write_bytes(b"x" * 10)
    (src / "notas.txt").write_text("no")
    (src / "sub1").mkdir()
    (src / "sub2").mkdir()
    return src


def test_scan_source_counts_and_subfolders(source):
    """CA-2"""
    scan = scan_source(source)
    assert (scan.videos, scan.images, scan.ignored_files, scan.subfolders) == (3, 1, 1, 2)
    assert scan.text == "4 archivos (3 videos · 1 imagen) · 2 subcarpetas se ignorarán"
    assert scan.ok and scan.total_bytes == 40
    assert "1 archivo no compatible" in scan.tooltip


def test_scan_source_singular_and_empty(tmp_path):
    src = tmp_path / "uno"
    src.mkdir()
    (src / "x.jpg").write_bytes(b"1")
    (src / "s").mkdir()
    assert scan_source(src).text == "1 archivo (1 imagen) · 1 subcarpeta se ignorará"
    empty = tmp_path / "vacia"
    empty.mkdir()
    (empty / "notas.txt").write_text("x")
    scan = scan_source(empty)
    assert not scan.ok and scan.text.startswith("La carpeta no tiene imágenes ni videos compatibles")
    assert "mp4" in scan.text
    assert not scan_source(tmp_path / "no_existe").ok
    assert not scan_source("").ok


def test_destination_checks(source, tmp_path):
    """CA-1: el error se ve al elegirla: el mismo origen o dentro de él."""
    assert check_destination(source, source).error
    assert check_destination(source / "salida", source).error
    ok = check_destination(tmp_path / "nueva" / "salida", source)
    assert ok.ok and ok.text.startswith("Espacio libre: ") and ok.warning is None
    assert not check_destination("", source).ok


def test_destination_space_warning(source, tmp_path, monkeypatch):
    import shutil
    from collections import namedtuple

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(10**12, 0, 10 * 2**20))
    check = check_destination(tmp_path / "out", source, needed_bytes=2 * 2**30, action="copy")
    assert check.ok and check.warning and "Puede faltar espacio" in check.warning
    assert check_destination(tmp_path / "out", source, needed_bytes=2 * 2**30, action="move").warning is None


def test_start_button_enabled_rules(source, tmp_path):
    """CA-1"""
    good = FormState(model_ready=True, source=scan_source(source), dest=DestCheck(True, "Espacio libre: 1 GB"))
    assert start_enabled(good)
    for change in (
        {"model_ready": False},
        {"running": True},
        {"busy": True},
        {"source": SourceScan()},
        {"dest": check_destination(source, source)},
    ):
        state = FormState(**{**good.__dict__, **change})
        assert not start_enabled(state), change
