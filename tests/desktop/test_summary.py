"""HU-DS-22 · CA-5 — el resumen cuenta solo esta corrida (F5-D5) y no tiene estadísticas por especie."""

from types import SimpleNamespace

from desktop.job.events import FileDone, JobSummary
from desktop.ui.summary import build_summary


def animal(i, folder, rank):
    result = SimpleNamespace(taxonomy=SimpleNamespace(rank=SimpleNamespace(value=rank)))
    return FileDone(i, f"a{i}.mp4", "done", 1000, result=result, action=SimpleNamespace(destination_folder=folder))


def other(i, status="done", code=None):
    return FileDone(
        i, f"o{i}.mp4", status, 1000, result=None, action=SimpleNamespace(destination_folder=None), error_code=code
    )


def test_summary_numbers_this_run():
    events = [
        animal(1, "panthera_onca_jaguar", "species"),
        animal(2, "panthera_onca_jaguar", "species"),
        animal(3, "tapirus_terrestris_lowland_tapir", "species"),
        animal(4, "felidae_fam", "family"),
        other(5),
        other(6, "error", "IA_DECODE_FAILED"),
        other(7, "cancelled"),
    ]
    s = build_summary(events, JobSummary(total=10, stopped=True, elapsed_ms=65_000), ref="j-1")
    assert s.title == "Detenido: 6 de 10"
    rows = dict(s.rows())
    assert rows["Analizados"] == "6"
    assert rows["Clasificados por especie"] == "3  (en 2 carpetas)"
    assert rows["Solo hasta género o familia"] == "1"
    assert rows["Sin especie (quedan en el origen)"] == "1"
    assert rows["Con error (quedan en el origen)"] == "1"
    assert rows["Tiempo total"] == "1 min 05 s"
    assert s.errors[0][0] == "o6.mp4" and "No se pudo leer" in s.errors[0][1]
    assert s.hint  # detenido a mitad: cómo continuar
    assert not any("jaguar" in label.lower() for label, _ in s.rows())  # sin estadísticas por especie


def test_summary_with_continue_does_not_add_previous_runs():
    """Con Continuar, JobStarted.total es solo lo que faltaba; el resumen no lee el registro anterior."""
    s = build_summary([animal(1, "panthera_sp", "genus")], JobSummary(total=1, processed=1))
    assert s.title == "Análisis terminado" and s.analyzed == 1 and s.genus_or_family == 1 and not s.hint
