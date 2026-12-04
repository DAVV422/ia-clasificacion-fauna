"""A qué carpeta del destino va cada archivo (HU-DS-02, E-06, TDR §3.4).

Todo archivo clasificado va a una carpeta: la de su taxón si es fauna (de especie a clase), o la de su categoría
(``vacio-desconocido``, ``personas``, ``vehiculos``). Los errores de análisis van a ``con_error`` desde
``FolderJob``; solo quedan en el origen los archivos que no se pudieron leer ni copiar.
"""

import os
from pathlib import Path
from typing import Optional

from .file_ops import BLANK_FOLDER, CATEGORY_FOLDERS, safe_folder_name


def target_folder(result) -> Optional[str]:
    """La carpeta de un resultado clasificado; ``None`` solo si no hay resultado.

    - animal → la carpeta de su taxón (``safe_folder_name``: especie, género, familia, orden o clase);
    - persona → ``personas``; vehículo → ``vehiculos``;
    - vacío → ``vacio-desconocido``: incluye el animal que MegaDetector vio y el clasificador no supo nombrar
      (la IA lo informa como ``blank``).
    """
    if result is None:
        return None
    category = result.decision.category
    category = getattr(category, "value", category)
    if category == "animal":
        if result.taxonomy is None:  # no debería pasar: el pipeline siempre trae taxonomía con animal
            return BLANK_FOLDER
        return safe_folder_name(result.taxonomy)
    return CATEGORY_FOLDERS.get(category, BLANK_FOLDER)


def is_same_or_inside(dest, source) -> bool:
    """``True`` si ``dest`` es ``source`` o está dentro de él (CB-90), sin distinguir mayúsculas."""
    d = os.path.normcase(str(Path(dest).resolve()))
    s = os.path.normcase(str(Path(source).resolve()))
    try:
        return os.path.commonpath([d, s]) == s
    except ValueError:  # unidades distintas en Windows
        return False
