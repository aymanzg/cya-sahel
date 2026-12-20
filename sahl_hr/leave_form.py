"""A printable leave request form on the company letterhead.

One request may be saved as several Leave Applications: HRMS books each
application against one allocation, so Sahl splits a leave at a period end,
and days past the annual balance go to unpaid leave. The form prints the
whole request: the applications Sahl saved together (same user, created in
the same moment) are printed as one, and the other leaves of the employee
that run on without a gap can be added to it."""

from __future__ import annotations

import frappe
from frappe.utils import add_days, flt

from sahl_hr import letters

FIELDS = ["name", "employee", "employee_name", "company", "leave_type", "from_date", "to_date", "total_leave_days",
		  "half_day", "status", "docstatus", "description", "posting_date", "owner", "creation", "leave_approver_name"]
TOGETHER_SECONDS = 60  # parts Sahl saves in one request are seconds apart
MAX_PARTS = 8


def _live(filters):
	rows = frappe.get_all("Leave Application", filters={**filters, "docstatus": ["<", 2], "status": ["not in", ["Rejected", "Cancelled"]]},
						  fields=FIELDS, order_by="creation", limit=1)
	return rows[0] if rows else None


def _chain(doc):
	"""Leaves of the employee that run on from this one without a gap, oldest first."""
	before, after, cur = [], [], doc
	while len(before) < MAX_PARTS and (cur := _live({"employee": doc.employee, "to_date": add_days(cur.from_date, -1)})):
		before.insert(0, cur)
	cur = doc
	while len(after) < MAX_PARTS and (cur := _live({"employee": doc.employee, "from_date": add_days(cur.to_date, 1)})):
		after.append(cur)
	return before + [doc] + after


def _together(a, b):
	return a.owner == b.owner and abs((b.creation - a.creation).total_seconds()) <= TOGETHER_SECONDS


def form(name):
	doc = frappe.db.get_value("Leave Application", name, FIELDS, as_dict=True)
	if not doc:
		frappe.throw("طلب الإجازة غير موجود", frappe.DoesNotExistError)
	parts = _chain(doc) if doc.docstatus < 2 and doc.status not in ("Rejected", "Cancelled") else [doc]
	i = next(k for k, p in enumerate(parts) if p.name == doc.name)
	# The parts saved with this one: walk out from it while neighbours were saved together.
	lo = i
	while lo > 0 and _together(parts[lo - 1], parts[lo]):
		lo -= 1
	hi = i
	while hi < len(parts) - 1 and _together(parts[hi], parts[hi + 1]):
		hi += 1
	annual = set(_annual_types())
	out = []
	for k, p in enumerate(parts):
		out.append({
			"name": p.name, "leave_type": p.leave_type, "from_date": str(p.from_date), "to_date": str(p.to_date),
			"days": flt(p.total_leave_days), "half_day": p.half_day, "status": p.status, "docstatus": p.docstatus,
			"description": p.description or "", "posting_date": str(p.posting_date or ""), "approver": p.leave_approver_name or "",
			"annual": p.leave_type in annual, "together": lo <= k <= hi,
		})

	e = frappe.db.get_value("Employee", doc.employee, ["employee_name", "designation", "department", "date_of_joining",
		"custom_nationality", "custom_id_number", "cell_number", "company"], as_dict=True) or {}
	return {
		"name": doc.name, "parts": out,
		"employee": {
			"name": doc.employee, "employee_name": e.get("employee_name") or doc.employee_name, "designation": e.get("designation") or "",
			"department": (e.get("department") or "").rsplit(" - ", 1)[0], "date_of_joining": str(e.get("date_of_joining") or ""),
			"nationality": e.get("custom_nationality") or "", "id_number": e.get("custom_id_number") or "", "mobile": e.get("cell_number") or "",
		},
		"company": doc.company, "letterhead": letters.letterhead(doc.company), "company_info": letters._company(doc.company),
		"signer": dict(zip(("name", "title"), letters._signer())),
	}


def _annual_types():
	from sahl_hr.api import _annual_types

	return _annual_types()
