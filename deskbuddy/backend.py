"""Load the optional native engine, keeping source-only installs usable."""
import logging
import os
from importlib import import_module

native = None
if os.environ.get("DESKBUDDY_PYTHON_ONLY") != "1":
    try:
        engine = import_module("deskbuddy._native")
        if getattr(engine, "API_VERSION", None) not in (3, 4, 5, 6, 7, 8, 9, 10):
            raise ImportError("Rebuild with tools/build-native.ps1")
        native = engine
    except ModuleNotFoundError as exc:
        if exc.name != "deskbuddy._native":
            raise
    except ImportError as exc:
        logging.getLogger(__name__).warning("DeskBuddy native extension unavailable: %s", exc)
