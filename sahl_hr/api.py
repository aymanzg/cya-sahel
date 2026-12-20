"""Endpoints for the Sahl HR interface (/sahl). Every call checks the HR roles
first; the queries then read with frappe.get_all, so a call never returns more
than an HR user could already see in the desk."""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import contextmanager
import json
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import add_days, add_months, add_years, cint, flt, get_first_day, get_last_day, getdate, now_datetime, today

from sahl_hr import payroll
from sahl_hr.engine import gosi
from sahl_hr.setup import constants as C

MANAGER_ROLES = ("HR Manager", "System Manager")
# Sections of /sahl and the site's own roles that open them (the roles and
# their document permissions are managed in ERPNext, not by this app). HR
# Manager and System Manager open every section; HR User alone gets the
# employee list. Writes still go through Frappe permissions of the role.
SECTION_ROLES = {
	"attendance": ("الحضور",),
	"leaves": ("اجازات",),
	"payroll": ("رواتب", "ادخال رواتب موظفين"),
	"advances": ("سلف",),
	"letters": ("خطابات",),
}
HR_ROLES = (*MANAGER_ROLES, "HR User", *(r for roles in SECTION_ROLES.values() for r in roles))
SECTION_LABELS = {"attendance": "الحضور", "leaves": "الإجازات", "payroll": "الرواتب", "advances": "السلف", "letters": "الخطابات", "manager": "مدير الموارد البشرية"}
PROBATION_DAYS = 90
ACTIVE = {"status": "Active"}


def access(user=None):
	"""Sections this user can open: {"manager", "attendance", "leaves", "payroll", "advances"} -> bool."""
	roles = set(frappe.get_roles(user))
	manager = bool(roles & set(MANAGER_ROLES))
	out = {k: manager or bool(roles & set(r)) for k, r in SECTION_ROLES.items()}
	out["manager"] = manager
	return out


def can(section):
	return bool(access().get(section))


# Actions that need a document right on top of the section (the site's own
# role permissions decide, e.g. «اجازات» enters leaves but does not approve).
ACTIONS = {
	"approve_leave": ("Leave Application", "submit", "اعتماد الإجازات"),
	"approve_advance": ("Employee Advance", "submit", "اعتماد السلف"),
	"run_payroll": ("Payroll Entry", "submit", "إنشاء دفعة الرواتب"),
}


def allowed(action):
	doctype, ptype, _label = ACTIONS[action]
	return bool(frappe.has_permission(doctype, ptype))


def _install_leave_access_hook():
	"""Wrap HRMS validate_leave_access once: it is skipped only while the
	current request set frappe.flags.sahl_leave_access (request-local, so other
	users and threads are never affected)."""
	from hrms.hr.doctype.leave_application import leave_application as la

	if getattr(la.validate_leave_access, "_sahl", False):
		return
	original = la.validate_leave_access

	def validate_leave_access(*args, **kwargs):
		if frappe.flags.get("sahl_leave_access"):
			return None
		return original(*args, **kwargs)

	validate_leave_access._sahl = True
	la.validate_leave_access = validate_leave_access


@contextmanager
def leave_access():
	"""HRMS shows balances and validates leaves only for users who can read the
	Employee record; the leave staff role («اجازات») cannot. Inside a call the
	section guard has already allowed, skip that one check."""
	if not can("leaves"):
		yield
		return
	_install_leave_access_hook()
	before = frappe.flags.get("sahl_leave_access")
	frappe.flags.sahl_leave_access = True
	try:
		yield
	finally:
		frappe.flags.sahl_leave_access = before


def need(action):
	if not allowed(action):
		frappe.throw(f"ليست لديك صلاحية {ACTIONS[action][2]}", frappe.PermissionError)


def guard(section=None):
	"""Every endpoint: a Sahl role, and the section's role when it names one."""
	frappe.only_for(HR_ROLES)
	if section and not can(section):
		frappe.throw(f"ليست لديك صلاحية {SECTION_LABELS.get(section, section)}", frappe.PermissionError)


def _company(company=None):
	if company:
		return company
	return frappe.defaults.get_user_default("Company") or frappe.db.get_value(
		"Employee", ACTIVE, "company", order_by="creation desc"
	)


def _list_filters(company=None):
	return [["status", "=", "Active"]] + ([["company", "=", company]] if company else [])


def _emp_filters(company=None, **extra):
	f = {"status": "Active", **extra}
	if company:
		f["company"] = company
	return f


# ------------------------------------------------------------------ boot


@frappe.whitelist()
def boot():
	guard()
	user = frappe.get_cached_doc("User", frappe.session.user)
	companies = frappe.db.sql_list(
		"select company from tabEmployee where status='Active' group by company order by count(*) desc"
	)
	rates = [
		{"group": r.gosi_group, "from_date": str(r.from_date), "employee": flt(r.employee_rate), "employer": flt(r.employer_rate)}
		for r in frappe.get_all("Sahl GOSI Rate", fields=["gosi_group", "from_date", "employee_rate", "employer_rate"])
	]
	return {
		"user": {"name": user.full_name or user.name, "initial": (user.first_name or user.name)[:1]},
		"roles": [r for r in HR_ROLES if r in frappe.get_roles()],
		"access": access(),
		"can": {k: allowed(k) for k in ACTIONS},
		"companies": companies,
		"company": companies[0] if companies else None,
		"today": today(),
		"gosi_rates": rates,
		"gosi_max_base": flt(frappe.db.get_single_value(payroll.SETTINGS, "gosi_max_base")) or gosi.DEFAULT_MAX_BASE,
	}


# ------------------------------------------------------------- dashboard


@frappe.whitelist()
def dashboard(company=None):
	guard()
	day = getdate(today())
	active = frappe.db.count("Employee", _emp_filters(company))

	att_filters = {"attendance_date": day, "docstatus": 1}
	if company:
		att_filters["company"] = company
	rows = frappe.get_all("Attendance", filters=att_filters, fields=["status", "leave_type", "late_entry", "early_exit"])
	sick_types = payroll.sick_leave_types()
	present = sum(1 for r in rows if r.status in ("Present", "Work From Home", "Half Day"))
	on_leave = sum(1 for r in rows if r.status == "On Leave")
	sick = sum(1 for r in rows if r.status == "On Leave" and r.leave_type in sick_types)
	absent = sum(1 for r in rows if r.status == "Absent")
	late = sum(1 for r in rows if r.status == "Present" and (r.late_entry or r.early_exit))

	week = []
	for i in range(6, -1, -1):
		d = add_days(day, -i)
		f = {"attendance_date": d, "docstatus": 1, "status": ["in", ["Present", "Work From Home", "Half Day"]]}
		if company:
			f["company"] = company
		week.append({"date": str(d), "present": frappe.db.count("Attendance", f)})

	alerts = summarize_alerts(_visible_alerts(cached_alerts(company)))
	return {
		"active": active,
		"today": {
			"present": present,
			"on_leave": on_leave,
			"sick": sick,
			"absent": absent,
			"late": late,
			"unmarked": max(0, active - len(rows)),
		},
		"week": week,
		"alerts": alerts,
		"alert_count": sum(a["count"] for a in alerts),
		"pending": len(_pending_requests(company)),
		"calendar": month_calendar(company, str(day)),
	}


@frappe.whitelist()
def month_calendar(company=None, date=None):
	guard()
	start = get_first_day(date or today())
	end = get_last_day(start)
	leave_days = Counter()
	f = {"status": "Approved", "docstatus": 1, "from_date": ["<=", end], "to_date": [">=", start]}
	if company:
		f["company"] = company
	for la in frappe.get_all("Leave Application", filters=f, fields=["from_date", "to_date"]):
		d = max(getdate(la.from_date), start)
		while d <= min(getdate(la.to_date), end):
			leave_days[d.day] += 1
			d += timedelta(days=1)
	expiries = Counter()
	ef = _emp_filters(company, custom_id_expiration_date=["between", [start, end]])
	for e in frappe.get_all("Employee", filters=ef, pluck="custom_id_expiration_date"):
		expiries[getdate(e).day] += 1
	return {
		"start": str(start),
		"days": (end - start).days + 1,
		"first_weekday": start.isoweekday() % 7,  # 0 = Sunday
		"leaves": dict(leave_days),
		"expiries": dict(expiries),
	}


# ---------------------------------------------------------------- alerts


@frappe.whitelist()
def alerts(company=None):
	guard()
	out = get_alerts(company)
	frappe.cache.set_value(f"sahl_alerts:{frappe.local.site}:{company or ''}:{today()}", out, expires_in_sec=ALERTS_CACHE_SECONDS)
	return _visible_alerts(out)


ALERT_GROUPS = {
	"id_expired": ("هويات وإقامات منتهية حسب النظام", "حدّث تاريخ الانتهاء في ملف الموظف بعد التجديد", "high"),
	"id": ("هويات وإقامات تنتهي خلال 30 يوماً", "", "high"),
	"salary": ("موظفون بدون راتب مُعيَّن", "لن تصدر لهم قسيمة راتب", "high"),
	"sick": ("انتقال في مراحل الإجازة المرضية", "المادة 117: بعد 30 يوماً ثلاثة أرباع الأجر، وبعد 90 بدون أجر", "medium"),
	"probation": ("فترات تجربة تنتهي خلال 30 يوماً", "قرّر التثبيت قبل نهاية الفترة", "medium"),
	"contract": ("عقود تنتهي خلال 60 يوماً", "التجديد أو الإشعار بعدم التجديد", "low"),
	"qiwa": ("عقود منتهية في قوى لموظفين على رأس العمل", "جدّد العقد في قوى أو حدّث حالة الموظف", "high"),
	"leave_pay": ("إجازات سنوية قريبة لم يُصرف بدلها", "يُصرف راتب الإجازة قبل السفر", "medium"),
	"leave_year": ("أرصدة الإجازات للسنة الجديدة لم تُفتح", "افتحها مع ترحيل المتبقي قبل بداية السنة", "high"),
}


# The section whose staff see each kind of alert.
ALERT_SECTION = {
	"id_expired": "manager", "id": "manager", "probation": "manager", "contract": "manager", "qiwa": "manager",
	"salary": "payroll", "leave_pay": "payroll", "sick": "leaves", "leave_year": "leaves",
}


def _visible_alerts(items):
	a = access()
	return [x for x in items if a.get(ALERT_SECTION.get(x["kind"], "manager"))]


def summarize_alerts(items):
	"""One line per kind with a count and the nearest case."""
	by_kind = defaultdict(list)
	for a in items:
		by_kind[a["kind"]].append(a)
	out = []
	for kind, (title, detail, level) in ALERT_GROUPS.items():
		rows = by_kind.get(kind)
		if not rows:
			continue
		first = rows[0]
		out.append({
			"kind": kind, "level": level, "title": title, "count": len(rows),
			"detail": first["title"] if len(rows) == 1 else (detail or f"أقربها: {first['title']}"),
		})
	return out


def _alert(kind, level, title, detail, employee=None, date=None, link=None):
	return {"kind": kind, "level": level, "title": title, "detail": detail, "employee": employee, "date": date, "link": link}


ALERTS_CACHE_SECONDS = 120


def cached_alerts(company=None):
	"""Company alerts for the dashboard counts, kept two minutes: computing
	them reads every employee (sick leave stages most of all). The alerts
	page itself always recomputes and refreshes this."""
	key = f"sahl_alerts:{frappe.local.site}:{company or ''}:{today()}"
	hit = frappe.cache.get_value(key)
	if hit is not None:
		return hit
	out = get_alerts(company)
	frappe.cache.set_value(key, out, expires_in_sec=ALERTS_CACHE_SECONDS)
	return out


def get_alerts(company=None, employee=None):
	"""All alerts of the company, or of one employee only (the profile)."""
	day = getdate(today())
	out = []
	emp_fields = ["name", "employee_name"]
	one = [["name", "=", employee]] if employee else []

	# "is set" first: Frappe compares an empty date as 0001-01-01, so a missing
	# expiry date would otherwise read as already expired.
	for e in frappe.get_all(
		"Employee",
		filters=[*_list_filters(company), *one, ["custom_id_expiration_date", "is", "set"], ["custom_id_expiration_date", "<=", add_days(day, 30)]],
		fields=emp_fields + ["custom_id_expiration_date", "custom_id_type"],
		order_by="custom_id_expiration_date",
	):
		exp = getdate(e.custom_id_expiration_date)
		label = "الإقامة" if e.custom_id_type == "Iqama" else "الهوية"
		if exp < day:
			out.append(_alert("id_expired", "high", f"{label} منتهية: {e.employee_name}", f"انتهت في {exp}", e.name, str(exp)))
		else:
			out.append(_alert("id", "high", f"{label} تنتهي خلال {(exp - day).days} يوماً: {e.employee_name}", f"تاريخ الانتهاء {exp}", e.name, str(exp)))

	for e in frappe.get_all(
		"Employee",
		filters=[*_list_filters(company), *one, ["final_confirmation_date", "is", "set"], ["final_confirmation_date", "between", [day, add_days(day, 30)]]],
		fields=emp_fields + ["final_confirmation_date"],
		order_by="final_confirmation_date",
	):
		out.append(_alert("probation", "medium", f"فترة التجربة تنتهي: {e.employee_name}", f"قرّر التثبيت قبل {e.final_confirmation_date}", e.name, str(e.final_confirmation_date)))

	for e in frappe.get_all(
		"Employee",
		filters=[*_list_filters(company), *one, ["contract_end_date", "is", "set"], ["contract_end_date", "between", [day, add_days(day, 60)]]],
		fields=emp_fields + ["contract_end_date"],
		order_by="contract_end_date",
	):
		out.append(_alert("contract", "medium", f"العقد ينتهي: {e.employee_name}", f"في {e.contract_end_date}: التجديد أو الإشعار بعدم التجديد", e.name, str(e.contract_end_date)))

	out += _sick_alerts(company, day, employee)
	out += _leave_pay_alerts(company, day, employee)
	out += _qiwa_alerts(company, employee)
	if not employee:
		out += _leave_year_alerts(company)

	with_ssa = set(frappe.db.sql_list("select distinct employee from `tabSalary Structure Assignment` where docstatus=1"
									   + (" and employee=%s" if employee else ""), [employee] if employee else []))
	missing = [
		e for e in frappe.get_all("Employee", filters=_emp_filters(company, **({"name": employee} if employee else {})), fields=emp_fields)
		if e.name not in with_ssa
	]
	for e in missing:
		out.append(_alert("salary", "high", f"بدون راتب مُعيَّن: {e.employee_name}", "لن تصدر له قسيمة راتب", e.name))
	return out


def _qiwa_alerts(company, employee=None):
	if not frappe.get_meta("Employee").has_field("sahl_qiwa_status"):
		return []
	from sahl_hr import contracts

	return [
		_alert("qiwa", "high", f"العقد منتهٍ في قوى: {e.employee_name}", f"حالة قوى: {e.sahl_qiwa_status}", e.name, None,
			   f"employee/{e.name}?tab=data")
		for e in frappe.get_all("Employee", filters=[*_list_filters(company), *([["name", "=", employee]] if employee else []), ["sahl_qiwa_status", "is", "set"]],
								fields=["name", "employee_name", "sahl_qiwa_status"])
		if contracts.status_kind(e.sahl_qiwa_status) == "ended"
	]


def _leave_year_alerts(company):
	"""In December: next year's annual balances are not opened yet."""
	d = getdate(today())
	if d.month != 12 or not frappe.get_meta("Leave Allocation").has_field("sahl_managed"):
		return []
	year = d.year + 1
	opened = frappe.db.sql(
		"""select count(*) from `tabLeave Allocation` la join tabEmployee e on e.name = la.employee
		where la.docstatus = 1 and la.sahl_managed = 1 and la.to_date >= %s and e.company = %s""",
		(f"{year}-12-31", company))[0][0] if company else 1
	if opened:
		return []
	return [_alert("leave_year", "high", f"أرصدة إجازات {year} لم تُفتح",
				   f"بدونها لا تُسجَّل إجازات من 1 يناير {year}", None, None, f"leaves/year?year={year}")]


def _leave_pay_alerts(company, day, employee=None):
	types = _annual_types()
	if not types:
		return []
	filters = {"docstatus": 1, "status": "Approved", "leave_type": ["in", types],
			   "from_date": ["between", [add_days(day, -7), add_days(day, 14)]]}
	if company:
		filters["company"] = company
	if employee:
		filters["employee"] = employee
	out = []
	for la in frappe.get_all("Leave Application", filters=filters,
							 fields=["name", "employee", "employee_name", "leave_type", "from_date", "total_leave_days", "sahl_leave_pay_entry"],
							 order_by="from_date"):
		if _leave_pay_state(la):
			continue
		out.append(_alert("leave_pay", "medium", f"بدل الإجازة لم يُصرف: {la.employee_name}",
						  f"{flt(la.total_leave_days):g} يوم تبدأ {la.from_date}", la.employee, str(la.from_date),
						  f"employee/{la.employee}?tab=leaves&pay={la.name}"))
	return out


def _sick_alerts(company, day, employee=None):
	types = payroll.sick_leave_types()
	if not types:
		return []
	f = {
		"docstatus": 1,
		"status": ["in", ["On Leave", "Half Day"]],
		"leave_type": ["in", list(types)],
		"attendance_date": ["between", [add_days(day, -31), day]],
	}
	if company:
		f["company"] = company
	if employee:
		f["employee"] = employee
	recent = set(frappe.get_all("Attendance", filters=f, pluck="employee"))
	out = []
	for emp in recent:
		info = payroll.classified_sick_days(emp, day)
		if not info:
			continue
		last = info[max(info)]
		if last.paid_fraction >= 1:
			continue
		name = frappe.get_cached_value("Employee", emp, "employee_name")
		if last.paid_fraction > 0:
			title = f"إجازة مرضية بثلاثة أرباع الأجر: {name}"
		else:
			title = f"إجازة مرضية بدون أجر: {name}"
		out.append(_alert("sick", "medium", title, f"اليوم المرضي رقم {last.number_in_year} في سنته التي بدأت {last.year_start}", emp, str(last.day)))
	return out


# -------------------------------------------------------------- requests


def _pending_requests(company=None):
	f = {"docstatus": 0}
	if company:
		f["company"] = company
	leaves = frappe.get_all("Leave Application", filters={**f, "status": "Open"}, pluck="name") if can("leaves") else []
	adv = frappe.get_all("Employee Advance", filters=f, pluck="name") if can("advances") else []
	return leaves + adv


@frappe.whitelist()
def requests(company=None):
	guard()
	base = {"company": company} if company else {}
	cards = []
	cards += _leave_requests(base) if can("leaves") else []
	cards += _advance_requests(base) if can("advances") else []
	return cards


def _leave_requests(base):
	cards = []
	leave_fields = ["name", "employee", "employee_name", "leave_type", "from_date", "to_date", "total_leave_days", "status", "docstatus", "modified", "description"]
	for la in frappe.get_all("Leave Application", filters={**base, "docstatus": 0, "status": "Open"}, fields=leave_fields, order_by="modified desc"):
		cards.append(_leave_card(la, "new"))
	for la in frappe.get_all(
		"Leave Application",
		filters={**base, "docstatus": 1, "status": "Approved", "modified": [">=", add_days(today(), -14)]},
		fields=leave_fields, order_by="modified desc", limit=20,
	):
		cards.append(_leave_card(la, "done"))
	return cards


def _advance_requests(base):
	cards = []
	adv_fields = ["name", "employee", "employee_name", "advance_amount", "paid_amount", "purpose", "status", "docstatus", "modified", "posting_date", "sahl_installments", "sahl_deduct_from"]
	for a in frappe.get_all("Employee Advance", filters={**base, "docstatus": 0}, fields=adv_fields, order_by="modified desc"):
		cards.append(_advance_card(a, "new"))
	for a in frappe.get_all("Employee Advance", filters={**base, "docstatus": 1, "status": "Unpaid"}, fields=adv_fields, order_by="posting_date desc", limit=40):
		cards.append(_advance_card(a, "payment"))
	for a in frappe.get_all(
		"Employee Advance",
		filters={**base, "docstatus": 1, "status": "Paid", "modified": [">=", add_days(today(), -14)]},
		fields=adv_fields, order_by="modified desc", limit=20,
	):
		cards.append(_advance_card(a, "done"))
	return cards


def _leave_card(la, stage):
	return {
		"doctype": "Leave Application",
		"name": la.name,
		"stage": stage,
		"type": la.leave_type,
		"kind": "leave",
		"employee": la.employee,
		"who": la.employee_name,
		"detail": f"{flt(la.total_leave_days):g} يوم، من {la.from_date} إلى {la.to_date}",
		"note": la.description or "",
		"when": str(la.modified)[:10],
		"actions": ["approve", "reject"] if stage == "new" and allowed("approve_leave") else [],
	}


def _advance_card(a, stage):
	return {
		"doctype": "Employee Advance",
		"name": a.name,
		"stage": stage,
		"type": "سلفة",
		"kind": "advance",
		"employee": a.employee,
		"who": a.employee_name,
		"detail": f"{flt(a.advance_amount):,.2f} ريال" + (f"، {a.purpose}" if a.purpose else ""),
		"note": "",
		"when": str(a.posting_date or a.modified)[:10],
		"actions": ["approve"] if stage == "new" and allowed("approve_advance") else [],
		"amount": flt(a.advance_amount),
		"installments": a.sahl_installments,
		"deduct_from": str(a.sahl_deduct_from) if a.sahl_deduct_from else None,
	}


@frappe.whitelist(methods=["POST"])
def act_on_request(doctype, name, action):
	guard()
	if doctype not in ("Leave Application", "Employee Advance") or action not in ("approve", "reject"):
		frappe.throw(_("Not allowed"))
	guard("leaves" if doctype == "Leave Application" else "advances")
	doc = frappe.get_doc(doctype, name)
	if doc.docstatus != 0:
		frappe.throw("هذا الطلب تمت معالجته مسبقاً")
	need("approve_leave" if doctype == "Leave Application" else "approve_advance")
	if doctype == "Leave Application":
		doc.status = "Approved" if action == "approve" else "Rejected"
		with leave_access():
			doc.submit()
	elif action == "approve":
		_approve_advance(doc)
	else:
		frappe.throw(_("Not allowed"))
	return {"name": doc.name, "status": doc.get("status"), "postponed": frappe.flags.sahl_postponed or []}


# ------------------------------------------------------------- employees


def _latest_ssa_map(employees):
	if not employees:
		return {}
	rows = frappe.db.sql(
		"""select ssa.employee, ssa.salary_structure, ssa.base, ssa.custom_housing, ssa.custom_transportation, ssa.variable
		from `tabSalary Structure Assignment` ssa
		where ssa.docstatus = 1 and ssa.employee in %(e)s and ssa.from_date = (
			select max(x.from_date) from `tabSalary Structure Assignment` x
			where x.employee = ssa.employee and x.docstatus = 1 and x.from_date <= %(d)s)""",
		{"e": employees, "d": today()},
		as_dict=True,
	)
	return {r.employee: r for r in rows}


@frappe.whitelist()
def employees(company=None, search=None, category=None, gosi_group=None, start=0, page_length=50):
	guard()
	f = _emp_filters(company)
	if gosi_group:
		f["sahl_gosi_group"] = gosi_group
	if category:
		workers = [r.grade for r in payroll.settings().grade_categories if r.category == "worker"]
		f["grade"] = ["in", workers] if category == "worker" else ["not in", workers or [""]]
	or_filters = None
	if search:
		like = f"%{search}%"
		or_filters = {"name": ["like", like], "employee_name": ["like", like], "custom_id_number": ["like", like], "cell_number": ["like", like]}
	fields = ["name", "employee_name", "designation", "department", "grade", "sahl_gosi_group", "date_of_joining", "custom_id_expiration_date", "cell_number"]
	rows = frappe.get_all(
		"Employee", filters=f, or_filters=or_filters, fields=fields, order_by="employee_name",
		start=max(cint(start), 0), page_length=min(max(cint(page_length), 1), 500),
	)
	total = len(frappe.get_all("Employee", filters=f, or_filters=or_filters, pluck="name"))
	ssa = _latest_ssa_map([r.name for r in rows]) if can("payroll") else {}
	for r in rows:
		s = ssa.get(r.name)
		r.category = payroll.category_for(r.grade)
		r.monthly = sum(flt(s.get(k)) for k in payroll.SSA_AMOUNT_KEYS) if s else None
		r.department = (r.department or "").rsplit(" - ", 1)[0]
	return {"rows": rows, "total": total}


@frappe.whitelist()
def employee_form_options(company=None):
	guard("manager")
	company = _company(company)
	nat = frappe.get_meta("Employee").get_field("custom_nationality")
	return {
		"company": company,
		"departments": frappe.get_all("Department", filters={"company": company, "is_group": 0}, pluck="name", order_by="name"),
		"designations": frappe.get_all("Designation", pluck="name", order_by="name"),
		"grades": [{"grade": g, "category": payroll.category_for(g)} for g in frappe.get_all("Employee Grade", pluck="name")],
		"nationalities": [n for n in (nat.options or "").split("\n") if n] if nat else [],
		"has_structure": bool(_unified_structure(company)),
		"next_id": next_employee_id(),
		"probation_days": PROBATION_DAYS,
		"salary_groups": _group_names(),
	}


@frappe.whitelist()
def search_employees(txt="", company=None):
	guard()
	like = f"%{txt}%"
	return frappe.get_all(
		"Employee",
		filters=_emp_filters(company),
		or_filters={"name": ["like", like], "employee_name": ["like", like]},
		fields=["name", "employee_name", "designation"],
		limit=10,
	)


def next_employee_id():
	"""HR numbers employees by hand (EM + number). Suggest the one after the
	most recently created employee that is still free."""
	import re

	last = frappe.db.sql("select name from tabEmployee where name regexp '^[A-Za-z]+[0-9]+$' order by creation desc limit 1")
	if not last:
		return None
	m = re.match(r"^([A-Za-z]+)(\d+)$", last[0][0])
	prefix, n = m.group(1), int(m.group(2))
	width = len(m.group(2))
	while True:
		n += 1
		candidate = f"{prefix}{str(n).zfill(width)}"
		if not frappe.db.exists("Employee", candidate):
			return candidate


def _unified_structure(company):
	return frappe.db.get_value(
		"Salary Structure",
		{"company": company, "docstatus": 1, "is_active": "Yes", "name": ["like", f"{C.UNIFIED_STRUCTURE}%"]},
	)


def _company_label(company):
	"""Value for the site's required custom_company_name select."""
	field = frappe.get_meta("Employee").get_field("custom_company_name")
	if not field:
		return None
	for opt in (field.options or "").split("\n"):
		number = opt.strip().split(" ")[-1]
		if opt and number.isdigit() and number in company:
			return opt
	return None


def _common_value(company, fieldname):
	row = frappe.db.sql(
		f"""select `{fieldname}` from tabEmployee where status='Active' and company=%s and ifnull(`{fieldname}`,'')!=''
		group by `{fieldname}` order by count(*) desc limit 1""",
		company,
	)
	return row[0][0] if row else None


@frappe.whitelist(methods=["POST"])
def create_employee(data):
	"""One step: Employee, GOSI group, probation and contract dates, and the
	salary assignment on the unified structure."""
	guard("manager")
	d = frappe._dict(frappe.parse_json(data))
	company = _company(d.company)
	structure = _unified_structure(company)
	if not structure:
		frappe.throw(f"لا يوجد هيكل راتب موحّد للشركة {company}")

	id_number = (d.id_number or "").strip()
	if not id_number.isdigit() or len(id_number) != 10 or id_number[0] not in "12":
		frappe.throw("رقم الهوية أو الإقامة يجب أن يكون 10 أرقام ويبدأ بـ 1 أو 2")
	if frappe.db.exists("Employee", {"custom_id_number": id_number, "status": "Active"}):
		frappe.throw("يوجد موظف نشط بنفس رقم الهوية")
	saudi = id_number[0] == "1"
	basic = flt(d.basic)
	if basic <= 0:
		frappe.throw("أدخل الراتب الأساسي")

	joining = getdate(d.date_of_joining)
	parts = (d.full_name or "").strip().split()
	if not parts:
		frappe.throw("أدخل اسم الموظف")

	emp = frappe.new_doc("Employee")
	emp.first_name = parts[0]
	emp.last_name = " ".join(parts[1:]) or None
	emp.gender = d.gender
	emp.date_of_birth = d.date_of_birth
	emp.date_of_joining = joining
	emp.company = company
	emp.status = "Active"
	emp.custom_id_type = "National ID" if saudi else "Iqama"
	emp.custom_id_number = id_number
	emp.custom_id_expiration_date = d.id_expiry or None
	emp.custom_nationality = "السعودية" if saudi else d.nationality
	emp.custom_company_name = _company_label(company)
	emp.custom_is_old_gosi = 1 if (saudi and d.old_gosi) else 0
	emp.cell_number = d.mobile or None
	emp.department = d.department or None
	emp.designation = d.designation or None
	emp.reports_to = d.reports_to or None
	emp.grade = d.grade or None
	emp.holiday_list = _common_value(company, "holiday_list")
	if d.salary_group and _has_groups():
		if not frappe.db.exists(GROUP_DT, d.salary_group):
			frappe.throw("مجموعة الرواتب غير موجودة")
		emp.custom_salary_order = d.salary_group
	emp.final_confirmation_date = add_days(joining, cint(d.probation_days or PROBATION_DAYS) - 1)
	if not saudi:
		emp.contract_end_date = add_days(add_years(joining, 1), -1)
	employee_id = (d.employee_id or "").strip().upper() or next_employee_id()
	if employee_id:
		if not employee_id.replace("-", "").isascii() or not employee_id.replace("-", "").isalnum():
			frappe.throw("الرقم الوظيفي يقبل حروفاً إنجليزية وأرقاماً فقط")
		if frappe.db.exists("Employee", employee_id):
			frappe.throw(f"الرقم الوظيفي {employee_id} مستخدم لموظف آخر")
		emp.insert(set_name=employee_id)
	else:
		emp.insert()

	ssa = frappe.new_doc("Salary Structure Assignment")
	ssa.employee = emp.name
	ssa.salary_structure = structure
	ssa.company = company
	ssa.from_date = joining
	ssa.base = basic
	ssa.custom_housing = flt(d.housing)
	ssa.custom_transportation = flt(d.transport)
	ssa.variable = flt(d.other)
	ssa.payroll_payable_account = frappe.get_cached_value("Company", company, "default_payroll_payable_account")
	ssa.insert()
	ssa.submit()

	return {
		"employee": emp.name,
		"employee_name": emp.employee_name,
		"gosi_group": emp.sahl_gosi_group,
		"category": payroll.category_for(emp.grade),
		"salary_assignment": ssa.name,
		"structure": structure,
		"probation_end": str(emp.final_confirmation_date),
		"contract_end": str(emp.contract_end_date) if emp.contract_end_date else None,
	}


# ------------------------------------------------------------ attendance


@frappe.whitelist()
def attendance(company=None, date=None, status=None):
	guard("attendance")
	day = getdate(date or today())
	f = {"attendance_date": day, "docstatus": 1}
	if company:
		f["company"] = company
	rows = frappe.get_all(
		"Attendance", filters=f,
		fields=["employee", "employee_name", "status", "leave_type", "late_entry", "early_exit", "in_time", "out_time", "department"],
		order_by="employee_name",
	)
	marked = {r.employee for r in rows}
	unmarked = [
		{"employee": e.name, "employee_name": e.employee_name, "status": "Unmarked", "department": e.department}
		for e in frappe.get_all("Employee", filters=_emp_filters(company), fields=["name", "employee_name", "department"])
		if e.name not in marked
	]
	for r in rows:
		r.late = bool(r.status == "Present" and (r.late_entry or r.early_exit))
		r.in_time = str(r.in_time)[11:16] if r.in_time else ""
		r.out_time = str(r.out_time)[11:16] if r.out_time else ""
	all_rows = rows + unmarked
	counts = Counter("Late" if r.get("late") else r["status"] for r in all_rows)
	if status:
		all_rows = [r for r in all_rows if ("Late" if r.get("late") else r["status"]) == status]
	for r in all_rows:
		r["department"] = (r.get("department") or "").rsplit(" - ", 1)[0]
	return {"date": str(day), "counts": counts, "rows": all_rows}


# --------------------------------------------------------------- payroll


@frappe.whitelist()
def payroll_month(company=None, month=None):
	guard("payroll")
	start = get_first_day(month or today())
	f = {"start_date": start, "docstatus": ["<", 2]}
	if company:
		f["company"] = company
	slips = frappe.get_all(
		"Salary Slip", filters=f,
		fields=["name", "employee", "employee_name", "docstatus", "gross_pay", "total_deduction", "net_pay", "payment_days",
				"sahl_payable_days", "sahl_gosi_days", "sahl_gosi_group", "absent_days", "leave_without_pay", "salary_structure"],
		order_by="employee_name",
	)
	gosi_by_slip = defaultdict(float)
	if slips:
		gosi_components = set(frappe.db.sql_list(
			"select name from `tabSalary Component` where salary_component_abbr in %s", [_gosi_abbrs()]
		))
		for d in frappe.get_all(
			"Salary Detail",
			filters={"parent": ["in", [s.name for s in slips]], "parentfield": "deductions", "salary_component": ["in", list(gosi_components) or [""]]},
			fields=["parent", "amount"],
		):
			gosi_by_slip[d.parent] += flt(d.amount)
	for s in slips:
		s.gosi = round(gosi_by_slip.get(s.name, 0), 2)
		s.days = s.sahl_payable_days if s.salary_structure and s.salary_structure.startswith(C.UNIFIED_STRUCTURE) else s.payment_days
	active = frappe.db.count("Employee", _emp_filters(company))
	return {
		"month": str(start),
		"prev": str(add_months(start, -1)),
		"next": str(add_months(start, 1)),
		"active": active,
		"count": len(slips),
		"draft": sum(1 for s in slips if s.docstatus == 0),
		"submitted": sum(1 for s in slips if s.docstatus == 1),
		"gross": round(sum(flt(s.gross_pay) for s in slips), 2),
		"deductions": round(sum(flt(s.total_deduction) for s in slips), 2),
		"net": round(sum(flt(s.net_pay) for s in slips), 2),
		"gosi": round(sum(s.gosi for s in slips), 2),
		"rows": slips,
	}


def _gosi_abbrs():
	return [C.GOSI_ABBR, "T102", "T10", "T92", "T9", "T11", "T12", "T1075", "T10753", "T10752"]


# ------------------------------------------------------------------ GOSI


@frappe.whitelist()
def gosi_overview(company=None):
	guard("payroll")
	day = getdate(today())
	rates = payroll.gosi_rates()
	max_base = flt(payroll.settings().gosi_max_base) or gosi.DEFAULT_MAX_BASE
	emps = frappe.get_all("Employee", filters=_emp_filters(company), fields=["name", "sahl_gosi_group", "custom_id_type", "custom_is_old_gosi"])
	ssa = _latest_ssa_map([e.name for e in emps])
	groups = {g: {"group": g, "count": 0, "base": 0.0, "employee": 0.0, "employer": 0.0, "employee_rate": 0, "employer_rate": 0} for g in gosi.GROUPS}
	for e in emps:
		g = e.sahl_gosi_group or gosi.derive_group(e.custom_id_type, e.custom_is_old_gosi)
		s = ssa.get(e.name)
		base = gosi.contribution_base(s.base, s.custom_housing, max_base) if s else 0
		rate = gosi.rate_on(rates, g, day)
		row = groups[g]
		row["count"] += 1
		row["base"] += base
		if rate:
			row["employee_rate"], row["employer_rate"] = rate.employee_rate, rate.employer_rate
			row["employee"] += base * rate.employee_rate / 100
			row["employer"] += base * rate.employer_rate / 100
	table = frappe.get_all(
		"Sahl GOSI Rate", fields=["name", "gosi_group", "from_date", "employee_rate", "employer_rate", "note"],
		order_by="gosi_group, from_date desc",
	)
	for g in groups.values():
		for k in ("base", "employee", "employer"):
			g[k] = round(g[k], 2)
	return {"groups": list(groups.values()), "rates": table, "max_base": max_base, "can_edit": "HR Manager" in frappe.get_roles() or "System Manager" in frappe.get_roles()}


@frappe.whitelist(methods=["POST"])
def save_gosi_rate(data):
	frappe.only_for(("HR Manager", "System Manager"))
	d = frappe._dict(frappe.parse_json(data))
	if d.gosi_group not in gosi.GROUPS:
		frappe.throw("مجموعة غير معروفة")
	if d.name:
		doc = frappe.get_doc("Sahl GOSI Rate", d.name)
	else:
		doc = frappe.new_doc("Sahl GOSI Rate")
	doc.update({
		"gosi_group": d.gosi_group, "from_date": d.from_date,
		"employee_rate": flt(d.employee_rate), "employer_rate": flt(d.employer_rate), "note": d.note,
	})
	doc.save()
	return doc.name


@frappe.whitelist(methods=["POST"])
def delete_gosi_rate(name):
	frappe.only_for(("HR Manager", "System Manager"))
	frappe.delete_doc("Sahl GOSI Rate", name)


# ======================================================================
# Employee profile, edits, leaves, advances, salary slips
# ======================================================================

EDITABLE_EMPLOYEE_FIELDS = {
	"first_name": "Data", "last_name": "Data", "gender": "Select", "date_of_birth": "Date",
	"cell_number": "Data", "personal_email": "Data",
	"custom_id_number": "Data", "custom_id_expiration_date": "Date", "custom_nationality": "Select",
	"department": "Link", "designation": "Link", "grade": "Link", "reports_to": "Link",
	"date_of_joining": "Date", "final_confirmation_date": "Date", "contract_end_date": "Date",
	"sahl_contract_years": "Int", "sahl_contract_start": "Date",
	"sahl_gosi_group": "Select", "custom_is_old_gosi": "Check", "custom_salary_order": "Link",
	"status": "Select", "relieving_date": "Date", "resignation_letter_date": "Date",
}
EMP_STATUS_TO_CUSTOM = {"Active": "Active", "Suspended": "Suspended", "Left": "Left", "Inactive": "Suspended"}


def _money(v):
	return round(flt(v), 2)


@frappe.whitelist()
def employee_profile(name):
	guard()
	e = frappe.get_doc("Employee", name)
	fields = {k: e.get(k) for k in EDITABLE_EMPLOYEE_FIELDS}
	fields.update({
		"name": e.name, "employee_name": e.employee_name, "company": e.company,
		"custom_id_type": e.get("custom_id_type"), "image": e.image,
		**{f: e.get(f) for f in QIWA_FIELDS},
	})
	if e.reports_to:
		fields["reports_to_name"] = frappe.db.get_value("Employee", e.reports_to, "employee_name")

	ssas = frappe.get_all(
		"Salary Structure Assignment", filters={"employee": name, "docstatus": 1},
		fields=["name", "from_date", "salary_structure", "base", "custom_housing", "custom_transportation", "variable"],
		order_by="from_date desc",
	)
	current = next((s for s in ssas if getdate(s.from_date) <= getdate(today())), ssas[-1] if ssas else None)
	for s in ssas:
		s.total = _money(sum(flt(s.get(k)) for k in payroll.SSA_AMOUNT_KEYS))

	try:
		from hrms.hr.doctype.leave_application.leave_application import get_leave_details
		balances = [
			{"leave_type": lt, "total": flt(v.get("total_leaves")), "taken": flt(v.get("leaves_taken")),
			 "pending": flt(v.get("leaves_pending_approval")), "remaining": flt(v.get("remaining_leaves"))}
			for lt, v in _leave_allocation(name, today()).items()
		]
	except Exception:
		balances = []

	leaves = frappe.get_all(
		"Leave Application", filters={"employee": name, "docstatus": ["<", 2]},
		fields=["name", "employee", "leave_type", "from_date", "to_date", "total_leave_days", "status", "docstatus",
				"sahl_leave_pay", "sahl_leave_pay_entry"],
		order_by="from_date desc", limit=12,
	)
	annual = set(_annual_types())
	for la in leaves:
		la.annual = la.leave_type in annual
		la.pay = _leave_pay_state(la)
	advances = _advances_with_balance(name)
	slips = frappe.get_all(
		"Salary Slip", filters={"employee": name, "docstatus": ["<", 2]},
		fields=["name", "start_date", "end_date", "gross_pay", "total_deduction", "net_pay", "docstatus"],
		order_by="start_date desc", limit=8,
	)
	month_start = get_first_day(today())
	att = Counter(
		r.status if not (r.status == "Present" and (r.late_entry or r.early_exit)) else "Late"
		for r in frappe.get_all(
			"Attendance", filters={"employee": name, "docstatus": 1, "attendance_date": ["between", [month_start, today()]]},
			fields=["status", "late_entry", "early_exit"],
		)
	)
	sick_info = payroll.classified_sick_days(name, today())
	sick = None
	if sick_info:
		last = sick_info[max(sick_info)]
		if (getdate(today()) - last.year_start).days < int(payroll.settings().sick_window_days or 365):
			sick = {"used": last.number_in_year, "year_start": str(last.year_start), "paid_fraction": last.paid_fraction}

	emp_alerts = _visible_alerts(get_alerts(e.company, employee=name))
	a = access()
	if not a["advances"]:
		advances = []
	if not a["payroll"]:
		current, ssas, slips = None, [], []
		for la in leaves:
			la.pay = None
			la.sahl_leave_pay = None
	if not a["leaves"]:
		balances, leaves, sick = [], [], None
	return {
		"employee": fields,
		"category": payroll.category_for(e.grade),
		"gosi_group": e.get("sahl_gosi_group") or payroll.employee_gosi_group(name),
		"salary": current,
		"salary_history": ssas,
		"balances": balances,
		"balance_corrections": _balance_corrections(name),
		"leaves": leaves,
		"advances": advances,
		"slips": slips,
		"attendance_month": att,
		"sick": sick,
		"alerts": emp_alerts,
		"options": _edit_options(e.company),
		"files": _employee_files(name) if _can_see_files(name) else [],
		"can_edit": _is_hr_manager(),
		"access": a,
	}


def _edit_options(company):
	meta = frappe.get_meta("Employee")
	opts = lambda f: [o for o in ((meta.get_field(f).options if meta.get_field(f) else "") or "").split("\n") if o]
	return {
		"departments": frappe.get_all("Department", filters={"company": company, "is_group": 0}, pluck="name", order_by="name"),
		"designations": frappe.get_all("Designation", pluck="name", order_by="name"),
		"grades": [{"grade": g, "category": payroll.category_for(g)} for g in frappe.get_all("Employee Grade", pluck="name")],
		"nationalities": opts("custom_nationality"),
		"statuses": opts("status"),
		"salary_groups": _group_names(),
	}


@frappe.whitelist(methods=["POST"])
def update_employee(name, data):
	"""Save only the fields the interface edits; Employee validation still runs."""
	guard("manager")
	d = frappe.parse_json(data)
	e = frappe.get_doc("Employee", name)
	changed = []
	for key, ftype in EDITABLE_EMPLOYEE_FIELDS.items():
		if key not in d or not e.meta.has_field(key):
			continue
		value = d[key]
		if ftype == "Check":
			value = 1 if value in (1, "1", True, "true", "on") else 0
		elif ftype == "Int":
			value = max(cint(value), 1)
		elif value in ("", None):
			value = None
		if (e.get(key) or None) != (value or None) and str(e.get(key) or "") != str(value or ""):
			e.set(key, value)
			changed.append(key)
	if "custom_id_number" in changed and e.custom_id_number:
		num_ = e.custom_id_number.strip()
		if not num_.isdigit() or len(num_) != 10 or num_[0] not in "12":
			frappe.throw("رقم الهوية أو الإقامة يجب أن يكون 10 أرقام ويبدأ بـ 1 أو 2")
		e.custom_id_type = "National ID" if num_[0] == "1" else "Iqama"
		if num_[0] == "1":
			e.custom_nationality = "السعودية"
	if "status" in changed:
		if e.status == "Left" and not e.relieving_date:
			frappe.throw("أدخل تاريخ آخر يوم عمل قبل تغيير الحالة إلى «ترك العمل»")
		if e.meta.has_field("custom_employee_status") and EMP_STATUS_TO_CUSTOM.get(e.status):
			e.custom_employee_status = EMP_STATUS_TO_CUSTOM[e.status]
	if not changed:
		return {"changed": []}
	e.save()
	if {"sahl_contract_years", "sahl_contract_start", "date_of_joining"} & set(changed) and "contract_end_date" not in changed:
		from sahl_hr import contracts

		end = contracts.update_end_date(e.name)
		if end:
			changed.append("contract_end_date")
	return {"changed": changed}


@frappe.whitelist(methods=["POST"])
def change_salary(employee, data):
	"""New salary from a date: a new assignment on the unified structure; the
	old one stays for the months before."""
	guard("manager")
	d = frappe._dict(frappe.parse_json(data))
	from_date = getdate(d.from_date)
	company = frappe.db.get_value("Employee", employee, "company")
	structure = _unified_structure(company)
	if not structure:
		frappe.throw(f"لا يوجد هيكل راتب موحّد للشركة {company}")
	if flt(d.basic) <= 0:
		frappe.throw("أدخل الراتب الأساسي")
	locked = frappe.db.get_value(
		"Salary Slip", {"employee": employee, "docstatus": 1, "end_date": [">=", from_date]}, "name"
	)
	if locked:
		frappe.throw(f"يوجد راتب معتمد يشمل هذا التاريخ ({locked}). اختر تاريخاً بعد آخر راتب معتمد.")
	if frappe.db.exists("Salary Structure Assignment", {"employee": employee, "docstatus": 1, "from_date": from_date}):
		frappe.throw("يوجد راتب مُعيَّن بنفس التاريخ")
	draft = frappe.get_all("Salary Slip", filters={"employee": employee, "docstatus": 0, "end_date": [">=", from_date]}, pluck="name")
	ssa = frappe.new_doc("Salary Structure Assignment")
	ssa.update({
		"employee": employee, "salary_structure": structure, "company": company, "from_date": from_date,
		"base": flt(d.basic), "custom_housing": flt(d.housing), "custom_transportation": flt(d.transport), "variable": flt(d.other),
		"payroll_payable_account": frappe.get_cached_value("Company", company, "default_payroll_payable_account"),
	})
	ssa.insert()
	ssa.submit()
	return {"name": ssa.name, "draft_slips": draft}


# --------------------------------------------------------------- leaves


def _leave_allocation(employee, day):
	from hrms.hr.doctype.leave_application.leave_application import get_leave_details

	with leave_access():
		return get_leave_details(employee, day)["leave_allocation"]


def _leave_types_for(employee, on_date):
	from hrms.hr.doctype.leave_application.leave_application import get_leave_details

	with leave_access():
		alloc = get_leave_details(employee, on_date)
	types = []
	allocated = alloc["leave_allocation"]
	for lt in frappe.get_all("Leave Type", fields=["name", "is_lwp", "is_ppl", "fraction_of_daily_salary_per_leave"], order_by="name"):
		row = allocated.get(lt.name)
		types.append({
			"name": lt.name,
			"is_lwp": lt.is_lwp,
			"remaining": flt(row["remaining_leaves"]) if row else None,
			"allocated": bool(row),
		})
	return types, alloc.get("leave_approver")


@frappe.whitelist()
def leave_context(employee, leave_type=None, from_date=None, to_date=None, half_day=0):
	"""Everything the leave form shows while the user types."""
	guard("leaves")
	from hrms.hr.doctype.leave_application.leave_application import get_number_of_leave_days

	e = frappe.db.get_value("Employee", employee, ["employee_name", "company", "status"], as_dict=True)
	if not e:
		frappe.throw("موظف غير موجود")
	types, approver = _leave_types_for(employee, from_date or today())
	out = {"employee_name": e.employee_name, "types": types, "approver": approver, "days": None, "sick": None, "overlaps": []}
	if not (leave_type and from_date and to_date) or getdate(to_date) < getdate(from_date):
		return out

	out["days"] = flt(get_number_of_leave_days(employee, leave_type, from_date, to_date, cint(half_day), from_date if cint(half_day) else None))
	out["overlaps"] = frappe.get_all(
		"Leave Application",
		filters={"employee": employee, "docstatus": ["<", 2], "status": ["in", ["Open", "Approved"]],
				 "from_date": ["<=", to_date], "to_date": [">=", from_date]},
		fields=["name", "leave_type", "from_date", "to_date"],
	)
	out["periods"] = _allocation_periods(employee, leave_type, from_date, to_date)
	if leave_type in _annual_types():
		row = next((t for t in types if t["name"] == leave_type), None)
		remaining = (row["remaining"] if row and row["allocated"] else 0) + _next_period_leaves(out["periods"])
		out["annual"] = _annual_plan(employee, leave_type, from_date, to_date, out["days"], remaining)
		if not can("payroll"):
			out["annual"].update(monthly=None, daily=None, amount=None)
	if leave_type in payroll.sick_leave_types():
		from sahl_hr.engine import sick as sick_engine

		window = int(payroll.settings().sick_window_days or 365)
		history = payroll.classified_sick_days(employee, add_days(from_date, -1))
		requested = []
		d = getdate(from_date)
		while d <= getdate(to_date):
			requested.append(d)
			d += timedelta(days=1)
		allc = sick_engine.classify_sick_days(list(history) + requested, payroll.sick_stages(), window)
		stages = Counter(allc[x].paid_fraction for x in requested)
		first = allc[requested[0]]
		out["sick"] = {
			"used_before": first.number_in_year - 1,
			"year_start": str(first.year_start),
			"full": stages.get(1.0, 0),
			"partial": sum(v for k, v in stages.items() if 0 < k < 1),
			"unpaid": stages.get(0.0, 0),
		}
	return out


@frappe.whitelist(methods=["POST"])
def create_leave(data):
	guard("leaves")
	d = frappe._dict(frappe.parse_json(data))
	if cint(d.approve):
		need("approve_leave")
	with leave_access():
		return _create_leave(d)


def _create_leave(d):
	if not (d.employee and d.leave_type and d.from_date and d.to_date):
		frappe.throw("أكمل الموظف ونوع الإجازة والتاريخين")
	company = frappe.db.get_value("Employee", d.employee, "company")
	types, approver = _leave_types_for(d.employee, d.from_date)

	parts = [(d.leave_type, d.from_date, d.to_date, d.reason or None)]
	if cint(d.split) and d.leave_type in _annual_types():
		from hrms.hr.doctype.leave_application.leave_application import get_number_of_leave_days

		row = next((t for t in types if t["name"] == d.leave_type), None)
		remaining = (flt(row["remaining"]) if row and row["allocated"] else 0) + _next_period_leaves(
			_allocation_periods(d.employee, d.leave_type, d.from_date, d.to_date))
		days =flt(get_number_of_leave_days(d.employee, d.leave_type, d.from_date, d.to_date))
		plan = _annual_plan(d.employee, d.leave_type, d.from_date, d.to_date, days, remaining)
		if plan["extra_days"] > 0:
			if plan["paid_days"] <= 0:
				frappe.throw("لا يوجد رصيد إجازة سنوية. اختر نوع «إجازة بدون راتب» للمدة كلها.")
			if not plan["unpaid_type"]:
				frappe.throw("لا يوجد نوع إجازة بدون راتب لتسجيل الأيام الزائدة")
			note = f"تكملة الإجازة السنوية بعد نفاد الرصيد ({plan['paid_days']:g} يوم سنوية)"
			parts = [
				(d.leave_type, d.from_date, plan["paid_to"], d.reason or None),
				(plan["unpaid_type"], add_days(plan["paid_to"], 1), d.to_date, ((d.reason + " — ") if d.reason else "") + note),
			]

	parts = _split_at_allocations(d.employee, parts)

	out = []
	for leave_type, from_date, to_date, reason in parts:
		la = frappe.new_doc("Leave Application")
		la.update({
			"employee": d.employee, "leave_type": leave_type, "from_date": from_date, "to_date": to_date,
			"half_day": cint(d.half_day), "half_day_date": from_date if cint(d.half_day) else None,
			"description": reason, "company": company, "posting_date": today(),
			"leave_approver": approver or frappe.session.user, "status": "Open", "follow_via_email": 0,
		})
		la.insert()
		if cint(d.approve):
			la.status = "Approved"
			la.submit()
		out.append({"name": la.name, "leave_type": leave_type, "days": la.total_leave_days, "from_date": str(from_date), "to_date": str(to_date)})
	first = out[0]
	return {"name": first["name"], "status": "Approved" if cint(d.approve) else "Open", "days": sum(flt(x["days"]) for x in out),
			"parts": out, "annual": d.leave_type in _annual_types(), "postponed": frappe.flags.sahl_postponed or []}


def _allocation_on(employee, leave_type, day):
	rows = frappe.get_all(
		"Leave Allocation",
		filters={"employee": employee, "leave_type": leave_type, "docstatus": 1,
				 "from_date": ["<=", day], "to_date": [">=", day]},
		fields=["name", "from_date", "to_date", "new_leaves_allocated"], order_by="from_date desc", limit=1,
	)
	return rows[0] if rows else None


def _allocation_periods(employee, leave_type, from_date, to_date):
	"""Pieces of [from_date, to_date] by leave allocation, as HRMS books each
	application against a single allocation. A piece with no allocation has
	allocation None. Leave types without balance (LWP, allow negative) are one piece."""
	if not leave_type or not from_date or not to_date:
		return []
	if frappe.db.get_value("Leave Type", leave_type, ["is_lwp"]) or frappe.db.get_value("Leave Type", leave_type, "allow_negative"):
		return [{"from_date": str(from_date), "to_date": str(to_date), "allocation": None, "needs": False}]
	start, end, out = getdate(from_date), getdate(to_date), []
	while start <= end and len(out) < 6:
		alloc = _allocation_on(employee, leave_type, start)
		if alloc:
			stop = min(getdate(alloc.to_date), end)
		else:
			nxt = frappe.get_all(
				"Leave Allocation",
				filters={"employee": employee, "leave_type": leave_type, "docstatus": 1, "from_date": ["between", [start, end]]},
				pluck="from_date", order_by="from_date", limit=1,
			)
			stop = add_days(nxt[0], -1) if nxt else end
		out.append({"from_date": str(start), "to_date": str(getdate(stop)), "allocation": alloc.name if alloc else None,
					"new_leaves": flt(alloc.new_leaves_allocated) if alloc else 0, "needs": True})
		start = add_days(stop, 1)
	return out


def _next_period_leaves(periods):
	"""New leaves granted by the later allocations a leave runs into."""
	return sum(p["new_leaves"] for p in periods[1:] if p.get("allocation"))


def _split_at_allocations(employee, parts):
	out = []
	for leave_type, from_date, to_date, reason in parts:
		periods = _allocation_periods(employee, leave_type, from_date, to_date)
		missing = [p for p in periods if p["needs"] and not p["allocation"]]
		if missing:
			m = missing[0]
			if len(periods) > 1:
				covered = next(p for p in periods if p["allocation"])
				frappe.throw(
					f"الإجازة تمتد من {m['from_date']} ولا يوجد رصيد «{leave_type}» لهذه الفترة بعد "
					f"(الرصيد الحالي ينتهي {covered['to_date']}). أنشئ أرصدة الفترة الجديدة أولاً، "
					f"أو اجعل الإجازة تنتهي في {covered['to_date']} وسجّل الباقي بعد إنشاء الرصيد."
				)
			frappe.throw(f"لا يوجد رصيد «{leave_type}» لهذا الموظف في الفترة {m['from_date']} → {m['to_date']}.")
		for p in periods:
			out.append((leave_type, p["from_date"], p["to_date"], reason))
	return out


# ------------------------------------------------------------ leave pay
# The company pays annual-leave salary before the employee travels: monthly
# gross / 30 x paid leave days, by a journal entry to the accrued leave-pay
# account (20106003). The annual leave types pay 0 in the salary slip, so the
# slip of the leave month pays only the days worked.


def _annual_types():
	sick = set(payroll.sick_leave_types())
	return [
		lt.name for lt in frappe.get_all("Leave Type", fields=["name", "is_ppl", "fraction_of_daily_salary_per_leave"])
		if lt.is_ppl and flt(lt.fraction_of_daily_salary_per_leave) == 0 and lt.name not in sick
	]


def _unpaid_type():
	sick = set(payroll.sick_leave_types())
	names = [n for n in frappe.get_all("Leave Type", filters={"is_lwp": 1}, pluck="name", order_by="name") if n not in sick]
	return next((n for n in names if "بدون راتب" in n), names[0] if names else None)


def _monthly_gross(employee, on_date):
	ssa = frappe.get_all(
		"Salary Structure Assignment",
		filters={"employee": employee, "docstatus": 1, "from_date": ["<=", on_date]},
		fields=list(payroll.SSA_AMOUNT_KEYS), order_by="from_date desc", limit=1,
	)
	return _money(sum(flt(ssa[0].get(k)) for k in payroll.SSA_AMOUNT_KEYS)) if ssa else 0.0


def _paid_to(employee, leave_type, from_date, paid_days):
	"""Last date of the paid part: the day the counted leave days reach paid_days."""
	from hrms.hr.doctype.leave_application.leave_application import get_number_of_leave_days

	day = getdate(from_date)
	for _i in range(int(paid_days) * 2 + 60):
		if flt(get_number_of_leave_days(employee, leave_type, from_date, day)) >= paid_days:
			return day
		day += timedelta(days=1)
	return day


def _annual_plan(employee, leave_type, from_date, to_date, days, remaining):
	days, remaining = flt(days), max(flt(remaining), 0)
	paid = min(days, remaining)
	extra = max(days - remaining, 0)
	monthly = _monthly_gross(employee, from_date)
	start = getdate(from_date)
	return {
		"remaining": remaining, "paid_days": paid, "extra_days": extra,
		"paid_to": str(_paid_to(employee, leave_type, from_date, paid) if extra > 0 and paid > 0 else to_date),
		"unpaid_type": _unpaid_type() if extra > 0 else None,
		"monthly": monthly, "daily": _money(monthly / 30), "amount": _money(monthly / 30 * paid),
		"worked_days": (start - get_first_day(start)).days,
	}


def _leave_pay_account(company):
	return frappe.db.get_value(
		"Account", {"company": company, "is_group": 0, "name": ["like", "20106003%"]}, "name"
	) or frappe.db.get_value("Account", {"company": company, "is_group": 0, "account_name": ["like", "%بدل اجازة%"]}, "name")


def _bank_accounts(company, pay_account):
	banks = frappe.get_all(
		"Account", filters={"company": company, "is_group": 0, "disabled": 0, "account_type": ["in", ["Bank", "Cash"]]},
		pluck="name", order_by="name",
	)
	used = frappe.db.sql(
		"""select jea2.account from `tabJournal Entry Account` jea
		join `tabJournal Entry Account` jea2 on jea2.parent = jea.parent and jea2.credit > 0
		join `tabJournal Entry` je on je.name = jea.parent and je.docstatus = 1
		where jea.account = %s and jea.debit > 0 group by jea2.account order by count(*) desc limit 1""",
		pay_account,
	) if pay_account else None
	default = used[0][0] if used and used[0][0] in banks else (frappe.get_cached_value("Company", company, "default_bank_account") or (banks[0] if banks else None))
	return banks, default


def _leave_pay_state(la):
	je = la.get("sahl_leave_pay_entry")
	st = frappe.db.get_value("Journal Entry", je, "docstatus") if je else None
	if st in (0, 1):
		return {"entry": je, "amount": flt(la.get("sahl_leave_pay")), "posted": st == 1}
	# Paid before Sahl HR: a manual entry to the leave-pay account for this
	# employee in the 45 days before the leave.
	if la.get("employee") and la.get("from_date") and la.get("leave_type") in _annual_types():
		row = frappe.db.sql(
			"""select je.name, jea.debit from `tabJournal Entry Account` jea
			join `tabJournal Entry` je on je.name = jea.parent and je.docstatus = 1
			where jea.party_type = 'Employee' and jea.party = %s and jea.debit > 0
			and jea.account like '20106003%%' and je.posting_date between %s and %s
			order by je.posting_date desc limit 1""",
			(la.employee, add_days(la.from_date, -45), add_days(la.from_date, 15)),
		)
		if row:
			return {"entry": row[0][0], "amount": flt(row[0][1]), "posted": True, "manual": True}
	return None


@frappe.whitelist()
def leave_form(name):
	"""The leave request form to print: the whole request, however many applications it was saved as."""
	guard("leaves")
	from sahl_hr import leave_form as F

	return F.form(name)


@frappe.whitelist()
def leave_pay_context(leave):
	guard("payroll")
	la = frappe.get_doc("Leave Application", leave)
	if la.docstatus != 1 or la.status != "Approved":
		frappe.throw("الإجازة غير معتمدة")
	monthly = _monthly_gross(la.employee, la.from_date)
	account = _leave_pay_account(la.company)
	banks, default_bank = _bank_accounts(la.company, account)
	start = getdate(la.from_date)
	month_start, month_end = get_first_day(start), get_last_day(start)
	slip = frappe.db.get_value(
		"Salary Slip", {"employee": la.employee, "start_date": month_start, "end_date": month_end, "docstatus": ["<", 2]},
		["name", "docstatus"], as_dict=True,
	)
	return {
		"leave": la.name, "employee": la.employee, "employee_name": la.employee_name, "leave_type": la.leave_type,
		"from_date": str(la.from_date), "to_date": str(la.to_date), "days": flt(la.total_leave_days),
		"annual": la.leave_type in _annual_types(),
		"monthly": monthly, "daily": _money(monthly / 30), "amount": _money(monthly / 30 * flt(la.total_leave_days)),
		"account": account, "banks": banks, "default_bank": default_bank,
		"paid": _leave_pay_state(la),
		"can_post": bool(frappe.has_permission("Journal Entry", "submit")),
		"month": str(month_start), "worked_days": (start - month_start).days, "slip": slip,
		"slip_from": str(_early_slip_from(la.from_date)), "slip_ready": getdate(today()) >= _early_slip_from(la.from_date),
		"installments": _installments_during(la.employee, la.from_date, la.to_date),
	}


def _early_slip_from(from_date):
	# Unmarked days count as absent in this payroll, so the slip waits for the
	# last working day before the leave.
	return getdate(add_days(from_date, -1))


def _installments_during(employee, from_date, to_date):
	"""Advance installments still due in months the employee spends mostly on
	leave (after any automatic postponement): the slip there may not cover them."""
	from sahl_hr import advances

	months = advances.leave_months(employee, from_date, add_days(to_date, 62))
	locked = advances._locked_months(employee)
	out = []
	for r in frappe.get_all(
		"Additional Salary",
		filters={"employee": employee, "docstatus": 1, "disabled": 0, "type": "Deduction", "ref_doctype": "Employee Advance"},
		fields=["amount", "from_date", "to_date", "payroll_date", "is_recurring", "ref_docname"],
	):
		span = advances.plan_months(r.from_date, r.to_date) if r.is_recurring else ([get_first_day(r.payroll_date)] if r.payroll_date else [])
		hit = [m for m in span if m in months and m not in locked]
		if hit:
			out.append({"amount": _money(r.amount), "from": str(hit[0]), "to": str(hit[-1]), "advance": r.ref_docname})
	return out


@frappe.whitelist(methods=["POST"])
def pay_leave(leave, amount, bank_account, post=0, early_slip=0):
	"""Journal entry for the leave salary (draft unless post=1), and optionally
	the slip of the leave month now, for the days worked before the leave."""
	frappe.only_for(("HR Manager", "System Manager"))
	la = frappe.get_doc("Leave Application", leave)
	if la.docstatus != 1 or la.status != "Approved":
		frappe.throw("الإجازة غير معتمدة")
	if _leave_pay_state(la):
		frappe.throw("صُرف بدل هذه الإجازة مسبقاً")
	amount = _money(amount)
	if amount <= 0:
		frappe.throw("أدخل مبلغ بدل الإجازة")
	account = _leave_pay_account(la.company)
	if not account:
		frappe.throw("لا يوجد حساب «بدل إجازة مستحقة» لهذه الشركة")
	banks, _d = _bank_accounts(la.company, account)
	if bank_account not in banks:
		frappe.throw("اختر حساب البنك")
	if cint(early_slip) and getdate(today()) < _early_slip_from(la.from_date):
		frappe.throw(f"قسيمة أيام العمل تُنشأ من {_early_slip_from(la.from_date)} (آخر يوم عمل)، لأن الأيام غير المسجلة تُحسب غياباً")

	remark = (f"بدل {la.leave_type} {flt(la.total_leave_days):g} يوم من {la.from_date} إلى {la.to_date} "
			  f"— {la.employee_name} ({la.name})")
	je = frappe.new_doc("Journal Entry")
	je.update({"voucher_type": "Journal Entry", "company": la.company, "posting_date": today(), "user_remark": remark})
	je.append("accounts", {"account": account, "party_type": "Employee", "party": la.employee,
						   "debit_in_account_currency": amount, "user_remark": remark})
	je.append("accounts", {"account": bank_account, "credit_in_account_currency": amount, "user_remark": remark})
	je.flags.ignore_permissions = True
	je.insert()
	posted = False
	if cint(post):
		if not frappe.has_permission("Journal Entry", "submit"):
			frappe.throw("ليست لديك صلاحية ترحيل القيود. احفظه كمسودة لتُرحّله الحسابات.")
		je.submit()
		posted = True
	la.db_set({"sahl_leave_pay": amount, "sahl_leave_pay_entry": je.name})

	slip = None
	if cint(early_slip):
		start = getdate(la.from_date)
		month_start, month_end = get_first_day(start), get_last_day(start)
		if (start - month_start).days > 0 and not frappe.db.exists(
			"Salary Slip", {"employee": la.employee, "start_date": month_start, "end_date": month_end, "docstatus": ["<", 2]}
		):
			emp = frappe.db.get_value("Employee", la.employee, ["name", "employee_name", "department", "designation"], as_dict=True)
			grp = frappe.db.get_value("Employee", la.employee, "custom_salary_order") if _has_groups() else ""
			pe = _make_payroll_entry(la.company, month_start, month_end, [emp], grp or "")
			slip = frappe.db.get_value("Salary Slip", {"employee": la.employee, "payroll_entry": pe.name}, "name")
	return {"entry": je.name, "posted": posted, "amount": amount, "slip": slip}


# ------------------------------------------------------------- advances

ADVANCE_DEDUCTION_COMPONENT = "خصم السلف"


def _advances_with_balance(employee, limit=15):
	advs = frappe.get_all(
		"Employee Advance", filters={"employee": employee, "docstatus": ["<", 2]},
		fields=["name", "posting_date", "advance_amount", "paid_amount", "return_amount", "status", "docstatus", "purpose",
				"sahl_installments", "sahl_deduct_from"],
		order_by="posting_date desc", limit=limit,
	)
	if not advs:
		return []
	plans = frappe.get_all(
		"Additional Salary",
		filters={"ref_doctype": "Employee Advance", "ref_docname": ["in", [a.name for a in advs]], "docstatus": 1},
		fields=["name", "ref_docname", "amount", "from_date", "to_date", "is_recurring", "payroll_date"],
	)
	deducted = defaultdict(float)
	if plans:
		for r in frappe.db.sql(
			"""select sd.additional_salary, sum(sd.amount) from `tabSalary Detail` sd
			join `tabSalary Slip` ss on ss.name = sd.parent and ss.docstatus = 1
			where sd.additional_salary in %s group by sd.additional_salary""",
			[[p.name for p in plans]],
		):
			deducted[r[0]] = flt(r[1])
	by_adv = defaultdict(list)
	for p in plans:
		by_adv[p.ref_docname].append(p)
	for a in advs:
		a.plan = [{"amount": _money(p.amount), "from": str(p.from_date or p.payroll_date or ""), "to": str(p.to_date or "")} for p in by_adv[a.name]]
		# HR also records the salary deduction as the advance's returned amount,
		# so the two overlap: take the larger, never the sum.
		a.deducted = _money(max(sum(deducted[p.name] for p in by_adv[a.name]), flt(a.return_amount)))
		a.remaining = _money(flt(a.advance_amount) - a.deducted)
	return advs


def _deduction_plan(adv, installments, deduct_from):
	n = cint(installments)
	if n <= 0:
		return None
	start = get_first_day(deduct_from or add_months(today(), 1))
	end = get_last_day(add_months(start, n - 1))
	monthly = round(flt(adv.advance_amount) / n, 2)
	add = frappe.new_doc("Additional Salary")
	add.update({
		"employee": adv.employee, "company": adv.company, "salary_component": ADVANCE_DEDUCTION_COMPONENT,
		"currency": adv.currency, "amount": monthly, "is_recurring": 1, "from_date": start, "to_date": end,
		"ref_doctype": "Employee Advance", "ref_docname": adv.name, "overwrite_salary_structure_amount": 0,
	})
	add.insert()
	add.submit()
	return {"name": add.name, "monthly": monthly, "from": str(start), "to": str(end)}


def _approve_advance(adv, installments=None, deduct_from=None):
	if installments is not None:
		adv.sahl_installments = cint(installments)
		adv.sahl_deduct_from = deduct_from or None
	if adv.docstatus == 0:
		adv.submit()
	return _deduction_plan(adv, adv.sahl_installments, adv.sahl_deduct_from)


@frappe.whitelist(methods=["POST"])
def create_advance(data):
	guard("advances")
	d = frappe._dict(frappe.parse_json(data))
	if cint(d.approve):
		need("approve_advance")
	amount = flt(d.amount)
	if not d.employee or amount <= 0:
		frappe.throw("أكمل الموظف ومبلغ السلفة")
	if cint(d.installments) < 0 or cint(d.installments) > 60:
		frappe.throw("عدد الأقساط بين 1 و60")
	e = frappe.db.get_value("Employee", d.employee, ["company", "department"], as_dict=True)
	adv = frappe.new_doc("Employee Advance")
	adv.update({
		"employee": d.employee, "company": e.company, "department": e.department, "posting_date": d.posting_date or today(),
		"advance_amount": amount, "purpose": d.purpose or "سلفة", "currency": frappe.get_cached_value("Company", e.company, "default_currency"),
		"exchange_rate": 1, "advance_account": frappe.get_cached_value("Company", e.company, "default_employee_advance_account"),
		"sahl_installments": cint(d.installments), "sahl_deduct_from": d.deduct_from or None,
		"custom_note": d.note or None,
	})
	adv.insert()
	plan = None
	if cint(d.approve):
		plan = _approve_advance(adv)
	return {"name": adv.name, "status": adv.status, "plan": plan}


@frappe.whitelist(methods=["POST"])
def approve_advance(name, installments=None, deduct_from=None):
	guard("advances")
	need("approve_advance")
	adv = frappe.get_doc("Employee Advance", name)
	if adv.docstatus != 0:
		frappe.throw("هذه السلفة معتمدة مسبقاً")
	plan = _approve_advance(adv, installments, deduct_from)
	return {"name": adv.name, "status": adv.status, "plan": plan}


# ----------------------------------------------------------- salary slip


@frappe.whitelist()
def salary_slip_view(name):
	guard("payroll")
	s = frappe.get_doc("Salary Slip", name)
	rows = lambda table: [
		{"component": r.salary_component, "abbr": r.abbr, "amount": _money(r.amount),
		 "additional": bool(r.additional_salary), "full": _money(r.default_amount)}
		for r in s.get(table) if flt(r.amount)
	]
	unified = (s.salary_structure or "").startswith(C.UNIFIED_STRUCTURE)
	return {
		"name": s.name, "employee": s.employee, "employee_name": s.employee_name, "designation": s.designation,
		"department": (s.department or "").rsplit(" - ", 1)[0], "start_date": str(s.start_date), "end_date": str(s.end_date),
		"status": s.status, "docstatus": s.docstatus, "structure": s.salary_structure, "unified": unified,
		"total_working_days": flt(s.total_working_days), "payment_days": flt(s.payment_days),
		"payable_days": flt(s.get("sahl_payable_days") if unified else s.get("custom_payable_days") or s.payment_days),
		"absent_days": flt(s.absent_days), "leave_without_pay": flt(s.leave_without_pay),
		"late": flt(s.get("custom_quarter_day_deductions")),
		"gosi_days": flt(s.get("sahl_gosi_days")), "gosi_group": s.get("sahl_gosi_group"), "gosi_rate": flt(s.get("sahl_gosi_rate")),
		"earnings": rows("earnings"), "deductions": rows("deductions"),
		"gross": _money(s.gross_pay), "total_deduction": _money(s.total_deduction), "net": _money(s.net_pay),
		"print": _slip_print_info(s),
	}


def _amount_words_ar(amount):
	from frappe.utils import in_words

	amount = round(flt(amount), 2)
	riyals, halalas = int(abs(amount)), int(round((abs(amount) - int(abs(amount))) * 100))
	lang = frappe.local.lang
	frappe.local.lang = "ar"
	try:
		text = f"{in_words(riyals)} ريال" if riyals else ""
		if halalas:
			text += (" و" if text else "") + f"{in_words(halalas)} هللة"
	finally:
		frappe.local.lang = lang
	return "فقط " + (text or "صفر ريال").replace(" و ", " و") + " لا غير"


def _slip_print_info(s):
	"""Company and employee details for the printed slip."""
	co = frappe.db.get_value("Company", s.company, ["company_name", "company_logo", "tax_id"], as_dict=True) or {}
	e = frappe.db.get_value("Employee", s.employee, ["custom_id_number", "date_of_joining", "bank_name", "bank_ac_no", "iban",
													 "custom_nationality" if frappe.get_meta("Employee").has_field("custom_nationality") else "name"],
							as_dict=True) or {}
	return {
		"company": co.get("company_name") or s.company, "logo": co.get("company_logo"), "tax_id": co.get("tax_id"),
		"id_number": e.get("custom_id_number"), "nationality": e.get("custom_nationality"),
		"joining": str(e.get("date_of_joining") or ""), "bank": e.get("bank_name"),
		"account": e.get("iban") or e.get("bank_ac_no"), "posting_date": str(s.posting_date or ""),
		"net_words": _amount_words_ar(s.net_pay), "printed_by": frappe.db.get_value("User", frappe.session.user, "full_name"),
		"printed_on": str(now_datetime())[:16],
	}


# ----------------------------------------------------------- payroll run

NO_GROUP = "__none__"


def _period(month):
	start = get_first_day(month or today())
	return start, get_last_day(start)


def _eligible_employees(company, start, end):
	"""Employees who should get a slip for the period, with their salary group."""
	return frappe.db.sql(
		"""select e.name, e.employee_name, e.department, e.designation, ifnull(e.custom_salary_order, '') as grp
		from tabEmployee e
		where e.company = %(company)s and e.date_of_joining <= %(end)s
		and (e.status = 'Active' or (e.relieving_date is not null and e.relieving_date >= %(start)s))
		and exists (select 1 from `tabSalary Structure Assignment` ssa where ssa.employee = e.name
			and ssa.docstatus = 1 and ssa.from_date <= %(end)s)""",
		{"company": company, "start": start, "end": end},
		as_dict=True,
	) if frappe.get_meta("Employee").has_field("custom_salary_order") else frappe.db.sql(
		"""select e.name, e.employee_name, e.department, e.designation, '' as grp from tabEmployee e
		where e.company = %(company)s and e.date_of_joining <= %(end)s
		and (e.status = 'Active' or (e.relieving_date is not null and e.relieving_date >= %(start)s))
		and exists (select 1 from `tabSalary Structure Assignment` ssa where ssa.employee = e.name
			and ssa.docstatus = 1 and ssa.from_date <= %(end)s)""",
		{"company": company, "start": start, "end": end},
		as_dict=True,
	)


@frappe.whitelist()
def payroll_groups(company=None, month=None):
	guard("payroll")
	company = _company(company)
	start, end = _period(month)
	emps = _eligible_employees(company, start, end)
	slips = {
		r.employee: r for r in frappe.get_all(
			"Salary Slip", filters={"company": company, "start_date": start, "end_date": end, "docstatus": ["<", 2]},
			fields=["employee", "docstatus", "payroll_entry"],
		)
	}
	entries = frappe.get_all(
		"Payroll Entry", filters={"company": company, "start_date": start, "end_date": end, "docstatus": ["<", 2]},
		fields=["name", "status", "docstatus", "custom_salary_order"] if frappe.get_meta("Payroll Entry").has_field("custom_salary_order") else ["name", "status", "docstatus"],
	)
	groups = {}
	for e in emps:
		g = groups.setdefault(e.grp or NO_GROUP, {"group": e.grp or NO_GROUP, "employees": 0, "missing": 0, "draft": 0, "submitted": 0, "queued": 0})
		g["employees"] += 1
		s = slips.get(e.name)
		if not s:
			g["missing"] += 1
		elif s.docstatus == 1:
			g["submitted"] += 1
		else:
			g["draft"] += 1
	for pe in entries:
		g = groups.get(pe.get("custom_salary_order") or NO_GROUP)
		if g and pe.status == "Queued":
			g["queued"] += 1
	return {"month": str(start), "groups": sorted(groups.values(), key=lambda g: -g["employees"]), "entries": len(entries),
			"days_left": _days_left(end)}


def _days_left(end):
	"""Days of the period still ahead. Payroll Settings count unmarked
	attendance as absent, so a slip made now deducts every one of them."""
	unmarked_absent = frappe.db.get_single_value("Payroll Settings", "consider_unmarked_attendance_as") == "Absent"
	return max((getdate(end) - getdate(today())).days, 0) if unmarked_absent else 0


def _payroll_defaults(company):
	last = frappe.get_all(
		"Payroll Entry", filters={"company": company, "docstatus": 1},
		fields=["payroll_payable_account", "cost_center", "payment_account", "currency", "exchange_rate"],
		order_by="creation desc", limit=1,
	)
	if last:
		return last[0]
	c = frappe.get_cached_doc("Company", company)
	return frappe._dict(payroll_payable_account=c.default_payroll_payable_account, cost_center=c.cost_center,
						payment_account=None, currency=c.default_currency, exchange_rate=1)


@frappe.whitelist(methods=["POST"])
def create_payroll(company=None, month=None, group=None, allow_early=0):
	"""Draft slips for the group's employees that have none yet."""
	guard("payroll")
	need("run_payroll")
	company = _company(company)
	start, end = _period(month)
	left = _days_left(end)
	if left and not cint(allow_early):
		frappe.throw(f"الشهر لم ينتهِ: الأيام الـ{left} المتبقية غير مسجّل حضورها وستُخصم غياباً. أنشئ القسائم في آخر يوم من الشهر.")
	grp = "" if group in (None, "", NO_GROUP) else group
	have = set(frappe.get_all("Salary Slip", filters={"company": company, "start_date": start, "end_date": end, "docstatus": ["<", 2]}, pluck="employee"))
	todo = [e for e in _eligible_employees(company, start, end) if (e.grp or "") == grp and e.name not in have]
	if not todo:
		frappe.throw("كل موظفي هذه المجموعة لديهم قسائم لهذا الشهر")
	pe = _make_payroll_entry(company, start, end, todo, grp)
	return {"name": pe.name, "status": frappe.db.get_value("Payroll Entry", pe.name, "status"), "employees": len(todo)}


def _make_payroll_entry(company, start, end, todo, grp):
	"""A submitted Payroll Entry for these employees; submitting it creates the
	draft slips (in the background for big groups)."""
	dflt = _payroll_defaults(company)
	pe = frappe.new_doc("Payroll Entry")
	pe.update({
		"company": company, "posting_date": end, "payroll_frequency": "Monthly", "start_date": start, "end_date": end,
		"currency": dflt.currency, "exchange_rate": dflt.exchange_rate or 1, "payroll_payable_account": dflt.payroll_payable_account,
		"cost_center": dflt.cost_center, "payment_account": dflt.payment_account, "validate_attendance": 0,
	})
	if grp and pe.meta.has_field("custom_salary_order"):
		pe.custom_salary_order = grp
	for e in todo:
		pe.append("employees", {"employee": e.name, "employee_name": e.employee_name, "department": e.department, "designation": e.designation})
	pe.insert()
	pe.submit()
	return pe


# ------------------------------------------------------- salary groups
# The groups are CYA's own "Salary Order" doctype, linked from
# Employee.custom_salary_order; payroll runs one group at a time.

GROUP_DT = "Salary Order"


def _has_groups():
	return bool(frappe.db.exists("DocType", GROUP_DT)) and frappe.get_meta("Employee").has_field("custom_salary_order")


def _group_names():
	return frappe.get_all(GROUP_DT, pluck="name", order_by="name") if _has_groups() else []


def _group_value(group):
	if group in (None, "", NO_GROUP):
		return None
	if not frappe.db.exists(GROUP_DT, group):
		frappe.throw(f"المجموعة {group} غير موجودة")
	return group


@frappe.whitelist()
def salary_groups(company=None):
	guard("payroll")
	if not _has_groups():
		return {"enabled": False, "groups": []}
	company = _company(company)
	counts = defaultdict(lambda: {"active": 0, "other": 0, "other_company": 0})
	for grp, status, comp, n in frappe.db.sql(
		"""select ifnull(custom_salary_order, ''), status, company, count(*) from tabEmployee group by 1, 2, 3"""
	):
		c = counts[grp or NO_GROUP]
		if comp != company:
			c["other_company"] += n
		elif status == "Active":
			c["active"] += n
		else:
			c["other"] += n
	groups = [{"name": g, **counts[g]} for g in _group_names()]
	groups.append({"name": NO_GROUP, **counts[NO_GROUP]})
	return {"enabled": True, "groups": groups, "can_edit": can("payroll")}


@frappe.whitelist()
def group_members(group, company=None, include_inactive=0):
	guard("payroll")
	company = _company(company)
	filters = {"company": company, "custom_salary_order": ["is", "not set"] if group == NO_GROUP else group}
	if not cint(include_inactive):
		filters["status"] = "Active"
	rows = frappe.get_all(
		"Employee", filters=filters,
		fields=["name", "employee_name", "designation", "department", "status", "grade"], order_by="employee_name",
	)
	ssa = _latest_ssa_map([r.name for r in rows])
	for r in rows:
		s = ssa.get(r.name)
		r.salary = _money(sum(flt(s.get(k)) for k in payroll.SSA_AMOUNT_KEYS)) if s else 0
		r.department = (r.department or "").rsplit(" - ", 1)[0]
	return rows


@frappe.whitelist(methods=["POST"])
def save_salary_group(name, old_name=None):
	"""Create a group, or rename one (the employees and past payroll runs follow the new name)."""
	guard("payroll")
	if not _has_groups():
		frappe.throw("مجموعات الرواتب غير مفعّلة في هذا النظام")
	name = (name or "").strip()
	if not name or len(name) > 40 or "/" in name:
		frappe.throw("اسم المجموعة مطلوب (حتى 40 حرفاً، بدون /)")
	if old_name and old_name == name:
		return {"name": name}
	if frappe.db.exists(GROUP_DT, name):
		frappe.throw(f"توجد مجموعة باسم {frappe.utils.escape_html(name)}")
	if old_name:
		frappe.rename_doc(GROUP_DT, old_name, name, force=True, show_alert=False)
		if frappe.get_meta(GROUP_DT).has_field("order"):
			frappe.db.set_value(GROUP_DT, name, "order", name)
	else:
		doc = frappe.new_doc(GROUP_DT)
		if doc.meta.has_field("order"):
			doc.order = name
		doc.insert(set_name=name)
	return {"name": name}


@frappe.whitelist(methods=["POST"])
def delete_salary_group(name):
	guard("payroll")
	n = frappe.db.count("Employee", {"custom_salary_order": name})
	if n:
		frappe.throw(f"في المجموعة {n} موظف (بمن فيهم من ترك العمل). انقلهم إلى مجموعة أخرى أولاً.")
	try:
		frappe.delete_doc(GROUP_DT, name)
	except frappe.LinkExistsError:
		frappe.throw("المجموعة مستخدمة في دفعات رواتب سابقة، لذلك لا يمكن حذفها")
	return True


@frappe.whitelist(methods=["POST"])
def move_to_group(employees, group):
	"""Move employees to a group (or out of every group). Slips already
	created this month keep their payroll run."""
	guard("payroll")
	if not _has_groups():
		frappe.throw("مجموعات الرواتب غير مفعّلة في هذا النظام")
	names = frappe.parse_json(employees) if isinstance(employees, str) else employees
	value = _group_value(group)
	moved = 0
	for name in names or []:
		if not frappe.db.exists("Employee", name):
			continue
		if frappe.db.get_value("Employee", name, "custom_salary_order") != value:
			frappe.db.set_value("Employee", name, "custom_salary_order", value)
			moved += 1
	return {"moved": moved}


@frappe.whitelist(methods=["POST"])
def submit_payroll(company=None, month=None, group=None):
	"""Submit the group's draft slips (this posts the payroll accrual entry)."""
	frappe.only_for(("HR Manager", "System Manager"))
	company = _company(company)
	start, end = _period(month)
	grp = "" if group in (None, "", NO_GROUP) else group
	members = {e.name for e in _eligible_employees(company, start, end) if (e.grp or "") == grp}
	drafts = frappe.get_all(
		"Salary Slip", filters={"company": company, "start_date": start, "end_date": end, "docstatus": 0},
		fields=["name", "employee", "payroll_entry"],
	)
	drafts = [s for s in drafts if s.employee in members]
	if not drafts:
		frappe.throw("لا توجد قسائم مسودة في هذه المجموعة")
	no_entry = [s.name for s in drafts if not s.payroll_entry]
	if no_entry:
		frappe.throw(f"{len(no_entry)} قسيمة أُنشئت يدوياً خارج دفعة رواتب. احذفها وأنشئها من «إنشاء القسائم».")
	for pe_name in sorted({s.payroll_entry for s in drafts}):
		frappe.get_doc("Payroll Entry", pe_name).submit_salary_slips()
	return {"slips": len(drafts)}


# ------------------------------------------------------------- settings


@frappe.whitelist()
def get_settings():
	guard()
	s = frappe.get_single(payroll.SETTINGS)
	return {
		"enable_engine": s.enable_engine, "postpone_advance_on_leave": s.get("postpone_advance_on_leave"),
		**{k: s.get(k) for k in ("leave_accrual_enabled", "accrual_start", "annual_days_short", "annual_days_long", "long_service_years")}, "default_category": s.default_category, "late_fraction": s.late_fraction,
		"grade_categories": [{"grade": r.grade, "category": r.category} for r in s.grade_categories],
		"sick_leave_types": [r.leave_type for r in s.sick_leave_types],
		"sick_window_days": s.sick_window_days, "sick_full_days": s.sick_full_days, "sick_partial_days": s.sick_partial_days,
		"sick_partial_paid": s.sick_partial_paid, "sick_unpaid_days": s.sick_unpaid_days, "gosi_max_base": s.gosi_max_base,
		"letter_signer_name": s.get("letter_signer_name"), "letter_signer_title": s.get("letter_signer_title"),
		"letter_companies": _letter_companies(),
		"all_grades": frappe.get_all("Employee Grade", pluck="name"), "all_leave_types": frappe.get_all("Leave Type", pluck="name", order_by="name"),
		"can_edit": bool({"HR Manager", "System Manager"} & set(frappe.get_roles())),
	}


def _letter_companies():
	from sahl_hr import letters

	from sahl_hr import letter_i18n

	names, en = letters.company_names(), letter_i18n.company_names_en()
	return [{"company": c, "name": n, "name_en": en.get(c) or ""} for c, n in names.items()]


@frappe.whitelist(methods=["POST"])
def save_settings(data):
	frappe.only_for(("HR Manager", "System Manager"))
	d = frappe._dict(frappe.parse_json(data))
	s = frappe.get_single(payroll.SETTINGS)
	for k in ("enable_engine", "postpone_advance_on_leave", "leave_accrual_enabled"):
		s.set(k, cint(d.get(k)))
	if d.get("accrual_start"):
		s.accrual_start = getdate(d.accrual_start)
	for k in ("annual_days_short", "annual_days_long", "long_service_years"):
		if d.get(k) not in (None, ""):
			s.set(k, flt(d.get(k)))
	for k in ("late_fraction", "sick_partial_paid", "gosi_max_base"):
		s.set(k, flt(d.get(k)))
	for k in ("sick_window_days", "sick_full_days", "sick_partial_days", "sick_unpaid_days"):
		s.set(k, cint(d.get(k)))
	for k in ("letter_signer_name", "letter_signer_title"):
		s.set(k, (d.get(k) or "").strip())
	if d.get("letter_companies") is not None:
		s.letter_company_names = json.dumps({c: (n or "").strip() for c, n in (d.get("letter_companies") or {}).items() if (n or "").strip()}, ensure_ascii=False)
	if d.get("letter_companies_en") is not None:
		s.letter_company_names_en = json.dumps({c: (n or "").strip() for c, n in (d.get("letter_companies_en") or {}).items() if (n or "").strip()}, ensure_ascii=False)
	s.default_category = d.default_category if d.default_category in ("staff", "worker") else "staff"
	s.set("grade_categories", [{"grade": r["grade"], "category": r["category"]} for r in d.get("grade_categories") or [] if r.get("grade")])
	s.set("sick_leave_types", [{"leave_type": t} for t in d.get("sick_leave_types") or []])
	s.save()
	return True


# ------------------------------------------------------------- contracts
# Qiwa export -> employee contract fields. See sahl_hr.contracts.

QIWA_FIELDS = ("sahl_qiwa_contract_id", "sahl_qiwa_contract_type", "sahl_qiwa_status", "sahl_qiwa_created", "sahl_qiwa_updated")


@frappe.whitelist()
def contracts_overview(company=None):
	guard("manager")
	from sahl_hr import contracts

	company = _company(company)
	emps = frappe.get_all(
		"Employee", filters={"company": company, "status": "Active"},
		fields=["name", "employee_name", "date_of_joining", "contract_end_date", "sahl_contract_years", "sahl_contract_start",
				"sahl_qiwa_status", "sahl_qiwa_contract_id", "sahl_qiwa_imported", "custom_id_number"],
		order_by="contract_end_date",
	)
	day = getdate(today())
	years = Counter(cint(e.sahl_contract_years) or 1 for e in emps)
	imported = max((e.sahl_qiwa_imported for e in emps if e.sahl_qiwa_imported), default=None)
	ended = [e for e in emps if contracts.status_kind(e.sahl_qiwa_status) == "ended"]
	no_qiwa = [e for e in emps if imported and not e.sahl_qiwa_contract_id]
	ending = [e for e in emps if e.contract_end_date and day <= getdate(e.contract_end_date) <= add_days(day, 60)]
	no_end = [e for e in emps if not e.contract_end_date]
	row = lambda e: {"name": e.name, "employee_name": e.employee_name, "end": str(e.contract_end_date or ""),
					 "years": cint(e.sahl_contract_years) or 1, "qiwa": e.sahl_qiwa_status or ""}
	return {
		"active": len(emps), "years": dict(years), "imported": str(imported) if imported else None,
		"ended_in_qiwa": [row(e) for e in ended], "not_in_qiwa": [row(e) for e in no_qiwa][:300],
		"ending": [row(e) for e in ending], "no_end": len(no_end),
		"can_edit": bool({"HR Manager", "System Manager"} & set(frappe.get_roles())),
	}


def _qiwa_match(filename, content, company):
	from sahl_hr import contracts

	by_id, cols = contracts.parse(filename, content)
	emps = frappe.get_all(
		"Employee", filters={"custom_id_number": ["in", list(by_id) or [""]]},
		fields=["name", "employee_name", "company", "status", "custom_id_number", "date_of_joining", "contract_end_date",
				"sahl_contract_years", "sahl_contract_start", *QIWA_FIELDS],
	)
	by_emp_id = {}
	for e in emps:
		# an ID can repeat (re-hired): prefer the active record
		cur = by_emp_id.get(e.custom_id_number)
		if not cur or (e.status == "Active" and cur.status != "Active"):
			by_emp_id[e.custom_id_number] = e
	rows, missing, other_company = [], [], 0
	for ident, q in by_id.items():
		e = by_emp_id.get(ident)
		if not e:
			missing.append({"id": ident, "name": q["name"], "status": q["status"]})
			continue
		if e.company != company:
			other_company += 1
			continue
		years = q["years"] or cint(e.sahl_contract_years) or 1
		start = q["start"] or e.sahl_contract_start or e.date_of_joining
		new_end = contracts.term_end(start, years) if (q["years"] or q["start"]) and start else None
		issue = None
		if e.status == "Active" and q["kind"] == "ended":
			issue = "ended"
		elif e.status == "Active" and q["kind"] == "pending":
			issue = "pending"
		elif e.status != "Active" and q["kind"] == "active":
			issue = "left_active"
		rows.append({
			"employee": e.name, "employee_name": e.employee_name, "emp_status": e.status, "id": ident,
			"qiwa_status": q["status"], "kind": q["kind"], "type": q["type"], "contract_id": q["contract_id"],
			"created": str(q["created"] or ""), "updated": str(q["updated"] or ""), "contracts": q.get("contracts", 1),
			"years": years, "years_from_file": q["years"], "start": str(q["start"] or ""),
			"end": str(e.contract_end_date or ""), "new_end": str(new_end) if new_end else None,
			"full_time": (not q["type"]) or ("كامل" in q["type"]) or ("full" in q["type"].lower()),
			"changed": any(str(e.get(f) or "") != str(v or "") for f, v in (
				("sahl_qiwa_contract_id", q["contract_id"]), ("sahl_qiwa_status", q["status"]),
				("sahl_qiwa_updated", q["updated"]))),
			"issue": issue,
		})
	in_file = {r["employee"] for r in rows}
	not_in_file = frappe.get_all(
		"Employee", filters={"company": company, "status": "Active", "name": ["not in", list(in_file) or [""]]},
		fields=["name", "employee_name", "custom_id_number"], order_by="employee_name",
	)
	return {"columns": cols, "rows": rows, "missing": missing, "other_company": other_company,
			"not_in_file": not_in_file, "total": len(by_id)}


@frappe.whitelist(methods=["POST"])
def qiwa_preview(filename, content, company=None):
	guard("manager")
	return _qiwa_match(filename, content, _company(company))


@frappe.whitelist(methods=["POST"])
def qiwa_apply(filename, content, company=None):
	"""Store the Qiwa contract data on the matched employees, and the contract
	length/start where the file has them (which also sets the end date)."""
	frappe.only_for(("HR Manager", "System Manager"))
	from sahl_hr import contracts

	company = _company(company)
	m = _qiwa_match(filename, content, company)
	stamp = now_datetime()
	ends = 0
	for r in m["rows"]:
		values = {
			"sahl_qiwa_contract_id": r["contract_id"] or None, "sahl_qiwa_contract_type": r["type"] or None,
			"sahl_qiwa_status": r["qiwa_status"] or None, "sahl_qiwa_created": r["created"] or None,
			"sahl_qiwa_updated": r["updated"] or None, "sahl_qiwa_imported": stamp,
		}
		if r["years_from_file"]:
			values["sahl_contract_years"] = r["years_from_file"]
		if r["start"]:
			values["sahl_contract_start"] = r["start"]
		frappe.db.set_value("Employee", r["employee"], values)
		if r["new_end"]:
			contracts.update_end_date(r["employee"])
			ends += 1
	return {"updated": len(m["rows"]), "end_dates": ends, "issues": sum(1 for r in m["rows"] if r["issue"])}


# ---------------------------------------------------------------- employee files

def can_open_app():
	"""Apps screen: show the Sahl icon to the users the /sahl page lets in."""
	return frappe.session.user != "Guest" and bool(set(HR_ROLES) & set(frappe.get_roles()))


def _is_hr_manager():
	return can("manager")


def _employee_files(employee):
	return frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Employee", "attached_to_name": employee, "is_folder": 0},
		fields=["name", "file_name", "file_url", "file_size", "is_private", "attached_to_field", "creation", "owner"],
		order_by="creation desc",
	)


def _can_see_files(employee):
	return can("manager") or bool(frappe.has_permission("Employee", "read", employee))


@frappe.whitelist()
def employee_files(employee):
	guard()
	if not _can_see_files(employee):
		frappe.throw("ليست لديك صلاحية مرفقات الموظف", frappe.PermissionError)
	return _employee_files(employee)


# Documents and photos only: no html/svg/js that a browser could run.
UPLOAD_TYPES = {"pdf", "jpg", "jpeg", "png", "gif", "webp", "heic", "bmp", "tif", "tiff",
				"doc", "docx", "xls", "xlsx", "csv", "txt", "ppt", "pptx", "zip", "rar", "7z"}


@frappe.whitelist(methods=["POST"])
def upload_employee_file(employee, filename, content):
	"""content: base64 or a data: URL. Stored as a private file attached to the employee."""
	frappe.only_for(("HR Manager", "System Manager"))
	if not frappe.db.exists("Employee", employee):
		frappe.throw(_("Employee not found"))
	import base64
	import os

	filename = os.path.basename((filename or "").replace("\\", "/")).strip()
	ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
	if ext not in UPLOAD_TYPES:
		frappe.throw("نوع الملف غير مسموح. المسموح: " + "، ".join(sorted(UPLOAD_TYPES)))
	data = content.split(",", 1)[1] if content.startswith("data:") else content
	raw = base64.b64decode(data)
	limit = frappe.get_system_settings("max_file_size") or 10 * 1024 * 1024
	if len(raw) > cint(limit):
		frappe.throw(f"حجم الملف أكبر من المسموح ({cint(limit) // (1024 * 1024)} ميجابايت)")
	f = frappe.get_doc({
		"doctype": "File", "file_name": filename, "content": raw, "is_private": 1,
		"attached_to_doctype": "Employee", "attached_to_name": employee,
	})
	f.save(ignore_permissions=True)
	return _employee_files(employee)


@frappe.whitelist(methods=["POST"])
def delete_employee_file(file):
	frappe.only_for(("HR Manager", "System Manager"))
	f = frappe.get_doc("File", file)
	if f.attached_to_doctype != "Employee":
		frappe.throw("هذا الملف غير مرفق بموظف")
	if f.attached_to_field:
		frappe.throw("هذا الملف مستخدم في حقل بملف الموظف (مثل الصورة) ولا يُحذف من هنا")
	employee = f.attached_to_name
	frappe.delete_doc("File", f.name, ignore_permissions=True)
	return _employee_files(employee)


# ------------------------------------------------------------ leave year
# Opening a year's leave balances and the monthly accrual. See sahl_hr.leave_accrual.

def _year_job_key(company, year):
	return f"sahl_open_year:{company}:{year}"


def _year_job(company, year):
	"""State of the open-year job. A job left "running" that the queue no
	longer holds was stopped (worker restart, timeout): it committed
	nothing, so it is reported as failed and can be run again."""
	from frappe.utils.background_jobs import is_job_enqueued

	key = _year_job_key(company, year)
	raw = frappe.cache.get_value(key)
	job = frappe.parse_json(raw) if raw else None
	if job and job.get("state") == "running":
		started = job.get("started")
		age = (now_datetime() - frappe.utils.get_datetime(started)).total_seconds() if started else 0
		if age > 60 and not is_job_enqueued(key):
			job = {"state": "failed", "error": "توقفت المهمة قبل أن تكتمل (ربما أُعيد تشغيل العمال). لم يُحفظ منها شيء، أعد المحاولة."}
			frappe.cache.set_value(key, frappe.as_json(job), expires_in_sec=86400)
		else:
			job["seconds"] = int(age)
	return job


@frappe.whitelist()
def leave_year_job(year, company):
	"""Light status check the page polls while the year is opening."""
	guard("leaves")
	return _year_job(company, cint(year))


@frappe.whitelist()
def leave_year(year=None, company=None):
	guard("leaves")
	from sahl_hr import leave_accrual

	year = cint(year) or getdate(today()).year + (1 if getdate(today()).month == 12 else 0)
	company = company or frappe.defaults.get_user_default("Company")
	p = leave_accrual.year_plan(year, company)
	job = _year_job(company, year)
	slim = lambda rows: [{k: x[k] for k in ("employee", "employee_name", "leave_type", "monthly", "years", "carry", "covered_to")} for x in rows]
	return {
		"year": year, "rules": p.rules, "employees": p.employees, "opened": p.opened,
		"carry_total": p.carry_total, "with_carry": p.with_carry, "short": p.short, "long": p.long,
		"covered": slim(p.covered), "no_history": slim(p.no_history), "reaches_long": slim(p.reaches_long),
		"top_carry": slim(p.top_carry), "job": job, "can_edit": _is_hr_manager(),
	}


@frappe.whitelist(methods=["POST"])
def open_leave_year(year, company):
	frappe.only_for(("HR Manager", "System Manager"))
	year = cint(year)
	if year < getdate(today()).year or year > getdate(today()).year + 1:
		frappe.throw("يمكن فتح السنة الحالية أو القادمة فقط")
	key = _year_job_key(company, year)
	job = _year_job(company, year)
	if job and job.get("state") == "running":
		frappe.throw("فتح السنة قيد التنفيذ بالفعل")
	frappe.cache.set_value(key, frappe.as_json({"state": "running", "started": str(now_datetime())}), expires_in_sec=86400)
	frappe.enqueue("sahl_hr.leave_accrual.run_open_year", queue="long", timeout=3600, year=year, company=company,
				   user=frappe.session.user, job_id=key, deduplicate=True)
	return {"state": "running"}


# ------------------------------------------------------------ leave balance correction
CORRECTION_TAG = "تصحيح رصيد"


def _current_balances(employee, day=None):
	from hrms.hr.doctype.leave_application.leave_application import get_leave_details

	try:
		alloc = _leave_allocation(employee, day or today())
	except Exception:
		alloc = {}
	return {lt: flt(v.get("remaining_leaves")) for lt, v in alloc.items()}


def _balance_corrections(employee):
	return frappe.get_all(
		"Comment",
		filters={"reference_doctype": "Employee", "reference_name": employee, "comment_type": "Comment",
				 "content": ["like", f"{CORRECTION_TAG}%"]},
		fields=["content", "owner", "creation"], order_by="creation desc", limit=20,
	)


@frappe.whitelist()
def leave_balance_context(employee):
	guard("leaves")
	current = _current_balances(employee)
	types = frappe.get_all("Leave Type", filters={"is_lwp": 0}, pluck="name", order_by="name")
	return {
		"types": [{"name": t, "balance": current.get(t), "allocated": t in current} for t in types],
		"today": today(),
	}


@frappe.whitelist(methods=["POST"])
def adjust_leave_balance(employee, leave_type, new_balance, reason):
	"""Set the employee's balance for a leave type today: the difference is
	added to (or taken from) the allocation in force, with a ledger entry, and
	logged on the employee with the reason."""
	frappe.only_for(("HR Manager", "System Manager"))
	from hrms.hr.utils import create_additional_leave_ledger_entry
	from sahl_hr import leave_accrual

	reason = (reason or "").strip()
	if len(reason) < 3:
		frappe.throw("اكتب سبب التصحيح")
	if frappe.db.get_value("Leave Type", leave_type, "is_lwp"):
		frappe.throw("الإجازة بدون راتب ليس لها رصيد")
	new_balance = flt(new_balance, 2)
	if new_balance < 0:
		frappe.throw("لا يمكن أن يكون الرصيد سالباً")
	day = getdate(today())
	old = flt(_current_balances(employee, day).get(leave_type), 2)
	delta = flt(new_balance - old, 2)
	if not delta:
		frappe.throw("الرصيد الجديد يساوي الرصيد الحالي")

	a = leave_accrual.allocation_on(employee, leave_type, day)
	if a:
		frappe.db.set_value("Leave Allocation", a.name, {
			"new_leaves_allocated": flt(flt(a.new_leaves_allocated) + delta, 2),
			"total_leaves_allocated": flt(flt(a.total_leaves_allocated) + delta, 2),
		}, update_modified=False)
		create_additional_leave_ledger_entry(frappe.get_doc("Leave Allocation", a.name), delta, day)
		name = a.name
	else:
		if delta < 0:
			frappe.throw("لا يوجد رصيد لهذا النوع لتخفيضه")
		start = leave_accrual._start_in_year(employee, leave_type, day.year)
		annual = leave_type in leave_accrual.annual_types()
		created = leave_accrual._create(employee, leave_type, min(start, day), leave_accrual.OPEN_END if annual else f"{day.year}-12-31", delta,
										accrued_to=day if leave_type in leave_accrual.annual_types() else None,
										note=f"سهل: {CORRECTION_TAG}")
		name = created.name

	text = (f"{CORRECTION_TAG} «{leave_type}»: من {old:g} إلى {new_balance:g} يوم "
			f"({'+' if delta > 0 else ''}{delta:g}). السبب: {reason}")
	frappe.get_doc("Leave Allocation", name).add_comment("Comment", text)
	frappe.get_doc("Employee", employee).add_comment("Comment", text)
	# a later year that carried this balance forward follows the correction
	if leave_type in leave_accrual.annual_types():
		for later in frappe.get_all("Leave Allocation", pluck="name", filters={
				"employee": employee, "leave_type": leave_type, "docstatus": 1,
				leave_accrual.FLAG: 1, "from_date": [">", day]}):
			leave_accrual.sync_carry(later)
	return {"old": old, "new": new_balance, "delta": delta, "allocation": name}


# ------------------------------------------------------------ reports
# Built in sahl_hr.reports; each section of a report follows access().


@frappe.whitelist()
def report_employee(employee, from_date=None, to_date=None):
	guard()
	from sahl_hr import reports

	return reports.employee_statement(employee, from_date, to_date)


@frappe.whitelist()
def report_leaves(company=None, from_date=None, to_date=None, leave_type=None, status=None, department=None, employee=None):
	guard("leaves")
	from sahl_hr import reports

	return reports.leaves_report(company, from_date, to_date, leave_type, status, department, employee)


@frappe.whitelist()
def report_leaves_options(company=None):
	guard("leaves")
	from sahl_hr import reports

	return reports.leaves_report_options(company)


@frappe.whitelist()
def report_financial(employee, from_date=None, to_date=None, kind=None):
	guard("payroll")
	from sahl_hr import reports

	return reports.financial_statement(employee, from_date, to_date, kind)


@frappe.whitelist()
def report_financial_options():
	guard("payroll")
	from sahl_hr import reports

	return reports.financial_options()


@frappe.whitelist()
def end_of_service(employee=None, end_date=None, reason=None, contract=None, wage=None, leave_days=None, unpaid_days=None,
				   exclude_lwp=1, extra=None, id=None):
	"""End-of-service award and final settlement: a fresh calculation, or a saved one by id."""
	guard("payroll")
	from sahl_hr import eos

	if id:
		return eos.load(id)
	if not employee:
		frappe.throw("اختر الموظف")
	rep = eos.settlement(employee, end_date, reason, contract, wage, leave_days, unpaid_days, exclude_lwp, extra)
	saved = frappe.db.get_value(eos.DT, {"employee": employee, "status": ["in", ["Draft", "Approved"]]}, ["name", "status"], as_dict=True)
	rep["existing"] = saved
	return rep


@frappe.whitelist()
def end_of_service_overview(company=None, year=None):
	guard("payroll")
	from sahl_hr import eos

	return eos.overview(company, year)


@frappe.whitelist(methods=["POST"])
def end_of_service_save(employee=None, inputs=None, id=None):
	guard("payroll")
	from sahl_hr import eos

	return eos.save(employee, inputs, id)


@frappe.whitelist(methods=["POST"])
def end_of_service_approve(id):
	guard("manager")
	from sahl_hr import eos

	return eos.approve(id)


@frappe.whitelist(methods=["POST"])
def end_of_service_cancel(id):
	"""A draft is deleted (payroll staff may); an approved settlement is cancelled (manager only)."""
	guard("payroll")
	from sahl_hr import eos

	if frappe.db.get_value(eos.DT, id, "status") != "Draft":
		guard("manager")
	return eos.cancel(id)


@frappe.whitelist()
def end_of_service_options():
	guard("payroll")
	from sahl_hr import eos

	return eos.options()


@frappe.whitelist()
def report_attendance(company=None, month=None, department=None, only_issues=0, employee=None):
	"""Monthly attendance: all employees, or one employee's days."""
	guard("attendance")
	from sahl_hr import reports

	if employee:
		return reports.attendance_employee(employee, month)
	return reports.attendance_month(company, month, department, only_issues)


@frappe.whitelist(methods=["GET"])
def report_xlsx(kind, args=None):
	"""The same report as an Excel file (downloaded through a plain link)."""
	from sahl_hr import reports

	args = frappe.parse_json(args) if args else {}
	allowed_args = {
		"statement": ("employee", "from_date", "to_date"),
		"leaves": ("company", "from_date", "to_date", "leave_type", "status", "department", "employee"),
		"financial": ("employee", "from_date", "to_date", "kind"),
		"attendance": ("company", "month", "department", "only_issues", "employee"),
		"eos": ("employee", "end_date", "reason", "contract", "wage", "leave_days", "unpaid_days", "exclude_lwp", "extra", "id"),
	}
	if kind not in allowed_args:
		frappe.throw("تقرير غير معروف")
	kw = {k: args.get(k) for k in allowed_args[kind] if args.get(k) not in (None, "")}
	if isinstance(kw.get("extra"), list):
		kw["extra"] = frappe.as_json(kw["extra"])
	rep = {"statement": report_employee, "leaves": report_leaves, "financial": report_financial, "eos": end_of_service, "attendance": report_attendance}[kind](**kw)
	stamp = rep["to_date"].replace("-", "")
	name = f"{kind}-{rep['employee']}-{stamp}.xlsx" if rep.get("employee") else f"{kind}-{stamp}.xlsx"
	frappe.response["filename"] = name
	frappe.response["filecontent"] = reports.to_xlsx(rep)
	frappe.response["type"] = "binary"


# ------------------------------------------------------------- letters
# Experience and salary certificates, warnings... See sahl_hr.letters.


@frappe.whitelist()
def letters(company=None, txt=None, template=None, employee=None):
	guard("letters")
	from sahl_hr import letters as L

	return {"letters": L.listing(company, txt, template, employee), "templates": L.templates(all=1 if can("manager") else 0),
			"can_edit": can("manager"), "can_salary": L.can_salary()}


@frappe.whitelist()
def letter(id):
	guard("letters")
	from sahl_hr import letters as L

	return L.get(id)


@frappe.whitelist()
def letter_employees(txt="", company=None):
	guard("letters")
	from sahl_hr import letters as L

	return L.search_employees(txt, company)


@frappe.whitelist()
def letter_prepare(employee, template, letter_date=None, hijri_date=None, values=None, language=None, tr_values=None):
	guard("letters")
	from sahl_hr import letters as L

	return L.prepare(employee, template, letter_date, hijri_date, values, language, tr_values)


@frappe.whitelist(methods=["POST"])
def letter_issue(data):
	guard("letters")
	from sahl_hr import letters as L

	return L.issue(data)


@frappe.whitelist(methods=["POST"])
def letter_cancel(id):
	guard("manager")
	from sahl_hr import letters as L

	return L.cancel(id)


@frappe.whitelist()
def letter_template(id=None):
	guard("manager")
	from sahl_hr import letters as L

	return L.template(id) if id else {"fields": L.FIELDS, "translations": {}, "languages": L.I18N.info()}


@frappe.whitelist(methods=["POST"])
def letter_template_save(data):
	guard("manager")
	from sahl_hr import letters as L

	return L.template_save(data)


@frappe.whitelist(methods=["POST"])
def letter_template_delete(id):
	guard("manager")
	from sahl_hr import letters as L

	return L.template_delete(id)


@frappe.whitelist()
def letter_titles():
	"""Job titles of the employees, with their translations for letters."""
	guard("manager")
	from sahl_hr import letter_i18n as I

	saved = {I._norm(k): v for k, v in I.saved_designations().items()}
	rows = frappe.db.sql("""select designation, count(*) n, sum(status='Active') active from tabEmployee
		where ifnull(designation, '') != '' group by designation order by active desc, n desc""", as_dict=True)
	out, seen = [], set()
	for r in rows:
		key = I._norm(r.designation)
		if key in seen:
			continue
		seen.add(key)
		builtin = I.builtin_designation(r.designation)
		mine = saved.get(key) or {}
		out.append({"title": r.designation, "employees": cint(r.n), "builtin": builtin,
					"value": {k: mine.get(k) or builtin.get(k) or "" for k in I.ORDER}})
	return {"titles": out, "languages": I.info(), "order": I.ORDER}


@frappe.whitelist(methods=["POST"])
def letter_titles_save(data):
	"""Keeps only what differs from the built-in list, so its later fixes still apply."""
	frappe.only_for(("HR Manager", "System Manager"))
	from sahl_hr import letter_i18n as I

	saved = {}
	for title, tr in (frappe.parse_json(data) or {}).items():
		builtin = I.builtin_designation(title)
		mine = {k: (tr.get(k) or "").strip() for k in I.ORDER if (tr.get(k) or "").strip() and (tr.get(k) or "").strip() != builtin.get(k)}
		if mine:
			saved[title.strip()] = mine
	frappe.db.set_single_value(payroll.SETTINGS, "designation_translations", json.dumps(saved, ensure_ascii=False))
	return len(saved)
