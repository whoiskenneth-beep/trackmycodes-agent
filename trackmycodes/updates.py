from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen

from . import __version__
from .activity import isoformat_utc, parse_timestamp, utc_now
from .config import update_settings
from .paths import APP_DIR


class UpdateError(Exception):
    """Raised when an update cannot be downloaded, verified, or applied."""


DEFAULT_RELEASE_MANIFEST_URL = os.environ.get(
    "TRACKMYCODES_RELEASE_MANIFEST_URL", "https://trackmy.codes/api/releases"
)

VENV_DIR = APP_DIR / "venv"


@dataclass(frozen=True)
class UpdateCheck:
    current_version: str
    latest_version: str | None
    update_available: bool
    required: bool
    download_url: str | None = None
    checksum_sha256: str | None = None
    app_url: str | None = None
    app_checksum_sha256: str | None = None
    release_notes: str | None = None
    checked: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "current_version": self.current_version,
            "latest_version": self.latest_version,
            "update_available": self.update_available,
            "required": self.required,
            "download_url": self.download_url,
            "checksum_sha256": self.checksum_sha256,
            "app_url": self.app_url,
            "app_checksum_sha256": self.app_checksum_sha256,
            "release_notes": self.release_notes,
            "checked": self.checked,
            "error": self.error,
        }


def check_for_updates(manifest_url: str | None = None, *, current_version: str = __version__) -> UpdateCheck:
    selected = (manifest_url or DEFAULT_RELEASE_MANIFEST_URL).strip()
    if not selected:
        return UpdateCheck(
            current_version=current_version,
            latest_version=None,
            update_available=False,
            required=False,
            checked=False,
            error="No release manifest URL configured.",
        )
    try:
        with urlopen(selected, timeout=8) as response:
            manifest = json.loads(response.read().decode("utf-8") or "{}")
    except (OSError, URLError, json.JSONDecodeError) as exc:
        return UpdateCheck(
            current_version=current_version,
            latest_version=None,
            update_available=False,
            required=False,
            checked=False,
            error=str(exc),
        )

    latest = str(manifest.get("version") or "")
    available = bool(latest and compare_versions(latest, current_version) > 0)
    return UpdateCheck(
        current_version=current_version,
        latest_version=latest or None,
        update_available=available,
        required=bool(manifest.get("required")),
        download_url=manifest.get("download_url"),
        checksum_sha256=manifest.get("checksum_sha256"),
        app_url=manifest.get("app_url"),
        app_checksum_sha256=manifest.get("app_checksum_sha256"),
        release_notes=manifest.get("release_notes"),
        checked=True,
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_and_verify(url: str, expected_sha256: str | None, dest: Path) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urlopen(url, timeout=120) as response, open(dest, "wb") as handle:
            shutil.copyfileobj(response, handle)
    except (OSError, URLError) as exc:
        dest.unlink(missing_ok=True)
        raise UpdateError(f"Download failed: {exc}") from exc
    if expected_sha256:
        actual = _sha256_file(dest)
        if actual.lower() != expected_sha256.strip().lower():
            dest.unlink(missing_ok=True)
            raise UpdateError(
                f"Checksum mismatch: expected {expected_sha256}, got {actual}"
            )
    return dest


def _user_agentwatch() -> str:
    candidate = VENV_DIR / "bin" / "agentwatch"
    if candidate.exists():
        return str(candidate)
    found = shutil.which("agentwatch")
    return found or "agentwatch"


def _ensure_install_venv() -> Path:
    python = VENV_DIR / "bin" / "python"
    if not python.exists():
        VENV_DIR.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, "-m", "venv", str(VENV_DIR)], check=True)
    if not python.exists():
        raise UpdateError("Could not create the TrackMyCodes Python environment.")
    subprocess.run([str(python), "-m", "pip", "--version"], check=True)
    return python


def install_wheel(wheel_path: Path) -> None:
    python = _ensure_install_venv()
    subprocess.run(
        [str(python), "-m", "pip", "install", "--upgrade",
         "--force-reinstall", str(wheel_path)],
        check=True,
    )


def swap_app(zip_path: Path, app_dir: Path | None = None) -> None:
    app_dir = app_dir or (Path.home() / "Applications")
    app_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as extract:
        subprocess.run(["ditto", "-x", "-k", str(zip_path), extract], check=True)
        src = Path(extract) / "TrackMyCodes.app"
        if not src.exists():
            raise UpdateError("Downloaded archive did not contain TrackMyCodes.app")
        dest = app_dir / "TrackMyCodes.app"
        if dest.exists():
            shutil.rmtree(dest)
        subprocess.run(["ditto", str(src), str(dest)], check=True)
        subprocess.run(
            ["xattr", "-dr", "com.apple.quarantine", str(dest)], check=False
        )


def trigger_restart() -> None:
    # Detached: re-prep runtime from the freshly upgraded site-packages and
    # re-bootstrap the launchd agent. Runs the USER-SITE agentwatch (new code),
    # not the running runtime copy. start_new_session detaches it so it survives
    # the agent being booted out mid-restart.
    agentwatch = _user_agentwatch()
    subprocess.Popen(
        ["/bin/sh", "-c", f'sleep 2; "{agentwatch}" install'],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def apply_update(result: "UpdateCheck") -> dict:
    if not result.download_url:
        raise UpdateError("No download URL in manifest.")
    # Refuse to install anything we cannot verify. The backend defaults
    # checksums to "" when release env vars are unset; installing an
    # unverified binary would defeat the point of the integrity check.
    if not result.checksum_sha256:
        raise UpdateError("Refusing to install: manifest has no wheel checksum.")
    if result.app_url and not result.app_checksum_sha256:
        raise UpdateError("Refusing to install: manifest has no app checksum.")
    downloads = APP_DIR / "downloads"
    wheel_name = result.download_url.rsplit("/", 1)[-1] or "trackmycodes.whl"
    wheel = download_and_verify(result.download_url, result.checksum_sha256, downloads / wheel_name)
    install_wheel(wheel)
    if result.app_url:
        app_name = result.app_url.rsplit("/", 1)[-1] or "TrackMyCodes.app.zip"
        app_zip = download_and_verify(result.app_url, result.app_checksum_sha256, downloads / app_name)
        swap_app(app_zip)
    trigger_restart()
    return {"ok": True, "version": result.latest_version}


def compare_versions(left: str, right: str) -> int:
    left_parts = _version_tuple(left)
    right_parts = _version_tuple(right)
    max_len = max(len(left_parts), len(right_parts))
    left_parts += (0,) * (max_len - len(left_parts))
    right_parts += (0,) * (max_len - len(right_parts))
    if left_parts == right_parts:
        return 0
    return 1 if left_parts > right_parts else -1


def should_auto_check(updates_settings: dict, now: datetime) -> bool:
    if not updates_settings.get("check_automatically"):
        return False
    last = updates_settings.get("last_checked_at")
    if not last:
        return True
    interval = timedelta(hours=float(updates_settings.get("check_interval_hours", 24) or 24))
    try:
        return (now - parse_timestamp(last)) >= interval
    except (ValueError, TypeError):
        return True


def cache_update_result(result: "UpdateCheck") -> None:
    update_settings({"updates": {
        "last_checked_at": isoformat_utc(utc_now()),
        "update_available": bool(result.update_available),
        "latest_version": result.latest_version,
        "latest_download_url": result.download_url,
        "latest_checksum_sha256": result.checksum_sha256,
        "latest_app_url": result.app_url,
        "latest_app_checksum_sha256": result.app_checksum_sha256,
        "latest_release_notes": result.release_notes,
    }})


def _version_tuple(value: str) -> tuple[int, ...]:
    clean = value.strip().lstrip("v")
    parts = []
    for part in clean.split("."):
        digits = "".join(char for char in part if char.isdigit())
        parts.append(int(digits or "0"))
    return tuple(parts or [0])
