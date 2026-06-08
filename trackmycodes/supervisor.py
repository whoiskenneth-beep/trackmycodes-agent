from __future__ import annotations

import signal
import subprocess
import sys
import time
from pathlib import Path

from .config import load_settings


SERVICES = ("server", "watch-processes", "watch-input")


def run_services(db_path: str | None = None) -> int:
    settings = load_settings()
    db = db_path or str(settings.get("db_path"))
    children: dict[str, subprocess.Popen] = {}
    stopping = False

    def stop_children(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True
        for child in children.values():
            if child.poll() is None:
                child.terminate()

    signal.signal(signal.SIGTERM, stop_children)
    signal.signal(signal.SIGINT, stop_children)

    try:
        while not stopping:
            for service in SERVICES:
                child = children.get(service)
                if child is not None and child.poll() is None:
                    continue
                children[service] = subprocess.Popen(_command(service, db))
            time.sleep(2)
    finally:
        deadline = time.time() + 5
        for child in children.values():
            if child.poll() is None:
                child.terminate()
        for child in children.values():
            remaining = max(0.0, deadline - time.time())
            try:
                child.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                child.kill()
        return 0


def _command(service: str, db: str | None) -> list[str]:
    command = [sys.executable, "-B", "-m", "trackmycodes", service]
    if db:
        command.extend(["--db", str(Path(db).expanduser())])
    return command
