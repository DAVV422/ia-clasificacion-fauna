"""``%LOCALAPPDATA%\WWM\settings.json``: la configuración de la persona (F5-D8, HU-DS-04).

Guarda:

- ``requirements_warned_version`` (HU-DS-20: el aviso de requisitos, una vez por versión);
- ``last_source`` y ``last_destination``: el último análisis (HU-DS-19 los usa para "Ver errores" y para anonimizar
  el diagnóstico);
- ``common_name_lang`` (``en`` | ``es``) y ``move_warning_shown`` (HU-DS-22).

Se escribe atómico; un archivo corrupto se ignora (con un aviso en el log) y se empieza vacío.
"""

import json
import logging
import os
from typing import Any, Dict

from desktop import paths

logger = logging.getLogger("desktop")


def load() -> Dict[str, Any]:
    path = paths.settings_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        logger.warning("settings.json ilegible; se usa la configuración por defecto")
        return {}


def save(data: Dict[str, Any]) -> None:
    path = paths.settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def get(key: str, default: Any = None) -> Any:
    return load().get(key, default)


def set_value(key: str, value: Any) -> None:
    update(**{key: value})


def update(**values: Any) -> None:
    data = load()
    data.update(values)
    save(data)


def remember_analysis(source, destination) -> None:
    """Al iniciar un análisis (F5-D8)."""
    update(last_source=str(source), last_destination=str(destination))
