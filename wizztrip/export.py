from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from wizztrip.config import SearchConfig
from wizztrip.models import RouteResult
from wizztrip.schedule_table import (
    FILL_GREEN,
    FILL_ORANGE,
    FILL_RED,
    SCHEDULE_HEADERS,
    build_trip_schedule_pairs,
    row_to_sheet_cells,
)

HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
HEADER_FONT = Font(bold=True, color="FFFFFF")
ROW_FILLS = {
    FILL_GREEN: PatternFill("solid", fgColor=FILL_GREEN),
    FILL_ORANGE: PatternFill("solid", fgColor=FILL_ORANGE),
    FILL_RED: PatternFill("solid", fgColor=FILL_RED),
}


def _format_days(days, primary_index: int = 0) -> str:
    if not days:
        return ""
    parts: list[str] = []
    for index, day in enumerate(days):
        label = day.day.isoformat()
        if day.price is not None:
            label += f" ({day.price:.0f} {day.currency or ''})".strip()
        if index == primary_index:
            label = f"*{label}*"
        parts.append(label)
    return ", ".join(parts)


def _format_flights(flights) -> str:
    if not flights:
        return ""
    parts = []
    for flight in flights:
        dep = flight.departure_time.strftime("%H:%M")
        if flight.arrival_time is not None:
            arr = flight.arrival_time.strftime("%H:%M")
            if flight.arrival_estimated:
                arr += " (est.)"
            parts.append(
                f"{flight.flight_number} {dep}->{arr}"
            )
        else:
            parts.append(f"{flight.flight_number} {dep}")
    return "; ".join(parts)


def export_excel(results: list[RouteResult], config: SearchConfig, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()

    schedule = wb.active
    schedule.title = "Trip schedule"
    schedule.append(list(SCHEDULE_HEADERS))
    for cell in schedule[1]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL

    rows = build_trip_schedule_pairs(results, config)
    row_index = 2
    for row in rows:
        row_fill = ROW_FILLS[row.color]
        schedule.append(row_to_sheet_cells(row))
        for cell in schedule[row_index]:
            cell.fill = row_fill
        row_index += 1

    legend_row = row_index + 1
    schedule.cell(
        legend_row,
        1,
        "Green = anchor dates with return landing by limit | Orange = other dates in window | "
        "Red = return landing after limit on anchor return date",
    )

    schedule.column_dimensions["A"].width = 22
    schedule.column_dimensions["B"].width = 8
    schedule.column_dimensions["C"].width = 12
    schedule.column_dimensions["D"].width = 14
    schedule.column_dimensions["E"].width = 16
    schedule.column_dimensions["F"].width = 8
    schedule.column_dimensions["G"].width = 12
    schedule.column_dimensions["H"].width = 14
    schedule.column_dimensions["I"].width = 16

    summary = wb.create_sheet("Summary")
    summary_headers = [
        "Destination",
        "City",
        "Round trip in range",
        "Earliest outbound",
        "Other outbound dates",
        "Latest return",
        "Other return dates",
        "Outbound flights (times)",
        "Return flights (times)",
        "Notes",
    ]
    summary.append(summary_headers)
    highlight = PatternFill("solid", fgColor="FFF2CC")
    bold = Font(bold=True)

    for result in results:
        summary.append(
            [
                result.destination,
                result.destination_name,
                "Yes" if result.round_trip_available else "No",
                result.earliest_outbound.day.isoformat() if result.earliest_outbound else "",
                _format_days(result.outbound_days[1:], -1) if len(result.outbound_days) > 1 else "",
                result.latest_return.day.isoformat() if result.latest_return else "",
                _format_days(result.return_days[:-1], -1) if len(result.return_days) > 1 else "",
                _format_flights(result.outbound_flights),
                _format_flights(result.return_flights),
                result.error or "",
            ]
        )

    for cell in summary[1]:
        cell.font = bold
        cell.fill = highlight
    for col in range(1, len(summary_headers) + 1):
        summary.column_dimensions[get_column_letter(col)].width = 22
    summary.column_dimensions["J"].width = 30

    details = wb.create_sheet("Daily availability")
    details.append(
        [
            "Destination",
            "Direction",
            "Date",
            "Price",
            "Currency",
            "Primary date",
        ]
    )
    for cell in details[1]:
        cell.font = bold
        cell.fill = highlight

    for result in results:
        for index, day in enumerate(result.outbound_days):
            details.append(
                [
                    result.destination,
                    "outbound",
                    day.day.isoformat(),
                    day.price,
                    day.currency,
                    "earliest" if index == 0 else "",
                ]
            )
        for index, day in enumerate(result.return_days):
            details.append(
                [
                    result.destination,
                    "return",
                    day.day.isoformat(),
                    day.price,
                    day.currency,
                    "latest" if index == len(result.return_days) - 1 else "",
                ]
            )

    flights_sheet = wb.create_sheet("Flight times")
    flights_sheet.append(
        [
            "Destination",
            "Direction",
            "Service date",
            "Flight",
            "Take-off",
            "Landing",
            "Price",
            "Currency",
        ]
    )
    for cell in flights_sheet[1]:
        cell.font = bold
        cell.fill = highlight

    for result in results:
        for flight in result.outbound_flights + result.return_flights:
            flights_sheet.append(
                [
                    result.destination,
                    flight.direction,
                    (flight.service_date or flight.departure_time.date()).isoformat(),
                    flight.flight_number,
                    flight.departure_time.strftime("%Y-%m-%d %H:%M"),
                    flight.arrival_time.strftime("%Y-%m-%d %H:%M")
                    + (" (est.)" if flight.arrival_estimated else "")
                    if flight.arrival_time
                    else "",
                    flight.price,
                    flight.currency,
                ]
            )

    wb.save(path)


def export_json(results: list[RouteResult], config: SearchConfig, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "origin": config.origin,
        "outbound_from": config.outbound_from.isoformat(),
        "outbound_to": config.outbound_to.isoformat(),
        "return_from": config.return_from.isoformat(),
        "return_to": config.return_to.isoformat(),
        "earliest_departure": (
            config.earliest_departure.strftime("%H:%M") if config.earliest_departure else None
        ),
        "latest_return": (
            config.latest_return.strftime("%H:%M") if config.latest_return else None
        ),
        "results": [],
    }
    for result in results:
        payload["results"].append(
            {
                "destination": result.destination,
                "destination_name": result.destination_name,
                "round_trip_available": result.round_trip_available,
                "error": result.error,
                "outbound_days": [
                    {"date": d.day.isoformat(), "price": d.price, "currency": d.currency}
                    for d in result.outbound_days
                ],
                "return_days": [
                    {"date": d.day.isoformat(), "price": d.price, "currency": d.currency}
                    for d in result.return_days
                ],
                "outbound_flights": [
                    {
                        "flight_number": f.flight_number,
                        "service_date": (
                            f.service_date or f.departure_time.date()
                        ).isoformat(),
                        "departure_time": f.departure_time.isoformat(),
                        "arrival_time": f.arrival_time.isoformat() if f.arrival_time else None,
                        "arrival_estimated": f.arrival_estimated,
                        "price": f.price,
                        "currency": f.currency,
                    }
                    for f in result.outbound_flights
                ],
                "return_flights": [
                    {
                        "flight_number": f.flight_number,
                        "service_date": (
                            f.service_date or f.departure_time.date()
                        ).isoformat(),
                        "departure_time": f.departure_time.isoformat(),
                        "arrival_time": f.arrival_time.isoformat() if f.arrival_time else None,
                        "arrival_estimated": f.arrival_estimated,
                        "price": f.price,
                        "currency": f.currency,
                    }
                    for f in result.return_flights
                ],
            }
        )
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
