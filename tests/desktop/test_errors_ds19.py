"""HU-DS-19 · CA-1, CA-2, CA-5 — FILE_LOCKED, OUT_OF_MEMORY con un reintento y el código de referencia."""

import json
import logging
import os

import pytest

from desktop import logging_setup
from desktop.job.events import FileDone
from desktop.job.job_log import JobLog
from desktop.messages import message_for
from desktop.ui import texts
from tests.desktop.test_folder_job import data_dir, run_job, scene, write_video  # noqa: F401 - data_dir es autouse
from wwm_pipeline.pipeline import classify_file


@pytest.fixture
def folder(tmp_path):
    import cv2

    src = tmp_path / "entrada"
    src.mkdir()
    write_video(src / "a_jaguar.mp4")
    cv2.imwrite(str(src / "b_foto.JPG"), scene(0))
    write_video(src / "c_vacio.mp4", bright=False)
    return src


def done(events):
    return {e.file_name: e for e in events if isinstance(e, FileDone)}


def test_file_locked_reported(folder):
    """CA-1: un PermissionError al leer el archivo de origen → FILE_LOCKED, queda en el origen."""

    def classify(path, *args, **kwargs):
        if path.name == "a_jaguar.mp4":
            raise PermissionError(13, "El proceso no tiene acceso al archivo porque está siendo utilizado")
        return classify_file(path, *args, **kwargs)

    summary, events = run_job(folder, classify=classify)
    event = done(events)["a_jaguar.mp4"]
    assert event.status == "error" and event.error_code == "FILE_LOCKED"
    assert summary.errors == 1
    assert "en uso por otro programa" in texts.file_done_lines(event, 3)[1][0]


@pytest.mark.skipif(os.name != "nt", reason="bloqueo real de Windows")
def test_file_locked_real_windows_lock(folder):
    """CA-1 con un bloqueo real (msvcrt.locking): el sondeo de lectura lo detecta antes de decodificar."""
    import msvcrt

    path = folder / "a_jaguar.mp4"
    with open(path, "r+b") as fh:
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, os.path.getsize(path))
        try:
            _, events = run_job(folder)
        finally:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, os.path.getsize(path))
    assert done(events)["a_jaguar.mp4"].error_code == "FILE_LOCKED"


@pytest.mark.parametrize(
    "error", [MemoryError(), RuntimeError("[enforce fail at alloc_cpu.cpp] DefaultCPUAllocator: not enough memory")]
)
def test_out_of_memory_retried_once(folder, error, caplog):
    """CA-2: una falla de memoria y éxito la segunda vez → done."""
    calls = []

    def classify(path, *args, **kwargs):
        calls.append(path.name)
        if path.name == "a_jaguar.mp4" and calls.count(path.name) == 1:
            raise error
        return classify_file(path, *args, **kwargs)

    _, events = run_job(folder, classify=classify)
    assert done(events)["a_jaguar.mp4"].status == "done"
    assert calls.count("a_jaguar.mp4") == 2
    assert "se reintenta" in caplog.text


def test_out_of_memory_twice_is_error(folder):
    """CA-2: dos MemoryError → error OUT_OF_MEMORY, y se sigue con el siguiente archivo."""

    def classify(path, *args, **kwargs):
        if path.name == "a_jaguar.mp4":
            raise MemoryError()
        return classify_file(path, *args, **kwargs)

    summary, events = run_job(folder, classify=classify)
    result = done(events)
    assert result["a_jaguar.mp4"].error_code == "OUT_OF_MEMORY"
    assert result["b_foto.JPG"].status == "done" and summary.processed == 3


def test_internal_error_reference_is_run_id(folder, tmp_path):
    """CA-5: "código de referencia j-…" es el run_id, que aparece en las líneas del log JSON."""
    log_path = logging_setup.configure(log_dir=tmp_path / "logs")
    try:

        def classify(path, *args, **kwargs):
            if path.name == "a_jaguar.mp4":
                raise ValueError("falla inesperada")
            return classify_file(path, *args, **kwargs)

        _, events = run_job(folder, classify=classify, run_id="j-20261116-091200")
    finally:
        for h in list(logging.getLogger().handlers):
            if getattr(h, "_wwm", False):
                h.close()
                logging.getLogger().removeHandler(h)
    event = done(events)["a_jaguar.mp4"]
    assert event.error_code == "IA_INTERNAL"
    text = texts.file_done_lines(event, 3, ref="j-20261116-091200")[1][0]
    assert "código de referencia j-20261116-091200" in text
    records = [json.loads(x) for x in log_path.read_text(encoding="utf-8").splitlines()]
    failure = next(r for r in records if "a_jaguar.mp4" in r["message"])
    assert failure["job_id"] == "j-20261116-091200"
    assert logging_setup._job_id == "-"  # se limpia al terminar


def test_internal_error_message_uses_ref():
    assert "(código de referencia j-1)" in message_for("INTERNAL_ERROR", ref="j-1")
    assert "(código de referencia -)" in message_for("IA_INTERNAL")
    assert "j-9" in texts.job_error_text(
        type("E", (), {"code": "DESKTOP_SOURCE_UNREADABLE", "message": ""})(), ref="j-9"
    )


def test_error_list_text(folder, tmp_path):
    """Ver errores: la última línea de cada archivo; un error que se reintentó y terminó bien no aparece."""
    from desktop.job.actions import make_species_action

    dest = tmp_path / "out"

    def failing(path, *args, **kwargs):
        if path.name in ("a_jaguar.mp4", "c_vacio.mp4"):
            raise PermissionError(13, "bloqueado")
        return classify_file(path, *args, **kwargs)

    def retry(path, *args, **kwargs):  # "Continuar": a_jaguar ya no está bloqueado, c_vacio sigue
        if path.name == "c_vacio.mp4":
            raise PermissionError(13, "bloqueado")
        return classify_file(path, *args, **kwargs)

    for classify in (failing, retry):
        log = JobLog(dest)
        log.start(folder, "copy")
        try:
            run_job(
                folder,
                classify=classify,
                apply_action=make_species_action(dest, "copy"),
                dest=dest,
                record=log.append,
                skip=log.is_processed,
            )
        finally:
            log.close()
    errors = texts.error_list(JobLog(dest).read())
    assert [name for name, _ in errors] == ["c_vacio.mp4"]
    assert "en uso por otro programa" in errors[0][1]
    assert texts.error_list_text(errors).startswith("c_vacio.mp4: El archivo está en uso")
    assert texts.error_list_text([]) == "No hubo errores en el último análisis."
