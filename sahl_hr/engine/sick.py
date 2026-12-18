"""Sick leave pay stages (Saudi Labor Law, article 117).

Within one year counted from the first sick day: the first 30 days at full pay,
the next 60 at three quarters, the next 30 without pay. The year restarts at the
first sick day that falls after the previous year ended. Days are counted
whether they are consecutive or spread out.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class SickStage:
	days: int
	paid_fraction: float


DEFAULT_STAGES = (SickStage(30, 1.0), SickStage(60, 0.75), SickStage(30, 0.0))
DEFAULT_WINDOW_DAYS = 365


@dataclass(frozen=True)
class SickDay:
	day: date
	number_in_year: int  # 1 for the first sick day of the sick year
	year_start: date
	paid_fraction: float

	@property
	def unpaid_fraction(self) -> float:
		return round(1.0 - self.paid_fraction, 6)


def paid_fraction_for(number_in_year: int, stages: Iterable[SickStage] = DEFAULT_STAGES) -> float:
	reached = 0
	for stage in stages:
		reached += stage.days
		if number_in_year <= reached:
			return stage.paid_fraction
	return 0.0


def classify_sick_days(
	sick_dates: Iterable[date],
	stages: Iterable[SickStage] = DEFAULT_STAGES,
	window_days: int = DEFAULT_WINDOW_DAYS,
) -> dict[date, SickDay]:
	"""Give every sick day its stage. Pass the employee's whole sick history
	(at least two windows back) so the count is right for the current period."""
	stages = tuple(stages)
	result: dict[date, SickDay] = {}
	year_start: date | None = None
	count = 0
	for day in sorted(set(sick_dates)):
		if year_start is None or (day - year_start).days >= window_days:
			year_start = day
			count = 0
		count += 1
		result[day] = SickDay(day, count, year_start, paid_fraction_for(count, stages))
	return result


def stage_changes(classified: dict[date, SickDay], start: date, end: date) -> list[SickDay]:
	"""Days inside [start, end] where the pay stage differs from the day before,
	for alerts such as "moved to three-quarter pay"."""
	changes = []
	previous = None
	for day in sorted(classified):
		info = classified[day]
		if previous is not None and info.paid_fraction != previous.paid_fraction and start <= day <= end:
			changes.append(info)
		previous = info
	return changes
