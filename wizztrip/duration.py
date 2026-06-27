from __future__ import annotations

import json
import math
from datetime import timedelta
from pathlib import Path
from typing import Any

from wizztrip.models import FlightLeg, RouteResult

DURATION_CACHE = Path("output/route_durations.json")
CRUISE_KMH = 800.0
BLOCK_MINUTES = 25


def _route_key(origin: str, destination: str) -> str:
    return f"{origin.upper()}:{destination.upper()}"


def round_up_to_5(minutes: int) -> int:
    return max(5, ((minutes + 4) // 5) * 5)


def _flight_block_minutes(flight: FlightLeg) -> int | None:
    if flight.arrival_time is None or flight.arrival_estimated:
        return None
    delta = flight.arrival_time - flight.departure_time
    minutes = int(delta.total_seconds() // 60)
    return minutes if minutes > 0 else None


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def coords_from_map(map_data: dict[str, Any]) -> dict[str, tuple[float, float]]:
    coords: dict[str, tuple[float, float]] = {}
    for city in map_data.get("cities") or []:
        code = str(city.get("iata") or "").upper()
        lat = city.get("latitude")
        lon = city.get("longitude")
        if code and lat is not None and lon is not None:
            coords[code] = (float(lat), float(lon))
    return coords


def distance_duration_minutes(
    origin: str,
    destination: str,
    coords: dict[str, tuple[float, float]],
) -> int:
    start = coords.get(origin.upper())
    end = coords.get(destination.upper())
    if not start or not end:
        return round_up_to_5(120)
    km = _haversine_km(start[0], start[1], end[0], end[1])
    airborne = (km / CRUISE_KMH) * 60.0
    return round_up_to_5(int(airborne + BLOCK_MINUTES))


def load_duration_cache(path: Path = DURATION_CACHE) -> dict[str, int]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {str(key): int(value) for key, value in raw.items()}
    except (json.JSONDecodeError, OSError, TypeError, ValueError):
        return {}


def save_duration_cache(cache: dict[str, int], path: Path = DURATION_CACHE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(sorted(cache.items())), indent=2), encoding="utf-8")


def _collect_known_durations(
    results: list[RouteResult],
    origin: str,
) -> dict[str, list[int]]:
    samples: dict[str, list[int]] = {}
    for result in results:
        for flight in result.outbound_flights + result.return_flights:
            minutes = _flight_block_minutes(flight)
            if minutes is None:
                continue
            if flight.direction == "outbound":
                key = _route_key(origin, result.destination)
            else:
                key = _route_key(result.destination, origin)
            samples.setdefault(key, []).append(minutes)
    return samples


def resolve_route_duration(
    origin: str,
    destination: str,
    *,
    samples: list[int] | None,
    cache: dict[str, int],
    coords: dict[str, tuple[float, float]],
) -> int:
    key = _route_key(origin, destination)
    if samples:
        duration = round_up_to_5(int(sum(samples) / len(samples)))
    elif key in cache:
        duration = cache[key]
    else:
        duration = distance_duration_minutes(origin, destination, coords)
    cache[key] = duration
    return duration


def enrich_route_arrivals(
    result: RouteResult,
    origin: str,
    map_data: dict[str, Any],
    *,
    cache_path: Path = DURATION_CACHE,
) -> None:
    coords = coords_from_map(map_data)
    cache = load_duration_cache(cache_path)
    sample_map = _collect_known_durations([result], origin)

    for flight in result.outbound_flights + result.return_flights:
        if flight.arrival_time is not None:
            continue
        if flight.direction == "outbound":
            leg_origin, leg_dest = origin, result.destination
        else:
            leg_origin, leg_dest = result.destination, origin
        key = _route_key(leg_origin, leg_dest)
        duration = resolve_route_duration(
            leg_origin,
            leg_dest,
            samples=sample_map.get(key),
            cache=cache,
            coords=coords,
        )
        flight.arrival_time = flight.departure_time + timedelta(minutes=duration)
        flight.arrival_estimated = True

    save_duration_cache(cache, cache_path)


def enrich_arrival_times(
    results: list[RouteResult],
    origin: str,
    map_data: dict[str, Any],
    *,
    cache_path: Path = DURATION_CACHE,
) -> None:
    coords = coords_from_map(map_data)
    cache = load_duration_cache(cache_path)
    sample_map = _collect_known_durations(results, origin)

    for samples in sample_map.values():
        if not samples:
            continue
        # cache updated per key inside resolve_route_duration

    for result in results:
        for flight in result.outbound_flights + result.return_flights:
            if flight.arrival_time is not None:
                continue
            if flight.direction == "outbound":
                leg_origin, leg_dest = origin, result.destination
            else:
                leg_origin, leg_dest = result.destination, origin
            key = _route_key(leg_origin, leg_dest)
            duration = resolve_route_duration(
                leg_origin,
                leg_dest,
                samples=sample_map.get(key),
                cache=cache,
                coords=coords,
            )
            flight.arrival_time = flight.departure_time + timedelta(minutes=duration)
            flight.arrival_estimated = True

    save_duration_cache(cache, cache_path)
