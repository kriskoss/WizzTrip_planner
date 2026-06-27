from __future__ import annotations

from datetime import date, time, timedelta
from pathlib import Path

import click

from wizztrip.config import SearchConfig
from wizztrip.date_input import TripSnapshot, clear_screen, draw_trip_screen, edit_date, flush_input
from wizztrip.session import load_session, save_session, session_date, session_time


def _parse_date(value: str, label: str) -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise click.BadParameter(f"{label}: use YYYY-MM-DD (e.g. 2026-07-01)") from exc


def _parse_destinations(value: str) -> list[str]:
    cleaned = value.strip()
    if not cleaned:
        return []
    return [code.strip().upper() for code in cleaned.replace(",", " ").split() if code.strip()]


def _parse_time(value: str, label: str) -> time | None:
    cleaned = value.strip()
    if not cleaned:
        return None
    parts = cleaned.split(":")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise click.BadParameter(f"{label}: use HH:MM (e.g. 08:30) or Enter for no limit")
    hour, minute = int(parts[0]), int(parts[1])
    if hour > 23 or minute > 59:
        raise click.BadParameter(f"{label}: hour must be 0-23, minute 0-59")
    return time(hour, minute)


def _ask_line(prompt: str, default: str = "") -> str:
    flush_input()
    suffix = f" [{default}]" if default else ""
    value = input(f"{prompt}{suffix}: ").strip()
    flush_input()
    return value if value else default


def _ask_yes_no(prompt: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    raw = input(f"{prompt} ({hint}): ").strip().lower()
    if not raw:
        return default
    return raw in ("y", "yes")


def _prompt_time(trip: TripSnapshot, label: str, field: str, default: time | None) -> time | None:
    draw_trip_screen(trip, footer=f"{label} (HH:MM, Enter = no limit)")
    default_text = default.strftime("%H:%M") if default else ""
    raw = _ask_line("Time", default_text)
    if not raw:
        parsed = None
    else:
        parsed = _parse_time(raw, label)
    if field == "earliest":
        trip.earliest_departure = parsed
    else:
        trip.latest_return = parsed
    return parsed


def prompt_search_config(defaults: SearchConfig | None = None) -> SearchConfig:
    """Ask for trip parameters in the terminal."""
    session = load_session()
    d = defaults
    today = date.today()

    outbound_default = (
        session_date(session, "outbound_date")
        or (d.outbound_from if d else today + timedelta(days=7))
    )
    return_default = (
        session_date(session, "return_date")
        or (d.return_from if d else outbound_default + timedelta(days=7))
    )

    trip = TripSnapshot(
        origin=str(session.get("origin") or (d.origin if d else "WAW")).upper(),
        outbound_date=outbound_default,
        return_date=return_default,
        earliest_departure=session_time(session, "earliest_departure")
        or (d.earliest_departure if d else None),
        latest_return=session_time(session, "latest_return")
        or (d.latest_return if d else None),
    )

    draw_trip_screen(trip, footer="Departure airport (IATA)")
    trip.origin = _ask_line("Station", trip.origin).upper()

    edit_date(trip, "outbound")
    edit_date(trip, "return")
    if trip.return_date < trip.outbound_date:
        raise click.ClickException("Return date must be on or after outbound date.")

    _prompt_time(trip, "Earliest take-off", "earliest", trip.earliest_departure)
    _prompt_time(trip, "Latest return", "latest", trip.latest_return)

    dest_default = session.get("destinations") or (d.destinations if d and d.destinations else [])
    draw_trip_screen(trip, footer="Destinations (comma-separated, empty = all)")
    dest_raw = _ask_line("Destinations", ",".join(dest_default) if dest_default else "")
    destinations = _parse_destinations(dest_raw)

    limit_default = session.get("limit") or (d.limit if d else None)
    draw_trip_screen(trip, footer="Limit to first N destinations (empty = no limit)")
    limit_raw = _ask_line("Limit", str(limit_default) if limit_default else "")
    limit_hint = limit_raw.strip()

    draw_trip_screen(trip, footer="")
    anywhere = _ask_yes_no(
        "Use fare-finder Anywhere (one search for all destinations)?",
        default=bool(d and d.anywhere),
    )
    browser_times = _ask_yes_no(
        "Load dep/arr times from wizzair.com booking pages?",
        default=bool(d.browser_times) if d else True,
    )

    draw_trip_screen(
        trip,
        footer="Destinations: "
        + ("all" if not destinations else ", ".join(destinations)),
    )
    print()
    if not _ask_yes_no("Start scan?", default=True):
        raise click.Abort()

    save_session(
        {
            "origin": trip.origin,
            "outbound_date": trip.outbound_date.isoformat(),
            "earliest_departure": (
                trip.earliest_departure.strftime("%H:%M") if trip.earliest_departure else None
            ),
            "return_date": trip.return_date.isoformat(),
            "latest_return": (
                trip.latest_return.strftime("%H:%M") if trip.latest_return else None
            ),
            "destinations": destinations,
            "limit": int(limit_hint) if limit_hint.isdigit() else None,
        }
    )

    clear_screen()

    return SearchConfig(
        origin=trip.origin,
        outbound_from=trip.outbound_date,
        outbound_to=trip.outbound_date,
        return_from=trip.return_date,
        return_to=trip.return_date,
        destinations=destinations,
        delay_seconds=d.delay_seconds if d else 2,
        headless=d.headless if d else True,
        output_dir=d.output_dir if d else Path("output"),
        browser_times=browser_times,
        anywhere=anywhere,
        limit=int(limit_hint) if limit_hint.isdigit() else None,
        earliest_departure=trip.earliest_departure,
        latest_return=trip.latest_return,
    )
