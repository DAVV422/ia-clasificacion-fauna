"""HU-DS-22 · CA-8, CA-9 — el idioma de los nombres comunes y settings.json (F5-D8)."""

import json
import queue
import threading
from dataclasses import replace

import pytest

from desktop import paths
from desktop import settings as user_settings
from desktop.job.actions import make_species_action
from desktop.job.events import FileDone
from desktop.job.folder_job import FolderJob
from desktop.ui import texts
from tests.desktop.test_folder_job import write_video
from tests.fakes import FakeModels
from tools._fixture_taxa import TAPIR
from wwm_pipeline.config import PipelineConfig


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("WWM_DATA_DIR", str(tmp_path / "wwm"))
    paths.ensure_dirs()
    return tmp_path / "wwm"


def test_common_name_lang_setting(data_dir):
    assert user_settings.get("common_name_lang", "en") == "en"  # inglés por defecto
    user_settings.set_value("common_name_lang", "es")
    user_settings.remember_analysis("C:/SD", "D:/Res")
    data = json.loads((data_dir / "settings.json").read_text(encoding="utf-8"))
    assert data == {"common_name_lang": "es", "last_source": "C:/SD", "last_destination": "D:/Res"}


def test_corrupt_settings_ignored(data_dir):
    (data_dir / "settings.json").write_text("{roto", encoding="utf-8")
    assert user_settings.load() == {}
    user_settings.set_value("move_warning_shown", True)
    assert user_settings.get("move_warning_shown") is True


@pytest.mark.parametrize("lang,folder", [("en", "tapirus_terrestris_lowland_tapir"), ("es", "tapirus_terrestris_anta")])
def test_spanish_changes_folder_name(tmp_path, lang, folder):
    """CA-8: el idioma cambia la carpeta (y con ella la línea de la ventana y la franja del fotograma)."""
    pytest.importorskip("cv2")
    src = tmp_path / "SD"
    src.mkdir()
    write_video(src / "tapir.mp4")
    events: queue.Queue = queue.Queue()
    config = replace(PipelineConfig.desktop(), common_name_lang=lang)
    FolderJob(
        src,
        FakeModels(labels=[TAPIR], scores=[0.95]),
        events,
        threading.Event(),
        apply_action=make_species_action(tmp_path / "out", "copy"),
        config=config,
        dest=tmp_path / "out",
    ).run()
    done = next(e for e in list(events.queue) if isinstance(e, FileDone))
    assert done.action.destination_folder == folder
    assert (tmp_path / "out" / folder / "tapir.mp4").exists()


def test_language_warning_text():
    """CA-9"""
    title, text = texts.LANG_WARNING
    assert "135 especies de Bolivia" in text
    assert "tapirus_terrestris_lowland_tapir y tapirus_terrestris_anta" in text
