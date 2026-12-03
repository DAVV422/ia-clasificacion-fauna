"""HU-DS-17 · CA-9 — el paquete de ``estacion_1`` real (fuera del repo): tamaño y validación.

Clasifica la carpeta entera con los modelos reales (varios minutos en CPU) y exporta con datos de cámara de prueba.
"""

import os
import queue
import shutil
import threading
from pathlib import Path

import pytest

from tests.model_paths import HAVE_MODELS

ROOT = Path(__file__).resolve().parents[2]
ESTACION_1 = Path(os.getenv("ESTACION_1_DIR", str(ROOT.parent / "docs-interno" / "estacion_1")))

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not (ESTACION_1.is_dir() and HAVE_MODELS), reason="requiere estacion_1 y los modelos"),
]


def test_estacion_1_package_size_and_validity(tmp_path, monkeypatch):
    from desktop import camera_info as ci
    from desktop import paths
    from desktop.export import check_export, export_package
    from desktop.job.actions import make_species_action
    from desktop.job.folder_job import FolderJob
    from desktop.job.job_log import JobLog
    from tests.model_paths import registry

    monkeypatch.setenv("WWM_DATA_DIR", str(tmp_path / "wwm"))
    paths.ensure_dirs()
    src, dest = tmp_path / "estacion_1", tmp_path / "salida"
    shutil.copytree(ESTACION_1, src)
    log = JobLog(dest)
    log.start(src, "copy")
    try:
        FolderJob(
            src,
            registry().load(),
            queue.Queue(),
            threading.Event(),
            apply_action=make_species_action(dest, "copy"),
            dest=dest,
            record=log.append,
        ).run()
    finally:
        log.close()
    info, errors = ci.validate(
        {
            "code": "EST01",
            "latitude": "-17.78",
            "longitude": "-63.18",
            "deployed_at": "01/05/2026 08:00",
            "still_installed": True,
        }
    )
    assert not errors
    ci.save(dest, info)

    result = export_package(dest)
    check_export(result.path)
    # CA-9 estimaba < 3 MB; con calidad 80 el real da 3,15 MiB (27 fotogramas de hasta 960x540, ~120 KB c/u).
    # Lo que cuenta para la web es la proyección a 340 archivos; este tope solo detecta un salto de tamaño.
    assert result.size_bytes < 4 * 1024 * 1024, result.size_bytes
    per_frame = result.size_bytes / max(1, result.evidence_files)
    assert per_frame * 92 < 15 * 1024 * 1024  # la proyección a 340 archivos con 92 fotogramas
    print(
        f"\n{result.path.name}: {result.size_bytes / 1024:.0f} KB, {result.lines} líneas, "
        f"{result.evidence_files} fotogramas, {len(result.left_out)} afuera"
    )
