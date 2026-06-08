from __future__ import annotations

import json
import os
import socket
import sqlite3
import threading
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

from .activity import (
    ACTIVE_EVENT_TYPES,
    ACTIVE_GRACE_SECONDS,
    ACTIVE_TIMEOUT_SECONDS,
    active_interval_for_event,
    intervals_overlap_seconds,
    isoformat_utc,
    parse_timestamp,
    utc_now,
)


DEFAULT_DB_PATH = Path.home() / ".trackmycodes" / "trackmycodes.sqlite"
CODING_AGENTS = ("codex", "claude", "cursor", "antigravity")


@dataclass(frozen=True)
class LocalDayWindow:
    date_label: str
    start_utc: datetime
    end_utc: datetime


def database_path(explicit: str | None = None) -> Path:
    selected = explicit or os.environ.get("TRACKMYCODES_DB") or str(DEFAULT_DB_PATH)
    return Path(selected).expanduser()


def default_bucket_id(source: str) -> str:
    hostname = socket.gethostname().split(".")[0] or "localhost"
    safe_source = "".join(char if char.isalnum() or char in "-_" else "-" for char in source)
    return f"agentwatch-{safe_source}_{hostname}"


def local_day_window(date_label: str | None = None) -> LocalDayWindow:
    if date_label:
        selected = date.fromisoformat(date_label)
    else:
        selected = datetime.now().astimezone().date()

    local_tz = datetime.now().astimezone().tzinfo
    start_local = datetime.combine(selected, time.min, tzinfo=local_tz)
    end_local = start_local + timedelta(days=1)
    return LocalDayWindow(
        date_label=selected.isoformat(),
        start_utc=start_local.astimezone(timezone.utc),
        end_utc=end_local.astimezone(timezone.utc),
    )


class Store:
    def __init__(self, path: str | Path | None = None):
        self.path = database_path(str(path) if path else None)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.connection = sqlite3.connect(self.path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.migrate()

    def close(self) -> None:
        self.connection.close()

    def migrate(self) -> None:
        with self._lock:
            self.connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    bucket_id TEXT,
                    source TEXT NOT NULL,
                    agent TEXT NOT NULL,
                    project_path TEXT,
                    command TEXT,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    status TEXT NOT NULL DEFAULT 'running',
                    exit_status INTEGER,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bucket_id TEXT,
                    session_id TEXT,
                    event_type TEXT NOT NULL,
                    source TEXT NOT NULL,
                    agent TEXT NOT NULL,
                    project_path TEXT,
                    occurred_at TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE INDEX IF NOT EXISTS idx_events_occurred_at ON events (occurred_at);
                CREATE INDEX IF NOT EXISTS idx_events_session_id ON events (session_id);

                CREATE TABLE IF NOT EXISTS active_intervals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bucket_id TEXT,
                    session_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    agent TEXT NOT NULL,
                    project_path TEXT,
                    start_at TEXT NOT NULL,
                    end_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_intervals_range ON active_intervals (start_at, end_at);
                CREATE INDEX IF NOT EXISTS idx_intervals_session_id ON active_intervals (session_id);

                CREATE TABLE IF NOT EXISTS buckets (
                    id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    hostname TEXT NOT NULL,
                    client TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );
                """
            )
            self._ensure_column("sessions", "bucket_id", "TEXT")
            self._ensure_column("events", "bucket_id", "TEXT")
            self._ensure_column("active_intervals", "bucket_id", "TEXT")
            self.connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_events_bucket_id ON events (bucket_id)"
            )
            self.connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_intervals_bucket_id ON active_intervals (bucket_id)"
            )
            self.connection.commit()

    def _ensure_column(self, table: str, column: str, column_type: str) -> None:
        columns = {
            row["name"]
            for row in self.connection.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in columns:
            self.connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")

    def record_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        event_type = str(payload.get("type") or payload.get("event_type") or "").strip()
        if event_type not in {
            "session_started",
            "heartbeat",
            "file_changed",
            "output_seen",
            "session_ended",
        }:
            raise ValueError(f"Unsupported event type: {event_type!r}")

        occurred_at = parse_timestamp(payload.get("timestamp") or payload.get("occurred_at"))
        session_id = str(payload.get("session_id") or "").strip() or None
        source = str(payload.get("source") or "unknown").strip() or "unknown"
        bucket_id = str(payload.get("bucket_id") or default_bucket_id(source)).strip()
        agent = str(payload.get("agent") or "unknown").strip() or "unknown"
        project_path = payload.get("project_path")
        if project_path is not None:
            project_path = str(project_path)

        metadata = payload.get("metadata") or {}
        if not isinstance(metadata, dict):
            metadata = {"value": metadata}

        if event_type == "session_started" and not session_id:
            raise ValueError("session_started requires session_id")

        with self._lock, self.connection:
            self._upsert_bucket(
                bucket_id=bucket_id,
                source=source,
                occurred_at=occurred_at,
                metadata=metadata,
            )

            if session_id:
                self._upsert_session(
                    session_id=session_id,
                    bucket_id=bucket_id,
                    event_type=event_type,
                    source=source,
                    agent=agent,
                    project_path=project_path,
                    occurred_at=occurred_at,
                    metadata=metadata,
                )

            self.connection.execute(
                """
                INSERT INTO events (
                    bucket_id, session_id, event_type, source, agent, project_path, occurred_at, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bucket_id,
                    session_id,
                    event_type,
                    source,
                    agent,
                    project_path,
                    isoformat_utc(occurred_at),
                    json.dumps(metadata, sort_keys=True),
                ),
            )

            if session_id and event_type in ACTIVE_EVENT_TYPES:
                active_grace_seconds = metadata.get("active_grace_seconds")
                if active_grace_seconds is not None:
                    try:
                        active_grace_seconds = float(active_grace_seconds)
                    except (TypeError, ValueError):
                        active_grace_seconds = None
                self._extend_active_interval(
                    session_id=session_id,
                    bucket_id=bucket_id,
                    source=source,
                    agent=agent,
                    project_path=project_path,
                    occurred_at=occurred_at,
                    active_grace_seconds=active_grace_seconds,
                )

        return {
            "ok": True,
            "bucket_id": bucket_id,
            "event_type": event_type,
            "session_id": session_id,
            "occurred_at": isoformat_utc(occurred_at),
        }

    def _upsert_bucket(
        self,
        *,
        bucket_id: str,
        source: str,
        occurred_at: datetime,
        metadata: dict[str, Any],
    ) -> None:
        hostname = socket.gethostname()
        self.connection.execute(
            """
            INSERT INTO buckets (
                id, source, event_type, hostname, client, created_at, last_seen_at, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                source = excluded.source,
                last_seen_at = excluded.last_seen_at,
                metadata_json = excluded.metadata_json
            """,
            (
                bucket_id,
                source,
                "app.agent.activity",
                hostname,
                "trackmycodes",
                isoformat_utc(occurred_at),
                isoformat_utc(occurred_at),
                json.dumps(metadata.get("bucket") or {}, sort_keys=True),
            ),
        )

    def _upsert_session(
        self,
        *,
        session_id: str,
        bucket_id: str,
        event_type: str,
        source: str,
        agent: str,
        project_path: str | None,
        occurred_at: datetime,
        metadata: dict[str, Any],
    ) -> None:
        existing = self.connection.execute(
            "SELECT id FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()

        command = metadata.get("command")
        if isinstance(command, list):
            command = " ".join(str(part) for part in command)
        elif command is not None:
            command = str(command)

        if not existing:
            self.connection.execute(
                """
                INSERT INTO sessions (
                    id, bucket_id, source, agent, project_path, command, started_at, status, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    bucket_id,
                    source,
                    agent,
                    project_path,
                    command,
                    isoformat_utc(occurred_at),
                    "ended" if event_type == "session_ended" else "running",
                    json.dumps(metadata, sort_keys=True),
                ),
            )

        if event_type == "session_started":
            self.connection.execute(
                """
                UPDATE sessions
                   SET bucket_id = ?, source = ?, agent = ?, project_path = COALESCE(?, project_path),
                       command = COALESCE(?, command), started_at = ?, status = 'running',
                       metadata_json = ?
                 WHERE id = ?
                """,
                (
                    bucket_id,
                    source,
                    agent,
                    project_path,
                    command,
                    isoformat_utc(occurred_at),
                    json.dumps(metadata, sort_keys=True),
                    session_id,
                ),
            )
        elif event_type == "session_ended":
            exit_status = metadata.get("exit_status")
            if exit_status is not None:
                try:
                    exit_status = int(exit_status)
                except (TypeError, ValueError):
                    exit_status = None
            self.connection.execute(
                """
                UPDATE sessions
                   SET ended_at = ?, status = 'ended', exit_status = ?
                 WHERE id = ?
                """,
                (isoformat_utc(occurred_at), exit_status, session_id),
            )

    def _extend_active_interval(
        self,
        *,
        session_id: str,
        bucket_id: str,
        source: str,
        agent: str,
        project_path: str | None,
        occurred_at: datetime,
        active_grace_seconds: float | None = None,
    ) -> None:
        start_at, event_end = active_interval_for_event(occurred_at)
        if active_grace_seconds is not None and active_grace_seconds > 0:
            event_end = occurred_at + timedelta(seconds=active_grace_seconds)
        latest = self.connection.execute(
            """
            SELECT id, end_at
              FROM active_intervals
             WHERE session_id = ?
             ORDER BY end_at DESC
             LIMIT 1
            """,
            (session_id,),
        ).fetchone()

        if latest:
            latest_end = parse_timestamp(latest["end_at"])
            gap = (start_at - latest_end).total_seconds()
            if gap <= ACTIVE_TIMEOUT_SECONDS:
                new_end = max(latest_end, event_end)
                self.connection.execute(
                    """
                    UPDATE active_intervals
                       SET bucket_id = ?, end_at = ?, source = ?, agent = ?, project_path = COALESCE(?, project_path)
                     WHERE id = ?
                    """,
                    (bucket_id, isoformat_utc(new_end), source, agent, project_path, latest["id"]),
                )
                return

        self.connection.execute(
            """
            INSERT INTO active_intervals (
                bucket_id, session_id, source, agent, project_path, start_at, end_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                bucket_id,
                session_id,
                source,
                agent,
                project_path,
                isoformat_utc(start_at),
                isoformat_utc(event_end),
            ),
        )

    def current_streak(self, *, today: date | None = None) -> int:
        """Number of consecutive local days with tracked activity ending at
        today. If today has no activity yet, the streak counts back from
        yesterday (the current day is not over, so it doesn't break it)."""
        today = today or datetime.now().astimezone().date()
        start = today - timedelta(days=365)
        local_tz = datetime.now().astimezone().tzinfo
        start_local = datetime.combine(start, time.min, tzinfo=local_tz)
        end_local = datetime.combine(today + timedelta(days=1), time.min, tzinfo=local_tz)
        start_utc = start_local.astimezone(timezone.utc)
        end_utc = end_local.astimezone(timezone.utc)

        with self._lock:
            rows = self.connection.execute(
                """
                SELECT start_at, end_at
                  FROM active_intervals
                 WHERE end_at > ? AND start_at < ?
                """,
                (isoformat_utc(start_utc), isoformat_utc(end_utc)),
            ).fetchall()

        active: set[str] = set()
        for row in rows:
            interval_start = max(parse_timestamp(row["start_at"]), start_utc)
            interval_end = min(parse_timestamp(row["end_at"]), end_utc)
            if interval_end <= interval_start:
                continue
            day_cursor = interval_start.astimezone(local_tz).date()
            last_day = (interval_end - timedelta(microseconds=1)).astimezone(local_tz).date()
            while day_cursor <= last_day:
                active.add(day_cursor.isoformat())
                day_cursor += timedelta(days=1)

        cursor = today
        if cursor.isoformat() not in active:
            cursor = cursor - timedelta(days=1)
        streak = 0
        while cursor.isoformat() in active:
            streak += 1
            cursor = cursor - timedelta(days=1)
        return streak

    def _day_summary(self, date_label: str | None = None) -> dict[str, Any]:
        """Compute per-day activity fields without the streak calculation.

        This private helper is used by both summary_for_date (which adds
        day_streak on top) and history_for_range (which must not trigger
        another streak look-up and cause mutual recursion).
        """
        window = local_day_window(date_label)
        now_utc = utc_now()
        today_label = datetime.now().astimezone().date().isoformat()
        is_today = window.date_label == today_label
        effective_end = min(window.end_utc, now_utc) if is_today else window.end_utc

        with self._lock:
            rows = self.connection.execute(
                """
                SELECT bucket_id, session_id, source, agent, project_path, start_at, end_at
                  FROM active_intervals
                 WHERE end_at > ? AND start_at < ?
                 ORDER BY start_at ASC
                """,
                (isoformat_utc(window.start_utc), isoformat_utc(window.end_utc)),
            ).fetchall()
            input_rows = self.connection.execute(
                """
                SELECT agent, occurred_at, metadata_json
                  FROM events
                 WHERE source = 'input' AND event_type = 'heartbeat'
                 ORDER BY occurred_at DESC, id DESC
                 LIMIT 100
                """
            ).fetchall()

        clipped_rows = []
        active_agents: set[str] = set()
        active_sources: set[str] = set()
        active_sources_by_agent: dict[str, set[str]] = {}
        active_buckets: set[str] = set()

        for row in rows:
            interval_start = parse_timestamp(row["start_at"])
            interval_end = parse_timestamp(row["end_at"])
            seconds = intervals_overlap_seconds(
                interval_start,
                interval_end,
                window.start_utc,
                effective_end,
            )
            agent = row["agent"] or "unknown"
            source = row["source"] or "unknown"
            bucket = row["bucket_id"] if "bucket_id" in row.keys() else None

            if is_today and interval_start <= now_utc < interval_end:
                active_agents.add(agent)
                active_sources.add(source)
                active_sources_by_agent.setdefault(agent, set()).add(source)
                if bucket:
                    active_buckets.add(bucket)

            if seconds <= 0:
                continue
            clipped_rows.append(
                {
                    "start_at": max(interval_start, window.start_utc),
                    "end_at": min(interval_end, effective_end),
                    "agent": agent,
                    "project": row["project_path"] or "No project",
                    "source": source,
                    "bucket": bucket,
                }
            )

        total_seconds = int(round(_union_seconds(clipped_rows)))
        elapsed_seconds = int(
            round(max(0.0, (effective_end - window.start_utc).total_seconds()))
        )
        inactive_seconds = max(0, elapsed_seconds - total_seconds)
        input_statuses = _input_statuses(input_rows, now_utc) if is_today else {}
        input_status = next(iter(input_statuses.values()), None) if is_today else None
        by_agent = _sorted_seconds_map(_union_seconds_by(clipped_rows, "agent"))
        by_project = _sorted_seconds_map(_union_seconds_by(clipped_rows, "project"))
        by_source = _sorted_seconds_map(_union_seconds_by(clipped_rows, "source"))
        by_bucket = _sorted_seconds_map(_union_seconds_by(clipped_rows, "bucket"))
        status_rows = [row for row in clipped_rows if row["agent"] in CODING_AGENTS]
        status_total_seconds = int(round(_union_seconds(status_rows)))
        status_active_agents = active_agents.intersection(CODING_AGENTS)
        status_active_sources = sorted(
            {
                source
                for agent in status_active_agents
                for source in active_sources_by_agent.get(agent, set())
            }
        )

        return {
            "date": window.date_label,
            "is_today": is_today,
            "now": isoformat_utc(now_utc),
            "day_start": isoformat_utc(window.start_utc),
            "elapsed_seconds": elapsed_seconds,
            "total_seconds": total_seconds,
            "inactive_seconds": inactive_seconds,
            "is_tracking": bool(active_agents),
            "active_agents": sorted(active_agents),
            "active_sources": sorted(active_sources),
            "active_buckets": sorted(active_buckets),
            "status_total_seconds": status_total_seconds,
            "status_inactive_seconds": max(0, elapsed_seconds - status_total_seconds),
            "status_is_tracking": bool(status_active_agents),
            "status_active_agents": sorted(status_active_agents),
            "status_active_sources": status_active_sources,
            "input_status": input_status,
            "input_statuses": input_statuses,
            "agent_statuses": _agent_statuses(
                clipped_rows=clipped_rows,
                active_agents=active_agents,
                active_sources_by_agent=active_sources_by_agent,
                input_statuses=input_statuses,
            ),
            "by_agent": by_agent,
            "by_project": by_project,
            "by_source": by_source,
            "by_bucket": by_bucket,
            "interval_count": len(rows),
        }

    def summary_for_date(self, date_label: str | None = None) -> dict[str, Any]:
        summary = self._day_summary(date_label)
        # Streak ending on the summarised day, so a shared past day shows the
        # streak that was running as of that date — not just today's.
        summary["day_streak"] = self.current_streak(
            today=date.fromisoformat(summary["date"])
        )
        return summary

    def history_for_range(
        self,
        start_label: str | None = None,
        end_label: str | None = None,
        *,
        max_days: int = 366,
    ) -> dict[str, Any]:
        today = datetime.now().astimezone().date()
        end_day = date.fromisoformat(end_label) if end_label else today
        start_day = date.fromisoformat(start_label) if start_label else end_day - timedelta(days=29)
        day_count = (end_day - start_day).days + 1
        if day_count < 1:
            raise ValueError("History start date must be on or before end date.")
        if day_count > max_days:
            raise ValueError(f"History range cannot exceed {max_days} days.")

        days = []
        total_seconds = 0
        for offset in range(day_count):
            current_day = end_day - timedelta(days=offset)
            date_label = current_day.isoformat()
            summary = self._day_summary(date_label)
            sessions = self.sessions_for_date(date_label, limit=1, offset=0)
            seconds = int(summary["total_seconds"])
            total_seconds += seconds
            days.append(
                {
                    "date": date_label,
                    "total_seconds": seconds,
                    "session_count": int(sessions["total_count"]),
                    "interval_count": int(summary["interval_count"]),
                    "is_today": bool(summary["is_today"]),
                }
            )

        return {
            "start_date": start_day.isoformat(),
            "end_date": end_day.isoformat(),
            "day_count": day_count,
            "total_seconds": total_seconds,
            "days": days,
        }

    def sessions_for_date(
        self,
        date_label: str | None = None,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> dict[str, Any]:
        window = local_day_window(date_label)
        limit = max(1, int(limit)) if limit is not None else None
        offset = max(0, int(offset))
        with self._lock:
            total_count = self.connection.execute(
                """
                SELECT COUNT(*) AS count
                  FROM sessions s
                 WHERE EXISTS (
                    SELECT 1 FROM active_intervals ai
                     WHERE ai.session_id = s.id
                       AND ai.end_at > ?
                       AND ai.start_at < ?
                 )
                """,
                (isoformat_utc(window.start_utc), isoformat_utc(window.end_utc)),
            ).fetchone()["count"]

            session_sql = """
                SELECT s.*
                  FROM sessions s
                 WHERE EXISTS (
                    SELECT 1 FROM active_intervals ai
                     WHERE ai.session_id = s.id
                       AND ai.end_at > ?
                       AND ai.start_at < ?
                 )
                 ORDER BY s.started_at DESC
            """
            session_params: list[Any] = [
                isoformat_utc(window.start_utc),
                isoformat_utc(window.end_utc),
            ]
            if limit is not None:
                session_sql += " LIMIT ? OFFSET ?"
                session_params.extend([limit, offset])

            sessions = self.connection.execute(
                session_sql,
                session_params,
            ).fetchall()

            interval_params: list[Any] = [
                isoformat_utc(window.start_utc),
                isoformat_utc(window.end_utc),
            ]
            interval_sql = """
                SELECT *
                  FROM active_intervals
                 WHERE end_at > ? AND start_at < ?
            """
            session_ids = [row["id"] for row in sessions]
            if limit is not None:
                if not session_ids:
                    intervals = []
                else:
                    placeholders = ",".join("?" for _ in session_ids)
                    interval_sql += f" AND session_id IN ({placeholders})"
                    interval_params.extend(session_ids)
                    interval_sql += " ORDER BY start_at ASC"
                    intervals = self.connection.execute(interval_sql, interval_params).fetchall()
            else:
                interval_sql += " ORDER BY start_at ASC"
                intervals = self.connection.execute(interval_sql, interval_params).fetchall()

        seconds_by_session: dict[str, float] = {}
        interval_payloads = []
        for row in intervals:
            seconds = intervals_overlap_seconds(
                parse_timestamp(row["start_at"]),
                parse_timestamp(row["end_at"]),
                window.start_utc,
                window.end_utc,
            )
            if seconds <= 0:
                continue
            seconds_by_session[row["session_id"]] = seconds_by_session.get(row["session_id"], 0) + seconds
            interval_payloads.append(
                {
                    "session_id": row["session_id"],
                    "bucket_id": row["bucket_id"] if "bucket_id" in row.keys() else None,
                    "source": row["source"],
                    "agent": row["agent"],
                    "project_path": row["project_path"],
                    "start_at": row["start_at"],
                    "end_at": row["end_at"],
                    "seconds": int(round(seconds)),
                }
            )

        return {
            "date": window.date_label,
            "total_count": total_count,
            "limit": limit,
            "offset": offset,
            "sessions": [
                {
                    "id": row["id"],
                    "bucket_id": row["bucket_id"] if "bucket_id" in row.keys() else None,
                    "source": row["source"],
                    "agent": row["agent"],
                    "project_path": row["project_path"],
                    "command": row["command"],
                    "started_at": row["started_at"],
                    "ended_at": row["ended_at"],
                    "status": row["status"],
                    "exit_status": row["exit_status"],
                    "active_seconds": int(round(seconds_by_session.get(row["id"], 0))),
                }
                for row in sessions
            ],
            "intervals": interval_payloads,
        }

    def buckets(self) -> dict[str, Any]:
        with self._lock:
            rows = self.connection.execute(
                """
                SELECT b.id, b.source, b.event_type, b.hostname, b.client,
                       b.created_at, b.last_seen_at, b.metadata_json,
                       COUNT(e.id) AS event_count
                  FROM buckets b
                  LEFT JOIN events e ON e.bucket_id = b.id
                 GROUP BY b.id
                 ORDER BY b.last_seen_at DESC
                """
            ).fetchall()

        return {
            "buckets": [
                {
                    "id": row["id"],
                    "source": row["source"],
                    "event_type": row["event_type"],
                    "hostname": row["hostname"],
                    "client": row["client"],
                    "created_at": row["created_at"],
                    "last_seen_at": row["last_seen_at"],
                    "event_count": row["event_count"],
                    "metadata": _loads_json(row["metadata_json"]),
                }
                for row in rows
            ]
        }

    def recent_events(self, limit: int = 50) -> dict[str, Any]:
        with self._lock:
            rows = self.connection.execute(
                """
                SELECT bucket_id, session_id, event_type, source, agent, project_path,
                       occurred_at, metadata_json
                  FROM events
                 ORDER BY occurred_at DESC, id DESC
                 LIMIT ?
                """,
                (limit,),
            ).fetchall()

        return {
            "events": [
                {
                    "bucket_id": row["bucket_id"],
                    "session_id": row["session_id"],
                    "type": row["event_type"],
                    "source": row["source"],
                    "agent": row["agent"],
                    "project_path": row["project_path"],
                    "occurred_at": row["occurred_at"],
                    "metadata": _loads_json(row["metadata_json"]),
                }
                for row in rows
            ]
        }

    def export_data(self) -> dict[str, Any]:
        with self._lock:
            sessions = self.connection.execute("SELECT * FROM sessions ORDER BY started_at ASC").fetchall()
            events = self.connection.execute("SELECT * FROM events ORDER BY occurred_at ASC, id ASC").fetchall()
            intervals = self.connection.execute("SELECT * FROM active_intervals ORDER BY start_at ASC").fetchall()
            buckets = self.connection.execute("SELECT * FROM buckets ORDER BY created_at ASC").fetchall()

        return {
            "sessions": [_row_dict(row) for row in sessions],
            "events": [_row_dict(row) for row in events],
            "active_intervals": [_row_dict(row) for row in intervals],
            "buckets": [_row_dict(row) for row in buckets],
        }

    def delete_activity_data(self) -> dict[str, Any]:
        with self._lock, self.connection:
            counts = {
                "events": self.connection.execute("SELECT COUNT(*) AS count FROM events").fetchone()["count"],
                "active_intervals": self.connection.execute("SELECT COUNT(*) AS count FROM active_intervals").fetchone()["count"],
                "sessions": self.connection.execute("SELECT COUNT(*) AS count FROM sessions").fetchone()["count"],
                "buckets": self.connection.execute("SELECT COUNT(*) AS count FROM buckets").fetchone()["count"],
            }
            self.connection.execute("DELETE FROM events")
            self.connection.execute("DELETE FROM active_intervals")
            self.connection.execute("DELETE FROM sessions")
            self.connection.execute("DELETE FROM buckets")
        return {"ok": True, "deleted": counts}


def _sorted_seconds_map(values: dict[str, float]) -> list[dict[str, Any]]:
    return [
        {"name": name, "seconds": int(round(seconds))}
        for name, seconds in sorted(values.items(), key=lambda item: item[1], reverse=True)
    ]


def _input_statuses(rows: list[sqlite3.Row], now_utc: datetime) -> dict[str, dict[str, Any]]:
    statuses: dict[str, dict[str, Any]] = {}
    for row in rows:
        agent = row["agent"] or "unknown"
        if agent in statuses:
            continue
        status = _input_status(row, now_utc)
        if status:
            statuses[agent] = status
    return statuses


def _agent_statuses(
    *,
    clipped_rows: list[dict[str, Any]],
    active_agents: set[str],
    active_sources_by_agent: dict[str, set[str]],
    input_statuses: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    statuses = []
    for agent in CODING_AGENTS:
        agent_rows = [row for row in clipped_rows if row["agent"] == agent]
        statuses.append(
            {
                "name": agent,
                "is_tracking": agent in active_agents,
                "active_sources": sorted(active_sources_by_agent.get(agent, set())),
                "total_seconds": int(round(_union_seconds(agent_rows))),
                "activities": _sorted_seconds_map(_union_seconds_by(agent_rows, "source")),
                "input_status": input_statuses.get(agent),
            }
        )
    return statuses


def _input_status(row: sqlite3.Row | None, now_utc: datetime) -> dict[str, Any] | None:
    if not row:
        return None

    last_seen_at = parse_timestamp(row["occurred_at"])
    metadata = _loads_json(row["metadata_json"])
    timeout_seconds = int(metadata.get("input_timeout_seconds") or ACTIVE_GRACE_SECONDS)
    elapsed_seconds = max(0, int(round((now_utc - last_seen_at).total_seconds())))
    remaining_seconds = max(0, timeout_seconds - elapsed_seconds)
    return {
        "agent": row["agent"] or "unknown",
        "last_seen_at": isoformat_utc(last_seen_at),
        "elapsed_seconds": elapsed_seconds,
        "remaining_seconds": remaining_seconds,
        "timeout_seconds": timeout_seconds,
        "is_active": remaining_seconds > 0,
        "reason": metadata.get("reason") or "input",
        "app_name": metadata.get("app_name"),
    }


def _union_seconds(rows: list[dict[str, Any]]) -> float:
    intervals = sorted(
        ((row["start_at"], row["end_at"]) for row in rows if row["end_at"] > row["start_at"]),
        key=lambda item: item[0],
    )
    if not intervals:
        return 0.0

    total = 0.0
    current_start, current_end = intervals[0]
    for start_at, end_at in intervals[1:]:
        if start_at <= current_end:
            current_end = max(current_end, end_at)
            continue
        total += (current_end - current_start).total_seconds()
        current_start, current_end = start_at, end_at
    total += (current_end - current_start).total_seconds()
    return total


def _union_seconds_by(rows: list[dict[str, Any]], key: str) -> dict[str, float]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        value = row.get(key)
        if not value:
            continue
        grouped.setdefault(str(value), []).append(row)
    return {value: _union_seconds(group_rows) for value, group_rows in grouped.items()}


def _loads_json(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _row_dict(row: sqlite3.Row) -> dict[str, Any]:
    payload = {key: row[key] for key in row.keys()}
    for key in ("metadata_json",):
        if key in payload:
            payload[key.replace("_json", "")] = _loads_json(payload.pop(key))
    return payload
