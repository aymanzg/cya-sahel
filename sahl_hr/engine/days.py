"""Payable days for salary and GOSI days.

Salary days follow the 30-day policy the company already uses, so moving to the
engine does not change anyone's pay. GOSI days come from dates only: absence,
leave and lateness never reduce them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

FULL_MONTH_DAYS = 30


@dataclass(frozen=True)
class Period:
	start: date
	end: date
	joining: date | None = None
	leaving: date | None = None

	@property
	def actual_start(self) -> date:
		if self.joining and self.start < self.joining <= self.end:
			return self.joining
		return self.start

	@property
	def actual_end(self) -> date:
		if self.leaving and self.start <= self.leaving < self.end:
			return self.leaving
		return self.end

	@property
	def is_partial(self) -> bool:
		"""True when the employee joined or left inside the period."""
		return self.actual_start != self.start or self.actual_end != self.end

	@property
	def days_in_service(self) -> int:
		return (self.actual_end - self.actual_start).days + 1


@dataclass(frozen=True)
class SalaryDays:
	working_days: float
	missed_days: float
	payment_days: float  # calendar days worked, shown as HRMS payment_days
	payable_days: float  # days paid under the 30-day policy, used by formulas


def salary_days(
	period: Period,
	total_working_days: float,
	leave_without_pay: float,
	absent_days: float,
	late_days: float,
) -> SalaryDays:
	"""Days the salary is paid for.

	- Full month without missed days: 30, whatever the month length.
	- Full month with missed days: 30 minus missed days, except in a 31-day month
	  where unpaid leave alone, or fewer than 15 days left, counts calendar days.
	- Joined or left inside the period: days in service minus missed days.
	"""
	lwp = float(leave_without_pay or 0)
	absent = float(absent_days or 0)
	late = float(late_days or 0)
	missed = lwp + absent + late

	if period.is_partial:
		working = float(period.days_in_service)
	else:
		working = float(total_working_days or 31)

	worked = working - missed

	if period.is_partial:
		payable = working - missed
	elif working == 31:
		if missed == 0:
			payable = FULL_MONTH_DAYS
		elif lwp > 0 and absent == 0 and late == 0:
			payable = worked
		elif worked < 15:
			payable = worked
		else:
			payable = FULL_MONTH_DAYS - missed
	else:
		payable = FULL_MONTH_DAYS - missed

	if worked <= 0:
		payable = 0

	return SalaryDays(
		working_days=working,
		missed_days=missed,
		payment_days=max(0.0, worked),
		payable_days=max(0.0, float(payable)),
	)


def gosi_days(period: Period) -> int:
	"""Days the GOSI contribution is due for: 30 for a full period, else days in
	service capped at 30. Absence and leave are deliberately ignored."""
	if not period.is_partial:
		return FULL_MONTH_DAYS
	return max(0, min(FULL_MONTH_DAYS, period.days_in_service))
