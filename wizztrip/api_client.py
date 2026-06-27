from __future__ import annotations

import asyncio
import calendar
from datetime import date
from typing import Any, Optional

import httpx

from wizztrip.models import DayAvailability

DEFAULT_API_BASE = "https://be.wizzair.com/29.4.0/Api"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
MAX_API_RETRIES = 4


def booking_referer(origin: str, destination: str, outbound: date, ret: date) -> str:
    return (
        "https://www.wizzair.com/en-gb/booking/select-flight/"
        f"{origin}/{destination}/{outbound.isoformat()}/{ret.isoformat()}/1/0/0/null"
    )


def fare_finder_referer(origin_slug: str, outbound: date, ret: date) -> str:
    range_start = outbound.replace(day=1)
    last_day = calendar.monthrange(ret.year, ret.month)[1]
    range_end = ret.replace(day=last_day)
    base = (
        "https://www.wizzair.com/en-gb/flights/fare-finder/"
        f"{origin_slug}/anywhere/0/0/0/1/0/0/{range_start}/{range_end}"
    )
    return f"{base}?departuredate={outbound.isoformat()}&returndate={ret.isoformat()}"


def _date_payload(value: date) -> str:
    return f"{value.isoformat()}T00:00:00"


class WizzApiClient:
    def __init__(self, api_base: str | None = None) -> None:
        self.api_base = (api_base or DEFAULT_API_BASE).rstrip("/")
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "WizzApiClient":
        self._client = httpx.AsyncClient(
            headers={
                "accept": "application/json, text/plain, */*",
                "content-type": "application/json;charset=UTF-8",
                "origin": "https://wizzair.com",
                "user-agent": USER_AGENT,
            },
            timeout=httpx.Timeout(60.0),
            follow_redirects=True,
        )
        await self._client.get("https://www.wizzair.com/en-gb")
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    def _require_client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("WizzApiClient is not open.")
        return self._client

    async def _post_json_with_retry(
        self,
        url: str,
        *,
        json: dict[str, Any],
        headers: dict[str, str],
    ) -> Optional[dict[str, Any]]:
        client = self._require_client()
        last_status: int | None = None

        for attempt in range(MAX_API_RETRIES):
            if attempt:
                await asyncio.sleep(min(2 ** attempt, 16))

            try:
                response = await client.post(url, json=json, headers=headers)
            except httpx.HTTPError:
                continue

            last_status = response.status_code
            if response.status_code == 200:
                body = response.json()
                return body if isinstance(body, dict) else None

            if response.status_code not in RETRYABLE_STATUS:
                return None

        if last_status == 429:
            return None
        return None

    async def load_map(self) -> dict[str, Any]:
        client = self._require_client()
        response = await client.get(
            f"{self.api_base}/asset/map",
            params={"languageCode": "en-gb", "withConnections": "true"},
            headers={"referer": "https://www.wizzair.com/en-gb"},
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise RuntimeError("Route map response was not JSON object.")
        return data

    async def fetch_farechart(
        self,
        origin: str,
        destination: str,
        outbound: date,
        ret: date,
    ) -> Optional[dict[str, Any]]:
        payload = {
            "wdc": True,
            "dayInterval": 3,
            "adultCount": 1,
            "childCount": 0,
            "infantCount": 0,
            "isRescueFare": False,
            "flightList": [
                {
                    "departureStation": origin,
                    "arrivalStation": destination,
                    "date": _date_payload(outbound),
                },
                {
                    "departureStation": destination,
                    "arrivalStation": origin,
                    "date": _date_payload(ret),
                },
            ],
        }
        return await self._post_json_with_retry(
            f"{self.api_base}/asset/farechart",
            json=payload,
            headers={"referer": booking_referer(origin, destination, outbound, ret)},
        )

    async def fetch_timetable(
        self,
        origin: str,
        destination: str,
        outbound_days: list[DayAvailability],
        return_days: list[DayAvailability],
    ) -> Optional[dict[str, Any]]:
        if not outbound_days or not return_days:
            return None

        outbound_from = min(day.day for day in outbound_days)
        outbound_to = max(day.day for day in outbound_days)
        return_from = min(day.day for day in return_days)
        return_to = max(day.day for day in return_days)

        payload = {
            "flightList": [
                {
                    "departureStation": origin,
                    "arrivalStation": destination,
                    "from": outbound_from.isoformat(),
                    "to": outbound_to.isoformat(),
                },
                {
                    "departureStation": destination,
                    "arrivalStation": origin,
                    "from": return_from.isoformat(),
                    "to": return_to.isoformat(),
                },
            ],
            "adultCount": 1,
            "childCount": 0,
            "infantCount": 0,
            "priceType": "regular",
        }

        headers = {
            "accept": "application/json, text/plain, */*",
            "content-type": "application/json;charset=UTF-8",
            "origin": "https://wizzair.com",
            "referer": "https://www.wizzair.com/en-gb/flights/timetable",
            "user-agent": USER_AGENT,
        }

        # Timetable must use its own session; sharing cookies with farechart breaks the API.
        async with httpx.AsyncClient(
            headers=headers,
            timeout=httpx.Timeout(45.0),
            follow_redirects=True,
        ) as client:
            for attempt in range(MAX_API_RETRIES):
                if attempt:
                    await asyncio.sleep(min(2 ** attempt, 16))
                try:
                    response = await client.post(
                        f"{self.api_base}/search/timetable",
                        json=payload,
                    )
                except httpx.HTTPError:
                    continue
                if response.status_code == 200:
                    body = response.json()
                    return body if isinstance(body, dict) else None
                if response.status_code not in RETRYABLE_STATUS:
                    return None
            return None

    async def fetch_smart_search(
        self,
        origin: str,
        outbound: date,
        ret: date,
        origin_slug: str,
    ) -> Optional[dict[str, Any]]:
        payload = {
            "departureStations": [origin.upper()],
            "arrivalStations": None,
            "stdPlan": None,
            "isReturnFlight": True,
            "tripDuration": "anytime",
            "pax": 1,
            "dateFilterType": "Exact",
            "departureDate": outbound.isoformat(),
            "returnDate": ret.isoformat(),
        }
        return await self._post_json_with_retry(
            f"{self.api_base}/search/SmartSearchCheapFlightsV2",
            json=payload,
            headers={"referer": fare_finder_referer(origin_slug, outbound, ret)},
        )
