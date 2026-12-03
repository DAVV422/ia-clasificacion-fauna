"""Exportar para la web: el paquete ``.wwm.zip`` liviano (HU-DS-17, DD-10, PKG §1–§4). Sin ``tkinter``.

``export_package(dest)`` lee ``<destino>\\_wwm\\clasificaciones.jsonl`` (HU-DS-14), toma la **última línea por
``file_sha256``** entre todas las corridas, recorta la franja de texto de cada fotograma de fauna (F2-D1) y escribe::

    <destino>\\_wwm\\WWM_<código o carpeta>_<AAAAMMDD-HHMM>.wwm.zip
        manifest.json               (deflate)
        classifications.jsonl       (deflate; sin el bloque "local")
        evidence/<sha256>.jpg       (stored; solo las líneas animal)

El zip se escribe en un ``.part``, se **valida** (``check_export``) y recién entonces se renombra. Si algo no
valida, se borra el ``.part`` y se lanza ``ExportError("EXPORT_INVALID")``: nunca queda un paquete inválido.

Una línea ``animal`` sin su ``_fotograma.jpg`` (borrado, renombrado o editado) **se deja afuera** y se informa
(F5-D4). ``write_zip`` y ``jsonl_bytes`` son el único código que escribe paquetes: también los usa
``tools/make_sample_packages.py``.
"""

import getpass
import hashlib
import io
import json
import logging
import os
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any, Dict, Iterable, List, Optional, Tuple, Union

from desktop import __version__
from desktop import camera_info as ci
from desktop.job.file_ops import clean_part
from desktop.job.job_log import Entry, JobLog
from desktop.job.transfer import WWM_DIR
from wwm_pipeline.config import PipelineConfig
from wwm_pipeline.package import (
    JSONL_NAME,
    MANIFEST_NAME,
    PACKAGE_FORMAT,
    CameraInfo,
    Manifest,
    PackageLine,
    count_lines,
)
from wwm_pipeline.response import model_info

logger = logging.getLogger("desktop.export")

FORMAT_VERSION = "1.0"
EVIDENCE_QUALITY = 80
MAX_NAME_PART = 40
EXPORT_SUFFIX = ".wwm.zip"


class ExportError(Exception):
    """El paquete no se pudo generar; no quedó ningún zip. ``code`` es el de E-11 (``EXPORT_INVALID``)."""

    def __init__(self, message: str, code: str = "EXPORT_INVALID"):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class LeftOut:
    file_name: str
    reason: str


@dataclass
class ExportResult:
    path: Path
    size_bytes: int
    lines: int
    evidence_files: int
    has_camera: bool
    left_out: List[LeftOut] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Escritura (compartida con tools/make_sample_packages.py)
# ---------------------------------------------------------------------------
def line_dict(line: PackageLine) -> Dict[str, Any]:
    """La línea tal como va al paquete: con los nombres del contrato (``class``, no ``class_``)."""
    return line.model_dump(mode="json", by_alias=True)


def jsonl_bytes(lines: Iterable[Dict[str, Any]]) -> bytes:
    return "".join(json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n" for line in lines).encode()


def checksum(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def write_zip(
    target: Union[str, Path, IO[bytes]],
    manifest: Optional[Dict[str, Any]],
    jsonl: bytes,
    evidence: Iterable[Tuple[str, bytes]],
    extra: Optional[Dict[str, bytes]] = None,
) -> None:
    """Los JSON en *deflate*, los JPEG en *stored* (F5-D7). ``manifest=None`` y ``extra`` solo para los paquetes
    inválidos de prueba."""
    with zipfile.ZipFile(target, "w") as zf:
        if manifest is not None:
            zf.writestr(
                MANIFEST_NAME, json.dumps(manifest, indent=2, ensure_ascii=False), compress_type=zipfile.ZIP_DEFLATED
            )
        zf.writestr(JSONL_NAME, jsonl, compress_type=zipfile.ZIP_DEFLATED)
        for name, data in evidence:
            zf.writestr(name, data, compress_type=zipfile.ZIP_STORED)
        for name, data in (extra or {}).items():
            zf.writestr(name, data)


# ---------------------------------------------------------------------------
# El manifiesto
# ---------------------------------------------------------------------------
def device_id() -> str:
    """F5-D6: los primeros 16 hex del ``sha256`` del ``MachineGuid`` de Windows (o de ``uuid.getnode()``)."""
    seed = ""
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY
        ) as key:
            seed = str(winreg.QueryValueEx(key, "MachineGuid")[0])
    except (ImportError, OSError):
        pass
    if not seed:
        seed = f"node-{uuid.getnode():012x}"
    return hashlib.sha256(seed.encode()).hexdigest()[:16]


def classifier_name() -> str:
    """La versión del modelo de SpeciesNet instalado (su ``info.json``), como en ``model`` del contrato."""
    from desktop import paths

    folder = paths.speciesnet_dir()
    try:
        version = json.loads((folder / "info.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        version = None
    if version:
        return f"speciesnet-{version}"
    return folder.name if folder.name.startswith("speciesnet-") else f"speciesnet-{folder.name}"


def sampling_label() -> str:
    """El muestreo del preset ``desktop`` (``15fps@0-2s+6fps/max120``)."""
    return PipelineConfig.desktop().sampling_label


def _to_utc(text: Optional[str], fallback: datetime) -> datetime:
    """Las fechas del registro son hora local sin zona; el manifiesto va en UTC con ``Z`` (F5-D2)."""
    try:
        value = datetime.fromisoformat(text) if text else fallback
    except ValueError:
        value = fallback
    return value.astimezone(timezone.utc)


def _utc_text(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_manifest(
    *,
    lines: List[PackageLine],
    jsonl: bytes,
    header: Dict[str, Any],
    entries: List[Entry],
    camera: Optional[CameraInfo],
    source_folder_name: str,
    now: datetime,
) -> Dict[str, Any]:
    stamps = [str(e.local["processed_at"]) for e in entries if e.local.get("processed_at")]
    started = _to_utc(header.get("started_at") or (min(stamps) if stamps else None), now)
    finished = _to_utc(max(stamps) if stamps else None, now)
    if finished < started:
        finished = started
    action = header.get("action") if header.get("action") in ("copy", "move") else "copy"
    manifest = {
        "format": PACKAGE_FORMAT,
        "format_version": FORMAT_VERSION,
        "app_version": __version__,
        "created_at": _utc_text(now),
        "device_id": device_id(),
        "camera_code": camera.code if camera is not None else None,  # F5-D3: sin código, null
        "camera": camera.model_dump(mode="json") if camera is not None else None,
        "source_folder_name": source_folder_name,
        "run": {
            "job_id": str(header.get("run_id") or (entries[0].local.get("run_id") if entries else None) or "-"),
            "started_at": _utc_text(started),
            "finished_at": _utc_text(finished),
            "action": action,
        },
        "model": model_info(sampling_label(), classifier_name()).model_dump(),
        "counts": count_lines(lines).model_dump(),
        "checksums": {JSONL_NAME: checksum(jsonl)},
    }
    Manifest.model_validate(manifest)
    return manifest


# ---------------------------------------------------------------------------
# Las líneas y los fotogramas
# ---------------------------------------------------------------------------
def latest_by_sha(entries: List[Entry]) -> List[Entry]:
    """CA-5: la última línea de cada ``file_sha256``, entre todas las corridas del registro vigente."""
    last: Dict[str, Entry] = {}
    for entry in entries:
        last.pop(entry.line.file_sha256, None)  # el orden del paquete es el de la última línea
        last[entry.line.file_sha256] = entry
    return list(last.values())


def _image_size(data: bytes) -> Tuple[int, int]:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        return img.size


def clean_evidence(dest: Path, entry: Entry) -> Tuple[Optional[bytes], str]:
    """El fotograma del paquete: el ``_fotograma.jpg`` sin la franja, del tamaño que dice la línea (F2-D1)."""
    from wwm_pipeline.evidence import crop_strip

    ev = entry.line.evidence
    rel = entry.local.get("evidence_file")
    if ev is None:
        return None, "sin evidencia"
    if not rel:
        return None, "no tiene fotograma en el destino"
    path = dest / rel
    try:
        jpeg = path.read_bytes()
    except OSError:
        return None, f"falta {Path(rel).name}"
    try:
        cropped = crop_strip(jpeg, ev.height, quality=EVIDENCE_QUALITY)
        size = _image_size(cropped)
    except Exception:  # un JPEG dañado o editado a mano
        return None, f"{Path(rel).name} está dañado"
    if size != (ev.width, ev.height):
        return None, f"{Path(rel).name} fue modificado (mide {size[0]}×{size[1]})"
    return cropped, ""


# ---------------------------------------------------------------------------
# La validación del paquete escrito
# ---------------------------------------------------------------------------
_ABSOLUTE = re.compile(r"(?i)(?:\b[a-z]:[\\/]|\\\\[^\\]+\\|(?:^|[\s\"'])/(?:users|home)/)")


def _has_exif(data: bytes) -> bool:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        return bool(img.getexif()) or b"Exif\x00\x00" in data[:65536]


def _personal_data(text: str) -> Optional[str]:
    if _ABSOLUTE.search(text):
        return "una ruta absoluta"
    home = str(Path.home())
    for needle in (home, home.replace("\\", "/")):
        if needle and needle.lower() in text.lower():
            return "la carpeta del usuario"
    try:
        user = getpass.getuser()
    except Exception:  # pragma: no cover - depende del sistema
        user = os.getenv("USERNAME", "")
    if user and len(user) > 2 and re.search(rf"(?i)[\\/]{re.escape(user)}[\\/]", text):
        return "el nombre de usuario"
    return None


def check_export(source: Union[str, Path, bytes]) -> None:
    """PKG §1 y §5, lo que se puede comprobar sin la web. Lanza ``ExportError`` con el detalle."""
    from wwm_pipeline.package_validator import validate_package

    raw = source if isinstance(source, bytes) else Path(source).read_bytes()
    report = validate_package(raw, check_images=True)
    if report.fatal_code:
        raise ExportError(f"{report.fatal_code}: {report.fatal_message}")
    if not report.ok:
        issue = next(i for i in report.issues if i.severity == "error")
        raise ExportError(f"{issue.code} ({issue.file_name or 'línea ' + str(issue.line)}): {issue.message}")
    expected = {line.evidence.file for line in report.lines if line.evidence is not None}
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names = [i.filename for i in zf.infolist()]
        if len(names) != len(set(names)):
            raise ExportError("El paquete tiene entradas repetidas")
        jpegs = {n for n in names if n.startswith("evidence/")}
        if jpegs != expected:
            extra = sorted(jpegs - expected)
            raise ExportError(f"Fotogramas que no corresponden a ninguna línea: {extra[:3]}")
        sizes = {
            line.evidence.file: (line.evidence.width, line.evidence.height) for line in report.lines if line.evidence
        }
        for name in sorted(jpegs):
            data = zf.read(name)
            if _image_size(data) != sizes[name]:
                raise ExportError(f"{name} no mide lo que dice su línea")
            if _has_exif(data):
                raise ExportError(f"{name} tiene metadatos EXIF")
        manifest_text = zf.read(MANIFEST_NAME).decode("utf-8")
        jsonl_text = zf.read(JSONL_NAME).decode("utf-8")
    for label, text in (("manifest.json", manifest_text), ("classifications.jsonl", jsonl_text)):
        found = _personal_data(text)
        if found:
            raise ExportError(f"{label} contiene {found}")
    if '"local"' in jsonl_text:
        raise ExportError("classifications.jsonl contiene el bloque local del registro")


# ---------------------------------------------------------------------------
# Exportar
# ---------------------------------------------------------------------------
def has_analysis(dest) -> bool:
    return JobLog(dest).exists()


def package_name(camera: Optional[CameraInfo], source_folder_name: str, now: datetime) -> str:
    base = clean_part(camera.code if camera is not None and camera.code else source_folder_name)[:MAX_NAME_PART]
    return f"WWM_{base.strip('_') or 'lote'}_{now:%Y%m%d-%H%M}"


def _unique(folder: Path, stem: str) -> Path:
    target = folder / f"{stem}{EXPORT_SUFFIX}"
    n = 2
    while target.exists():
        target = folder / f"{stem}-{n}{EXPORT_SUFFIX}"
        n += 1
    return target


def export_package(dest, *, camera: Optional[CameraInfo] = None, now: Optional[datetime] = None) -> ExportResult:
    """Genera el paquete del destino ``dest``. ``camera`` = ``None`` lee ``camara.json`` si existe (HU-DS-21)."""
    dest = Path(dest)
    now = (now or datetime.now()).astimezone()
    log = JobLog(dest)
    if not log.exists():
        raise ExportError("Esta carpeta no tiene resultados de un análisis (falta _wwm\\clasificaciones.jsonl)")
    entries = latest_by_sha(log.read())
    if not entries:
        raise ExportError("El registro del análisis no tiene líneas válidas")
    camera = camera if camera is not None else ci.load(dest)
    header = log.header()
    source_name = Path(str(header.get("source") or "")).name or dest.name or "lote"

    lines: List[PackageLine] = []
    evidence: List[Tuple[str, bytes]] = []
    left_out: List[LeftOut] = []
    for entry in entries:
        line = entry.line
        if line.evidence is not None:
            jpeg, reason = clean_evidence(dest, entry)
            if jpeg is None:
                left_out.append(LeftOut(line.file_name, reason))
                continue
            evidence.append((line.evidence.file, jpeg))
        lines.append(line)
    if not lines:
        raise ExportError("No quedó ningún archivo para exportar")

    jsonl = jsonl_bytes(line_dict(line) for line in lines)
    manifest = build_manifest(
        lines=lines,
        jsonl=jsonl,
        header=header,
        entries=entries,
        camera=camera,
        source_folder_name=source_name,
        now=now,
    )
    folder = dest / WWM_DIR
    target = _unique(folder, package_name(camera, source_name, now))
    part = target.with_name(target.name + ".part")
    try:
        with open(part, "wb") as fh:
            write_zip(fh, manifest, jsonl, evidence)
            fh.flush()
            os.fsync(fh.fileno())
        check_export(part)
        os.replace(part, target)
    except ExportError:
        logger.exception("El paquete no validó; se descarta")
        raise
    except OSError as exc:
        raise ExportError(f"No se pudo escribir el paquete: {exc}") from exc
    finally:
        part.unlink(missing_ok=True)
    result = ExportResult(
        path=target,
        size_bytes=target.stat().st_size,
        lines=len(lines),
        evidence_files=len(evidence),
        has_camera=camera is not None,
        left_out=left_out,
    )
    logger.info(
        "Paquete exportado: %s (%d líneas, %d fotogramas, %d afuera)",
        target.name,
        result.lines,
        result.evidence_files,
        len(left_out),
        extra={"event": "desktop.export.done"},
    )
    return result


def size_text(size_bytes: int) -> str:
    mb = size_bytes / (1024 * 1024)
    return f"{mb:.1f} MB".replace(".", ",") if mb >= 0.1 else f"{max(1, round(size_bytes / 1024))} KB"


def done_text(result: ExportResult) -> str:
    """El mensaje final (E-10)."""
    text = (
        f"Paquete listo ({size_text(result.size_bytes)}): {result.lines} archivos, {result.evidence_files} "
        "fotogramas.\nSúbelo en la plataforma: tu cámara → Importar desde escritorio."
    )
    if not result.has_camera:
        text += "\n\nEl paquete no tiene datos de la cámara: la web te los pedirá al importar."
    if result.left_out:
        n = len(result.left_out)
        head = (
            "1 archivo no se exportó porque falta su fotograma:"
            if n == 1
            else f"{n} archivos no se exportaron porque falta su fotograma:"
        )
        items = [f"  • {x.file_name} ({x.reason})" for x in result.left_out[:15]]
        if n > 15:
            items.append(f"  … y {n - 15} más")
        text += "\n\n" + "\n".join([head, *items])
    return text
