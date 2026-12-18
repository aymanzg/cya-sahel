"""Frappe side of the engine: reads HRMS data, calls sahl_hr.engine, writes back."""

from __future__ import annotations

from datetime import timedelta

import frappe
from frappe.utils import flt, getdate

from sahl_hr.engine import days, gosi, sick

SETTINGS = "Sahl HR Settings"
WORKER, STAFF = "worker", "staff"

# Values the unified salary structure's formulas read.
SSA_AMOUNT_KEYS = ("base", "variable", "custom_housing", "custom_transportation")
FORMULA_KEYS = ("sahl_category", "sahl_payable_days", "sahl_gosi_days", "sahl_gosi_base", "sahl_gosi_rate")


def settings():
	return frappe.get_cached_doc(SETTINGS)


def engine_enabled() -> bool:
	return bool(frappe.db.get_single_value(SETTINGS, "enable_engine"))


def category_for(grade: str | None) -> str:
	s = settings()
	for row in s.grade_categories or []:
		if row.grade == grade:
			return row.category
	return s.default_category or STAFF


def sick_leave_types() -> set[str]:
	return {row.leave_type for row in settings().sick_leave_types or []}


def sick_stages() -> tuple[sick.SickStage, ...]:
	s = settings()
	return (
		sick.SickStage(int(s.sick_full_days or 30), 1.0),
		sick.SickStage(int(s.sick_partial_days or 60), flt(s.sick_partial_paid or 0.75)),
		sick.SickStage(int(s.sick_unpaid_days or 30), 0.0),
	)


def gosi_rates() -> list[gosi.GosiRate]:
	rows = frappe.get_all(
		"Sahl GOSI Rate", fields=["gosi_group", "from_date", "employee_rate", "employer_rate"]
	)
	return [
		gosi.GosiRate(r.gosi_group, getdate(r.from_date), flt(r.employee_rate), flt(r.employer_rate))
		for r in rows
	]


def employee_gosi_group(employee: str) -> str:
	emp = frappe.get_cached_doc("Employee", employee)
	if emp.get("sahl_gosi_group"):
		return emp.sahl_gosi_group
	return gosi.derive_group(emp.get("custom_id_type"), emp.get("custom_is_old_gosi"))


def set_gosi_group_if_missing(doc, method=None):
	"""Employee validate hook: new employees get their GOSI group without anyone
	having to pick it."""
	if not doc.get("sahl_gosi_group"):
		doc.sahl_gosi_group = gosi.derive_group(doc.get("custom_id_type"), doc.get("custom_is_old_gosi"))


def late_days(employee: str, start, end) -> float:
	"""Quarter day (by default) for every present day with a late entry or early exit."""
	count = frappe.db.count(
		"Attendance",
		{
			"employee": employee,
			"attendance_date": ["between", [start, end]],
			"status": "Present",
			"docstatus": 1,
		},
	)
	if not count:
		return 0.0
	flagged = frappe.db.sql(
		"""select count(*) from `tabAttendance`
		where employee=%s and attendance_date between %s and %s and status='Present'
		and docstatus=1 and (late_entry=1 or early_exit=1)""",
		(employee, start, end),
	)[0][0]
	return flt(flagged) * flt(settings().late_fraction or 0.25)


def gosi_leaving_date(slip):
	"""Last working day for GOSI: relieving date, else resignation date."""
	emp = frappe.get_cached_doc("Employee", slip.employee)
	return emp.get("relieving_date") or emp.get("resignation_letter_date")


def apply_days(slip) -> None:
	"""Replace HRMS payment days with the engine's, and record the GOSI days."""
	start, end = getdate(slip.start_date), getdate(slip.end_date)
	joining = getdate(slip.joining_date) if slip.joining_date else None
	relieving = getdate(slip.relieving_date) if slip.relieving_date else None
	gosi_leaving = gosi_leaving_date(slip)

	late = late_days(slip.employee, start, end)
	result = days.salary_days(
		days.Period(start, end, joining, relieving),
		slip.total_working_days,
		slip.leave_without_pay,
		slip.absent_days,
		late,
	)
	slip.payment_days = result.payment_days
	slip.sahl_payable_days = result.payable_days
	slip.sahl_gosi_days = days.gosi_days(
		days.Period(start, end, joining, getdate(gosi_leaving) if gosi_leaving else None)
	)
	slip.sahl_category = category_for(frappe.get_cached_value("Employee", slip.employee, "grade"))
	slip.sahl_gosi_group = employee_gosi_group(slip.employee)

	# Fields the old CYA setup and reports (gastat_reports) read.
	if slip.meta.has_field("custom_payable_days"):
		slip.custom_payable_days = result.payable_days
	if slip.meta.has_field("custom_quarter_day_deductions"):
		slip.custom_quarter_day_deductions = late


def add_formula_values(slip, data, default_data) -> None:
	ssa = getattr(slip, "_salary_structure_assignment", None) or {}
	base = gosi.contribution_base(
		ssa.get("base"), ssa.get("custom_housing"), flt(settings().gosi_max_base) or gosi.DEFAULT_MAX_BASE
	)
	group = slip.get("sahl_gosi_group") or employee_gosi_group(slip.employee)
	rate = gosi.rate_on(gosi_rates(), group, getdate(slip.end_date))
	slip.sahl_gosi_rate = rate.employee_rate if rate else 0.0

	values = {
		"sahl_category": slip.get("sahl_category") or STAFF,
		"sahl_payable_days": flt(slip.get("sahl_payable_days")),
		"sahl_gosi_days": flt(slip.get("sahl_gosi_days")),
		"sahl_gosi_base": base,
		"sahl_gosi_rate": slip.sahl_gosi_rate,
	}
	# Monthly amounts always come from the assignment. Salary Slip has its own
	# custom_housing / custom_transportation fields (filled by a server script
	# on save), which are empty while the slip is calculated and would
	# otherwise shadow the assignment's values.
	for key in SSA_AMOUNT_KEYS:
		values[key] = flt(ssa.get(key))
	data.update(values)
	# Un-prorated defaults: a full month.
	default_data.update(values | {"sahl_payable_days": days.FULL_MONTH_DAYS, "sahl_gosi_days": days.FULL_MONTH_DAYS})


def classified_sick_days(employee: str, until) -> dict:
	types = sick_leave_types()
	if not types:
		return {}
	window = int(settings().sick_window_days or sick.DEFAULT_WINDOW_DAYS)
	since = getdate(until) - timedelta(days=window * 2)
	dates = frappe.get_all(
		"Attendance",
		filters={
			"employee": employee,
			"docstatus": 1,
			"status": ["in", ["On Leave", "Half Day"]],
			"leave_type": ["in", list(types)],
			"attendance_date": ["between", [since, until]],
		},
		pluck="attendance_date",
	)
	return sick.classify_sick_days([getdate(d) for d in dates], sick_stages(), window)


def lwp_and_absent_from_attendance(slip, holidays, half_day_fraction, consider_marked_attendance_on_holidays):
	"""HRMS's attendance-based count with two corrections:

	1. A partially paid leave deducts (1 - paid fraction) of a day, as HRMS
	   already does for leave applications. HRMS's attendance path deducts the
	   paid fraction instead, so a three-quarter-pay day lost three quarters.
	2. Sick leave days are paid by their stage in the employee's sick year
	   (article 117), whichever sick leave type was picked.
	"""
	lwp = 0.0
	absent = 0
	leave_type_map = slip.get_leave_type_map()
	sick_types = sick_leave_types()
	sick_info = classified_sick_days(slip.employee, slip.actual_end_date) if sick_types else {}
	rows = slip.get_employee_attendance(start_date=slip.start_date, end_date=slip.actual_end_date)

	for d in rows:
		leave_type = d.leave_type
		is_sick = bool(leave_type) and leave_type in sick_types
		in_map = bool(leave_type) and leave_type in leave_type_map

		if d.status in ("Half Day", "On Leave") and leave_type and not (is_sick or in_map):
			continue

		if not consider_marked_attendance_on_holidays and getdate(d.attendance_date) in holidays:
			if d.status in ("Absent", "Half Day") or (
				in_map and not is_sick and not leave_type_map[leave_type]["include_holiday"]
			):
				continue

		if is_sick and d.status in ("On Leave", "Half Day"):
			info = sick_info.get(getdate(d.attendance_date))
			unpaid = info.unpaid_fraction if info else 0.0
			if d.status == "Half Day":
				unpaid *= 1 - half_day_fraction
			lwp += unpaid
			continue

		if d.status in ("Half Day", "On Leave") and in_map:
			equivalent = (1 - half_day_fraction) if d.status == "Half Day" else 1.0
			lt = leave_type_map[leave_type]
			if lt["is_ppl"]:
				paid = flt(lt["fraction_of_daily_salary_per_leave"])
				equivalent *= (1 - paid) if paid else 1.0
			lwp += equivalent
		elif d.status == "Absent":
			absent += 1

	return lwp, absent
