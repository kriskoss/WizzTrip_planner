from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from wizztrip.models import DayAvailability, FlightLeg, RouteResult

HISTORY_FILE = Path("output/wizztrip_history.json")


def _route_key(origin: str, destination: str) -> str:
    return f"{origin.upper()}:{destination.upper()}"


def _flight_key(flight: FlightLeg) -> str:
    service = flight.service_date.isoformat() if flight.service_date else flight.departure_time.date().isoformat()
    arrival = flight.arrival_time.isoformat() if flight.arrival_time else ""
    return (
        f"{flight.direction}:{service}:{flight.flight_number}:"
        f"{flight.departure_time.isoformat()}:{arrival}"
    )


def _flight_to_dict(flight: FlightLeg) -> dict[str, Any]:
    return {
        "direction": flight.direction,
        "service_date": (
            flight.service_date.isoformat()
            if flight.service_date
            else flight.departure_time.date().isoformat()
        ),
        "flight_number": flight.flight_number,
        "departure_time": flight.departure_time.isoformat(),
        "arrival_time": flight.arrival_time.isoformat() if flight.arrival_time else None,
        "arrival_estimated": flight.arrival_estimated,
        "price": flight.price,
        "currency": flight.currency,
    }


def _flight_from_dict(data: dict[str, Any]) -> FlightLeg:
    dep = datetime.fromisoformat(data["departure_time"])
    raw_arr = data.get("arrival_time")
    arr = datetime.fromisoformat(raw_arr) if raw_arr else None
    service_raw = data.get("service_date")
    return FlightLeg(
        direction=data["direction"],
        departure_time=dep,
        flight_number=data.get("flight_number") or "",
        price=data.get("price"),
        currency=data.get("currency"),
        arrival_time=arr,
        service_date=date.fromisoformat(service_raw) if service_raw else dep.date(),
        arrival_estimated=bool(data.get("arrival_estimated", False)),
    )


def _day_to_dict(day: DayAvailability) -> dict[str, Any]:
    return {
        "date": day.day.isoformat(),
        "price": day.price,
        "currency": day.currency,
    }


def _day_from_dict(data: dict[str, Any]) -> DayAvailability:
    return DayAvailability(
        day=date.fromisoformat(data["date"]),
        price=data.get("price"),
        currency=data.get("currency"),
    )


def load_history(path: Path = HISTORY_FILE) -> dict[str, Any]:
    if not path.exists():
        return {"routes": {}}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"routes": {}}


def save_history(history: dict[str, Any], path: Path = HISTORY_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(history, indent=2), encoding="utf-8")


def merge_result_from_history(result: RouteResult, origin: str, history: dict[str, Any]) -> None:
    if not result.scan_ok:
        return

    entry = history.get("routes", {}).get(_route_key(origin, result.destination))
    if not entry:
        return

    day_out = {day.day.isoformat() for day in result.outbound_days}
    for item in entry.get("outbound_days", []):
        if item["date"] not in day_out:
            result.outbound_days.append(_day_from_dict(item))
            day_out.add(item["date"])

    day_ret = {day.day.isoformat() for day in result.return_days}
    for item in entry.get("return_days", []):
        if item["date"] not in day_ret:
            result.return_days.append(_day_from_dict(item))
            day_ret.add(item["date"])

    result.outbound_days.sort(key=lambda item: item.day)
    result.return_days.sort(key=lambda item: item.day)


def update_history(
    history: dict[str, Any],
    results: list[RouteResult],
    origin: str,
) -> None:
    routes = history.setdefault("routes", {})
    now = datetime.now().isoformat(timespec="seconds")

    for result in results:
        if not result.scan_ok:
            continue

        key = _route_key(origin, result.destination)
        existing = routes.get(key, {})

        outbound_map = {
            _flight_key(_flight_from_dict(item)): item
            for item in existing.get("outbound_flights", [])
        }
        return_map = {
            _flight_key(_flight_from_dict(item)): item
            for item in existing.get("return_flights", [])
        }

        for flight in result.outbound_flights:
            outbound_map[_flight_key(flight)] = _flight_to_dict(flight)
        for flight in result.return_flights:
            return_map[_flight_key(flight)] = _flight_to_dict(flight)

        day_out = {item["date"]: item for item in existing.get("outbound_days", [])}
        day_ret = {item["date"]: item for item in existing.get("return_days", [])}
        for day in result.outbound_days:
            day_out[day.day.isoformat()] = _day_to_dict(day)
        for day in result.return_days:
            day_ret[day.day.isoformat()] = _day_to_dict(day)

        routes[key] = {
            "destination_name": result.destination_name,
            "updated_at": now,
            "outbound_days": sorted(day_out.values(), key=lambda item: item["date"]),
            "return_days": sorted(day_ret.values(), key=lambda item: item["date"]),
            "outbound_flights": list(outbound_map.values()),
            "return_flights": list(return_map.values()),
            "error": result.error,
        }

    history["updated_at"] = now
