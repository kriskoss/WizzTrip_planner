from __future__ import annotations

import asyncio
from datetime import date
from typing import Any, Callable

LogFn = Callable[[str, int], None]

from wizztrip.api_client import WizzApiClient
from wizztrip.browser_times import BrowserTimesFetcher
from wizztrip.config import SearchConfig
from wizztrip.models import DayAvailability, FlightLeg, RouteResult
from wizztrip.parse import (
    apply_waw_arrivals,
    attach_day_prices,
    destinations_from_map,
    origin_fare_finder_slug,
    parse_all_farechart_days,
    parse_search_flights,
    parse_smart_search_items,
    parse_timetable_flights,
    pick_outbound_window,
    pick_return_window,
)
from wizztrip.duration import enrich_route_arrivals
from wizztrip.smart_fetch import (
    anchor_pair_satisfied,
    outbound_day_satisfied,
    outbound_search_days,
    return_day_satisfied,
    return_search_days,
    select_matching_flights,
)
from wizztrip.waw_arrivals import WawArrivalsClient
from wizztrip.terminal_log import (
    ScanLogger,
    format_days,
    format_flights,
    summarize_farechart,
    summarize_timetable,
)


class WizzTripScraper:
    def __init__(self, config: SearchConfig, log: LogFn | None = None) -> None:
        self.config = config
        self.logger = ScanLogger(log)
        self._api: WizzApiClient | None = None
        self._browser_times: BrowserTimesFetcher | None = None
        self._waw_arrivals: WawArrivalsClient | None = None
        self._destination_names: dict[str, str] = {}
        self._all_destination_names: dict[str, str] = {}
        self._origin_slug = ""
        self._map_data: dict[str, Any] = {}

    async def __aenter__(self) -> "WizzTripScraper":
        self._api = WizzApiClient()
        await self._api.__aenter__()
        await self._bootstrap()
        if self.config.waw_arrivals and self.config.origin.upper() == "WAW":
            self._waw_arrivals = WawArrivalsClient()
            await self._waw_arrivals.__aenter__()
        if self.config.browser_times:
            mode = "headless (background)" if self.config.headless else "minimized Chrome"
            self.logger.detail(
                f"Wizz website search enabled for bookable flight times ({mode})"
            )
            self._browser_times = BrowserTimesFetcher(
                headless=self.config.headless,
                api_base=self._api.api_base,
            )
            await self._browser_times.start()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._browser_times:
            await self._browser_times.stop()
            self._browser_times = None
        if self._waw_arrivals:
            await self._waw_arrivals.__aexit__(exc_type, exc, tb)
            self._waw_arrivals = None
        if self._api:
            await self._api.__aexit__(exc_type, exc, tb)
            self._api = None

    async def _bootstrap(self) -> None:
        assert self._api is not None
        self.logger.waiting("Loading Wizz Air route map (HTTP)...")
        map_data = await self._api.load_map()
        self._all_destination_names = {
            str(city.get("iata") or "").upper(): str(city.get("shortName") or "")
            .replace("\r\n", " ")
            .strip()
            for city in map_data.get("cities") or []
            if city.get("iata")
        }
        self._destination_names = destinations_from_map(map_data, self.config.origin)
        self._origin_slug = origin_fare_finder_slug(map_data, self.config.origin)
        self._map_data = map_data
        self.logger.ok(
            f"Route map - {len(self._destination_names)} destinations from {self.config.origin}"
        )
        self.logger.detail(f"API base: {self._api.api_base}")

    async def list_destinations(self) -> dict[str, str]:
        if self.config.destinations:
            return {
                code: self._destination_names.get(code, code)
                for code in self.config.destinations
            }
        return dict(self._destination_names)

    async def scan_all(self, progress: Callable[[str], None] | None = None) -> list[RouteResult]:
        if self.config.anywhere:
            return await self.scan_anywhere(progress)

        destinations = await self.list_destinations()
        return await self._scan_route_list(destinations, progress)

    async def _scan_route_list(
        self,
        destinations: dict[str, str],
        progress: Callable[[str], None] | None,
    ) -> list[RouteResult]:
        results: list[RouteResult] = []
        total = len(destinations)
        self.logger.section(
            f"Scan: {self.config.origin} | outbound {self.config.outbound_from} "
            f"(+2 days) | return {self.config.return_to} (-2 days) | {total} routes"
        )
        for index, (code, name) in enumerate(destinations.items(), start=1):
            self.logger.route_header(index, total, self.config.origin, code, name)
            if progress:
                progress(f"[{index}/{total}] {self.config.origin} -> {code} ({name})")
            result = await self.check_route(code, name)
            self.logger.route_summary(result)
            results.append(result)
            if index < total:
                await asyncio.sleep(max(self.config.delay_seconds, 5))
        return results

    async def scan_anywhere(self, progress: Callable[[str], None] | None = None) -> list[RouteResult]:
        assert self._api is not None
        self.logger.section(
            f"Fare-finder anywhere: {self.config.origin} | "
            f"{self.config.outbound_from} -> {self.config.return_from}"
        )
        self.logger.detail("SmartSearchCheapFlightsV2 request...")
        data = await self._api.fetch_smart_search(
            self.config.origin,
            self.config.outbound_from,
            self.config.return_from,
            self._origin_slug,
        )
        if not data:
            self.logger.fail("Fare-finder search failed or empty response")
            return []

        results = parse_smart_search_items(
            data.get("items"),
            self._all_destination_names,
            self.config.outbound_from,
            self.config.return_from,
        )
        self.logger.ok(f"Fare-finder returned {len(results)} destinations")

        if self.config.destinations:
            allowed = set(self.config.destinations)
            results = [result for result in results if result.destination in allowed]
        if self.config.limit is not None:
            results = results[: self.config.limit]

        total = len(results)
        outbound_days_set = {self.config.outbound_from}
        return_days_set = {self.config.return_from}

        for index, result in enumerate(results, start=1):
            self.logger.route_header(
                index,
                total,
                self.config.origin,
                result.destination,
                result.destination_name,
            )
            if progress:
                progress(
                    f"[{index}/{total}] {self.config.origin} -> "
                    f"{result.destination} ({result.destination_name})"
                )

            if self.config.browser_times:
                outbound_flights: list[FlightLeg] = []
                return_flights: list[FlightLeg] = []
                used_website = await self._load_website_flights(
                    result.destination,
                    outbound_days_set,
                    return_days_set,
                    result.outbound_days,
                    result.return_days,
                    outbound_flights,
                    return_flights,
                    return_anchor=self.config.return_from,
                    outbound_anchor=self.config.outbound_from,
                )
                if used_website:
                    result.outbound_flights = self._dedupe_flights(outbound_flights)
                    result.return_flights = self._dedupe_flights(return_flights)

            if result.outbound_flights:
                self.logger.subdetail(format_flights("TO flights", result.outbound_flights))
            if result.return_flights:
                self.logger.subdetail(format_flights("BACK flights", result.return_flights))

            before_out = len(result.outbound_flights)
            before_ret = len(result.return_flights)
            result.outbound_flights = self._dedupe_flights(result.outbound_flights)
            result.return_flights = self._dedupe_flights(result.return_flights)
            self._apply_time_filters(result)
            if self.config.earliest_departure or self.config.latest_return:
                removed_out = before_out - len(result.outbound_flights)
                removed_ret = before_ret - len(result.return_flights)
                if removed_out or removed_ret:
                    self.logger.detail(
                        f"Time filter removed {removed_out} outbound, {removed_ret} return flights"
                    )

            self.logger.route_summary(result)
            if index < total:
                await asyncio.sleep(self.config.delay_seconds)

        return results

    async def check_route(self, destination: str, destination_name: str) -> RouteResult:
        result = RouteResult(destination=destination, destination_name=destination_name)
        assert self._api is not None

        try:
            self.logger.detail(
                f"Farechart request: {self.config.origin}/{destination} "
                f"{self.config.outbound_from} / {self.config.return_from}"
            )
            farechart = await self._api.fetch_farechart(
                self.config.origin,
                destination,
                self.config.outbound_from,
                self.config.return_from,
            )
            if not farechart:
                self.logger.warn("Farechart empty; retrying after cooldown...")
                await asyncio.sleep(20)
                farechart = await self._api.fetch_farechart(
                    self.config.origin,
                    destination,
                    self.config.outbound_from,
                    self.config.return_from,
                )
            if not farechart:
                result.error = "No fare data returned."
                self.logger.fail("Farechart request failed or empty response")
                return result

            self.logger.subdetail(f"API asset/farechart - {summarize_farechart(farechart)}")

            all_outbound = parse_all_farechart_days(farechart.get("outboundFlights"))
            all_return = parse_all_farechart_days(farechart.get("returnFlights"))
            self.logger.subdetail(
                f"Farechart parsed: {len(all_outbound)} outbound dates, "
                f"{len(all_return)} return dates in chart"
            )
            outbound_raw = pick_outbound_window(all_outbound, self.config.outbound_from, extra_after=2)
            return_raw = pick_return_window(all_return, self.config.return_to, extra_before=2)

            result.outbound_days = [
                DayAvailability(day=d, price=p, currency=c) for d, p, c in outbound_raw
            ]
            result.return_days = [
                DayAvailability(day=d, price=p, currency=c) for d, p, c in return_raw
            ]
            self.logger.detail(format_days("Selected outbound window", result.outbound_days))
            self.logger.detail(format_days("Selected return window", result.return_days))

            if not result.outbound_days or not result.return_days:
                result.error = "No bookable dates in selected window."
                self.logger.warn(result.error)
                return result

            outbound_days_set = {item.day for item in result.outbound_days}
            return_days_set = {item.day for item in result.return_days}

            outbound_flights, return_flights = await self._fetch_route_flights(
                destination,
                result.outbound_days,
                result.return_days,
            )
            outbound_flights = attach_day_prices(outbound_flights, result.outbound_days)
            return_flights = attach_day_prices(return_flights, result.return_days)

            if outbound_flights:
                self.logger.subdetail(format_flights("TO flights", outbound_flights))
            if return_flights:
                self.logger.subdetail(format_flights("BACK flights", return_flights))

            before_out = len(outbound_flights)
            before_ret = len(return_flights)
            result.outbound_flights = self._dedupe_flights(outbound_flights)
            result.return_flights = self._dedupe_flights(return_flights)
            self._apply_time_filters(result)
            if self.config.earliest_departure:
                removed_out = before_out - len(result.outbound_flights)
                removed_ret = before_ret - len(result.return_flights)
                if removed_out or removed_ret:
                    self.logger.detail(
                        f"Time filter removed {removed_out} outbound, {removed_ret} return flights"
                    )
            elif self.config.latest_return and result.return_flights:
                late = sum(
                    1
                    for flight in result.return_flights
                    if flight.arrival_time
                    and flight.arrival_time.date() == self.config.return_to
                    and flight.arrival_time.time() > self.config.latest_return
                )
                if late:
                    self.logger.subdetail(
                        f"{late} return flights land after "
                        f"{self.config.latest_return.strftime('%H:%M')} on {self.config.return_to} "
                        "(shown as red in schedule)"
                    )
        except Exception as exc:
            result.error = str(exc)
            self.logger.fail(str(exc))

        return result

    async def _fetch_route_flights(
        self,
        destination: str,
        outbound_days: list[DayAvailability],
        return_days: list[DayAvailability],
    ) -> tuple[list[FlightLeg], list[FlightLeg]]:
        if self.config.browser_times and self._browser_times:
            flights = await self._fetch_route_flights_browser(
                destination, outbound_days, return_days
            )
            if flights[0] or flights[1]:
                return flights
            self.logger.warn(
                "Wizz website search unavailable; falling back to timetable "
                "(timetable may list flights not shown on wizzair.com)"
            )
        return await self._fetch_route_flights_timetable(
            destination, outbound_days, return_days
        )

    async def _fetch_route_flights_timetable(
        self,
        destination: str,
        outbound_days: list[DayAvailability],
        return_days: list[DayAvailability],
    ) -> tuple[list[FlightLeg], list[FlightLeg]]:
        assert self._api is not None
        outbound_days_set = {item.day for item in outbound_days}
        return_days_set = {item.day for item in return_days}

        self.logger.detail("Take-off times via timetable API")
        timetable = await self._api.fetch_timetable(
            self.config.origin,
            destination,
            outbound_days,
            return_days,
        )
        if not timetable:
            self.logger.warn("Timetable API returned no data for flight times")
            return [], []

        self.logger.subdetail(f"Timetable: {summarize_timetable(timetable)}")
        outbound_flights = [
            FlightLeg(**flight)
            for flight in parse_timetable_flights(
                timetable.get("outboundFlights"),
                "outbound",
                outbound_days_set,
            )
        ]
        return_flights = [
            FlightLeg(**flight)
            for flight in parse_timetable_flights(
                timetable.get("returnFlights"),
                "return",
                return_days_set,
            )
        ]
        partial = RouteResult(
            destination=destination,
            destination_name="",
            outbound_flights=outbound_flights,
            return_flights=return_flights,
        )
        enrich_route_arrivals(partial, self.config.origin, self._map_data)
        await self._fill_missing_back_arrivals(destination, return_flights)
        return self._select_and_log_flights(
            outbound_flights,
            return_flights,
            outbound_days,
            return_days,
        )

    async def _fetch_route_flights_browser(
        self,
        destination: str,
        outbound_days: list[DayAvailability],
        return_days: list[DayAvailability],
    ) -> tuple[list[FlightLeg], list[FlightLeg]]:
        assert self._browser_times is not None
        self.logger.detail(f"Bookable flight times via Wizz website ({destination})...")

        outbound_flights: list[FlightLeg] = []
        return_flights: list[FlightLeg] = []
        outbound_anchor = self.config.outbound_from

        for out_day in outbound_search_days(outbound_days, self.config.outbound_from):
            raw = await self._browser_times.fetch_outbound_times(
                self.config.origin,
                destination,
                out_day,
                self.config.return_to,
            )
            outbound_flights.extend(
                FlightLeg(**flight)
                for flight in parse_search_flights(
                    {"outboundFlights": raw},
                    "outbound",
                    {out_day},
                )
            )
            outbound_flights = self._dedupe_flights(outbound_flights)
            partial = RouteResult(
                destination=destination,
                destination_name="",
                outbound_flights=outbound_flights,
                return_flights=[],
            )
            enrich_route_arrivals(partial, self.config.origin, self._map_data)
            if outbound_day_satisfied(outbound_flights, out_day, self.config):
                outbound_anchor = out_day
                if out_day == self.config.outbound_from:
                    self.logger.subdetail(
                        f"Outbound ok on anchor {out_day}; skipping later outbound dates"
                    )
                else:
                    self.logger.subdetail(
                        f"Outbound ok on {out_day}; skipping later outbound dates"
                    )
                break

        for ret_day in return_search_days(return_days, self.config.return_to):
            raw = await self._browser_times.fetch_return_times(
                self.config.origin,
                destination,
                outbound_anchor,
                ret_day,
            )
            return_flights.extend(
                FlightLeg(**flight)
                for flight in parse_search_flights(
                    {"returnFlights": raw},
                    "return",
                    {ret_day},
                )
            )
            return_flights = self._dedupe_flights(return_flights)
            partial = RouteResult(
                destination=destination,
                destination_name="",
                outbound_flights=[],
                return_flights=return_flights,
            )
            enrich_route_arrivals(partial, self.config.origin, self._map_data)
            await self._fill_missing_back_arrivals(destination, return_flights)
            if return_day_satisfied(return_flights, ret_day, self.config):
                if ret_day == self.config.return_to:
                    self.logger.subdetail(
                        f"Return ok on anchor {ret_day}; skipping other return dates"
                    )
                else:
                    self.logger.subdetail(
                        f"Return ok on earlier date {ret_day} (landing limit not applied)"
                    )
                break

        if anchor_pair_satisfied(outbound_flights, return_flights, self.config):
            self.logger.subdetail("Anchor dates match criteria; skipped remaining window days")

        return self._select_and_log_flights(
            outbound_flights,
            return_flights,
            outbound_days,
            return_days,
        )

    def _select_and_log_flights(
        self,
        outbound_flights: list[FlightLeg],
        return_flights: list[FlightLeg],
        outbound_days: list[DayAvailability],
        return_days: list[DayAvailability],
    ) -> tuple[list[FlightLeg], list[FlightLeg]]:
        selected_out, selected_ret, chosen_out, chosen_ret = select_matching_flights(
            outbound_flights,
            return_flights,
            outbound_days,
            return_days,
            self.config,
        )
        if chosen_out and chosen_ret:
            if (
                chosen_out == self.config.outbound_from
                and chosen_ret == self.config.return_to
            ):
                self.logger.subdetail(
                    "Keeping flights on anchor dates only "
                    f"({chosen_out} out, {chosen_ret} back)"
                )
            else:
                anchor_ret_kept = (
                    chosen_ret != self.config.return_to
                    and any(
                        (flight.service_date or flight.departure_time.date())
                        == self.config.return_to
                        for flight in return_flights
                    )
                )
                detail = (
                    f"Keeping flights on {chosen_out} out and {chosen_ret} back "
                    f"(anchor return {self.config.return_to} kept for schedule)"
                    if anchor_ret_kept
                    else f"Keeping flights on {chosen_out} out and {chosen_ret} back"
                )
                self.logger.subdetail(detail)
        return selected_out, selected_ret

    async def _load_website_flights(
        self,
        destination: str,
        outbound_days_set: set[date],
        return_days_set: set[date],
        outbound_days: list[DayAvailability],
        return_days: list[DayAvailability],
        outbound_flights: list[FlightLeg],
        return_flights: list[FlightLeg],
        *,
        return_anchor: date,
        outbound_anchor: date,
    ) -> bool:
        if not (self.config.browser_times and self._browser_times):
            return False

        self.logger.detail(
            f"Bookable flight times via Wizz website ({destination})..."
        )
        search = await self._fetch_wizz_search(
            destination,
            outbound_days_set,
            return_days_set,
            return_anchor=return_anchor,
            outbound_anchor=outbound_anchor,
        )
        if not search:
            return False

        outbound_flights.extend(
            FlightLeg(**flight)
            for flight in parse_search_flights(
                search.get("outboundFlights"),
                "outbound",
                outbound_days_set,
            )
        )
        return_flights.extend(
            FlightLeg(**flight)
            for flight in parse_search_flights(
                search.get("returnFlights"),
                "return",
                return_days_set,
            )
        )
        outbound_flights[:] = attach_day_prices(outbound_flights, outbound_days)
        return_flights[:] = attach_day_prices(return_flights, return_days)

        if not outbound_flights and not return_flights:
            self.logger.warn("Wizz website search returned no flights in selected window")
            return False

        self.logger.subdetail(
            f"Website search: {len(outbound_flights)} TO + {len(return_flights)} BACK flights"
        )
        return True

    async def _fill_missing_back_arrivals(
        self,
        destination: str,
        return_flights: list[FlightLeg],
    ) -> None:
        if not self._waw_arrivals or not return_flights:
            return
        if not any(flight.arrival_time is None for flight in return_flights):
            return

        self.logger.detail(
            f"BACK landings via Warsaw Chopin Airport website ({destination})..."
        )
        try:
            arrivals = await self._waw_arrivals.fetch_arrivals_from(destination)
            merged, count = apply_waw_arrivals(return_flights, arrivals, destination)
            return_flights.clear()
            return_flights.extend(merged)
            if count:
                self.logger.subdetail(
                    f"WAW airport matched {count} BACK arrival times"
                )
        except Exception as exc:
            self.logger.warn(f"WAW airport lookup failed: {exc}")

    async def _fetch_wizz_search(
        self,
        destination: str,
        outbound_days: set[date],
        return_days: set[date],
        *,
        return_anchor: date,
        outbound_anchor: date,
    ) -> dict[str, Any] | None:
        assert self._browser_times is not None
        search = await self._browser_times.fetch_search_window(
            self.config.origin,
            destination,
            outbound_days,
            return_days,
            return_anchor=return_anchor,
            outbound_anchor=outbound_anchor,
        )
        if not search:
            self.logger.warn("Wizz website search failed")
            return None
        return search

    def _dedupe_flights(self, flights: list[FlightLeg]) -> list[FlightLeg]:
        seen: set[str] = set()
        unique: list[FlightLeg] = []
        for flight in flights:
            key = (
                f"{flight.direction}:{flight.service_date}:{flight.flight_number}:"
                f"{flight.departure_time.isoformat()}"
            )
            if key in seen:
                continue
            seen.add(key)
            unique.append(flight)
        return sorted(unique, key=lambda item: item.departure_time)

    def _apply_time_filters(self, result: RouteResult) -> None:
        if self.config.earliest_departure:
            result.outbound_flights = [
                flight
                for flight in result.outbound_flights
                if flight.departure_time.time() >= self.config.earliest_departure
            ]
