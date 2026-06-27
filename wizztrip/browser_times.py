from __future__ import annotations

import asyncio
import re
from datetime import date
from typing import Any, Optional

from playwright.async_api import Browser, BrowserContext, Page, Response, async_playwright

from wizztrip.api_client import booking_referer

HUMAN_VERIFY_TITLE = "human verification"
HOMEPAGE_URL = "https://www.wizzair.com/en-gb"
NAVIGATION_DELAY_SECONDS = 2.5


async def accept_privacy_consent(page: Page) -> None:
    await page.wait_for_timeout(2000)
    await page.evaluate(
        """() => {
            document.querySelector('#uc-btn-accept-banner')?.click();
            const host = document.querySelector('#usercentrics-cmp-ui');
            if (host?.shadowRoot) {
                for (const btn of host.shadowRoot.querySelectorAll('button')) {
                    if (/accept all/i.test(btn.textContent || '')) btn.click();
                }
            }
        }"""
    )
    await page.wait_for_timeout(1500)


def _flight_key(flight: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(flight.get("flightNumber") or ""),
        str(flight.get("departureDateTime") or ""),
        str(flight.get("arrivalDateTime") or ""),
    )


class BrowserTimesFetcher:
    """Browser session that loads Wizz booking pages to capture bookable flight times."""

    def __init__(self, *, headless: bool = True, api_base: str | None = None) -> None:
        self.headless = headless
        self.api_base = api_base
        self._playwright = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._warmed_up = False

    async def start(self) -> None:
        self._playwright = await async_playwright().start()
        await self._launch_browser(self.headless)

    async def _launch_browser(self, headless: bool) -> None:
        if self._context:
            await self._context.close()
        if self._browser:
            await self._browser.close()

        launch_args = ["--disable-blink-features=AutomationControlled"]
        launch_kwargs: dict[str, Any] = {"headless": headless, "args": launch_args}
        if not headless:
            launch_kwargs["channel"] = "chrome"

        try:
            self._browser = await self._playwright.chromium.launch(**launch_kwargs)
        except Exception:
            launch_kwargs.pop("channel", None)
            self._browser = await self._playwright.chromium.launch(**launch_kwargs)

        self._context = await self._browser.new_context(
            locale="en-GB",
            timezone_id="Europe/Warsaw",
            viewport={"width": 1400, "height": 900},
        )
        self._warmed_up = False

    async def stop(self) -> None:
        if self._context:
            await self._context.close()
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()
        self._context = None
        self._browser = None
        self._playwright = None
        self._warmed_up = False

    async def fetch_search_window(
        self,
        origin: str,
        destination: str,
        outbound_days: set[date],
        return_days: set[date],
        *,
        return_anchor: date,
        outbound_anchor: date,
    ) -> Optional[dict[str, Any]]:
        if not self._context or not outbound_days or not return_days:
            return None

        data = await self._fetch_search_window_once(
            origin,
            destination,
            outbound_days,
            return_days,
            return_anchor=return_anchor,
            outbound_anchor=outbound_anchor,
        )
        if data or self.headless is False:
            return data

        await self._launch_browser(headless=False)
        return await self._fetch_search_window_once(
            origin,
            destination,
            outbound_days,
            return_days,
            return_anchor=return_anchor,
            outbound_anchor=outbound_anchor,
        )

    async def _fetch_search_window_once(
        self,
        origin: str,
        destination: str,
        outbound_days: set[date],
        return_days: set[date],
        *,
        return_anchor: date,
        outbound_anchor: date,
    ) -> Optional[dict[str, Any]]:
        assert self._context is not None

        await self._warmup_session()
        if not self._warmed_up:
            return None

        merged: dict[str, list[dict[str, Any]]] = {
            "outboundFlights": [],
            "returnFlights": [],
        }
        seen_outbound: set[tuple[str, str, str]] = set()
        seen_return: set[tuple[str, str, str]] = set()

        for outbound_day in sorted(outbound_days):
            body = await self._capture_booking_search(
                origin,
                destination,
                outbound_day,
                return_anchor,
            )
            if not body:
                continue
            for flight in body.get("outboundFlights") or []:
                key = _flight_key(flight)
                if key in seen_outbound:
                    continue
                seen_outbound.add(key)
                merged["outboundFlights"].append(flight)
            await asyncio.sleep(NAVIGATION_DELAY_SECONDS)

        for return_day in sorted(return_days):
            body = await self._capture_booking_search(
                origin,
                destination,
                outbound_anchor,
                return_day,
            )
            if not body:
                continue
            for flight in body.get("returnFlights") or []:
                key = _flight_key(flight)
                if key in seen_return:
                    continue
                seen_return.add(key)
                merged["returnFlights"].append(flight)
            await asyncio.sleep(NAVIGATION_DELAY_SECONDS)

        if not merged["outboundFlights"] and not merged["returnFlights"]:
            return None
        return merged

    async def fetch_outbound_times(
        self,
        origin: str,
        destination: str,
        outbound_day: date,
        return_anchor: date,
    ) -> list[dict[str, Any]]:
        assert self._context is not None
        await self._warmup_session()
        if not self._warmed_up:
            return []
        body = await self._capture_booking_search(
            origin, destination, outbound_day, return_anchor
        )
        return list(body.get("outboundFlights") or []) if body else []

    async def fetch_return_times(
        self,
        origin: str,
        destination: str,
        outbound_anchor: date,
        return_day: date,
    ) -> list[dict[str, Any]]:
        assert self._context is not None
        await self._warmup_session()
        if not self._warmed_up:
            return []
        body = await self._capture_booking_search(
            origin, destination, outbound_anchor, return_day
        )
        return list(body.get("returnFlights") or []) if body else []

    async def _warmup_session(self) -> None:
        assert self._context is not None
        if self._warmed_up:
            return

        page = await self._context.new_page()
        try:
            await page.goto(HOMEPAGE_URL, wait_until="domcontentloaded", timeout=120_000)
            if HUMAN_VERIFY_TITLE in (await page.title()).lower():
                return
            await accept_privacy_consent(page)
            await page.wait_for_timeout(4000)
            self._warmed_up = True
        finally:
            await page.close()

    async def _capture_booking_search(
        self,
        origin: str,
        destination: str,
        outbound: date,
        ret: date,
    ) -> Optional[dict[str, Any]]:
        assert self._context is not None

        page = await self._context.new_page()
        captured: dict[str, Any] = {}
        done = asyncio.Event()

        async def on_response(response: Response) -> None:
            if "search/search" not in response.url:
                return
            if response.status != 200:
                return
            try:
                body = await response.json()
            except Exception:
                return
            flights = (body.get("outboundFlights") or []) + (body.get("returnFlights") or [])
            if not flights:
                return
            if "departureDateTime" not in flights[0]:
                return
            match = re.search(r"(https://be\.wizzair\.com/[\d.]+/Api)", response.url)
            if match:
                self.api_base = match.group(1)
            captured["data"] = body
            done.set()

        page.on("response", on_response)
        url = booking_referer(origin, destination, outbound, ret)
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=120_000)
            if HUMAN_VERIFY_TITLE in (await page.title()).lower():
                return None
            try:
                await asyncio.wait_for(done.wait(), timeout=45)
            except asyncio.TimeoutError:
                return None
            return captured.get("data")
        finally:
            page.remove_listener("response", on_response)
            await page.close()
