"""HU-DS-17 · Exportar para la web: el paquete .wwm.zip desde un destino procesado (F-SET-SINT)."""

import io
import json
import zipfile
from datetime import datetime, timezone

import pytest

from desktop import camera_info as ci
from desktop import export
from desktop.export import ExportError, check_export, export_package
from desktop.job.job_log import JobLog
from tests.desktop.fixtures import ANIMALS, RELOCATED, write_f_set_sint
from tests.desktop.test_job_log import data_dir, run  # noqa: F401 - fixture
from wwm_pipeline.package import Manifest, PackageLine, count_lines
from wwm_pipeline.package_validator import validate_package

PIL = pytest.importorskip("PIL")
NOW = datetime(2026, 11, 16, 9, 12, tzinfo=timezone.utc)


@pytest.fixture
def sd(tmp_path):
    """F-SET-SINT con contenidos distintos: sus videos de animal son idénticos byte a byte (la especie la decide el
    nombre), y el paquete deduplica por ``sha256`` (CA-5). Los bytes de más al final no impiden leerlos."""
    src = tmp_path / "SD"
    for path in write_f_set_sint(src):
        with open(path, "ab") as fh:
            fh.write(path.name.encode())
    return src


@pytest.fixture
def dest(sd, tmp_path):
    out = tmp_path / "out"
    run(sd, out)
    return out


def read_zip(path):
    with zipfile.ZipFile(path) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        lines = [json.loads(x) for x in zf.read("classifications.jsonl").decode().splitlines()]
        names = [i.filename for i in zf.infolist()]
        infos = {i.filename: i for i in zf.infolist()}
        files = {n: zf.read(n) for n in names}
    return manifest, lines, names, infos, files


def camera():
    info, errors = ci.validate(
        {
            "code": "CAM 01/Norte",
            "name": "Quebrada norte",
            "latitude": "-17.78345",
            "longitude": "-63.18211",
            "deployed_at": "01/03/2026 08:30",
            "still_installed": True,
        }
    )
    assert not errors
    return info


def test_export_package_structure(dest):
    """CA-1"""
    result = export_package(dest, now=NOW)
    local = NOW.astimezone()
    assert result.path.parent == dest / "_wwm"
    assert result.path.name == f"WWM_sd_{local:%Y%m%d-%H%M}.wwm.zip"
    _, lines, names, infos, _ = read_zip(result.path)
    evidence = [n for n in names if n.startswith("evidence/")]
    assert set(names) == {"manifest.json", "classifications.jsonl", *evidence}
    assert len(evidence) == len(ANIMALS) == result.evidence_files  # persona y vehículo: solo en la carpeta local
    assert infos["manifest.json"].compress_type == zipfile.ZIP_DEFLATED
    assert all(infos[n].compress_type == zipfile.ZIP_STORED for n in evidence)
    assert not list((dest / "_wwm").glob("*.part"))


def test_export_validates_with_package_schema(dest):
    """CA-2"""
    result = export_package(dest, now=NOW)
    report = validate_package(result.path)
    assert report.ok, (report.fatal_code, report.issues)
    assert count_lines(report.lines) == report.manifest.counts
    assert report.manifest.model.sampling == "15fps@0-2s+6fps/max120"
    check_export(result.path)


def test_export_checksum(dest):
    """CA-3"""
    result = export_package(dest, now=NOW)
    manifest, _, _, _, files = read_zip(result.path)
    assert manifest["checksums"]["classifications.jsonl"] == export.checksum(files["classifications.jsonl"])


def test_evidence_cropped_without_exif(dest):
    """CA-4: el alto es evidence.height (sin la franja), sin EXIF, y persona o vehículo no llevan fotograma."""
    from PIL import Image

    result = export_package(dest, now=NOW)
    _, lines, names, _, files = read_zip(result.path)
    for line in lines:
        if line["category"] != "animal":
            assert line["evidence"] is None
            continue
        data = files[line["evidence"]["file"]]
        with Image.open(io.BytesIO(data)) as img:
            assert img.size == (line["evidence"]["width"], line["evidence"]["height"])
            assert not img.getexif()
        local = next(
            json.loads(x)["local"]
            for x in (dest / "_wwm/clasificaciones.jsonl").read_text(encoding="utf-8").splitlines()
            if json.loads(x)["file_sha256"] == line["file_sha256"]
        )
        with Image.open(dest / local["evidence_file"]) as full:  # el de disco tiene la franja: es más alto
            assert full.size[1] > line["evidence"]["height"]


def test_export_dedup_by_sha(sd, tmp_path):
    """CA-5: un archivo con una línea error y después una done se exporta solo con la done."""
    out = tmp_path / "out"

    def failing(path, *args, **kwargs):
        from wwm_pipeline.errors import PipelineError
        from wwm_pipeline.pipeline import classify_file

        if path.name == "especie_a.mp4":
            raise PipelineError("IA_DECODE_FAILED", "falla simulada")
        return classify_file(path, *args, **kwargs)

    run(sd, out, classify=failing)
    run(sd, out)  # "Continuar": reintenta el error
    raw = [json.loads(x) for x in (out / "_wwm/clasificaciones.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [x["status"] for x in raw if x["file_name"] == "especie_a.mp4"] == ["error", "done"]
    _, lines, _, _, _ = read_zip(export_package(out, now=NOW).path)
    mine = [x for x in lines if x["file_name"] == "especie_a.mp4"]
    assert len(mine) == 1 and mine[0]["status"] == "done"
    assert len({x["file_sha256"] for x in lines}) == len(lines)


def test_export_no_absolute_paths(dest):
    """CA-6"""
    result = export_package(dest, now=NOW)
    manifest, lines, _, _, files = read_zip(result.path)
    text = files["manifest.json"].decode() + files["classifications.jsonl"].decode()
    assert str(dest) not in text and str(dest).replace("\\", "\\\\") not in text
    assert ":\\\\" not in text and '"local"' not in text
    assert manifest["source_folder_name"] == "SD"
    assert all("local" not in line for line in lines)
    assert all("class_" not in json.dumps(line) for line in lines)  # los nombres del contrato


def test_manifest_camera_and_code(dest):
    """CA-7"""
    without = read_zip(export_package(dest, now=NOW).path)[0]
    assert without["camera"] is None and without["camera_code"] is None
    ci.save(dest, camera())
    result = export_package(dest, now=NOW)
    manifest = read_zip(result.path)[0]
    assert manifest["camera_code"] == "CAM 01/Norte"
    assert Manifest.model_validate(manifest).camera.is_complete
    assert set(manifest["camera"]) == set(ci.FIELDS)
    assert result.path.name.startswith("WWM_cam_01_norte_")


def test_manifest_run_and_device(dest):
    manifest = read_zip(export_package(dest, now=NOW).path)[0]
    header = JobLog(dest).header()
    assert manifest["run"]["job_id"] == header["run_id"] and manifest["run"]["action"] == "copy"
    assert manifest["run"]["started_at"].endswith("Z") and manifest["created_at"] == "2026-11-16T09:12:00Z"
    assert manifest["run"]["finished_at"] >= manifest["run"]["started_at"]
    assert len(manifest["device_id"]) == 16 and manifest["device_id"] == export.device_id()  # estable


def test_missing_frame_is_left_out(dest):
    """CA-8 (F5-D4): un _fotograma.jpg borrado a mano → esa línea no va, el paquete valida y se informa."""
    folder = dest / RELOCATED["especie_a.mp4"]
    (folder / "especie_a_fotograma.jpg").unlink()
    result = export_package(dest, now=NOW)
    names = [x.file_name for x in result.left_out]
    assert names == ["especie_a.mp4"]  # orden_e.mp4 ya tiene su carpeta y su fotograma: va en el paquete
    _, lines, _, _, _ = read_zip(result.path)
    assert "especie_a.mp4" not in {x["file_name"] for x in lines}
    assert validate_package(result.path).ok
    assert "especie_a.mp4" in export.done_text(result) and "falta su fotograma" in export.done_text(result)


def test_edited_frame_is_left_out(dest):
    from PIL import Image

    frame = dest / RELOCATED["genero_c.mp4"] / "genero_c_fotograma.jpg"
    with Image.open(frame) as img:
        img.resize((100, 60)).save(frame)
    result = export_package(dest, now=NOW)
    assert any(x.file_name == "genero_c.mp4" and "modificado" in x.reason for x in result.left_out)


def test_identical_files_are_one_line(tmp_path):
    """Dos archivos con el mismo contenido (mismo sha256) van una sola vez: la web los trata como duplicados."""
    src, out = tmp_path / "SD2", tmp_path / "out2"
    write_f_set_sint(src)  # especie_a, genero_c y familia_d son el mismo video
    run(src, out)
    _, lines, names, _, _ = read_zip(export_package(out, now=NOW).path)
    assert len({x["file_sha256"] for x in lines}) == len(lines)
    assert len(names) == len(set(names))


def test_same_minute_gets_suffix(dest):
    first = export_package(dest, now=NOW).path
    second = export_package(dest, now=NOW).path
    assert first != second and second.name.endswith("-2.wwm.zip")


def test_no_analysis_raises(tmp_path):
    with pytest.raises(ExportError) as err:
        export_package(tmp_path, now=NOW)
    assert err.value.code == "EXPORT_INVALID"


def test_sampling_label_follows_preset():
    from wwm_pipeline.config import PipelineConfig

    assert export.sampling_label() == PipelineConfig.desktop().sampling_label == "15fps@0-2s+6fps/max120"


def _rebuild(path, mutate):
    with zipfile.ZipFile(path) as zf:
        items = {i.filename: zf.read(i.filename) for i in zf.infolist()}
    mutate(items)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in items.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_validate_package_rejects(dest):
    path = export_package(dest, now=NOW).path
    manifest, lines, _, _, files = read_zip(path)
    some_jpeg = next(n for n in files if n.startswith("evidence/"))

    def extra_path(items):
        items["notas.txt"] = b"x"

    def bad_checksum(items):
        m = json.loads(items["manifest.json"])
        m["checksums"]["classifications.jsonl"] = "sha256:" + "0" * 64
        items["manifest.json"] = json.dumps(m).encode()

    def extra_jpeg(items):
        items["evidence/" + "f" * 64 + ".jpg"] = items[some_jpeg]

    def bad_counts(items):
        m = json.loads(items["manifest.json"])
        m["counts"]["blank"] += 1
        items["manifest.json"] = json.dumps(m).encode()

    def absolute_path(items):
        m = json.loads(items["manifest.json"])
        m["camera"] = {"observations": "copiado de C:\\Users\\alguien\\SD"}
        items["manifest.json"] = json.dumps(m).encode()

    for mutate in (extra_path, bad_checksum, extra_jpeg, bad_counts, absolute_path):
        with pytest.raises(ExportError):
            check_export(_rebuild(path, mutate))


def test_invalid_package_leaves_no_zip(dest, monkeypatch):
    def broken(*args, **kwargs):
        raise ExportError("simulado")

    monkeypatch.setattr(export, "check_export", broken)
    with pytest.raises(ExportError):
        export_package(dest, now=NOW)
    assert not list((dest / "_wwm").glob("*.wwm.zip*"))


def test_old_log_lines_with_class_underscore_still_export(dest):
    """Los registros escritos antes de HU-DS-17 guardaban ``class_``; se leen igual y se exportan como ``class``."""
    path = dest / "_wwm/clasificaciones.jsonl"
    text = path.read_text(encoding="utf-8").replace('"class":', '"class_":')
    path.write_text(text, encoding="utf-8")
    _, lines, _, _, _ = read_zip(export_package(dest, now=NOW).path)
    animal = next(x for x in lines if x["category"] == "animal")
    assert "class" in animal["taxonomy"] and PackageLine.model_validate(animal)


def test_export_flow_runs_in_thread_and_reports(dest):
    """La ventana: el paquete se arma en un hilo, "Exportando…" mientras tanto, y el mensaje final con el tamaño."""
    import time

    tk = pytest.importorskip("tkinter")
    from desktop.ui import export_flow

    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover - sin pantalla
        pytest.skip(f"sin pantalla: {exc}")
    root.withdraw()
    busy, asked, done = [], [], []
    try:
        export_flow.run_export(
            root,
            dest,
            None,
            on_busy=busy.append,
            on_done=done.append,
            ask=lambda title, text, parent=None: asked.append((title, text)) and False,
        )
        deadline = time.monotonic() + 60
        while not done and time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
    finally:
        root.destroy()
    assert busy == [True, False]
    assert asked and asked[0][0] == "Paquete listo" and "Paquete listo (" in asked[0][1]
    assert "no tiene datos de la cámara" in asked[0][1]
    assert done[0].path.exists()
