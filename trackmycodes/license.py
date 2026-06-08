from __future__ import annotations

import hashlib
import json
import os
import platform
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .activity import isoformat_utc, parse_timestamp, utc_now
from .config import HOSTED_SITE_URL
from .paths import LICENSE_PATH, ensure_app_dirs


OFFLINE_GRACE_DAYS = 14
LIFETIME_OFFLINE_GRACE_DAYS = 30
# Falls back to the hosted production API so installed daemons (whose launchd
# environment does not inject this var) can still reach activate/refresh/portal.
LICENSE_API_URL = os.environ.get(
    "TRACKMYCODES_LICENSE_API", f"{HOSTED_SITE_URL}/api"
).rstrip("/")


@dataclass(frozen=True)
class LicenseStatus:
    status: str
    entitled: bool
    mode: str
    message: str
    license_key: str | None = None
    plan: str | None = None
    machine_id: str | None = None
    subscription_renews_at: str | None = None
    last_checked_at: str | None = None
    grace_ends_at: str | None = None
    provider_status: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "entitled": self.entitled,
            "mode": self.mode,
            "message": self.message,
            "license_key": mask_license_key(self.license_key),
            "plan": self.plan,
            "machine_id": self.machine_id,
            "subscription_renews_at": self.subscription_renews_at,
            "last_checked_at": self.last_checked_at,
            "grace_ends_at": self.grace_ends_at,
            "provider_status": self.provider_status,
        }


def load_license(path: str | Path | None = None) -> dict[str, Any]:
    selected = Path(path).expanduser() if path else LICENSE_PATH
    try:
        with selected.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    if not data:
        # There is no free trial: an unactivated machine is simply inactive
        # until a paid license key is activated.
        data = {"status": "inactive", "machine_id": machine_id()}
    return data


def save_license(data: dict[str, Any], path: str | Path | None = None) -> dict[str, Any]:
    selected = Path(path).expanduser() if path else LICENSE_PATH
    if path is None:
        ensure_app_dirs()
    selected.parent.mkdir(parents=True, exist_ok=True)
    with selected.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return data


def license_status(path: str | Path | None = None, *, now: datetime | None = None) -> LicenseStatus:
    now = now or utc_now()
    data = load_license(path)
    status = str(data.get("status") or "inactive")
    last_checked_at = data.get("last_checked_at")
    grace_ends_at = None

    if status == "active":
        if last_checked_at:
            grace_days = (
                LIFETIME_OFFLINE_GRACE_DAYS
                if data.get("plan") == "lifetime"
                else OFFLINE_GRACE_DAYS
            )
            grace_ends = parse_timestamp(last_checked_at) + timedelta(days=grace_days)
            grace_ends_at = isoformat_utc(grace_ends)
            if now <= grace_ends:
                return _status(data, True, "active", "License active.", grace_ends_at)
            return _status(data, False, "expired", "License needs to be refreshed.", grace_ends_at)
        return _status(data, True, "active", "License active.", None)

    if status == "grace":
        grace_ends_at = data.get("grace_ends_at")
        if grace_ends_at and now <= parse_timestamp(grace_ends_at):
            return _status(data, True, "grace", "Offline grace period active.", grace_ends_at)
        return _status(data, False, "expired", "Offline grace period expired.", grace_ends_at)

    return _status(data, False, status or "inactive", "No active license.", grace_ends_at)


def can_record_events(path: str | Path | None = None) -> bool:
    return license_status(path).entitled


def activate_license(license_key: str, *, api_url: str | None = None) -> dict[str, Any]:
    key = license_key.strip()
    if not key:
        raise ValueError("License key is required.")
    endpoint = (api_url or LICENSE_API_URL).rstrip("/")
    payload = {
        "license_key": key,
        "machine_id": machine_id(),
        "machine_hash": machine_hash(),
        "platform": platform.platform(),
    }
    if endpoint:
        response = _post_json(f"{endpoint}/activate", payload)
        response.setdefault("license_key", key)
        response.setdefault("machine_id", payload["machine_id"])
        save_license(response)
        return license_status().to_dict()

    now = utc_now()
    save_license(
        {
            "status": "active",
            "plan": "annual",
            "license_key": key,
            "machine_id": payload["machine_id"],
            "last_checked_at": isoformat_utc(now),
            "subscription_renews_at": isoformat_utc(now + timedelta(days=365)),
            "source": "local-dev",
        }
    )
    return license_status().to_dict()


def refresh_license(*, api_url: str | None = None) -> dict[str, Any]:
    data = load_license()
    endpoint = (api_url or LICENSE_API_URL).rstrip("/")
    if not endpoint or not data.get("license_key"):
        return license_status().to_dict()
    # Send the freshly-computed hardware id (not the stored one) so that a
    # license.json copied to another machine presents that machine's real
    # fingerprint and is rejected by the server's seat-limit check.
    current_machine_id = machine_id()
    response = _post_json(
        f"{endpoint}/refresh",
        {
            "license_key": data.get("license_key"),
            "machine_id": current_machine_id,
            "machine_hash": machine_hash(),
            "platform": platform.platform(),
        },
    )
    response.setdefault("license_key", data.get("license_key"))
    response.setdefault("machine_id", current_machine_id)
    save_license(response)
    return license_status().to_dict()


def deactivate_license(*, api_url: str | None = None) -> dict[str, Any]:
    data = load_license()
    endpoint = (api_url or LICENSE_API_URL).rstrip("/")
    if endpoint and data.get("license_key"):
        try:
            _post_json(
                f"{endpoint}/deactivate",
                {
                    "license_key": data.get("license_key"),
                    "machine_id": data.get("machine_id") or machine_id(),
                    "machine_hash": machine_hash(),
                },
            )
        except (OSError, URLError, ValueError):
            pass
    save_license({"status": "inactive", "machine_id": machine_id()})
    return license_status().to_dict()


def billing_portal_url(
    path: str | Path | None = None, *, api_url: str | None = None
) -> dict[str, Any]:
    data = load_license(path)
    key = data.get("license_key")
    if not key:
        raise ValueError("No license key on this machine.")
    endpoint = (api_url or LICENSE_API_URL).rstrip("/")
    if not endpoint:
        raise ValueError("License API is not configured.")
    response = _post_json(f"{endpoint}/billing-portal", {"license_key": key})
    url = response.get("url")
    if not url:
        raise ValueError("Billing portal URL was not returned.")
    return {"url": url}


def machine_id() -> str:
    node = uuid.getnode()
    hostname = platform.node() or "localhost"
    return hashlib.sha256(f"{hostname}:{node}".encode("utf-8")).hexdigest()[:24]


def machine_hash() -> str:
    return hashlib.sha256(machine_id().encode("utf-8")).hexdigest()


def mask_license_key(value: str | None) -> str | None:
    if not value:
        return None
    if len(value) <= 8:
        return "****"
    return f"{value[:4]}...{value[-4:]}"


def _status(
    data: dict[str, Any],
    entitled: bool,
    mode: str,
    message: str,
    grace_ends_at: str | None,
) -> LicenseStatus:
    return LicenseStatus(
        status=str(data.get("status") or mode),
        entitled=entitled,
        mode=mode,
        message=message,
        license_key=data.get("license_key"),
        plan=data.get("plan"),
        machine_id=data.get("machine_id"),
        subscription_renews_at=data.get("subscription_renews_at"),
        last_checked_at=data.get("last_checked_at"),
        grace_ends_at=grace_ends_at or data.get("grace_ends_at"),
        provider_status=data.get("provider_status"),
    )


def _post_json(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    request = Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=8) as response:
            decoded = json.loads(response.read().decode("utf-8") or "{}")
    except HTTPError as exc:
        # Surface the server's JSON error message (e.g. seat-limit reached)
        # instead of a generic "HTTP Error 409: Conflict".
        try:
            detail = json.loads(exc.read().decode("utf-8") or "{}")
        except (ValueError, OSError):
            detail = {}
        message = detail.get("error") if isinstance(detail, dict) else None
        raise ValueError(message or f"License server error (HTTP {exc.code}).") from exc
    if not isinstance(decoded, dict):
        raise ValueError("License server returned an invalid response.")
    return decoded
