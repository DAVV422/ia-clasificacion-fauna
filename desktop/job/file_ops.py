"""Operaciones de archivos del escritorio.

- HU-DS-03: ``safe_folder_name`` (nombre de la carpeta por taxón, válido en Windows) y las carpetas fijas de
  vacío/desconocido, personas, vehículos y errores.
- HU-DS-10: ``unique_pair``, ``evidence_name`` y ``write_atomic`` (el fotograma junto al archivo).
- HU-DS-30: la copia y el movimiento verificados están en ``transfer.py`` (con el diario y ``reconcile``).
"""

import os
import re
import time
import unicodedata
from pathlib import Path
from typing import Optional, Tuple

from wwm_pipeline.enums import Rank

MAX_FOLDER_CHARS = 80
WINDOWS_RESERVED = frozenset(
    {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
)
# Carpetas fijas para lo que no es fauna identificada. Ninguna puede chocar con una de taxón: esas siempre llevan
# "_" y un sufijo (``_sp``, ``_fam``, ``_ord``, ``_clase``) o el par género_especie.
BLANK_FOLDER = "vacio-desconocido"  # vacío, y también el animal que el clasificador no supo nombrar
PERSON_FOLDER = "personas"
VEHICLE_FOLDER = "vehiculos"
ERROR_FOLDER = "con_error"
CATEGORY_FOLDERS = {"blank": BLANK_FOLDER, "person": PERSON_FOLDER, "vehicle": VEHICLE_FOLDER}
_NOT_ALLOWED = re.compile(r"[^a-z0-9_]+")
_REPEATED = re.compile(r"_+")


def clean_part(text: Optional[str]) -> str:
    """Minúsculas, sin tildes, solo ``[a-z0-9_]``, sin ``_`` repetidos ni en los extremos."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = _NOT_ALLOWED.sub("_", text)
    return _REPEATED.sub("_", text).strip("_")


def _windows_safe(name: str) -> str:
    name = name[:MAX_FOLDER_CHARS].rstrip("_. ")
    if name in WINDOWS_RESERVED:
        name += "_"
    return name


def safe_folder_name(taxonomy) -> str:
    """Nombre de la carpeta de un resultado ``animal`` (HU-DS-03, F2-D4).

    - ``species`` → ``panthera_onca_jaguar`` (el nombre común es el de ``taxonomy.common_name``, que ya viene
      en el idioma configurado: F2-D7);
    - ``genus`` → ``panthera_sp``;
    - ``family`` → ``felidae_fam``;
    - ``order`` → ``carnivora_ord``;
    - ``class`` → ``aves_clase``.
    """
    rank = Rank(taxonomy.rank)
    if rank is Rank.SPECIES:
        parts = [taxonomy.genus, taxonomy.species, taxonomy.common_name]
    elif rank is Rank.GENUS:
        parts = [taxonomy.genus, "sp"]
    elif rank is Rank.FAMILY:
        parts = [taxonomy.family, "fam"]
    elif rank is Rank.ORDER:
        parts = [taxonomy.order, "ord"]
    else:
        parts = [taxonomy.class_, "clase"]
    name = _windows_safe("_".join(p for p in (clean_part(x) for x in parts) if p))
    if not name:
        raise ValueError(f"no se pudo armar un nombre de carpeta para {taxonomy.scientific_name!r}")
    return name


# ---------------------------------------------------------------------------
# HU-DS-10 · El archivo y su fotograma, con nombres que nunca se pisan
# ---------------------------------------------------------------------------
EVIDENCE_SUFFIX = "_fotograma.jpg"
REPLACE_RETRIES = 3
REPLACE_WAIT_S = 0.2


def evidence_name(file_name: str) -> str:
    """``CAM01.mp4`` → ``CAM01_fotograma.jpg``."""
    return f"{Path(file_name).stem}{EVIDENCE_SUFFIX}"


def unique_pair(folder: Path, file_name: str) -> Tuple[Path, Path]:
    """El primer par libre: ``NOMBRE.ext`` + ``NOMBRE_fotograma.jpg``, luego ``NOMBRE (2).ext`` + … (CB-91).

    Los dos nombres tienen que estar libres a la vez: nunca se sobrescribe ni se mezcla el fotograma de otro archivo.
    """
    folder = Path(folder)
    stem, suffix = Path(file_name).stem, Path(file_name).suffix
    n = 1
    while True:
        base = stem if n == 1 else f"{stem} ({n})"
        target, evidence = folder / f"{base}{suffix}", folder / f"{base}{EVIDENCE_SUFFIX}"
        if not target.exists() and not evidence.exists():
            return target, evidence
        n += 1


def write_atomic(path: Path, data: bytes) -> None:
    """Escribe a ``<path>.part`` y lo renombra; reintenta el renombre si un antivirus lo bloquea un instante."""
    part = path.with_name(path.name + ".part")
    try:
        with open(part, "wb") as fh:  # HU-DS-30: con fsync, para que un corte de luz no deje un JPEG vacío
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(REPLACE_RETRIES):
            try:
                os.replace(part, path)
                return
            except PermissionError:
                if attempt == REPLACE_RETRIES - 1:
                    raise
                time.sleep(REPLACE_WAIT_S)
    finally:
        if part.exists():
            part.unlink(missing_ok=True)
