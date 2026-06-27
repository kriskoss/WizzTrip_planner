from __future__ import annotations

import calendar
import os
import sys
from dataclasses import dataclass
from datetime import date, time, timedelta
from typing import Literal

MANUAL_LINE = "← → month | ↑ ↓ day | Enter confirm | Esc cancel"

EditField = Literal["outbound", "return"]


@dataclass
class TripSnapshot:
    origin: str
    outbound_date: date
    return_date: date
    earliest_departure: time | None = None
    latest_return: time | None = None


def clear_screen() -> None:
    if sys.platform == "win32":
        os.system("cls")
    else:
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()


def flush_input() -> None:
    """Drop stray keypresses (e.g. Enter) left in the buffer between prompts."""
    if sys.platform == "win32":
        import msvcrt

        while msvcrt.kbhit():
            msvcrt.getch()
    elif sys.stdin.isatty():
        import termios

        termios.tcflush(sys.stdin, termios.TCIFLUSH)


def _format_time(value: time | None) -> str:
    return value.strftime("%H:%M") if value else "any time"


def _shift_month(current: date, delta: int) -> date:
    month = current.month + delta
    year = current.year
    while month < 1:
        month += 12
        year -= 1
    while month > 12:
        month -= 12
        year += 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(current.day, last_day))


def _apply_key(current: date, key: str) -> date | None:
    if key == "left":
        return _shift_month(current, -1)
    if key == "right":
        return _shift_month(current, 1)
    if key == "up":
        return current + timedelta(days=1)
    if key == "down":
        return current - timedelta(days=1)
    return None


def _read_key_windows() -> str | None:
    import msvcrt

    ch = msvcrt.getch()
    if ch in (b"\x00", b"\xe0"):
        code = ord(msvcrt.getch())
        if code == 0x4B:
            return "left"
        if code == 0x4D:
            return "right"
        if code == 0x48:
            return "up"
        if code == 0x50:
            return "down"
        return None
    if ch in (b"\r", b"\n"):
        return "enter"
    if ch == b"\x1b":
        return "esc"
    return None


def _read_key_unix() -> str | None:
    import readchar

    key = readchar.readkey()
    if key in (readchar.key.ENTER, "\r", "\n"):
        return "enter"
    if key in (readchar.key.ESC, "\x1b"):
        return "esc"
    if key == readchar.key.LEFT:
        return "left"
    if key == readchar.key.RIGHT:
        return "right"
    if key == readchar.key.UP:
        return "up"
    if key == readchar.key.DOWN:
        return "down"
    return None


def draw_trip_screen(
    trip: TripSnapshot,
    *,
    editing: EditField | None = None,
    footer: str = "Enter confirm  ·  Esc cancel",
) -> None:
    clear_screen()
    print("WizzTrip")
    print(MANUAL_LINE)
    print()
    print(f"Station:   {trip.origin}")
    outbound_mark = "  ◀" if editing == "outbound" else ""
    return_mark = "  ◀" if editing == "return" else ""
    print(
        f"Outbound:  {trip.outbound_date.isoformat()}  ({trip.outbound_date.strftime('%a')})"
        f"  from {_format_time(trip.earliest_departure)}{outbound_mark}"
    )
    print(
        f"Return:    {trip.return_date.isoformat()}  ({trip.return_date.strftime('%a')})"
        f"  by {_format_time(trip.latest_return)}{return_mark}"
    )
    print()
    print(footer)


def edit_date(trip: TripSnapshot, field: EditField) -> date:
    """Adjust outbound or return date; trip summary stays on screen."""
    if not sys.stdin.isatty():
        current = trip.outbound_date if field == "outbound" else trip.return_date
        typed = input(f"{field} date [{current.isoformat()}]: ").strip()
        chosen = date.fromisoformat(typed) if typed else current
        if field == "outbound":
            trip.outbound_date = chosen
        else:
            trip.return_date = chosen
        return chosen

    read_key = _read_key_windows if sys.platform == "win32" else _read_key_unix
    initial = trip.outbound_date if field == "outbound" else trip.return_date
    current = initial
    flush_input()
    draw_trip_screen(trip, editing=field)

    while True:
        key = read_key()
        if key == "enter":
            if field == "outbound":
                trip.outbound_date = current
            else:
                trip.return_date = current
            flush_input()
            return current
        if key == "esc":
            if field == "outbound":
                trip.outbound_date = initial
            else:
                trip.return_date = initial
            flush_input()
            return initial

        updated = _apply_key(current, key) if key else None
        if updated is None:
            continue

        current = updated
        if field == "outbound":
            trip.outbound_date = current
        else:
            trip.return_date = current
        draw_trip_screen(trip, editing=field)
