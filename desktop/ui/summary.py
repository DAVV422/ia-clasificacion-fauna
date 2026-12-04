"""El resumen final (HU-DS-22, E-09): los números de **esta corrida** (F5-D5), sin estadísticas por especie
(TDR §3.4). Sin ``tkinter``.
"""

from dataclasses import dataclass, field
from typing import List, Set, Tuple

from desktop.job.events import FileDone
from desktop.messages import message_for
from desktop.ui.texts import RESUME_HINT, format_duration, stopped_title


@dataclass
class RunSummary:
    total: int = 0  # los que había que analizar en esta corrida
    analyzed: int = 0
    by_species: int = 0
    species_folders: Set[str] = field(default_factory=set)
    genus_or_family: int = 0
    order_or_class: int = 0
    blank: int = 0  # vacio-desconocido
    person: int = 0
    vehicle: int = 0
    errors: List[Tuple[str, str]] = field(default_factory=list)
    left_in_place: int = 0  # sin carpeta: errores que no se pudieron apartar (archivo bloqueado, falló la copia)
    not_deleted: int = 0
    stopped: bool = False
    elapsed_ms: int = 0

    @property
    def title(self) -> str:
        if self.stopped:
            return stopped_title(self)
        return "Análisis terminado"

    @property
    def processed(self) -> int:  # para stopped_title
        return self.analyzed

    def rows(self) -> List[Tuple[str, str]]:
        """Las filas del diálogo, en orden (CA-5)."""
        folders = len(self.species_folders)
        species = str(self.by_species)
        if self.by_species:
            species += f"  (en {folders} {'carpeta' if folders == 1 else 'carpetas'})"
        rows = [
            ("Analizados", str(self.analyzed)),
            ("Clasificados por especie", species),
            ("Solo hasta género o familia", str(self.genus_or_family)),
            ("Solo hasta orden o clase", str(self.order_or_class)),
            ("Vacíos o desconocidos", str(self.blank)),
            ("Personas", str(self.person)),
            ("Vehículos", str(self.vehicle)),
            ("Con error", str(len(self.errors))),  # la ventana cuelga "Ver errores" de esta fila
        ]
        if self.left_in_place:
            rows.append(("Quedaron en el origen", str(self.left_in_place)))
        if self.not_deleted:
            rows.append(("No se pudieron borrar del origen", f"{self.not_deleted} (quedaron como copia)"))
        rows.append(("Tiempo total", format_duration(self.elapsed_ms / 1000)))
        return rows

    @property
    def hint(self) -> str:
        return RESUME_HINT if self.stopped and self.analyzed < self.total else ""


def build_summary(done_events: List[FileDone], job_summary=None, ref=None) -> RunSummary:
    """Desde los ``FileDone`` de esta corrida (no del registro entero: con Continuar no suma las anteriores)."""
    s = RunSummary()
    for event in done_events:
        if event.status == "cancelled":
            continue
        s.analyzed += 1
        if event.warning_code == "SOURCE_NOT_DELETED":
            s.not_deleted += 1
        folder = getattr(event.action, "destination_folder", None)
        if not folder:
            s.left_in_place += 1
        if event.status == "error":
            s.errors.append((event.file_name, message_for(event.error_code or "INTERNAL_ERROR", ref=ref)))
            continue
        taxonomy = getattr(event.result, "taxonomy", None) if event.result is not None else None
        rank = getattr(getattr(taxonomy, "rank", None), "value", getattr(taxonomy, "rank", None))
        decision = getattr(event.result, "decision", None)
        category = getattr(getattr(decision, "category", None), "value", getattr(decision, "category", None))
        if rank == "species":
            s.by_species += 1
            if folder:
                s.species_folders.add(folder)
        elif rank in ("genus", "family"):
            s.genus_or_family += 1
        elif rank in ("order", "class"):
            s.order_or_class += 1
        elif category == "person":
            s.person += 1
        elif category == "vehicle":
            s.vehicle += 1
        else:
            s.blank += 1
    if job_summary is not None:
        s.total = job_summary.total
        s.stopped = job_summary.stopped
        s.elapsed_ms = job_summary.elapsed_ms
    return s
