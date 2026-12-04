"""Textos de la ventana para cada evento del análisis (E-06, E-09). Sin ``tkinter``: se prueban solos."""

import os
from pathlib import Path
from typing import List, Optional, Tuple

from desktop.messages import message_for
from wwm_pipeline.evidence import mmss

Line = Tuple[str, str]  # (texto, etiqueta de color: ok | warn | error | dim | head)


def format_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min {secs:02d} s"


def _verb(action) -> str:
    kind = getattr(getattr(action, "type", None), "value", None)
    return {"copy": "COPIADO", "move": "MOVIDO"}.get(kind or "", "")


def _placed(event, photo: bool = False) -> str:
    """``COPIADO a personas (+ fotograma)``, o ``queda en el origen`` si el archivo no tiene carpeta."""
    dest = getattr(event.action, "destination_folder", None)
    if not dest:
        return "queda en el origen"
    return f"{_verb(event.action)} a {dest}" + (" (+ fotograma)" if photo else "")


def file_done_lines(event, total: int, ref: Optional[str] = None) -> List[Line]:
    """Las líneas del log de pantalla para un ``FileDone`` (tabla de E-06). ``ref``: el ``run_id`` (HU-DS-19)."""
    lines: List[Line] = [
        (f"🔍 [{event.file_index}/{total}]  {event.file_name}  ({event.elapsed_ms / 1000:.0f} s)", "dim")
    ]
    if event.status == "cancelled":
        if event.error_code:  # DISK_SPACE_LOW (F3-D7): no se escribió nada de este archivo
            lines.append((f"   ⏹  {message_for(event.error_code, ref=ref)}", "error"))
        else:
            lines.append(("   ⏹  Detenido a mitad del archivo · queda en el origen", "warn"))
        return lines
    if event.status == "error":
        message = message_for(event.error_code or "INTERNAL_ERROR", ref=ref)
        if getattr(event.action, "destination_folder", None):  # error de análisis, apartado en con_error
            message += f" · {_placed(event)}"
        elif "origen" not in message and "no se movió" not in message:
            message += " · queda en el origen"
        lines.append((f"   ⚠  {message}", "error"))
        return lines
    result = event.result
    category = result.decision.category
    photo = result.evidence is not None and bool(getattr(event.action, "destination_folder", None))
    if category == "animal":
        tax = result.taxonomy
        if tax is None or getattr(event.action, "destination_folder", None) is None:
            lines.append(("   🐾  Animal sin especie identificada · queda en el origen", "warn"))
            return lines
        name = f"{tax.scientific_name} ({tax.common_name})" if tax.common_name else tax.scientific_name
        level = {
            "genus": " (solo género)",
            "family": " (solo familia)",
            "order": " (solo orden)",
            "class": " (solo clase)",
        }.get(tax.rank.value, "")
        when = ""
        if result.media_type == "video" and result.evidence is not None:
            when = f" · {mmss(result.evidence.timestamp_seconds)}"
        review = "  ⚠️ revisar" if result.low_evidence else ""
        conf = f"{round(result.decision.confidence * 100)} %"
        lines.append((f"   🐾  {name}{level} {conf}{when} · {_placed(event, photo)}{review}", "ok"))
    elif category == "person":
        lines.append((f"   🧍  Persona · {_placed(event, photo)}", "dim"))
    elif category == "vehicle":
        lines.append((f"   🚙  Vehículo · {_placed(event, photo)}", "dim"))
    else:
        lines.append((f"   ⬜  Vacío o desconocido · {_placed(event)}", "dim"))
    if getattr(event, "warning_code", None):  # SOURCE_NOT_DELETED: puede pasar con cualquier categoría
        lines.append((f"   ⚠  {message_for(event.warning_code)}", "warn"))
    return lines


CLOSE_PROMPT = (
    "Análisis en curso",
    "Hay un análisis en curso. ¿Detener y salir?\n\n"
    "Lo analizado queda guardado y podrás continuar después con el mismo destino.",
)
RESUME_HINT = "Para seguir, vuelve a pulsar Iniciar con el mismo destino."


def stopping_text(stage, file_name) -> str:
    """HU-DS-31 (F3-D5): clasificando, se cancela; guardando, termina."""
    if stage == "save" and file_name:
        return f"⏹  Deteniendo… terminando de guardar {file_name}"
    return "⏹  Deteniendo… se cancela el análisis del archivo actual (queda en el origen y se repite al continuar)"


def stopped_title(summary) -> str:
    """E-09: "Detenido: N de M"."""
    return f"Detenido: {summary.processed} de {summary.total}"


def summary_lines(summary) -> List[Line]:
    """El resumen final del log (E-09: contadores, sin estadísticas por especie)."""
    title = f"⏹  {stopped_title(summary).upper()}" if summary.stopped else "✅  ANÁLISIS COMPLETADO"
    hint = [(f"  {RESUME_HINT}", "warn")] if summary.stopped and summary.processed < summary.total else []
    return [
        (f"\n{'─' * 54}", "head"),
        (f"  {title}", "head"),
        *hint,
        (f"  Total en la carpeta     : {summary.total}", "head"),
        (f"  Analizados              : {summary.processed}", "head"),
        (f"  Clasificados (copiados o movidos) : {summary.relocated}  🐾", "ok"),
        (f"  Con error               : {summary.errors}", "error" if summary.errors else "dim"),
        (f"  Quedaron en el origen   : {summary.left_in_place}", "dim"),
        *_not_deleted_lines(summary),
        (f"  Tiempo                  : {format_duration(summary.elapsed_ms / 1000)}", "dim"),
        (f"{'─' * 54}\n", "head"),
    ]


def _not_deleted_lines(summary) -> List[Line]:
    n = getattr(summary, "not_deleted", 0)
    if not n:
        return []
    if n == 1:
        return [("  ⚠  1 no se pudo borrar del origen (en uso): quedó como copia", "warn")]
    return [(f"  ⚠  {n} no se pudieron borrar del origen (en uso): quedaron como copia", "warn")]


def summary_dialog_text(summary, output_dir: str) -> str:
    return (
        (f"{stopped_title(summary)}. {RESUME_HINT}\n\n" if summary.stopped else "Proceso terminado.\n\n")
        + f"  Clasificados            : {summary.relocated}\n"
        f"  Con error               : {summary.errors}\n"
        f"  Quedaron en el origen   : {summary.left_in_place}\n"
        + (
            f"  No se pudieron borrar del origen: {summary.not_deleted} (quedaron como copia)\n"
            if getattr(summary, "not_deleted", 0)
            else ""
        )
        + f"\nResultados guardados en:\n{output_dir}"
    )


def job_error_text(event, ref: Optional[str] = None) -> str:
    """Un código sin mensaje propio cae en INTERNAL_ERROR, con el ``run_id`` como código de referencia (HU-DS-19)."""
    return message_for(event.code, ref=ref) if event.code else (event.message or "")


def error_list(lines) -> List[Tuple[str, str]]:
    """Ver errores (HU-DS-19): ``(archivo, mensaje)`` de cada archivo cuya última línea del registro es un error.

    ``lines``: las ``Entry`` (o ``PackageLine``) del registro, en orden; si un archivo se reintentó y terminó bien, no
    aparece."""
    last = {}
    for item in lines:
        line = getattr(item, "line", item)
        last[(line.file_name.lower(), line.file_sha256)] = (line, getattr(item, "local", None) or {})
    out = []
    for line, local in last.values():
        if line.status.value == "error":
            message = message_for(line.error_code or "INTERNAL_ERROR", ref=local.get("run_id"))
            folder = line.desktop_action.destination_folder
            if folder:
                message += f" Está en la carpeta {folder}."
            elif "origen" not in message and "no se movió" not in message:
                message += " Queda en la carpeta de origen."
            out.append((line.file_name, message))
    return out


def error_list_text(errors: List[Tuple[str, str]]) -> str:
    """Para "Copiar lista"."""
    if not errors:
        return "No hubo errores en el último análisis."
    return "\n".join(f"{name}: {message}" for name, message in errors)


def _same_folder(a: Optional[str], b: str) -> bool:
    if not a:
        return True
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except OSError:
        return os.path.normcase(a) == os.path.normcase(b)


def resume_prompt(info, source: str, remaining: int) -> Tuple[str, str]:
    """El diálogo de E-08 (HU-DS-14) para ``messagebox.askyesnocancel``: Sí = Continuar, No = Empezar de nuevo."""
    when = f", {info.last_at:%d/%m/%Y %H:%M}" if info.last_at else ""
    noun = "archivo analizado" if info.done == 1 else "archivos analizados"
    lines = [f"Esta carpeta de destino ya tiene resultados de un análisis anterior ({info.done} {noun}{when})."]
    if not _same_folder(info.source, source):  # F3-D6: se avisa y se deja continuar
        lines.append(f"Este registro es de la carpeta {info.source}.")
    if info.errors:
        lines.append(
            "1 con error se volverá a intentar."
            if info.errors == 1
            else f"{info.errors} con error se volverán a intentar."
        )
    pending = "el 1 que falta" if remaining == 1 else f"los {remaining} que faltan"
    lines += [
        "",
        "¿Qué quieres hacer?",
        f"   Sí  →  Continuar (analizar solo {pending})",
        "   No  →  Empezar de nuevo (analizar todo; el registro anterior se guarda como respaldo)",
        "   Cancelar  →  no hacer nada",
    ]
    return "Análisis anterior encontrado", "\n".join(lines)


# ---------------------------------------------------------------------------
# HU-DS-22
# ---------------------------------------------------------------------------
WINDOW_TITLE = "WWM Clasificador de cámaras trampa — v{version}"
MOVE_WARNING = (
    "Mover archivos",
    "Los archivos se moverán a la carpeta de destino: cada uno a la carpeta de su especie, o a vacio-desconocido, "
    "personas, vehiculos o con_error. Solo quedan en el origen los que no se puedan leer ni copiar.\n\n"
    "Cada archivo se verifica (tamaño y sha256) antes de borrar el original.",
)
SPANISH_COUNT = 135

# Créditos y contacto (pie de la ventana, Acerca de y menú Ayuda)
SUPPORT_LABEL = "Con el apoyo de"
SUPPORT_TEXT = "Con el apoyo de WWF y FUNDESOC"
CREDITS = "Desarrollado por CETERIS404 con el apoyo de WWF Bolivia y FUNDESOC (InnovaHack 2026)."
CONTACT_EMAIL = "diegoalberto42216@gmail.com"
LINKEDIN_URL = "https://www.linkedin.com/in/davv42216/"
REPO_URL = "https://github.com/DAVV422/ia-clasificacion-fauna"


def contact_mailto(version: str) -> str:
    """El enlace ``mailto:`` con el asunto ya escrito (la versión ayuda a soporte)."""
    from urllib.parse import quote

    return f"mailto:{CONTACT_EMAIL}?subject={quote(f'WWM Clasificador v{version}')}"


LANG_WARNING = (
    "Nombres comunes en español",
    f"Los nombres en español cubren {SPANISH_COUNT} especies de Bolivia; las demás siguen en inglés.\n\n"
    "Si cambias el idioma entre dos análisis, una misma especie puede quedar en dos carpetas distintas "
    "(p. ej. tapirus_terrestris_lowland_tapir y tapirus_terrestris_anta).",
)


def timed(line: str, when) -> str:
    """La línea del registro de la ventana con la hora: ``04:31  NOMBRE → …``."""
    return f"{when:%H:%M}  {line.strip()}"
