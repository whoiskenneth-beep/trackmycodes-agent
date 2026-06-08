from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import load_settings, save_settings
from .paths import LAUNCH_AGENTS_DIR, LOG_DIR, RUNTIME_DIR, ensure_app_dirs


RUNTIME_LAUNCH_AGENTS_DIR = RUNTIME_DIR / "LaunchAgents"


SERVICES = {
    "agent": {
        "label": "com.trackmycodes.agent",
        "args": ["run-services"],
        "log": "agent",
    },
}

LEGACY_SERVICES = {
    "server": "com.trackmycodes.server",
    "process-watcher": "com.trackmycodes.process-watcher",
    "input-watcher": "com.trackmycodes.input-watcher",
    "waiting-watcher": "com.trackmycodes.waiting-watcher",
}


@dataclass(frozen=True)
class ServiceStatus:
    name: str
    label: str
    installed: bool
    loaded: bool
    plist_path: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "installed": self.installed,
            "loaded": self.loaded,
            "plist_path": self.plist_path,
        }


def install_services(*, binary_path: str | None = None, start: bool = True) -> dict[str, Any]:
    ensure_app_dirs()
    LAUNCH_AGENTS_DIR.mkdir(parents=True, exist_ok=True)
    settings = load_settings()
    settings["auto_start"] = True
    settings = save_settings(settings)
    binary = binary_path or resolve_agentwatch_binary()
    runtime_path = prepare_python_runtime() if Path(binary).name.startswith("python") else None
    if runtime_path:
        binary = prepare_python_helper(runtime_path)
    _remove_legacy_services()
    written = []
    for name in SERVICES:
        plist_path = service_plist_path(name)
        plist_path.write_bytes(
            plistlib.dumps(
                build_plist(
                    name,
                    binary_path=binary,
                    settings=settings,
                    pythonpath=runtime_path,
                ),
                sort_keys=False,
            )
        )
        written.append(str(plist_path))
        if start:
            _launchctl(["bootout", _gui_label(SERVICES[name]["label"])], check=False)
            _launchctl(["bootstrap", _gui_domain(), str(plist_path)], check=False)
    return {"ok": True, "installed": written, "services": service_statuses()}


def configure_auto_start_services(*, enabled: bool, binary_path: str | None = None) -> dict[str, Any]:
    if enabled:
        result = install_services(binary_path=binary_path, start=False)
        return {"ok": True, "auto_start": True, "services": result["services"]}

    for name in SERVICES:
        path = service_plist_path(name)
        if path.exists():
            path.unlink()
    _remove_legacy_service_plists()
    settings = load_settings()
    settings["auto_start"] = False
    save_settings(settings)
    return {"ok": True, "auto_start": False, "services": service_statuses()}


def uninstall_services(*, delete_data: bool = False) -> dict[str, Any]:
    for service in SERVICES.values():
        _launchctl(["bootout", _gui_label(service["label"])], check=False)
    _bootout_legacy_services()
    removed = []
    for name in SERVICES:
        path = service_plist_path(name)
        if path.exists():
            path.unlink()
            removed.append(str(path))
    removed.extend(_remove_legacy_service_plists())
    settings = load_settings()
    settings["auto_start"] = False
    save_settings(settings)
    if delete_data:
        from .paths import APP_DIR

        shutil.rmtree(APP_DIR, ignore_errors=True)
    return {"ok": True, "removed": removed, "services": service_statuses()}


def start_services(*, binary_path: str | None = None) -> dict[str, Any]:
    settings = load_settings()
    binary = binary_path or resolve_agentwatch_binary()
    runtime_path = prepare_python_runtime() if Path(binary).name.startswith("python") else None
    if runtime_path:
        binary = prepare_python_helper(runtime_path)
    _remove_legacy_services()
    for name in SERVICES:
        path = service_plist_path(name)
        if not path.exists():
            path = runtime_service_plist_path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(
                plistlib.dumps(
                    build_plist(
                        name,
                        binary_path=binary,
                        settings=settings,
                        pythonpath=runtime_path,
                    ),
                    sort_keys=False,
                )
            )
        _launchctl(["bootstrap", _gui_domain(), str(path)], check=False)
    return {"ok": True, "services": service_statuses()}


def stop_services() -> dict[str, Any]:
    for service in SERVICES.values():
        _launchctl(["bootout", _gui_label(service["label"])], check=False)
    _bootout_legacy_services()
    return {"ok": True, "services": service_statuses()}


def restart_services() -> dict[str, Any]:
    stop_services()
    return start_services()


def service_statuses() -> list[dict[str, Any]]:
    return [status.to_dict() for status in _statuses()]


def build_plist(
    name: str,
    *,
    binary_path: str,
    settings: dict[str, Any] | None = None,
    pythonpath: str | None = None,
) -> dict[str, Any]:
    settings = settings or load_settings()
    service = SERVICES[name]
    db_path = str(settings.get("db_path"))
    log_dir = Path(str(settings.get("log_dir") or LOG_DIR)).expanduser()
    log_dir.mkdir(parents=True, exist_ok=True)
    program_args = [binary_path]
    environment = {
        "HOME": str(Path.home()),
        "TRACKMYCODES_HOME": str(Path.home() / ".trackmycodes"),
    }
    working_directory = None
    if Path(binary_path).name.startswith("python"):
        runtime = pythonpath or str(Path(__file__).resolve().parent.parent)
        environment["PYTHONPATH"] = runtime
        working_directory = runtime
        program_args.extend(["-B", "-m", "trackmycodes"])
    args = [*program_args, *service["args"], "--db", db_path]
    plist = {
        "Label": service["label"],
        "ProgramArguments": args,
        "EnvironmentVariables": environment,
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(log_dir / f"{service['log']}.launchd.log"),
        "StandardErrorPath": str(log_dir / f"{service['log']}.launchd.err.log"),
    }
    if working_directory:
        plist["WorkingDirectory"] = working_directory
    return plist


def service_plist_path(name: str) -> Path:
    return LAUNCH_AGENTS_DIR / f"{SERVICES[name]['label']}.plist"


def runtime_service_plist_path(name: str) -> Path:
    return RUNTIME_LAUNCH_AGENTS_DIR / f"{SERVICES[name]['label']}.plist"


def resolve_agentwatch_binary() -> str:
    found = shutil.which("agentwatch")
    if found:
        return found
    return sys.executable


def prepare_python_runtime() -> str:
    source_package = Path(__file__).resolve().parent
    target_package = RUNTIME_DIR / "trackmycodes"
    if target_package.exists():
        shutil.rmtree(target_package)
    target_package.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        source_package,
        target_package,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    return str(RUNTIME_DIR)


def prepare_python_helper(runtime_path: str) -> str:
    helper_path = Path(runtime_path) / "TrackMyCodes Agent"
    helper_path.write_text(
        "#!/bin/sh\n"
        "set -eu\n"
        'runtime_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"\n'
        'export PYTHONPATH="$runtime_dir"\n'
        'exec /usr/bin/python3 -B -m trackmycodes "$@"\n',
        encoding="utf-8",
    )
    helper_path.chmod(0o755)
    return str(helper_path)


def _statuses() -> list[ServiceStatus]:
    loaded_labels = _loaded_labels()
    statuses = []
    for name, service in SERVICES.items():
        path = service_plist_path(name)
        label = service["label"]
        statuses.append(
            ServiceStatus(
                name=name,
                label=label,
                installed=path.exists(),
                loaded=label in loaded_labels,
                plist_path=str(path),
            )
        )
    return statuses


def _loaded_labels() -> set[str]:
    result = _launchctl(["print", _gui_domain()], check=False, capture=True)
    if result.returncode != 0:
        return set()
    output = result.stdout or ""
    return {service["label"] for service in SERVICES.values() if service["label"] in output}


def _remove_legacy_services() -> None:
    _bootout_legacy_services()
    _remove_legacy_service_plists()


def _bootout_legacy_services() -> None:
    for label in LEGACY_SERVICES.values():
        _launchctl(["bootout", _gui_label(label)], check=False)


def _remove_legacy_service_plists() -> list[str]:
    removed = []
    for label in LEGACY_SERVICES.values():
        for directory in (LAUNCH_AGENTS_DIR, RUNTIME_LAUNCH_AGENTS_DIR):
            path = directory / f"{label}.plist"
            if path.exists():
                path.unlink()
                removed.append(str(path))
    return removed


def _launchctl(args: list[str], *, check: bool, capture: bool = False) -> subprocess.CompletedProcess:
    if sys.platform != "darwin":
        return subprocess.CompletedProcess(["launchctl", *args], 1, "", "launchctl requires macOS")
    return subprocess.run(
        ["launchctl", *args],
        check=check,
        text=True,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.PIPE if capture else subprocess.DEVNULL,
    )


def _gui_domain() -> str:
    return f"gui/{os.getuid()}"


def _gui_label(label: str) -> str:
    return f"{_gui_domain()}/{label}"
