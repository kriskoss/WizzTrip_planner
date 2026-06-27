from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Optional

from wizztrip.models import DayAvailability, FlightLeg, RouteResult
from wizztrip.waw_arrivals import WawArrival

UNAVAILABLE_FARE_TYPES = frozenset({"soldOut", "notAvailable", "unavailable", "noFlights"})


def farechart_entry_bookable(entry: dict[str, Any]) -> bool:
    if entry.get("priceType") in UNAVAILABLE_FARE_TYPES:
        return False
    price_info = entry.get("price") or {}
    amount = price_info.get("amount")
    if amount is None:
        return False
    return float(amount) > 0


def has_bookable_days(days: list[DayAvailability]) -> bool:
    return any(day.price is not None and day.price > 0 for day in days)

def parse_wizz_datetime(value: str) -> datetime:
    cleaned = value.replace("Z", "+00:00")
    if "+" not in cleaned[10:] and cleaned.endswith("T00:00:00"):
        return datetime.fromisoformat(cleaned)
    return datetime.fromisoformat(cleaned)


def parse_farechart_days(
    entries: list[dict[str, Any]] | None,
    date_from: date,
    date_to: date,
) -> list[tuple[date, Optional[float], Optional[str]]]:
    results: list[tuple[date, Optional[float], Optional[str]]] = []
    for entry in entries or []:
        raw_date = entry.get("date")
        if not raw_date:
            continue
        day = parse_wizz_datetime(str(raw_date)).date()
        if day < date_from or day > date_to:
            continue
        if not farechart_entry_bookable(entry):
            continue
        price_info = entry.get("price") or {}
        amount = price_info.get("amount")
        currency = price_info.get("currencyCode")
        results.append((day, float(amount), currency))
    results.sort(key=lambda item: item[0])
    return results


def parse_all_farechart_days(
    entries: list[dict[str, Any]] | None,
) -> list[tuple[date, Optional[float], Optional[str]]]:
    results: list[tuple[date, Optional[float], Optional[str]]] = []
    for entry in entries or []:
        raw_date = entry.get("date")
        if not raw_date:
            continue
        day = parse_wizz_datetime(str(raw_date)).date()
        if not farechart_entry_bookable(entry):
            continue
        price_info = entry.get("price") or {}
        amount = price_info.get("amount")
        currency = price_info.get("currencyCode")
        results.append((day, float(amount), currency))
    results.sort(key=lambda item: item[0])
    return results


def pick_outbound_window(
    available: list[tuple[date, Optional[float], Optional[str]]],
    anchor: date,
    extra_after: int = 2,
) -> list[tuple[date, Optional[float], Optional[str]]]:
    by_day = {day: (price, currency) for day, price, currency in available}
    days = sorted(by_day)
    if anchor in by_day:
        start = days.index(anchor)
        picked = days[start : start + 1 + extra_after]
    else:
        later = [day for day in days if day >= anchor]
        picked = later[: 1 + extra_after]
    return [(day, by_day[day][0], by_day[day][1]) for day in picked]


def pick_return_window(
    available: list[tuple[date, Optional[float], Optional[str]]],
    anchor: date,
    extra_before: int = 2,
) -> list[tuple[date, Optional[float], Optional[str]]]:
    by_day = {day: (price, currency) for day, price, currency in available}
    days = sorted(by_day)
    if anchor in by_day:
        end = days.index(anchor)
        start = max(0, end - extra_before)
        picked = days[start : end + 1]
    else:
        earlier = [day for day in days if day <= anchor]
        picked = earlier[-(1 + extra_before) :]
    return [(day, by_day[day][0], by_day[day][1]) for day in picked]


def parse_timetable_flights(
    entries: list[dict[str, Any]] | None,
    direction: str,
    allowed_days: set[date],
) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for entry in entries or []:
        raw_date = entry.get("departureDate")
        if not raw_date:
            continue
        service_day = parse_wizz_datetime(str(raw_date)).date()
        if service_day not in allowed_days:
            continue

        price_info = entry.get("price") or {}

        for raw_departure in entry.get("departureDates") or []:
            departure = parse_wizz_datetime(str(raw_departure))
            if departure.date() != service_day:
                continue
            parsed.append(
                {
                    "direction": direction,
                    "departure_time": departure,
                    "arrival_time": None,
                    "flight_number": "",
                    "price": price_info.get("amount"),
                    "currency": price_info.get("currencyCode"),
                    "service_date": service_day,
                }
            )
    return parsed


def apply_waw_arrivals(
    flights: list[FlightLeg],
    arrivals: list[WawArrival],
    destination: str,
) -> tuple[list[FlightLeg], int]:
    dest = destination.upper()
    by_day: dict[date, list[WawArrival]] = {}
    for arrival in arrivals:
        if arrival.origin_code != dest:
            continue
        by_day.setdefault(arrival.service_date, []).append(arrival)

    used: set[tuple[date, str, str]] = set()
    updated = 0
    merged: list[FlightLeg] = []

    for leg in flights:
        day = leg.service_date or leg.departure_time.date()
        candidates = [
            item
            for item in by_day.get(day, [])
            if (item.service_date, item.scheduled_time.strftime("%H:%M"), item.flight_number)
            not in used
        ]
        match = _pick_waw_arrival(leg, candidates)
        if not match:
            merged.append(leg)
            continue

        used_key = (
            match.service_date,
            match.scheduled_time.strftime("%H:%M"),
            match.flight_number,
        )
        used.add(used_key)
        updated += 1
        merged.append(
            FlightLeg(
                direction=leg.direction,
                departure_time=leg.departure_time,
                flight_number=match.flight_number or leg.flight_number,
                price=leg.price,
                currency=leg.currency,
                arrival_time=datetime.combine(match.service_date, match.scheduled_time),
                service_date=leg.service_date,
            )
        )
    return merged, updated


def _pick_waw_arrival(leg: FlightLeg, candidates: list[WawArrival]) -> WawArrival | None:
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]

    best: WawArrival | None = None
    best_delta: float | None = None
    for candidate in sorted(candidates, key=lambda item: item.scheduled_time):
        arrival_dt = datetime.combine(candidate.service_date, candidate.scheduled_time)
        if arrival_dt < leg.departure_time:
            continue
        delta = (arrival_dt - leg.departure_time).total_seconds()
        if best is None or best_delta is None or delta < best_delta:
            best = candidate
            best_delta = delta
    return best or candidates[0]


def apply_search_arrivals(
    flights: list[FlightLeg],
    search_flights: list[dict[str, Any]] | None,
) -> tuple[list[FlightLeg], int]:
    lookup: dict[tuple[date, str], dict[str, Any]] = {}
    for flight in search_flights or []:
        raw_dep = flight.get("departureDateTime")
        raw_arr = flight.get("arrivalDateTime")
        if not raw_dep or not raw_arr:
            continue
        departure = parse_wizz_datetime(str(raw_dep))
        lookup[(departure.date(), departure.strftime("%H:%M"))] = flight

    updated = 0
    merged: list[FlightLeg] = []
    for leg in flights:
        key = (
            leg.service_date or leg.departure_time.date(),
            leg.departure_time.strftime("%H:%M"),
        )
        match = lookup.get(key)
        if not match:
            merged.append(
                FlightLeg(
                    direction=leg.direction,
                    departure_time=leg.departure_time,
                    flight_number=leg.flight_number,
                    price=leg.price,
                    currency=leg.currency,
                    arrival_time=None,
                    service_date=leg.service_date,
                )
            )
            continue
        updated += 1
        merged.append(
            FlightLeg(
                direction=leg.direction,
                departure_time=leg.departure_time,
                flight_number=str(match.get("flightNumber") or leg.flight_number or ""),
                price=leg.price,
                currency=leg.currency,
                arrival_time=parse_wizz_datetime(str(match["arrivalDateTime"])),
                service_date=leg.service_date,
            )
        )
    return merged, updated


def parse_search_flights(
    flights: list[dict[str, Any]] | None,
    direction: str,
    allowed_days: set[date] | None = None,
) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for flight in flights or []:
        raw_dep = flight.get("departureDateTime")
        raw_arr = flight.get("arrivalDateTime")
        if not raw_dep or not raw_arr:
            continue
        departure = parse_wizz_datetime(str(raw_dep))
        service_day = departure.date()
        if allowed_days is not None and service_day not in allowed_days:
            continue

        price: float | None = None
        currency: str | None = None
        fares = flight.get("fares") or []
        if fares:
            basic = next((f for f in fares if f.get("bundle") == "basic"), fares[0])
            price_info = basic.get("discountedPrice") or basic.get("fullBasePrice") or {}
            amount = price_info.get("amount")
            price = float(amount) if amount is not None else None
            currency = price_info.get("currencyCode")

        parsed.append(
            {
                "direction": direction,
                "departure_time": departure,
                "arrival_time": parse_wizz_datetime(str(raw_arr)),
                "flight_number": flight.get("flightNumber") or "",
                "price": price,
                "currency": currency,
                "service_date": service_day,
            }
        )
    return parsed


def attach_day_prices(
    flights: list[FlightLeg],
    days: list[DayAvailability],
) -> list[FlightLeg]:
    by_day = {day.day: day for day in days}
    updated: list[FlightLeg] = []
    for flight in flights:
        day_info = by_day.get(flight.service_date or flight.departure_time.date())
        if day_info and flight.price is None and day_info.price is not None:
            updated.append(
                FlightLeg(
                    direction=flight.direction,
                    departure_time=flight.departure_time,
                    flight_number=flight.flight_number,
                    price=day_info.price,
                    currency=day_info.currency,
                    arrival_time=flight.arrival_time,
                    service_date=flight.service_date,
                )
            )
        else:
            updated.append(flight)
    return updated


def destinations_from_map(map_data: dict[str, Any], origin: str) -> dict[str, str]:
    names: dict[str, str] = {}
    for city in map_data.get("cities") or []:
        code = str(city.get("iata") or "").upper()
        short_name = str(city.get("shortName") or code).replace("\r\n", " ").strip()
        names[code] = short_name

    destinations: dict[str, str] = {}
    for city in map_data.get("cities") or []:
        if str(city.get("iata") or "").upper() != origin:
            continue
        for connection in city.get("connections") or []:
            dest = str(connection.get("iata") or "").upper()
            if not dest or dest == origin:
                continue
            if not connection.get("isDirectFlight"):
                continue
            destinations[dest] = names.get(dest, dest)
    return dict(sorted(destinations.items()))


def origin_fare_finder_slug(map_data: dict[str, Any], origin: str) -> str:
    for city in map_data.get("cities") or []:
        if str(city.get("iata") or "").upper() != origin.upper():
            continue
        name = str(city.get("shortName") or origin).replace("\r\n", " ").strip()
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        return slug or origin.lower()
    return origin.lower()


def _price_amount(price_info: dict[str, Any] | None) -> float | None:
    if not price_info:
        return None
    amount = price_info.get("amount")
    return float(amount) if amount is not None else None


def parse_smart_search_items(
    items: list[dict[str, Any]] | None,
    destination_names: dict[str, str],
    outbound: date,
    ret: date,
) -> list[RouteResult]:
    results: list[RouteResult] = []
    for item in items or []:
        destination = str(item.get("arrivalStation") or "").upper()
        if not destination:
            continue

        outbound_leg = item.get("outboundFlight") or {}
        return_leg = item.get("inboundFlight") or {}
        raw_outbound = outbound_leg.get("std")
        raw_return = return_leg.get("std")
        if not raw_outbound or not raw_return:
            continue

        currency = str(
            item.get("currencyCode")
            or (item.get("regularPrice") or {}).get("currencyCode")
            or outbound_leg.get("currencyCode")
            or ""
        )
        total_price = _price_amount(item.get("regularPrice"))
        outbound_price = _price_amount(outbound_leg.get("regularPrice")) or total_price
        return_price = _price_amount(return_leg.get("regularPrice"))

        outbound_departure = parse_wizz_datetime(str(raw_outbound))
        return_departure = parse_wizz_datetime(str(raw_return))

        results.append(
            RouteResult(
                destination=destination,
                destination_name=destination_names.get(destination, destination),
                outbound_days=[
                    DayAvailability(
                        day=outbound,
                        price=outbound_price,
                        currency=currency or None,
                    )
                ],
                return_days=[
                    DayAvailability(
                        day=ret,
                        price=return_price,
                        currency=currency or None,
                    )
                ],
                outbound_flights=[
                    FlightLeg(
                        direction="outbound",
                        departure_time=outbound_departure,
                        flight_number="",
                        price=outbound_price,
                        currency=currency or None,
                        service_date=outbound,
                    )
                ],
                return_flights=[
                    FlightLeg(
                        direction="return",
                        departure_time=return_departure,
                        flight_number="",
                        price=return_price,
                        currency=currency or None,
                        service_date=ret,
                    )
                ],
            )
        )

    results.sort(
        key=lambda route: (
            route.outbound_days[0].price is None,
            route.outbound_days[0].price or 0,
            route.destination,
        )
    )
    return results
