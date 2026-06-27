from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from wizztrip.config import SearchConfig
from wizztrip.models import FlightLeg, RouteResult

FILL_GREEN = "C6EFCE"
FILL_ORANGE = "FFEB9C"
FILL_RED = "FFC7CE"

TIME_SEPARATOR = " / "


@dataclass(frozen=True)
class TripScheduleRow:
    destination: str
    leg: str
    date: str
    departure_time: str
    arrival_time: str
    color: str
    is_outbound_side: bool


def _short_city_name(name: str) -> str:
    cleaned = name.replace("\r\n", " ").strip()
    if not cleaned:
        return ""
    if " " in cleaned:
        return cleaned.split()[0]
    return cleaned


def format_destination(code: str, name: str) -> str:
    city = _short_city_name(name) or code
    return f"{code} ({city})"


def format_day(day: date) -> str:
    return f"{day.day} {day.strftime('%b')}"


def outbound_window(config: SearchConfig) -> list[date]:
    return sorted(config.outbound_from + timedelta(days=offset) for offset in range(3))


def return_window(config: SearchConfig) -> list[date]:
    return sorted(config.return_to - timedelta(days=offset) for offset in range(2, -1, -1))


def _flights_on_day(flights: list[FlightLeg], service_day: date) -> list[FlightLeg]:
    return sorted(
        (
            flight
            for flight in flights
            if (flight.service_date or flight.departure_time.date()) == service_day
        ),
        key=lambda flight: flight.departure_time,
    )


def _format_departures(flights: list[FlightLeg]) -> str:
    if not flights:
        return "-"
    return TIME_SEPARATOR.join(flight.departure_time.strftime("%H:%M") for flight in flights)


def _format_arrivals(flights: list[FlightLeg]) -> str:
    if not flights:
        return "-"
    parts: list[str] = []
    for flight in flights:
        if flight.arrival_time is None:
            parts.append("-")
            continue
        label = flight.arrival_time.strftime("%H:%M")
        if flight.arrival_estimated:
            label = f"{label} (est.)"
        parts.append(label)
    return TIME_SEPARATOR.join(parts)


def _show_times_for_outbound_day(config: SearchConfig, day: date, flights: list[FlightLeg]) -> bool:
    if flights:
        return True
    return day == config.outbound_from


def _show_times_for_return_day(config: SearchConfig, day: date, flights: list[FlightLeg]) -> bool:
    if flights:
        return True
    return day == config.return_to


def _times_or_dash(
    flights: list[FlightLeg],
    *,
    show: bool,
    arrival: bool,
) -> str:
    if not show or not flights:
        return "-"
    if arrival:
        return _format_arrivals(flights)
    return _format_departures(flights)


def _latest_return_deadline(config: SearchConfig) -> datetime | None:
    if not config.latest_return:
        return None
    return datetime.combine(config.return_to, config.latest_return)


def _return_landing_late(flights: list[FlightLeg], config: SearchConfig) -> bool:
    deadline = _latest_return_deadline(config)
    if deadline is None:
        return False
    for flight in flights:
        if flight.arrival_time is None:
            continue
        if flight.arrival_time > deadline:
            return True
    return False


def classify_outbound_row_color(config: SearchConfig, day: date) -> str:
    if day == config.outbound_from:
        return FILL_GREEN
    if day in set(outbound_window(config)):
        return FILL_ORANGE
    return FILL_ORANGE


def classify_return_row_color(
    config: SearchConfig,
    day: date,
    flights: list[FlightLeg],
) -> str:
    if day < config.return_to:
        return FILL_ORANGE
    if day == config.return_to:
        if _return_landing_late(flights, config):
            return FILL_RED
        if not flights:
            return FILL_ORANGE
        return FILL_GREEN
    if day in set(return_window(config)):
        return FILL_ORANGE
    return FILL_ORANGE


def build_schedule_rows(result: RouteResult, config: SearchConfig) -> list[TripScheduleRow]:
    if result.error or not result.scan_ok:
        return []

    destination = format_destination(result.destination, result.destination_name)
    rows: list[TripScheduleRow] = []
    first = True

    for day in outbound_window(config):
        day_flights = _flights_on_day(result.outbound_flights, day)
        has_day = day in {item.day for item in result.outbound_days}
        if not day_flights and not has_day:
            continue
        show_times = _show_times_for_outbound_day(config, day, day_flights)
        rows.append(
            TripScheduleRow(
                destination=destination if first else "",
                leg="TO",
                date=format_day(day),
                departure_time=_times_or_dash(day_flights, show=show_times, arrival=False),
                arrival_time=_times_or_dash(day_flights, show=show_times, arrival=True),
                color=classify_outbound_row_color(config, day),
                is_outbound_side=True,
            )
        )
        first = False

    for day in return_window(config):
        day_flights = _flights_on_day(result.return_flights, day)
        has_day = day in {item.day for item in result.return_days}
        if not day_flights and not has_day:
            continue
        show_times = _show_times_for_return_day(config, day, day_flights)
        rows.append(
            TripScheduleRow(
                destination="",
                leg="BACK",
                date=format_day(day),
                departure_time=_times_or_dash(day_flights, show=show_times, arrival=False),
                arrival_time=_times_or_dash(day_flights, show=show_times, arrival=True),
                color=classify_return_row_color(config, day, day_flights),
                is_outbound_side=False,
            )
        )

    return rows


def result_has_timely_anchor_return(result: RouteResult, config: SearchConfig) -> bool:
    if not result.scan_ok:
        return False
    if not config.latest_return:
        return result.round_trip_available
    for flight in result.return_flights:
        day = flight.service_date or flight.departure_time.date()
        if day != config.return_to:
            continue
        if flight.arrival_time and flight.arrival_time.time() <= config.latest_return:
            return True
    return False


def build_trip_schedule_pairs(
    results: list[RouteResult],
    config: SearchConfig,
) -> list[TripScheduleRow]:
    rows: list[TripScheduleRow] = []
    for result in sorted(results, key=lambda item: item.destination):
        if not result.scan_ok:
            continue
        rows.extend(build_schedule_rows(result, config))
    return rows


SCHEDULE_HEADERS = (
    "Destination",
    "Leg",
    "Date",
    "departure_time",
    "arrival_time",
    "Leg",
    "Date",
    "departure_time",
    "arrival_time",
)


def row_to_sheet_cells(row: TripScheduleRow) -> list[str]:
    if row.is_outbound_side:
        return [
            row.destination,
            row.leg,
            row.date,
            row.departure_time,
            row.arrival_time,
            "",
            "",
            "",
            "",
        ]
    return [
        row.destination,
        "",
        "",
        "",
        "",
        row.leg,
        row.date,
        row.departure_time,
        row.arrival_time,
    ]


def render_terminal_table(rows: list[TripScheduleRow]) -> str:
    if not rows:
        return "No matching trips to display."

    headers = SCHEDULE_HEADERS
    sheet_rows = [row_to_sheet_cells(row) for row in rows]
    widths = [len(header) for header in headers]
    for sheet_row in sheet_rows:
        for index, value in enumerate(sheet_row):
            widths[index] = max(widths[index], len(value))

    def fmt_line(cells: list[str]) -> str:
        return "  ".join(cell.ljust(widths[index]) for index, cell in enumerate(cells))

    lines = [fmt_line(list(headers)), "  ".join("-" * width for width in widths)]
    lines.extend(fmt_line(sheet_row) for sheet_row in sheet_rows)
    return "\n".join(lines)


ScheduleRow = TripScheduleRow


def build_all_schedule_rows(
    results: list[RouteResult],
    config: SearchConfig,
) -> list[TripScheduleRow]:
    return build_trip_schedule_pairs(results, config)
