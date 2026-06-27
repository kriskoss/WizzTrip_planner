from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time

import httpx

WAW_ARRIVALS_URL = "https://lotnisko-chopina.pl/en/arrivals-and-departures/"
WAW_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "X-Requested-With": "XMLHttpRequest",
    "Accept-Language": "en-GB,en;q=0.9",
}

DATE_HEADER_RE = re.compile(
    r'<div class="text-start m-3 mt-2 fw-bolder">([^<]+)</div>'
)
FLIGHT_ROW_START = re.compile(r'class="row flight-row mb-3')
ORIGIN_RE = re.compile(r"\(([A-Z]{3})\)\s*$")
TIME_RE = re.compile(r"^\d{1,2}:\d{2}$")


@dataclass(frozen=True)
class WawArrival:
    service_date: date
    scheduled_time: time
    origin_code: str
    flight_number: str


class WawArrivalsClient:
    """Fetch scheduled arrivals from the official Warsaw Chopin Airport website."""

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "WawArrivalsClient":
        self._client = httpx.AsyncClient(
            headers=WAW_HEADERS,
            follow_redirects=True,
            timeout=httpx.Timeout(60.0),
        )
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    async def fetch_arrivals_from(self, origin_code: str) -> list[WawArrival]:
        if not self._client:
            return []

        query = f"?operation=a&flight_search={origin_code.upper()}"
        response = await self._client.get(WAW_ARRIVALS_URL + query)
        response.raise_for_status()
        return parse_arrivals_html(response.text)


def parse_board_date(label: str) -> date | None:
    cleaned = " ".join(label.split())
    for fmt in ("%A, %d.%m.%Y", "%A, %d.%m.%y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def _extract_column(row_html: str, class_fragment: str) -> str:
    pattern = rf'column {class_fragment}[^"]*">\s*([^<]+?)\s*</div>'
    match = re.search(pattern, row_html, re.DOTALL)
    return match.group(1).strip() if match else ""


def parse_flight_row(row_html: str, service_date: date) -> WawArrival | None:
    if "wzz.png" not in row_html and "Wizz Air" not in row_html:
        return None

    scheduled = _extract_column(row_html, "column-s column-time fw-semibold arrivals-col")
    if not TIME_RE.match(scheduled):
        return None

    origin_label = _extract_column(row_html, "column-xl column-origin-destination fw-semibold")
    origin_match = ORIGIN_RE.search(origin_label)
    if not origin_match:
        return None

    flight_number = _extract_column(row_html, "column-s column-flight-no fw-semibold")
    hour, minute = scheduled.split(":")
    return WawArrival(
        service_date=service_date,
        scheduled_time=time(int(hour), int(minute)),
        origin_code=origin_match.group(1),
        flight_number=flight_number,
    )


def parse_arrivals_html(html: str) -> list[WawArrival]:
    arrivals: list[WawArrival] = []
    current_date: date | None = None
    cursor = 0

    for match in re.finditer(
        r'<div class="text-start m-3 mt-2 fw-bolder">([^<]+)</div>|class="row flight-row mb-3',
        html,
    ):
        if match.group(1):
            current_date = parse_board_date(match.group(1))
            continue
        if current_date is None:
            continue

        row_start = match.start()
        row_end = html.find("</li>", row_start)
        row_html = html[row_start : row_end if row_end > row_start else row_start + 4000]
        parsed = parse_flight_row(row_html, current_date)
        if parsed:
            arrivals.append(parsed)
        cursor = row_start

    return arrivals
