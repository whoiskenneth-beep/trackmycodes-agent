from __future__ import annotations

from datetime import datetime, timedelta, timezone

ACTIVE_TIMEOUT_SECONDS = 90
# Grace window applied to each caught heartbeat. I/O-bound agents (notably
# Claude Code) spend most wall-clock time sleeping on the model API at <5% CPU,
# so the process watcher only catches them on intermittent CPU/running-state
# polls. The grace window must outlast the gaps between those catches, or the
# agent flips to "Idle" while actively working. 60s comfortably bridges a
# multi-poll model-API wait while keeping the post-work tail bounded.
ACTIVE_GRACE_SECONDS = 60


ACTIVE_EVENT_TYPES = {
    "heartbeat",
    "file_changed",
    "output_seen",
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_timestamp(value: str | None) -> datetime:
    if not value:
        return utc_now()

    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"

    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def isoformat_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def active_interval_for_event(timestamp: datetime) -> tuple[datetime, datetime]:
    return timestamp, timestamp + timedelta(seconds=ACTIVE_GRACE_SECONDS)


def intervals_overlap_seconds(
    start_at: datetime,
    end_at: datetime,
    window_start: datetime,
    window_end: datetime,
) -> float:
    start = max(start_at, window_start)
    end = min(end_at, window_end)
    if end <= start:
        return 0.0
    return (end - start).total_seconds()
