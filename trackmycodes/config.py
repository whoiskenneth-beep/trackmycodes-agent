from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any

from .db import DEFAULT_DB_PATH
from .paths import CONFIG_PATH, LOG_DIR, ensure_app_dirs


HOSTED_SITE_URL = os.environ.get("TRACKMYCODES_SITE_URL", "https://trackmy.codes").rstrip("/")


def _billing_settings() -> dict[str, str]:
    return {
        "site_url": HOSTED_SITE_URL,
        "checkout_url": f"{HOSTED_SITE_URL}/pricing",
        "download_url": f"{HOSTED_SITE_URL}/download",
        "docs_url": f"{HOSTED_SITE_URL}/docs",
        "portal_url": f"{HOSTED_SITE_URL}/billing",
    }


DEFAULT_SETTINGS: dict[str, Any] = {
    "api_url": "http://127.0.0.1:8765/events",
    "dashboard_url": "http://127.0.0.1:8765",
    "db_path": str(DEFAULT_DB_PATH),
    "log_dir": str(LOG_DIR),
    "auto_start": False,
    "tracking": {
        "process_watcher": True,
        "input_watcher": True,
        "waiting_watcher": False,
        "vscode_events": True,
        "cli_wrapper": True,
    },
    "tracked_agents": {
        "codex": True,
        "claude": True,
        "cursor": True,
        "terminal_agents": True,
        "antigravity": True,
    },
    "thresholds": {
        "process_interval_seconds": 5.0,
        "input_interval_seconds": 2.0,
        "waiting_interval_seconds": 5.0,
        "process_cpu_threshold": 5.0,
        "codex_ui_cpu_threshold": 30.0,
        "gui_cpu_threshold": 30.0,
        "input_idle_threshold_seconds": 4.0,
        "waiting_idle_threshold_seconds": 8.0,
    },
    "updates": {
        "channel": "stable",
        "manifest_url": "",
        "check_automatically": True,
        "check_interval_hours": 24,
        "last_checked_at": None,
        "update_available": False,
        "latest_version": None,
        "latest_download_url": None,
        "latest_checksum_sha256": None,
        "latest_app_url": None,
        "latest_app_checksum_sha256": None,
        "latest_release_notes": None,
    },
    "billing": _billing_settings(),
    "privacy": {
        "diagnostics": False,
        "analytics": False,
    },
    "share": {
        "x_username": "",
    },
    "paused": False,
}


def settings_path(path: str | Path | None = None) -> Path:
    return Path(path).expanduser() if path else CONFIG_PATH


def load_settings(path: str | Path | None = None) -> dict[str, Any]:
    selected = settings_path(path)
    settings = deepcopy(DEFAULT_SETTINGS)
    try:
        with selected.open("r", encoding="utf-8") as handle:
            loaded = json.load(handle)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        settings["billing"] = _billing_settings()
        return settings
    if isinstance(loaded, dict):
        _deep_update(settings, loaded)
    settings["billing"] = _billing_settings()
    return settings


def save_settings(settings: dict[str, Any], path: str | Path | None = None) -> dict[str, Any]:
    selected = settings_path(path)
    if path is None:
        ensure_app_dirs()
    merged = deepcopy(DEFAULT_SETTINGS)
    _deep_update(merged, settings)
    selected.parent.mkdir(parents=True, exist_ok=True)
    with selected.open("w", encoding="utf-8") as handle:
        json.dump(merged, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return merged


def update_settings(patch: dict[str, Any], path: str | Path | None = None) -> dict[str, Any]:
    settings = load_settings(path)
    _deep_update(settings, patch)
    return save_settings(settings, path)


def source_is_enabled(source: str, settings: dict[str, Any] | None = None) -> bool:
    settings = settings or load_settings()
    if settings.get("paused"):
        return False
    tracking = settings.get("tracking") or {}
    key_by_source = {
        "process": "process_watcher",
        "input": "input_watcher",
        "waiting": "waiting_watcher",
        "vscode": "vscode_events",
        "cli": "cli_wrapper",
    }
    key = key_by_source.get(source)
    return bool(tracking.get(key, True)) if key else True


def agent_is_enabled(agent: str, settings: dict[str, Any] | None = None) -> bool:
    settings = settings or load_settings()
    tracked_agents = settings.get("tracked_agents") or {}
    key = str(agent or "").strip().lower()
    return bool(tracked_agents.get(key, True))


def _deep_update(target: dict[str, Any], patch: dict[str, Any]) -> None:
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_update(target[key], value)
        else:
            target[key] = value
