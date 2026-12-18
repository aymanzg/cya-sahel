"""Employee contracts: length in years, end date, and the Qiwa export.

Qiwa's contract export has no end date, only the contract's status and dates of
creation and last update. The end date is therefore worked out here: from the
contract start (the joining date unless set), the contract renews every
"contract years" (1, 2 or 3...) and the end date is the end of the current term.
"""

from __future__ import annotations

import base64
import io
import re
from datetime import date, datetime

import frappe
from frappe.utils import add_days, add_years, cint, getdate, now_datetime, today

ACTIVE_WORDS = ("ساري", "موثق", "نشط", "فعال", "active", "valid")
ENDED_WORDS = ("إنهاء", "انهاء", "منتهي", "منتهى", "ملغ", "مرفوض", "terminat", "expired", "cancel", "reject")


def status_kind(status):
	s = (status or "").strip().lower()
	if any(w in s for w in ENDED_WORDS):
		return "ended"
	if any(w in s for w in ACTIVE_WORDS):
		return "active"
	return "pending" if s else ""


def term_end(start, years, on=None):
	"""End of the contract term that contains `on` (today): start + k*years - 1 day."""
	years = max(cint(years) or 1, 1)
	start, on = getdate(start), getdate(on or today())
	k = 1
	end = add_days(add_years(start, years * k), -1)
	while getdate(end) < on:
		k += 1
		end = add_days(add_years(start, years * k), -1)
	return getdate(end)


def contract_start(emp):
	return getdate(emp.get("sahl_contract_start") or emp.get("date_of_joining"))


def update_end_date(employee):
	e = frappe.db.get_value(
		"Employee", employee, ["name", "date_of_joining", "sahl_contract_start", "sahl_contract_years", "contract_end_date"], as_dict=True
	)
	if not e or not (e.sahl_contract_start or e.date_of_joining):
		return None
	end = term_end(contract_start(e), e.sahl_contract_years)
	if not e.contract_end_date or getdate(e.contract_end_date) != end:
		frappe.db.set_value("Employee", employee, "contract_end_date", end)
	return end


def roll_contract_ends():
	"""Daily: an active employee whose term ended renews for another term of
	their contract length (replaces the old one-year-only script)."""
	for e in frappe.get_all(
		"Employee",
		filters=[["status", "=", "Active"], ["contract_end_date", "is", "set"], ["contract_end_date", "<", today()]],
		fields=["name", "date_of_joining", "sahl_contract_start", "sahl_contract_years", "contract_end_date"],
	):
		years = max(cint(e.sahl_contract_years) or 1, 1)
		end = getdate(e.contract_end_date)
		while end < getdate(today()):
			end = getdate(add_years(end, years))
		frappe.db.set_value("Employee", e.name, "contract_end_date", end, update_modified=False)


# ---------------------------------------------------------------- import

HEADERS = {
	"id": ("employee id", "رقم الهوية", "رقم الإقامة", "رقم الاقامة", "الهوية", "id number", "iqama"),
	"name": ("employee name", "اسم الموظف", "الاسم"),
	"contract_id": ("contract id", "رقم العقد"),
	"type": ("contract type", "نوع العقد"),
	"created": ("created at", "تاريخ الإنشاء", "تاريخ الانشاء"),
	"updated": ("last updated", "آخر تحديث", "اخر تحديث", "تاريخ آخر تحديث"),
	"status": ("contract status", "حالة العقد"),
	"years": ("مدة العقد", "contract years", "contract length", "المدة"),
	"start": ("بداية العقد", "contract start", "تاريخ بداية العقد"),
}


def _norm(h):
	return re.sub(r"\s+", " ", str(h or "")).strip().lower()


def _cell_date(v):
	if v in (None, ""):
		return None
	if isinstance(v, datetime):
		return v.date()
	if isinstance(v, date):
		return v
	s = str(v).strip()
	for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y", "%Y-%m-%d %H:%M:%S"):
		try:
			return datetime.strptime(s[:19] if " " in s else s, fmt).date()
		except ValueError:
			continue
	return None


def _id(v):
	if v is None:
		return ""
	if isinstance(v, float) and v.is_integer():
		v = int(v)
	return re.sub(r"\D", "", str(v))


def read_rows(filename, content_b64):
	raw = base64.b64decode(content_b64.split(",", 1)[-1])
	if filename.lower().endswith((".xlsx", ".xlsm")):
		from openpyxl import load_workbook

		ws = load_workbook(io.BytesIO(raw), read_only=True, data_only=True).active
		rows = [list(r) for r in ws.iter_rows(values_only=True)]
	elif filename.lower().endswith(".csv"):
		import csv

		text = raw.decode("utf-8-sig", errors="replace")
		rows = list(csv.reader(io.StringIO(text)))
	else:
		frappe.throw("الملف يجب أن يكون Excel (xlsx) أو CSV")
	# the header row is the first one that has an ID column
	for i, r in enumerate(rows[:10]):
		cols = {}
		for j, h in enumerate(r):
			for key, names in HEADERS.items():
				if _norm(h) in names and key not in cols:
					cols[key] = j
		if "id" in cols and "status" in cols:
			return cols, rows[i + 1 :]
	frappe.throw("لم أجد عمودي «Employee ID» و«Contract status» في الملف")


def parse(filename, content_b64):
	cols, body = read_rows(filename, content_b64)
	get = lambda r, k: r[cols[k]] if k in cols and cols[k] < len(r) else None
	by_id = {}
	for r in body:
		ident = _id(get(r, "id"))
		if not ident:
			continue
		row = {
			"id": ident, "name": str(get(r, "name") or "").strip(),
			"contract_id": str(_id(get(r, "contract_id")) or get(r, "contract_id") or "").strip(),
			"type": str(get(r, "type") or "").strip(), "status": str(get(r, "status") or "").strip(),
			"created": _cell_date(get(r, "created")), "updated": _cell_date(get(r, "updated")),
			"years": cint(get(r, "years")) or None, "start": _cell_date(get(r, "start")),
		}
		row["kind"] = status_kind(row["status"])
		# several contracts for one employee (old ones ended): keep the live one,
		# else the most recently updated
		cur = by_id.get(ident)
		rank = lambda x: (x["kind"] == "active", x["kind"] == "pending", x["updated"] or date.min)
		if not cur or rank(row) > rank(cur):
			row["contracts"] = (cur or {}).get("contracts", 0) + 1
			by_id[ident] = row
		else:
			cur["contracts"] += 1
	return by_id, sorted(k for k in cols)
