"""HU-DS-21 · CA-2, CA-3, CA-4, CA-5, CA-6 — los datos de la cámara, sin ventana."""

import json
from datetime import datetime

import pytest

from desktop import camera_info as ci
from wwm_pipeline.package import CameraInfo

NOW = datetime(2026, 11, 16, 9, 12)


def form(**values):
    base = {f: "" for f in ci.TEXT_FIELDS}
    base["still_installed"] = False
    base.update(values)
    return base


def check(**values):
    return ci.validate(form(**values), now=lambda: NOW)


COMPLETE = dict(
    code="CAM01",
    name="Quebrada norte",
    latitude="−17,78345",
    longitude="-63.18211",
    deployed_at="01/03/2026 08:30",
    retrieved_at="19/03/2026 17:00",
    observations="Sobre sendero de tapires",
)


def test_empty_form_is_valid_and_has_no_info():
    assert check() == (None, {})


def test_complete_form():
    info, errors = check(**COMPLETE)
    assert errors == {}
    assert info.latitude == pytest.approx(-17.78345) and info.longitude == pytest.approx(-63.18211)
    assert info.deployed_at == datetime(2026, 3, 1, 8, 30) and info.retrieved_at == datetime(2026, 3, 19, 17, 0)
    assert info.still_installed is False and info.is_complete


@pytest.mark.parametrize(
    "values,field,message",
    [
        ({"latitude": "95", "longitude": "-63"}, "latitude", "La latitud va de −90 a 90"),
        ({"latitude": "-17", "longitude": "-200"}, "longitude", "La longitud va de −180 a 180"),
        ({"latitude": "17°46'59\"S", "longitude": "-63"}, "latitude", ci.MSG["coordinate_format"]),
        ({"latitude": "-17.5"}, "longitude", "Completa latitud y longitud"),  # CA-3
        ({"longitude": "-63.1"}, "latitude", "Completa latitud y longitud"),
        (
            {"deployed_at": "10/03/2026 10:00", "retrieved_at": "01/03/2026 10:00"},
            "retrieved_at",
            ci.MSG["retrieved_before"],
        ),
        ({"deployed_at": "01/01/2027 10:00"}, "deployed_at", ci.MSG["future"]),
        ({"deployed_at": "32/13/2026"}, "deployed_at", ci.MSG["date_format"]),
        ({"code": "C" * 51}, "code", "Como mucho 50 caracteres"),  # CA-6
        ({"name": "n" * 121}, "name", "Como mucho 120 caracteres"),
        ({"observations": "o" * 2001}, "observations", "Como mucho 2000 caracteres"),
    ],
)
def test_camera_info_validation(values, field, message):
    info, errors = check(**values)
    assert info is None
    assert errors[field] == message


def test_coordinate_formats():
    assert ci.parse_coordinate("−17,78345") == pytest.approx(-17.78345)
    assert ci.parse_coordinate(" -17.5 ") == pytest.approx(-17.5)
    assert ci.parse_coordinate("") is None
    with pytest.raises(ValueError):
        ci.parse_coordinate("abc")


@pytest.mark.parametrize(
    "text", ["−17.78345, −63.18211", "-17,78345 -63,18211", "-17.78345;-63.18211", "  -17.78345,-63.18211\n"]
)
def test_parse_gps_paste(text):
    lat, lon = ci.parse_gps_paste(text)
    assert lat == pytest.approx(-17.78345) and lon == pytest.approx(-63.18211)


@pytest.mark.parametrize("text", ["", "hola", "-17.78345", "-17.7 -63.1 12", "lat -17.7 lon -63.1"])
def test_parse_gps_paste_rejects_garbage(text):
    with pytest.raises(ValueError):
        ci.parse_gps_paste(text)


def test_still_installed_clears_retrieved():
    info, errors = check(deployed_at="01/03/2026 08:30", retrieved_at="19/03/2026 17:00", still_installed=True)
    assert errors == {} and info.still_installed is True and info.retrieved_at is None


def test_iso_dates_are_accepted():
    assert ci.parse_local_datetime("2026-03-01T08:30:00") == datetime(2026, 3, 1, 8, 30)
    assert ci.parse_local_datetime("01/03/2026") == datetime(2026, 3, 1)


def test_camera_json_roundtrip(tmp_path):
    info, _ = check(**COMPLETE)
    path = ci.save(tmp_path, info)
    assert path == tmp_path / "_wwm" / "camara.json"
    CameraInfo.model_validate(json.loads(path.read_text(encoding="utf-8")))  # CA-6
    assert ci.load(tmp_path) == info
    assert ci.validate(ci.to_form(info), now=lambda: NOW) == (info, {})  # la precarga vuelve a validar


def test_corrupt_camera_json_ignored(tmp_path, caplog):
    path = ci.camera_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{no es json", encoding="utf-8")
    assert ci.load(tmp_path) is None
    assert "camara.json" in caplog.text
    assert ci.load(tmp_path / "otro") is None  # sin archivo


def test_status_text():
    complete, _ = check(**COMPLETE)
    partial, _ = check(code="CAM02")
    assert ci.status_text(None) == "sin datos"
    assert ci.status_text(complete) == "CAM01 ✓"
    assert ci.status_text(partial) == "CAM02 (incompleto)"
