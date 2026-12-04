"""HU-DS-22 · CA-3 — la etapa, el %, el tiempo restante (mediana, desde el 3.er archivo) y los contadores."""

from types import SimpleNamespace

from desktop.job.events import FileDone, JobStarted, Progress
from desktop.ui.progress import ProgressTracker


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def done(i, status="done", seconds=10, folder=None, name=None, category=None):
    action = SimpleNamespace(destination_folder=folder)
    result = SimpleNamespace(decision=SimpleNamespace(category=category)) if category else None
    return FileDone(i, name or f"f{i}.mp4", status, int(seconds * 1000), result=result, action=action)


def test_stage_text():
    tracker = ProgressTracker(Clock())
    tracker.on_event(JobStarted(340))
    tracker.on_event(Progress(128, "CAM01_20260315_042210.mp4", "detection", 42, 59))
    assert tracker.stage_text == "[128/340] CAM01_20260315_042210.mp4 · Analizando fotogramas 42/59"
    tracker.on_event(Progress(128, "CAM01_20260315_042210.mp4", "save", 0, 1))
    assert tracker.stage_text.endswith("· Guardando")
    assert 37 < tracker.percent < 38


def test_eta_from_third_file_with_median():
    clock = Clock()
    tracker = ProgressTracker(clock)
    tracker.on_event(JobStarted(10))
    tracker.on_event(done(1, seconds=2))
    assert tracker.remaining_seconds() is None and "Restante" not in tracker.time_text
    tracker.on_event(done(2, seconds=80))
    tracker.on_event(done(3, seconds=90))
    clock.now = 172
    assert tracker.remaining_seconds() == 80 * 7  # la mediana, no la media (57,3)
    assert tracker.time_text == "Transcurrido 2 min 52 s · Restante ~9 min 20 s"


def test_live_counters():
    tracker = ProgressTracker(Clock())
    tracker.on_event(JobStarted(5))
    events = [
        done(1, folder="panthera_onca_jaguar", category="animal"),
        done(2, folder="vacio-desconocido", category="blank"),  # también tiene carpeta: cuenta la categoría
        done(3, status="error", folder="con_error"),
        done(4, folder="galliformes_ord", category="animal"),
        done(5, status="cancelled"),
    ]
    for event in events:
        tracker.on_event(event)
    assert tracker.counters_text == "Clasificados 2 · Sin especie 1 · Errores 1"
    assert tracker.processed == 4
