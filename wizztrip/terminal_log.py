from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any, Optional

from wizztrip.models import DayAvailability, FlightLeg, RouteResult

LogFn = Callable[[str, int], None]


def _price_label(price: Optional[float], currency: Optional[str]) -> str:
    if price is None:
        return "n/a"
    if price == 0:
        return f"0 {currency or ''}".strip()
    return f"{price:.0f} {currency or ''}".strip()


def format_days(label: str, days: list[DayAvailability]) -> str:
    if not days:
        return f"{label}: (none)"
    parts = [f"{d.day.isoformat()} {_price_label(d.price, d.currency)}" for d in days]
    return f"{label} ({len(days)}): " + ", ".join(parts)


def format_flight(flight: FlightLeg) -> str:
    service = flight.service_date or flight.departure_time.date()
    dep = flight.departure_time.strftime("%H:%M")
    if flight.arrival_time is not None:
        time_label = f"{dep}->{flight.arrival_time.strftime('%H:%M')}"
    else:
        time_label = dep
    return (
        f"{flight.flight_number or '?'} {service.isoformat()} "
        f"{time_label} ({_price_label(flight.price, flight.currency)})"
    )


def format_flights(label: str, flights: list[FlightLeg]) -> str:
    if not flights:
        return f"{label}: (none)"
    return f"{label} ({len(flights)}): " + "; ".join(format_flight(f) for f in flights)


def api_slug(url: str) -> str:
    if "/Api/" not in url:
        return url
    return url.split("/Api/")[-1].split("?")[0]


def summarize_farechart(data: dict[str, Any]) -> str:
    outbound = len(data.get("outboundFlights") or [])
    ret = len(data.get("returnFlights") or [])
    return f"{outbound} outbound + {ret} return price rows"


def summarize_timetable(data: dict[str, Any]) -> str:
    outbound = data.get("outboundFlights") or []
    ret = data.get("returnFlights") or []
    outbound_times = sum(len(row.get("departureDates") or []) for row in outbound)
    return_times = sum(len(row.get("departureDates") or []) for row in ret)
    return f"{outbound_times} outbound + {return_times} return take-off times"


def summarize_search(data: dict[str, Any]) -> str:
    outbound = len(data.get("outboundFlights") or [])
    ret = len(data.get("returnFlights") or [])
    return f"{outbound} outbound + {ret} return flight rows"


class ScanLogger:
    def __init__(self, emit: LogFn | None) -> None:
        self._emit = emit

    def line(self, message: str, indent: int = 0) -> None:
        if self._emit:
            self._emit(message, indent)

    def section(self, message: str) -> None:
        self.line(message, 0)

    def detail(self, message: str) -> None:
        self.line(message, 1)

    def subdetail(self, message: str) -> None:
        self.line(message, 2)

    def ok(self, message: str, indent: int = 1) -> None:
        self.line(f"[OK] {message}", indent)

    def warn(self, message: str, indent: int = 1) -> None:
        self.line(f"[!!] {message}", indent)

    def fail(self, message: str, indent: int = 1) -> None:
        self.line(f"[FAIL] {message}", indent)

    def waiting(self, message: str, indent: int = 1) -> None:
        self.line(f"[..] {message}", indent)

    def route_header(self, index: int, total: int, origin: str, code: str, name: str) -> None:
        self.section(f"[{index}/{total}] {origin} -> {code} ({name})")

    def route_summary(self, result: RouteResult) -> None:
        self.detail(format_days("Outbound dates", result.outbound_days))
        self.detail(format_days("Return dates", result.return_days))
        self.detail(format_flights("Outbound flights", result.outbound_flights))
        self.detail(format_flights("Return flights", result.return_flights))
        if result.error:
            self.fail(result.error)
        elif result.round_trip_available:
            self.ok("Round trip available in window")
        else:
            self.warn("No round trip in window")
