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
    assert rows["Vacíos o desconocidos"] == "1"
    assert rows["Con error"] == "1"
    assert rows["Quedaron en el origen"] == "2"  # o5 y o6 no tienen carpeta
    assert rows["Tiempo total"] == "1 min 05 s"
    assert s.errors[0][0] == "o6.mp4" and "No se pudo leer" in s.errors[0][1]
    assert s.hint  # detenido a mitad: cómo continuar
    assert not any("jaguar" in label.lower() for label, _ in s.rows())  # sin estadísticas por especie


def test_summary_with_continue_does_not_add_previous_runs():
    """Con Continuar, JobStarted.total es solo lo que faltaba; el resumen no lee el registro anterior."""
    s = build_summary([animal(1, "panthera_sp", "genus")], JobSummary(total=1, processed=1))
    assert s.title == "Análisis terminado" and s.analyzed == 1 and s.genus_or_family == 1 and not s.hint


def placed(i, category, folder, status="done", rank=None, code=None):
    taxonomy = SimpleNamespace(rank=SimpleNamespace(value=rank)) if rank else None
    result = SimpleNamespace(taxonomy=taxonomy, decision=SimpleNamespace(category=category))
    return FileDone(
        i,
        f"p{i}.mp4",
        status,
        1000,
        result=None if status == "error" else result,
        action=SimpleNamespace(destination_folder=folder),
        error_code=code,
    )


def test_summary_row_per_destination_folder():
    events = [
        placed(1, "animal", "galliformes_ord", rank="order"),
        placed(2, "animal", "aves_clase", rank="class"),
        placed(3, "blank", "vacio-desconocido"),
        placed(4, "blank", "vacio-desconocido"),
        placed(5, "person", "personas"),
        placed(6, "vehicle", "vehiculos"),
        placed(7, None, "con_error", status="error", code="IA_DECODE_FAILED"),
        placed(8, None, None, status="error", code="FILE_LOCKED"),
    ]
    rows = dict(build_summary(events, JobSummary(total=8, processed=8)).rows())
    assert rows["Solo hasta orden o clase"] == "2"
    assert rows["Vacíos o desconocidos"] == "2"
    assert (rows["Personas"], rows["Vehículos"], rows["Con error"]) == ("1", "1", "2")
    assert rows["Quedaron en el origen"] == "1"  # solo el bloqueado
    assert "Quedaron en el origen" not in dict(build_summary(events[:6], JobSummary(total=6)).rows())
