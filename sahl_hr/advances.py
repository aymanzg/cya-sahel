"""Postpone advance installments that fall in leave months.

An advance is deducted by a recurring Additional Salary ("خصم السلف") over a
range of months. When an employee spends more than half of a month on annual
or unpaid leave, the slip of that month has little or nothing to deduct from,
so the installment moves to the end of the plan instead.

A plan whose earlier months were already deducted keeps those months: its end
date is cut back (the document is submitted and HRMS offers no amendment for
this), and the remaining months become new Additional Salary documents. Months
of a submitted salary slip are never moved.
"""

from __future__ import annotations

import calendar
from collections import defaultdict

import frappe
from frappe.utils import add_days, add_months, cint, flt, get_first_day, get_last_day, getdate, today

from sahl_hr import payroll

COMPONENT = "خصم السلف"
LEAVE_SHARE = 0.5  # a month is skipped when leave covers more than this share of it


def enabled():
	return bool(cint(frappe.db.get_single_value(payroll.SETTINGS, "postpone_advance_on_leave")))


def _leave_types():
	sick = set(payroll.sick_leave_types())
	return [
		lt.name for lt in frappe.get_all("Leave Type", fields=["name", "is_lwp", "is_ppl", "fraction_of_daily_salary_per_leave"])
		if lt.name not in sick and (lt.is_lwp or (lt.is_ppl and flt(lt.fraction_of_daily_salary_per_leave) == 0))
	]


def _months(start, end):
	m, out = get_first_day(start), []
	while m <= getdate(end):
		out.append(m)
		m = add_months(m, 1)
	return out


def plan_months(from_date, to_date):
	"""Months a recurring plan deducts in: HRMS takes it into a monthly slip
	when the plan covers the slip's last day."""
	start, end = getdate(from_date), getdate(to_date)
	return [m for m in _months(start, end) if start <= get_last_day(m) <= end]


def leave_months(employee, start, end):
	"""Month starts in [start, end] that the employee spends mostly on leave."""
	covered = defaultdict(int)
	for la in frappe.get_all(
		"Leave Application",
		filters={"employee": employee, "docstatus": 1, "status": "Approved", "leave_type": ["in", _leave_types()],
				 "from_date": ["<=", get_last_day(end)], "to_date": [">=", get_first_day(start)]},
		fields=["from_date", "to_date"],
	):
		d = getdate(la.from_date)
		while d <= getdate(la.to_date):
			covered[get_first_day(d)] += 1
			d = add_days(d, 1)
	return {m for m, n in covered.items() if n > calendar.monthrange(m.year, m.month)[1] * LEAVE_SHARE}


def _locked_months(employee):
	return {
		getdate(r) for r in frappe.get_all(
			"Salary Slip", filters={"employee": employee, "docstatus": 1}, pluck="start_date"
		)
	}


def _runs(months):
	"""Contiguous runs of month starts: [[m1, m2], [m5], ...]."""
	runs = []
	for m in sorted(months):
		if runs and add_months(runs[-1][-1], 1) == m:
			runs[-1].append(m)
		else:
			runs.append([m])
	return runs


def _new_plan(src, months):
	add = frappe.new_doc("Additional Salary")
	add.update({
		"employee": src.employee, "company": src.company, "salary_component": src.salary_component,
		"currency": src.currency, "amount": src.amount, "is_recurring": 1,
		"from_date": months[0], "to_date": get_last_day(months[-1]),
		"ref_doctype": src.ref_doctype, "ref_docname": src.ref_docname,
		"overwrite_salary_structure_amount": src.overwrite_salary_structure_amount,
	})
	add.flags.ignore_permissions = True
	add.insert()
	add.submit()
	return add.name


def postpone_for_employee(employee):
	"""Move this employee's installments out of leave months. Returns one line
	per changed plan."""
	plans = frappe.get_all(
		"Additional Salary",
		filters={"employee": employee, "docstatus": 1, "disabled": 0, "salary_component": COMPONENT,
				 "ref_doctype": "Employee Advance", "ref_docname": ["is", "set"]},
		fields=["name", "is_recurring", "from_date", "to_date", "payroll_date", "amount", "ref_docname"],
		order_by="from_date",
	)
	if not plans:
		return []
	locked = _locked_months(employee)
	first = min(getdate(p.from_date if p.is_recurring else p.payroll_date) for p in plans)
	last = max(getdate(p.to_date if p.is_recurring else p.payroll_date) for p in plans)
	skip = leave_months(employee, first, add_months(last, 36))
	changes = []

	for p in plans:
		months = plan_months(p.from_date, p.to_date) if p.is_recurring else [get_first_day(p.payroll_date)]
		moved = sorted(m for m in months if m in skip and m not in locked)
		if not moved or not months:
			continue
		kept = [m for m in months if m not in moved]
		# a moved installment goes to a month still open: never one whose slip
		# is submitted, nor one before the current month (its payroll is done)
		extra, m = [], max(add_months(months[-1], 1), get_first_day(today()))
		while len(extra) < len(moved):
			if m not in skip and m not in locked:
				extra.append(m)
			m = add_months(m, 1)
		prefix = [m for m in months if m < moved[0]]
		rest = sorted([m for m in kept if m >= moved[0]] + extra)

		advance_before = frappe.db.get_value("Employee Advance", p.ref_docname, ["return_amount"], as_dict=True)
		save_point = "sahl_postpone"
		frappe.db.savepoint(save_point)
		try:
			src = frappe.get_doc("Additional Salary", p.name)
			if prefix:
				new_end = get_last_day(prefix[-1])
				frappe.db.set_value("Additional Salary", p.name, "to_date", new_end, update_modified=True)
				src.add_comment("Info", f"سهل: قُصّرت الخطة إلى {new_end} لتأجيل أقساط أشهر الإجازة")
			else:
				src.flags.ignore_permissions = True
				src.cancel()
			created = [_new_plan(src, run) for run in _runs(rest)]
		except Exception:
			frappe.db.rollback(save_point=save_point)
			frappe.log_error(title=f"Sahl: postpone advance {p.ref_docname}")
			changes.append({"advance": p.ref_docname, "error": True, "months": [str(m)[:7] for m in moved]})
			continue
		# HRMS adds each submitted plan's monthly amount to the advance's
		# returned amount; moving months returns nothing, so put it back.
		if advance_before:
			frappe.db.set_value("Employee Advance", p.ref_docname, "return_amount", advance_before.return_amount, update_modified=False)
			frappe.get_doc("Employee Advance", p.ref_docname).set_status(update=True)
		changes.append({
			"advance": p.ref_docname, "amount": flt(p.amount), "months": [str(m)[:7] for m in moved],
			"to": [str(m)[:7] for m in extra], "plans": created,
		})

	if changes:
		_refresh_drafts(employee, {m for c in changes for m in c["months"] + c.get("to", [])})
	return changes


def _refresh_drafts(employee, month_keys):
	for name, start in frappe.get_all(
		"Salary Slip", filters={"employee": employee, "docstatus": 0}, fields=["name", "start_date"], as_list=True
	):
		if str(start)[:7] in month_keys:
			slip = frappe.get_doc("Salary Slip", name)
			slip.flags.ignore_permissions = True
			slip.save()


def describe(changes):
	lines = []
	for c in changes:
		if c.get("error"):
			lines.append(f"تعذّر تأجيل أقساط السلفة {c['advance']} لأشهر {', '.join(c['months'])}: راجعها يدوياً")
		else:
			lines.append(f"أُجّل قسط السلفة ({c['amount']:g}) من {', '.join(c['months'])} إلى {', '.join(c['to'])}")
	return lines


def on_leave_submit(doc, method=None):
	"""Leave Application on_submit: postpone installments if the leave is approved."""
	if doc.status != "Approved" or not enabled():
		return
	try:
		changes = postpone_for_employee(doc.employee)
	except Exception:
		frappe.log_error(title=f"Sahl: postpone advances for {doc.employee}")
		return
	if changes:
		frappe.flags.sahl_postponed = (frappe.flags.sahl_postponed or []) + describe(changes)
		frappe.msgprint("<br>".join(describe(changes)), title="أقساط السلف", indicator="blue")
