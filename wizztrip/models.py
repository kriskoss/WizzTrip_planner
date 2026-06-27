from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional


@dataclass
class DayAvailability:
    day: date
    price: Optional[float]
    currency: Optional[str]


@dataclass
class FlightLeg:
    direction: str  # "outbound" or "return"
    departure_time: datetime
    flight_number: str
    price: Optional[float]
    currency: Optional[str]
    arrival_time: Optional[datetime] = None
    service_date: Optional[date] = None
    arrival_estimated: bool = False


def _has_bookable_days(days: list[DayAvailability]) -> bool:
    return any(day.price is not None and day.price > 0 for day in days)


@dataclass
class RouteResult:
    destination: str
    destination_name: str
    outbound_days: list[DayAvailability] = field(default_factory=list)
    return_days: list[DayAvailability] = field(default_factory=list)
    outbound_flights: list[FlightLeg] = field(default_factory=list)
    return_flights: list[FlightLeg] = field(default_factory=list)
    error: Optional[str] = None

    @property
    def scan_ok(self) -> bool:
        if self.error:
            return False
        return _has_bookable_days(self.outbound_days) and _has_bookable_days(self.return_days)

    @property
    def round_trip_available(self) -> bool:
        if not self.scan_ok:
            return False
        if self.outbound_flights or self.return_flights:
            return bool(self.outbound_flights and self.return_flights)
        return True

    @property
    def earliest_outbound(self) -> Optional[DayAvailability]:
        return self.outbound_days[0] if self.outbound_days else None

    @property
    def latest_outbound(self) -> Optional[DayAvailability]:
        return self.outbound_days[-1] if self.outbound_days else None

    @property
    def earliest_return(self) -> Optional[DayAvailability]:
        return self.return_days[0] if self.return_days else None

    @property
    def latest_return(self) -> Optional[DayAvailability]:
        return self.return_days[-1] if self.return_days else None
