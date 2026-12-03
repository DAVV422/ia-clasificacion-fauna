"""Exportar diagnóstico (HU-DS-19, E-12). Sin ``tkinter``.

``export_diagnostics()`` genera ``WWM_diagnostico_<AAAAMMDD-HHMM>.zip`` en el **Escritorio** (la carpeta real de
Windows, aunque OneDrive la haya movido) con::

    logs/*.log               los logs de %LOCALAPPDATA%\\WWM\\logs, anonimizados línea por línea
    sistema.json             el Report de requirements_check (HU-DS-20) + el disco libre del destino y las versiones
    models.ok                el de la carpeta de modelos en uso (HU-DS-13), si existe
    settings.json            la configuración
    ultimo_analisis.jsonl    las últimas 200 líneas del registro del último destino
    analisis.json            su encabezado

Todo pasa por ``anonymize_text``: la carpeta del usuario, el nombre de usuario y el del equipo, y las rutas de origen
y destino del último análisis se reemplazan por ``<usuario>``, ``<equipo>``, ``<origen>`` y ``<destino>``. No se
copia ningún archivo crudo. Los **nombres de archivo** de la cámara no se tocan: soporte los necesita.
"""

import contextlib
import getpass
import json
import logging
import os
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from desktop import __version__, paths
from desktop import settings as user_settings
from desktop.job.job_log import HEADER_NAME, LOG_NAME
from desktop.job.transfer import WWM_DIR

logger = logging.getLogger("desktop")

LAST_LINES = 200
FOLDERID_DESKTOP = "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}"


# ---------------------------------------------------------------------------
# Anonimizar
# ---------------------------------------------------------------------------
def _user_name() -> str:
    try:
        return getpass.getuser()
    except Exception:  # pragma: no cover - depende del sistema
        return os.getenv("USERNAME", "")


def known_values(last_source: Optional[str] = None, last_destination: Optional[str] = None) -> Dict[str, Any]:
    """Lo que hay que ocultar en este equipo."""
    return {
        "source": last_source,
        "destination": last_destination,
        "home": str(Path.home()),
        "user": _user_name(),
        "computer": os.getenv("COMPUTERNAME", ""),
    }


def _path_forms(path: str) -> List[str]:
    """La ruta como aparece en un texto: con ``\\``, con ``/`` y escapada en JSON (``\\\\``)."""
    path = path.rstrip("\\/")
    forms = {path, path.replace("\\", "/"), path.replace("\\", "\\\\"), path.replace("/", "\\\\")}
    return sorted((f for f in forms if f), key=len, reverse=True)


def _word(value: str) -> "re.Pattern[str]":
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(value)}(?![A-Za-z0-9])", re.IGNORECASE)


def anonymize_text(text: str, known: Dict[str, Any]) -> str:
    """Reemplaza, sin distinguir mayúsculas, primero las rutas más largas (el destino suele estar dentro de la carpeta
    del usuario) y después el nombre de usuario y el del equipo como palabras sueltas."""
    replacements: List[Tuple[str, str]] = []
    for key, tag in (("destination", "<destino>"), ("source", "<origen>"), ("home", "<usuario>")):
        value = known.get(key)
        if value and len(str(value)) > 3:
            replacements += [(form, tag) for form in _path_forms(str(value))]
    replacements.sort(key=lambda r: len(r[0]), reverse=True)
    for needle, tag in replacements:
        text = re.sub(re.escape(needle), tag, text, flags=re.IGNORECASE)
    for key, tag in (("computer", "<equipo>"), ("user", "<usuario>")):  # el equipo suele contener al usuario
        value = known.get(key)
        if value and len(str(value)) > 2:
            text = _word(str(value)).sub(tag, text)
    return text


# ---------------------------------------------------------------------------
# Dónde
# ---------------------------------------------------------------------------
def desktop_dir() -> Path:
    """El Escritorio real (``SHGetKnownFolderPath``); si falla, ``~/Desktop``; si no existe, la carpeta de logs."""
    if os.name == "nt":
        try:
            import ctypes
            import uuid
            from ctypes import wintypes

            guid = uuid.UUID(FOLDERID_DESKTOP)

            class GUID(ctypes.Structure):
                _fields_ = [
                    ("Data1", wintypes.DWORD),
                    ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD),
                    ("Data4", wintypes.BYTE * 8),
                ]

            g = GUID(
                guid.fields[0], guid.fields[1], guid.fields[2], (wintypes.BYTE * 8).from_buffer_copy(guid.bytes[8:])
            )
            out = ctypes.c_wchar_p()
            shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
            if shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
                folder = Path(out.value or "")
                ctypes.windll.ole32.CoTaskMemFree(out)  # type: ignore[attr-defined]
                if folder.is_dir():
                    return folder
        except Exception:  # pragma: no cover - depende de Windows
            logger.warning("No se pudo leer la carpeta del Escritorio; se usa ~/Desktop")
    fallback = Path.home() / "Desktop"
    return fallback if fallback.is_dir() else paths.logs_dir()


# ---------------------------------------------------------------------------
# El contenido
# ---------------------------------------------------------------------------
def system_info(last_destination: Optional[str]) -> Dict[str, Any]:
    from importlib import metadata

    from desktop import requirements_check as rc

    try:
        data: Dict[str, Any] = rc.check(rc.probe()).to_dict()
    except Exception as exc:  # el diagnóstico sale igual, con lo que se pudo leer
        data = {"error": f"{type(exc).__name__}: {exc}"}
    versions: Dict[str, str] = {"app": __version__}
    try:
        from wwm_pipeline import __version__ as pipeline_version

        versions["pipeline"] = pipeline_version
    except ImportError:  # pragma: no cover
        pass
    for pkg in ("torch", "speciesnet", "opencv-python-headless", "numpy"):
        with contextlib.suppress(metadata.PackageNotFoundError):
            versions[pkg] = metadata.version(pkg)
    versions["models"] = (
        ", ".join(p.name for p in (paths.megadetector_path(), paths.speciesnet_dir()) if p.exists()) or "no instalados"
    )
    data["versions"] = versions
    data["models_dir"] = str(paths.models_dir())
    if last_destination:
        try:
            data["destination_free_gb"] = round(shutil.disk_usage(last_destination).free / 2**30, 1)
        except OSError:
            data["destination_free_gb"] = None
    return data


def _tail(path: Path, n: int) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-n:]) + ("\n" if lines else "")


def unique_zip(folder: Path, now: datetime) -> Path:
    target = folder / f"WWM_diagnostico_{now:%Y%m%d-%H%M}.zip"
    n = 2
    while target.exists():
        target = folder / f"WWM_diagnostico_{now:%Y%m%d-%H%M}-{n}.zip"
        n += 1
    return target


def export_diagnostics(target_dir: Optional[Path] = None, now: Optional[datetime] = None) -> Path:
    """CA-3, CA-4. Devuelve la ruta del zip."""
    now = now or datetime.now()
    config = user_settings.load()
    last_source, last_dest = config.get("last_source"), config.get("last_destination")
    known = known_values(last_source, last_dest)

    def clean(text: str) -> str:
        return anonymize_text(text, known)

    folder = Path(target_dir) if target_dir is not None else desktop_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target = unique_zip(folder, now)
    part = target.with_name(target.name + ".part")
    try:
        with zipfile.ZipFile(part, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            logs = paths.logs_dir()
            for log in sorted(logs.glob("*.log*")) if logs.is_dir() else []:
                try:
                    text = log.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                zf.writestr(f"logs/{log.name}", "\n".join(clean(line) for line in text.splitlines()) + "\n")
            zf.writestr("sistema.json", clean(json.dumps(system_info(last_dest), ensure_ascii=False, indent=1)))
            models_ok = paths.models_dir() / "models.ok"
            if models_ok.is_file():
                zf.writestr("models.ok", clean(models_ok.read_text(encoding="utf-8", errors="replace")))
            zf.writestr("settings.json", clean(json.dumps(config, ensure_ascii=False, indent=1)))
            if last_dest:
                wwm = Path(last_dest) / WWM_DIR
                if (wwm / LOG_NAME).is_file():
                    zf.writestr("ultimo_analisis.jsonl", clean(_tail(wwm / LOG_NAME, LAST_LINES)))
                if (wwm / HEADER_NAME).is_file():
                    zf.writestr(HEADER_NAME, clean(_tail(wwm / HEADER_NAME, 1000)))
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    logger.info("Diagnóstico exportado: %s", target.name, extra={"event": "desktop.diagnostics.exported"})
    return target
