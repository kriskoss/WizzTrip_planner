from __future__ import annotations

from datetime import date

from wizztrip.config import SearchConfig
from wizztrip.models import DayAvailability, FlightLeg


def _flights_on_day(flights: list[FlightLeg], service_day: date) -> list[FlightLeg]:
    return [
        flight
        for flight in flights
        if (flight.service_date or flight.departure_time.date()) == service_day
    ]


def outbound_search_days(
    bookable: list[DayAvailability],
    anchor: date,
) -> list[date]:
    return sorted(day.day for day in bookable if day.day >= anchor)


def return_search_days(
    bookable: list[DayAvailability],
    anchor: date,
) -> list[date]:
    return sorted((day.day for day in bookable if day.day <= anchor), reverse=True)


def outbound_day_satisfied(
    flights: list[FlightLeg],
    day: date,
    config: SearchConfig,
) -> bool:
    on_day = _flights_on_day(flights, day)
    if not on_day:
        return False
    if config.earliest_departure:
        return any(
            flight.departure_time.time() >= config.earliest_departure for flight in on_day
        )
    return True


def return_day_satisfied(
    flights: list[FlightLeg],
    day: date,
    config: SearchConfig,
) -> bool:
    on_day = _flights_on_day(flights, day)
    if not on_day:
        return False
    if day == config.return_to and config.latest_return:
        return any(
            flight.arrival_time is not None
            and flight.arrival_time.time() <= config.latest_return
            for flight in on_day
        )
    return True


def anchor_pair_satisfied(
    outbound_flights: list[FlightLeg],
    return_flights: list[FlightLeg],
    config: SearchConfig,
) -> bool:
    return outbound_day_satisfied(
        outbound_flights, config.outbound_from, config
    ) and return_day_satisfied(return_flights, config.return_to, config)


def trim_flights_to_days(flights: list[FlightLeg], days: set[date]) -> list[FlightLeg]:
    if not days:
        return []
    return [
        flight
        for flight in flights
        if (flight.service_date or flight.departure_time.date()) in days
    ]


def choose_matching_days(
    outbound_flights: list[FlightLeg],
    return_flights: list[FlightLeg],
    outbound_days: list[DayAvailability],
    return_days: list[DayAvailability],
    config: SearchConfig,
) -> tuple[date | None, date | None]:
    chosen_out: date | None = None
    for day in outbound_search_days(outbound_days, config.outbound_from):
        if outbound_day_satisfied(outbound_flights, day, config):
            chosen_out = day
            break

    chosen_ret: date | None = None
    for day in return_search_days(return_days, config.return_to):
        if return_day_satisfied(return_flights, day, config):
            chosen_ret = day
            break

    return chosen_out, chosen_ret


def select_matching_flights(
    outbound_flights: list[FlightLeg],
    return_flights: list[FlightLeg],
    outbound_days: list[DayAvailability],
    return_days: list[DayAvailability],
    config: SearchConfig,
) -> tuple[list[FlightLeg], list[FlightLeg], date | None, date | None]:
    chosen_out, chosen_ret = choose_matching_days(
        outbound_flights,
        return_flights,
        outbound_days,
        return_days,
        config,
    )
    keep_out = {chosen_out} if chosen_out else set()
    keep_ret = {chosen_ret} if chosen_ret else set()

    if chosen_ret and chosen_ret != config.return_to:
        if _flights_on_day(return_flights, config.return_to):
            keep_ret.add(config.return_to)

    if chosen_out and chosen_out != config.outbound_from:
        if _flights_on_day(outbound_flights, config.outbound_from):
            keep_out.add(config.outbound_from)

    return (
        trim_flights_to_days(outbound_flights, keep_out),
        trim_flights_to_days(return_flights, keep_ret),
        chosen_out,
        chosen_ret,
    )

