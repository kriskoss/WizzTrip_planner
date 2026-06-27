from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time
from pathlib import Path
from typing import Any

import yaml


@dataclass
class SearchConfig:
    origin: str
    outbound_from: date
    outbound_to: date
    return_from: date
    return_to: date
    destinations: list[str]
    delay_seconds: float
    headless: bool
    output_dir: Path
    waw_arrivals: bool = True
    browser_times: bool = True
    anywhere: bool = False
    all_routes: bool = False
    limit: int | None = None
    earliest_departure: time | None = None
    latest_return: time | None = None

    @property
    def outbound_date(self) -> date:
        return self.outbound_from

    @property
    def return_date(self) -> date:
        return self.return_from

    @classmethod
    def load(cls, path: Path) -> "SearchConfig":
        raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
        outbound_from = date.fromisoformat(
            str(raw.get("outbound_date") or raw.get("outbound_from"))
        )
        outbound_to = date.fromisoformat(
            str(raw.get("outbound_date") or raw.get("outbound_to") or outbound_from)
        )
        return_from = date.fromisoformat(str(raw.get("return_date") or raw.get("return_from")))
        return_to = date.fromisoformat(
            str(raw.get("return_date") or raw.get("return_to") or return_from)
        )

        earliest = raw.get("earliest_departure")
        latest = raw.get("latest_return")

        return cls(
            origin=str(raw.get("origin", "WAW")).upper(),
            outbound_from=outbound_from,
            outbound_to=outbound_to,
            return_from=return_from,
            return_to=return_to,
            destinations=[d.upper() for d in raw.get("destinations") or []],
            delay_seconds=float(raw.get("delay_seconds", 5)),
            headless=bool(raw.get("headless", True)),
            waw_arrivals=bool(raw.get("waw_arrivals", True)),
            browser_times=bool(raw.get("browser_times", True)),
            anywhere=bool(raw.get("anywhere", False)),
            all_routes=bool(raw.get("all_routes", False)),
            output_dir=Path(raw.get("output_dir", "output")),
            limit=None,
            earliest_departure=_parse_optional_time(earliest),
            latest_return=_parse_optional_time(latest),
        )


def _parse_optional_time(value: Any) -> time | None:
    if value is None or value == "":
        return None
    text = str(value)
    hour, minute = text.split(":")
    return time(int(hour), int(minute))
