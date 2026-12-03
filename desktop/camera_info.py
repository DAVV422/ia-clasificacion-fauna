"""Datos de la cámara de un lote (HU-DS-21, E-04 bloque 4, PKG §2). Sin ``tkinter``: se prueba solo.

El formulario (``desktop/ui/camera_form.py``) entrega un ``dict`` de textos; ``validate`` lo convierte en un
``CameraInfo`` (``wwm_pipeline.package``) o devuelve los errores **por campo**, para mostrarlos al lado de cada
uno. Todo es opcional: un formulario vacío es válido y no escribe nada.

``<destino>\\_wwm\\camara.json`` = ``CameraInfo.model_dump(mode="json")``, escrito atómico. Las fechas son hora
local **sin zona**, como ``captured_at`` (F5-D2).
"""

import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from pydantic import ValidationError

from desktop.job.transfer import WWM_DIR, write_durable
from wwm_pipeline.package import CameraInfo

logger = logging.getLogger("desktop")

CAMERA_FILE = "camara.json"
FIELDS = ("code", "name", "latitude", "longitude", "deployed_at", "still_installed", "retrieved_at", "observations")
TEXT_FIELDS = tuple(f for f in FIELDS if f != "still_installed")
MAX_LENGTH = {"code": 50, "name": 120, "observations": 2000}  # los de CameraInfo (CA-6)
FUTURE_TOLERANCE = timedelta(minutes=5)
DATE_FORMAT = "%d/%m/%Y %H:%M"

LABELS = {
    "code": "Código",
    "name": "Nombre",
    "latitude": "Latitud",
    "longitude": "Longitud",
    "deployed_at": "Colocación",
    "still_installed": "Sigue instalada",
    "retrieved_at": "Retiro",
    "observations": "Observaciones",
}
MSG = {
    "latitude_range": "La latitud va de −90 a 90",
    "longitude_range": "La longitud va de −180 a 180",
    "coordinate_format": "Escribe grados decimales, p. ej. −17,78345",
    "both_coordinates": "Completa latitud y longitud",
    "date_format": "Usa dd/mm/aaaa hh:mm, p. ej. 01/03/2026 08:30",
    "future": "La fecha no puede ser futura",
    "retrieved_before": "El retiro no puede ser anterior a la colocación",
    "too_long": "Como mucho {n} caracteres",
    "gps_paste": "El portapapeles no tiene dos números (latitud y longitud), p. ej. -17.78345, -63.18211",
}

Form = Mapping[str, Any]
Errors = Dict[str, str]

_MINUS = str.maketrans({"−": "-", "–": "-", "—": "-"})
_NUMBER = re.compile(r"[-+]?\d+(?:[.,]\d+)?")


def _norm(text: Optional[str]) -> str:
    return (text or "").translate(_MINUS).strip()


def parse_coordinate(text: Optional[str]) -> Optional[float]:
    """``"−17,78345"`` → ``-17.78345``; vacío → ``None``. Acepta coma o punto, espacios y el signo ``−``."""
    value = _norm(text).replace(" ", "")
    if not value:
        return None
    if not re.fullmatch(r"[-+]?\d+(?:[.,]\d+)?", value):
        raise ValueError(MSG["coordinate_format"])
    return float(value.replace(",", "."))


def parse_gps_paste(text: Optional[str]) -> Tuple[float, float]:
    """Lo que copia un GPS o un mapa: ``"−17.78345, −63.18211"``, ``"-17,78345 -63,18211"``, ``"-17.78345;-63.18211"``."""
    value = _norm(text)
    numbers = _NUMBER.findall(value)
    rest = _NUMBER.sub("", value)
    if len(numbers) != 2 or rest.strip(" \t,;\r\n"):
        raise ValueError(MSG["gps_paste"])
    lat, lon = (float(n.replace(",", ".")) for n in numbers)
    return lat, lon


def parse_local_datetime(text: Optional[str]) -> Optional[datetime]:
    """``dd/mm/aaaa hh:mm`` (o solo la fecha) o ISO 8601; hora local sin zona (F5-D2). Vacío → ``None``."""
    value = _norm(text)
    if not value:
        return None
    for fmt in (DATE_FORMAT, "%d/%m/%Y %H:%M:%S", "%d/%m/%Y", "%d-%m-%Y %H:%M", "%d-%m-%Y"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            pass
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(MSG["date_format"]) from None
    if parsed.tzinfo is not None:  # una fecha con zona se pasa a la hora local del equipo
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def format_datetime(value: Optional[datetime]) -> str:
    return value.strftime(DATE_FORMAT) if value else ""


def format_coordinate(value: Optional[float]) -> str:
    return "" if value is None else f"{value:.6f}".rstrip("0").rstrip(".")


def is_empty(form: Form) -> bool:
    return not any(_norm(form.get(f)) for f in TEXT_FIELDS) and not form.get("still_installed")


def validate(form: Form, now: Callable[[], datetime] = datetime.now) -> Tuple[Optional[CameraInfo], Errors]:
    """``(CameraInfo, {})`` si es válido, ``(None, {})`` si está vacío, ``(None, {campo: mensaje})`` si no."""
    if is_empty(form):
        return None, {}
    errors: Errors = {}
    data: Dict[str, Any] = {}

    for key in ("code", "name", "observations"):
        text = (form.get(key) or "").strip()
        if len(text) > MAX_LENGTH[key]:
            errors[key] = MSG["too_long"].format(n=MAX_LENGTH[key])
        data[key] = text or None

    for key, bound in (("latitude", 90), ("longitude", 180)):
        try:
            coord = parse_coordinate(form.get(key))
        except ValueError as exc:
            errors[key] = str(exc)
            continue
        if coord is not None and not -bound <= coord <= bound:
            errors[key] = MSG[f"{key}_range"]
        data[key] = coord
    if "latitude" not in errors and "longitude" not in errors:
        if (data["latitude"] is None) != (data["longitude"] is None):
            missing = "latitude" if data["latitude"] is None else "longitude"
            errors[missing] = MSG["both_coordinates"]

    still = bool(form.get("still_installed"))
    limit = now() + FUTURE_TOLERANCE
    for key in ("deployed_at", "retrieved_at"):
        if key == "retrieved_at" and still:
            data[key] = None  # "Sigue instalada": el retiro queda vacío (CA-4)
            continue
        try:
            when = parse_local_datetime(form.get(key))
        except ValueError as exc:
            errors[key] = str(exc)
            continue
        if when is not None and when > limit:
            errors[key] = MSG["future"]
        data[key] = when
    if not errors.keys() & {"deployed_at", "retrieved_at"}:
        if data["deployed_at"] and data["retrieved_at"] and data["retrieved_at"] < data["deployed_at"]:
            errors["retrieved_at"] = MSG["retrieved_before"]
    data["still_installed"] = True if still else (False if data.get("retrieved_at") else None)

    if errors:
        return None, errors
    try:
        return CameraInfo.model_validate(data), {}
    except ValidationError as exc:  # no debería pasar: las reglas de arriba cubren las de CameraInfo
        for err in exc.errors():
            key = str(err["loc"][0]) if err.get("loc") else "code"
            errors[key if key in FIELDS else "code"] = err["msg"]
        return None, errors


def to_form(info: Optional[CameraInfo]) -> Dict[str, Any]:
    """Para precargar el formulario."""
    if info is None:
        return {f: ("" if f != "still_installed" else False) for f in FIELDS}
    return {
        "code": info.code or "",
        "name": info.name or "",
        "latitude": format_coordinate(info.latitude),
        "longitude": format_coordinate(info.longitude),
        "deployed_at": format_datetime(info.deployed_at),
        "still_installed": bool(info.still_installed),
        "retrieved_at": format_datetime(info.retrieved_at),
        "observations": info.observations or "",
    }


def status_text(info: Optional[CameraInfo]) -> str:
    """El indicador de la cabecera del bloque: ``CAM01 ✓``, ``CAM01 (incompleto)`` o ``sin datos``."""
    if info is None:
        return "sin datos"
    name = info.code or "sin código"
    return f"{name} ✓" if info.is_complete else f"{name} (incompleto)"


def camera_path(dest) -> Path:
    return Path(dest) / WWM_DIR / CAMERA_FILE


def load(dest) -> Optional[CameraInfo]:
    """``camara.json`` del destino, o ``None`` si no existe. Un archivo corrupto se ignora con un aviso en el log."""
    path = camera_path(dest)
    try:
        return CameraInfo.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, ValidationError) as exc:
        logger.warning("%s ilegible; se ignora: %s", CAMERA_FILE, str(exc)[:200])
        return None


def save(dest, info: CameraInfo) -> Path:
    path = camera_path(dest)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(info.model_dump(mode="json"), ensure_ascii=False, indent=1)
    write_durable(path, payload.encode("utf-8"))
    return path
