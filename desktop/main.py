"""Punto de entrada de la app de escritorio (HU-DS-00).

Orden estricto (las librerías pesadas leen sus variables de entorno al importarse):
    1. freeze_support (PyInstaller)          4. logging JSON
    2. stdout/stderr en modo ventana         5. argumentos (--selftest, --version)
    3. rutas de datos + variables de entorno 6. recién entonces wwm_pipeline y la ventana

Uso:
    python -m desktop.main              abre la app
    python -m desktop.main --version    imprime la versión
    python -m desktop.main --selftest   verifica rutas, logs e imports (sin cargar los modelos); código 0 si todo bien
    python -m desktop.main --check-requirements   imprime el informe de requisitos (HU-DS-20) en JSON; código 1 si
                                                   el equipo no es compatible
    python -m desktop.main --smoke DIR  carga los modelos locales y clasifica los archivos de DIR sin abrir la
                                        ventana (HU-DS-11); imprime un JSON; código 0 si todo bien
"""

import atexit
import multiprocessing
import os
import sys


class _NullStream:
    """En el ejecutable sin consola, stdout/stderr son None y algunas librerías fallan al escribir."""

    def write(self, data):
        return len(data) if data else 0

    def flush(self):
        pass

    def isatty(self):
        return False

    def fileno(self):
        return -1


def _fix_streams() -> None:
    if sys.stdout is None:
        sys.stdout = _NullStream()  # type: ignore[assignment]
    if sys.stderr is None:
        sys.stderr = _NullStream()  # type: ignore[assignment]


def _close_splash() -> None:
    """El splash de PyInstaller solo existe en el ejecutable; la ventana lo cierra, el selftest también."""
    try:
        import pyi_splash  # type: ignore[import-not-found]

        if pyi_splash.is_alive():
            pyi_splash.close()
    except Exception:
        pass


def selftest() -> int:
    """Comprueba que el entorno (o el ejecutable) tenga todo lo necesario, sin cargar los modelos."""
    import importlib

    from desktop import __version__, paths
    from desktop.logging_setup import log_event

    report = {"version": __version__, "data_dir": str(paths.data_dir())}
    failures = []
    for module in (
        "torch",
        "torchvision",
        "cv2",
        "PIL",
        "numpy",
        "speciesnet.classifier",
        "wwm_pipeline.pipeline",
        "desktop.job.folder_job",
        "tkinter",
    ):
        try:
            mod = importlib.import_module(module)
            report[module] = getattr(mod, "__version__", "ok")
        except Exception as exc:  # pragma: no cover - depende del entorno
            failures.append(f"{module}: {exc}")
    try:
        import torch

        report["torch_hub_dir"] = torch.hub.get_dir()
    except Exception:  # pragma: no cover
        pass
    log_event("desktop.selftest.completed", "selftest", failures=failures, report=report)
    for key, value in report.items():
        print(f"{key}: {value}")
    for failure in failures:
        print(f"FALTA {failure}")
    return 1 if failures else 0


def check_requirements(needs_model_download: bool = False):
    """HU-DS-20 · E-02 paso 1."""
    from desktop import requirements_check as rc
    from desktop.logging_setup import log_event

    report = rc.check(rc.probe(), needs_model_download=needs_model_download)
    log_event("desktop.requirements", "requisitos", report=report.to_dict())
    return report


def requirements_gate(needs_model_download: bool) -> bool:
    """BLOQUEADA si no cumple el mínimo (no se cargan los modelos); aviso una vez por versión si está justo."""
    from desktop import __version__, settings
    from desktop.ui import requirements_view

    report = check_requirements(needs_model_download)
    if report.blocked:
        requirements_view.show_blocked(report)
        return False
    if requirements_view.show_warning_once(report, settings.get("requirements_warned_version"), __version__):
        settings.set_value("requirements_warned_version", __version__)
    return True


def resolve_models():
    """HU-DS-13 (F4-D5): elige la carpeta de modelos y la deja fijada en ``paths``. Devuelve (carpeta, manifiesto,
    pendientes): la de la instalación si tiene ``models.ok`` y está bien; si no, la de AppData."""
    from desktop import model_store as ms
    from desktop import paths
    from desktop.logging_setup import log_event

    if paths.migrate_legacy_model():
        log_event("desktop.models.migrated", "modelo copiado desde la instalación anterior")
    manifest = ms.load_manifest()
    user_dir = paths.data_dir() / "models"
    root = ms.resolve_models_dir(user_dir=user_dir)
    pending = ms.quick_check(root, manifest)
    if pending and root != user_dir:  # la de la instalación está dañada (y es de solo lectura): AppData
        root = user_dir
        pending = ms.quick_check(root, manifest)
    paths.set_models_dir(root)
    log_event("desktop.models.resolved", str(root), pending=[a.id for a in pending])
    return root, manifest, pending


def ensure_models() -> bool:
    """E-02: requisitos y, si falta algo o no coincide, la pantalla DESCARGANDO; ``False`` si la app no debe seguir
    (equipo no compatible, o la persona canceló o salió)."""
    root, manifest, pending = resolve_models()
    if not requirements_gate(needs_model_download=bool(pending)):
        return False
    if not pending:
        return True
    from desktop.ui.first_run import run_first_run

    return run_first_run(root, manifest)


def smoke(folder: str) -> int:
    """HU-DS-11: los modelos de la carpeta local y el pipeline, sin ventana. Lo usan el CI y la prueba en PC limpia."""
    import json
    import time
    from pathlib import Path

    from desktop import paths
    from desktop.job.folder_job import configure_threads, list_media
    from desktop.logging_setup import log_event
    from wwm_pipeline.config import PipelineConfig
    from wwm_pipeline.models import ModelRegistry
    from wwm_pipeline.pipeline import classify_file

    root, _, pending = resolve_models()
    report: dict = {"models_dir": str(root), "pending": [a.id for a in pending], "files": {}}
    t0 = time.monotonic()
    try:
        configure_threads()
        models = ModelRegistry(paths.megadetector_path(), paths.speciesnet_dir()).load()
        report["load_s"] = round(time.monotonic() - t0, 1)
        for path in list_media(Path(folder)):
            result = classify_file(path, path.name, PipelineConfig.desktop(), models)
            tax = result.taxonomy.scientific_name if result.taxonomy else None
            report["files"][path.name] = {"category": result.decision.category, "taxon": tax}
        report["ok"] = True
    except Exception as exc:  # el smoke informa, no se cae sin decir nada
        report.update(ok=False, error=f"{type(exc).__name__}: {exc}")
    report["total_s"] = round(time.monotonic() - t0, 1)
    log_event("desktop.smoke.completed", "smoke", report=report)
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 1


def run(argv=None) -> int:
    multiprocessing.freeze_support()
    _fix_streams()
    args = list(sys.argv[1:] if argv is None else argv)

    from desktop import __version__

    if "--version" in args:
        print(__version__)
        return 0

    from desktop import paths

    paths.ensure_dirs()
    paths.configure_env()
    # HU-DS-04: si alguna librería escribe con rutas relativas, que caiga en AppData y no junto al .exe.
    os.chdir(paths.data_dir())
    paths.clear_tmp()  # restos de una sesión que terminó mal
    atexit.register(paths.clear_tmp)

    from desktop import logging_setup

    logging_setup.configure()
    logging_setup.log_event("desktop.started", f"WWM desktop {__version__}", argv=args)

    if "--selftest" in args:
        _close_splash()
        return selftest()
    if "--check-requirements" in args:
        import json

        report = check_requirements()
        print(json.dumps(report.to_dict(), indent=1))  # ASCII: funciona en cualquier consola
        return 1 if report.blocked else 0
    if "--smoke" in args:
        _close_splash()
        i = args.index("--smoke")
        if i + 1 >= len(args):
            print("uso: --smoke <carpeta>")
            return 2
        return smoke(args[i + 1])

    # Evita que un subproceso que heredó el entorno vuelva a abrir la ventana (comportamiento del prototipo).
    if os.environ.get("WWM_GUI_LOCKED") == "1":
        return 0
    os.environ["WWM_GUI_LOCKED"] = "1"

    if not ensure_models():  # HU-DS-13: Cancelar o Salir en la pantalla de descarga
        return 0

    from desktop.ui.main_window import MainWindow, set_dpi_awareness

    set_dpi_awareness()  # HU-DS-22: nítida al 125 %
    try:
        app = MainWindow()
        app.mainloop()
    finally:
        paths.clear_tmp()
    return 0


if __name__ == "__main__":
    sys.exit(run())
