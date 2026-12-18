"""GOSI contribution base, group and rate lookup."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

SAUDI_OLD = "Saudi - Old"
SAUDI_NEW = "Saudi - New"
NON_SAUDI = "Non-Saudi"
GROUPS = (SAUDI_OLD, SAUDI_NEW, NON_SAUDI)

DEFAULT_MAX_BASE = 45000.0


@dataclass(frozen=True)
class GosiRate:
	group: str
	from_date: date
	employee_rate: float  # percent, e.g. 9.75
	employer_rate: float = 0.0


def derive_group(id_type: str | None, is_old_gosi: bool | int | None) -> str:
	"""Group from the fields CYA already keeps on Employee."""
	if (id_type or "").strip() == "National ID":
		return SAUDI_OLD if is_old_gosi else SAUDI_NEW
	return NON_SAUDI


def contribution_base(basic: float, housing: float, max_base: float = DEFAULT_MAX_BASE) -> float:
	base = float(basic or 0) + float(housing or 0)
	return min(base, float(max_base or DEFAULT_MAX_BASE))


def rate_on(rates: Iterable[GosiRate], group: str, on_date: date) -> GosiRate | None:
	"""Latest rate of the group that is in force on the date."""
	best = None
	for rate in rates:
		if rate.group != group or rate.from_date > on_date:
			continue
		if best is None or rate.from_date > best.from_date:
			best = rate
	return best


def employee_contribution(base: float, employee_rate: float, days: float) -> float:
	return round(base * employee_rate / 100.0 * days / 30.0, 2)
