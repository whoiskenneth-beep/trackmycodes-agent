"""Claude Code hook bridge.

Claude Code can run a command on lifecycle events, passing a JSON payload on
stdin. This module turns those events into TrackMyCodes "waiting" markers so the
dashboard reports *genuine* waiting time — an approval/confirmation prompt, or an
idle "waiting for your input" notification — and clears it the instant Claude
resumes.

The markers are emitted with ``source="hook"`` and **no** ``session_id`` so they
record a queryable signal without inflating any source's tracked duration. The
polling ``watch-waiting`` watcher reads the most recent marker to decide whether
Claude is parked (see ``waiting_watcher.last_recent_work_event``):

* ``Notification`` while a permission/approval prompt is up  -> ``approval_prompt``
* ``Notification`` while idle waiting for the user's input    -> ``waiting_for_user``
* ``UserPromptSubmit`` / ``PostToolUse`` / ``Stop`` / ``SessionEnd`` -> ``resumed``

A ``resumed`` marker newer than the prompt marker supersedes it, so waiting time
stops accruing the moment the user responds rather than lingering for the full
waiting window.

Wire it into ``~/.claude/settings.json`` with ``scripts/install-claude-hooks``.
"""

from __future__ import annotations

import json
from typing import Callable

# Substrings that mark a Notification as an approval/confirmation/permission
# prompt rather than a generic "waiting for your input" idle nudge.
APPROVAL_HINTS = ("permission", "approve", "approval", "confirm", "allow", "grant")

# Hook events that mean Claude is active again (the user responded or a tool ran
# after approval). Any of these clears an outstanding waiting marker.
RESUME_EVENTS = frozenset(
    {"UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "SessionEnd"}
)


def reason_for_hook(event: str, message: str) -> str | None:
    """Map a Claude Code hook event to a TrackMyCodes waiting reason.

    Returns ``None`` for events that should not record a marker.
    """
    if event == "Notification":
        low = (message or "").lower()
        if any(hint in low for hint in APPROVAL_HINTS):
            return "approval_prompt"
        return "waiting_for_user"
    if event in RESUME_EVENTS:
        return "resumed"
    return None


def run_claude_hook(stdin_text: str, sink_factory: Callable[[], object] | None = None) -> int:
    """Read one Claude Code hook payload and emit the matching marker.

    Never raises: a hook must not break the agent it is attached to. Unknown or
    irrelevant events are ignored. ``sink_factory`` is injectable for tests.
    """
    try:
        data = json.loads(stdin_text or "{}")
    except (json.JSONDecodeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}

    event = str(data.get("hook_event_name") or "").strip()
    reason = reason_for_hook(event, str(data.get("message") or ""))
    if reason is None:
        return 0

    if sink_factory is None:
        try:
            from .cli import EventSink
        except Exception:
            return 0
        sink_factory = EventSink

    project_path = data.get("cwd")
    try:
        sink = sink_factory()
    except Exception:
        return 0
    try:
        sink.emit(
            {
                "type": "heartbeat",
                # No session_id on purpose: this is a marker, not an interval.
                "source": "hook",
                "agent": "claude",
                "project_path": str(project_path) if project_path else None,
                "metadata": {"reason": reason, "hook_event": event},
            }
        )
    except Exception:
        pass
    finally:
        try:
            sink.close()
        except Exception:
            pass
    return 0
