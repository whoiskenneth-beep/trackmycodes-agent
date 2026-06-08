from __future__ import annotations

import os
from pathlib import Path


APP_DIR = Path(os.environ.get("TRACKMYCODES_HOME", "~/.trackmycodes")).expanduser()
CONFIG_PATH = APP_DIR / "config.json"
LICENSE_PATH = APP_DIR / "license.json"
LOG_DIR = APP_DIR / "logs"
RUNTIME_DIR = APP_DIR / "runtime"
LAUNCH_AGENTS_DIR = Path.home() / "Library" / "LaunchAgents"


def ensure_app_dirs() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
