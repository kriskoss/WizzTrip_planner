from __future__ import annotations

import json
from datetime import date, time
from pathlib import Path
from typing import Any

SESSION_FILE = Path(".wizztrip_session.json")


def _parse_time(value: str | None) -> time | None:
    if not value:
        return None
    hour, minute = value.split(":")
    return time(int(hour), int(minute))


def load_session(path: Path = SESSION_FILE) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_session(data: dict[str, Any], path: Path = SESSION_FILE) -> None:
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def session_date(session: dict[str, Any], key: str, fallback: date | None = None) -> date | None:
    raw = session.get(key)
    if raw:
        return date.fromisoformat(str(raw))
    return fallback


def session_time(session: dict[str, Any], key: str) -> time | None:
    raw = session.get(key)
    if raw is None or raw == "":
        return None
    return _parse_time(str(raw))
