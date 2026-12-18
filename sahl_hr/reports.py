"""Reports of the Sahl HR interface: the employee statement and the leaves
report. Each report is one structure (info, totals cards and tables) that the
page shows, prints on A4 and exports to Excel, so the three always match.
Sections follow the caller's access, like the employee profile."""

from __future__ import annotations

from collections import Counter, defaultdict
from io import BytesIO

import frappe
from frappe.utils import add_days, cint, flt, get_first_day, getdate, now_datetime, today

from sahl_hr import api, payroll

LEAVE_STATUS = {"Open": "بانتظار الاعتماد", "Approved": "معتمدة", "Rejected": "مرفوضة", "Cancelled": "ملغاة"}
ADVANCE_STATUS = {
	"Draft": "مسودة", "Unpaid": "غير مصروفة", "Paid": "مصروفة", "Claimed": "مسوّاة", "Returned": "مستردة",
	"Partly Claimed and Returned": "مسوّاة جزئياً", "Cancelled": "ملغاة",
}
ATT_STATUS = {"Present": "حضور", "Late": "حضور مع تأخير", "Absent": "غياب", "On Leave": "إجازة", "Half Day": "نصف يوم", "Work From Home": "عن بُعد"}
EMP_STATUS = {"Active": "على رأس العمل", "Inactive": "غير نشط", "Suspended": "موقوف", "Left": "منتهية خدمته"}


def col(label, kind="text"):
	return {"label": label, "kind": kind}


def table(key, title, columns, rows, total=None, note=None, link=None):
	"""link: index of a column holding an employee id, shown as a profile link."""
	return {"key": key, "title": title, "columns": columns, "rows": rows, "total": total, "note": note, "link": link}


def _period(from_date, to_date, default_from):
	to_date = getdate(to_date or today())
	from_date = getdate(from_date or default_from)
	if from_date > to_date:
		frappe.throw("تاريخ البداية بعد تاريخ النهاية")
	return from_date, to_date


def _header(company):
	co = frappe.db.get_value("Company", company, ["company_name", "company_logo", "tax_id"], as_dict=True) or {}
	return {
		"company": co.get("company_name") or company, "logo": co.get("company_logo"), "tax_id": co.get("tax_id"),
		"printed_by": frappe.db.get_value("User", frappe.session.user, "full_name") or frappe.session.user,
		"printed_on": str(now_datetime())[:16],
	}


def _sum(rows, i):
	return round(sum(flt(r[i]) for r in rows), 2)


def _d(v):
	return str(v) if v else ""


# ------------------------------------------------------------ employee statement


def employee_statement(employee, from_date=None, to_date=None):
	a = api.access()
	e = frappe.get_doc("Employee", employee)
	frm, to = _period(from_date, to_date, get_first_day(f"{getdate(today()).year}-01-01"))
	has = frappe.get_meta("Employee").has_field
	info = [
		["الاسم", e.employee_name], ["الرقم الوظيفي", e.name],
		["رقم الهوية / الإقامة", e.get("custom_id_number") or ""], ["الجنسية", e.get("custom_nationality") if has("custom_nationality") else ""],
		["المسمى الوظيفي", e.designation or ""], ["القسم", (e.department or "").rsplit(" - ", 1)[0]],
		["تاريخ المباشرة", _d(e.date_of_joining)], ["الحالة", EMP_STATUS.get(e.status, e.status)],
	]
	if e.relieving_date:
		info.append(["تاريخ ترك العمل", _d(e.relieving_date)])
	cards, tables = [], []

	if a["payroll"]:
		ssas = frappe.get_all(
			"Salary Structure Assignment", filters={"employee": employee, "docstatus": 1},
			fields=["from_date", "base", "custom_housing", "custom_transportation", "variable"], order_by="from_date",
		)
		rows = [[_d(s.from_date), flt(s.base), flt(s.custom_housing), flt(s.custom_transportation), flt(s.variable),
				 round(sum(flt(s.get(k)) for k in payroll.SSA_AMOUNT_KEYS), 2)] for s in ssas]
		current = next((r for r in reversed(rows) if getdate(r[0]) <= to), None)
		if current:
			cards.append(["الراتب الشهري", current[5], "money"])
		if e.get("iban") or e.get("bank_ac_no"):
			info.append(["البنك / الآيبان", f"{e.bank_name or ''} {e.get('iban') or e.get('bank_ac_no')}".strip()])
		tables.append(table("salary", "الراتب وتعديلاته", [
			col("من تاريخ", "date"), col("الأساسي", "money"), col("السكن", "money"), col("النقل", "money"),
			col("بدلات أخرى", "money"), col("الإجمالي", "money")], rows[::-1]))

		slips = frappe.get_all(
			"Salary Slip", filters={"employee": employee, "docstatus": ["<", 2], "start_date": ["between", [get_first_day(frm), to]]},
			fields=["name", "start_date", "payment_days", "gross_pay", "total_deduction", "net_pay", "docstatus"], order_by="start_date",
		)
		rows = [[str(s.start_date)[:7], flt(s.payment_days), flt(s.gross_pay), flt(s.total_deduction), flt(s.net_pay),
				 "معتمدة" if s.docstatus == 1 else "مسودة"] for s in slips]
		paid = [r for r in rows if r[5] == "معتمدة"]
		cards.append(["صافي الرواتب المعتمدة", _sum(paid, 4), "money"])
		tables.append(table("slips", "قسائم الرواتب", [
			col("الشهر", "month"), col("أيام الراتب", "num"), col("المستحقات", "money"), col("الاستقطاعات", "money"),
			col("الصافي", "money"), col("الحالة")], rows,
			total=["الإجمالي", None, _sum(rows, 2), _sum(rows, 3), _sum(rows, 4), None] if rows else None,
			note="الإجمالي يشمل المسودات إن وجدت." if len(paid) != len(rows) else None))

		extra = frappe.get_all(
			"Additional Salary",
			filters={"employee": employee, "docstatus": 1, "ref_doctype": ["!=", "Employee Advance"],
					 "payroll_date": ["between", [frm, to]]},
			fields=["payroll_date", "salary_component", "type", "amount"], order_by="payroll_date",
		)
		rows = [[_d(x.payroll_date), x.salary_component, "إضافة" if x.type == "Earning" else "خصم", flt(x.amount)] for x in extra]
		if rows:
			tables.append(table("extra", "إضافات وخصومات على الراتب", [col("التاريخ", "date"), col("البند"), col("النوع"), col("المبلغ", "money")], rows))

	if a["advances"]:
		advs = [x for x in api._advances_with_balance(employee, limit=500)
				if getdate(x.posting_date) <= to and (getdate(x.posting_date) >= frm or flt(x.remaining) > 0)]
		advs.sort(key=lambda x: x.posting_date)
		rows = [[_d(x.posting_date), x.purpose or "", flt(x.advance_amount), flt(x.deducted), flt(x.remaining),
				 ADVANCE_STATUS.get(x.status, x.status) if x.docstatus == 1 else "بانتظار الاعتماد"] for x in advs]
		cards.append(["رصيد السلف المتبقي", _sum([r for r in rows if r[5] != "بانتظار الاعتماد"], 4), "money"])
		tables.append(table("advances", "السلف", [
			col("التاريخ", "date"), col("الغرض"), col("المبلغ", "money"), col("المسدد", "money"), col("المتبقي", "money"), col("الحالة")],
			rows, total=["الإجمالي", None, _sum(rows, 2), _sum(rows, 3), _sum(rows, 4), None] if rows else None,
			note="تشمل السلف السابقة للفترة إذا بقي عليها رصيد."))

	if a["leaves"]:
		leaves = frappe.get_all(
			"Leave Application",
			filters={"employee": employee, "docstatus": ["<", 2], "from_date": ["<=", to], "to_date": [">=", frm]},
			fields=["name", "employee", "leave_type", "from_date", "to_date", "total_leave_days", "status", "docstatus",
					"sahl_leave_pay", "sahl_leave_pay_entry"], order_by="from_date",
		)
		cols = [col("نوع الإجازة"), col("من", "date"), col("إلى", "date"), col("الأيام", "num"), col("الحالة")]
		if a["payroll"]:
			cols.append(col("بدل الإجازة", "money"))
		rows = []
		for la in leaves:
			r = [la.leave_type, _d(la.from_date), _d(la.to_date), flt(la.total_leave_days), LEAVE_STATUS.get(la.status, la.status)]
			if a["payroll"]:
				pay = api._leave_pay_state(la)
				r.append(flt(pay["amount"]) if pay else None)
			rows.append(r)
		approved = [r for r in rows if r[4] == LEAVE_STATUS["Approved"]]
		cards.append(["أيام الإجازات المعتمدة", _sum(approved, 3), "num"])
		by_type = Counter()
		for r in approved:
			by_type[r[0]] += flt(r[3])
		tables.append(table("leaves", "الإجازات", cols, rows,
			total=["إجمالي المعتمدة", None, None, _sum(approved, 3), None] + ([_sum(rows, 5)] if a["payroll"] else []) if rows else None))
		balances = api._current_balances(employee, to)
		taken = Counter()
		for r in frappe.get_all("Leave Ledger Entry", filters={"employee": employee, "docstatus": 1, "transaction_type": "Leave Application",
				"is_expired": 0, "from_date": ["between", [frm, to]]}, fields=["leave_type", "leaves"]):
			taken[r.leave_type] -= flt(r.leaves)
		rows = [[lt, round(taken[lt], 2), flt(b)] for lt, b in sorted(balances.items())]
		tables.append(table("balances", f"أرصدة الإجازات في {to}", [col("نوع الإجازة"), col("المأخوذ في الفترة", "num"), col("الرصيد المتبقي", "num")], rows))

	if a["attendance"]:
		att = Counter(
			"Late" if (r.status == "Present" and (r.late_entry or r.early_exit)) else r.status
			for r in frappe.get_all("Attendance", filters={"employee": employee, "docstatus": 1, "attendance_date": ["between", [frm, to]]},
									fields=["status", "late_entry", "early_exit"])
		)
		rows = [[ATT_STATUS.get(k, k), n] for k, n in att.most_common()]
		cards.append(["أيام الغياب", att.get("Absent", 0), "num"])
		tables.append(table("attendance", "ملخص الحضور", [col("الحالة"), col("عدد الأيام", "num")], rows,
							total=["الإجمالي", sum(att.values())] if rows else None))

	return {
		"kind": "statement", "title": f"كشف موظف — {e.employee_name}", "subtitle": f"الفترة من {frm} إلى {to}",
		"from_date": str(frm), "to_date": str(to), "employee": employee, "employee_name": e.employee_name,
		"joining": _d(e.date_of_joining), "info": info, "cards": cards, "tables": tables, "print": _header(e.company),
	}


# ------------------------------------------------------------ leaves report


def leave_balances(company, day, leave_type=None, department=None, employee=None):
	"""Remaining balance per employee and leave type on a day, from the leave
	ledger of the allocation in force (same figures as HRMS, one query)."""
	cond, args = "", {"d": day, "company": company}
	if leave_type:
		cond += " and la.leave_type = %(lt)s"
		args["lt"] = leave_type
	if department:
		cond += " and e.department = %(dept)s"
		args["dept"] = department
	if employee:
		cond += " and e.name = %(emp)s"
		args["emp"] = employee
	return frappe.db.sql(
		f"""select e.name employee, e.employee_name, e.department, la.leave_type,
			sum(case when l.transaction_type = 'Leave Application' then -l.leaves else 0 end) taken,
			sum(l.leaves) balance
		from `tabLeave Allocation` la
		join tabEmployee e on e.name = la.employee and e.status = 'Active' and e.company = %(company)s
		join `tabLeave Ledger Entry` l on l.employee = la.employee and l.leave_type = la.leave_type and l.docstatus = 1
			and l.is_expired = 0 and l.from_date between la.from_date and la.to_date
		where la.docstatus = 1 and %(d)s between la.from_date and la.to_date {cond}
		group by e.name, la.leave_type order by e.employee_name, la.leave_type""",
		args, as_dict=True,
	)


def leaves_report(company=None, from_date=None, to_date=None, leave_type=None, status=None, department=None, employee=None):
	a = api.access()
	company = api._company(company)
	frm, to = _period(from_date, to_date, get_first_day(f"{getdate(today()).year}-01-01"))
	filters = {"company": company, "docstatus": ["<", 2], "from_date": ["<=", to], "to_date": [">=", frm]}
	for k, v in (("leave_type", leave_type), ("status", status), ("department", department), ("employee", employee)):
		if v:
			filters[k] = v
	leaves = frappe.get_all(
		"Leave Application", filters=filters,
		fields=["name", "employee", "employee_name", "department", "leave_type", "from_date", "to_date", "total_leave_days",
				"status", "docstatus", "sahl_leave_pay", "sahl_leave_pay_entry"],
		order_by="from_date, employee_name", limit=5000,
	)
	dept = lambda v: (v or "").rsplit(" - ", 1)[0]
	cols = [col("الرقم", "emp"), col("الموظف"), col("القسم"), col("نوع الإجازة"), col("من", "date"), col("إلى", "date"), col("الأيام", "num"), col("الحالة")]
	pay = a["payroll"]
	annual = set(api._annual_types())
	if pay:
		cols.append(col("بدل الإجازة", "money"))
	rows = []
	for la in leaves:
		r = [la.employee, (la.employee_name or "").strip(), dept(la.department), la.leave_type, _d(la.from_date), _d(la.to_date),
			 flt(la.total_leave_days), LEAVE_STATUS.get(la.status, la.status)]
		if pay:
			p = api._leave_pay_state(la) if la.leave_type in annual and la.docstatus == 1 else None
			r.append(flt(p["amount"]) if p else None)
		rows.append(r)
	approved = [r for r in rows if r[7] == LEAVE_STATUS["Approved"]]

	summary = defaultdict(lambda: [0, 0.0, set()])
	for r in approved:
		s = summary[r[3]]
		s[0] += 1
		s[1] += flt(r[6])
		s[2].add(r[0])
	sum_rows = [[lt, n, round(days, 2), len(emps)] for lt, (n, days, emps) in sorted(summary.items(), key=lambda x: -x[1][1])]

	bal = leave_balances(company, to, leave_type, department, employee)
	if not leave_type:
		bal = [b for b in bal if b.leave_type in annual]
	bal_rows = [[b.employee, (b.employee_name or "").strip(), dept(b.department), b.leave_type, round(flt(b.taken), 2), round(flt(b.balance), 2)] for b in bal]

	cards = [["عدد الإجازات المعتمدة", len(approved), "num"], ["أيامها", _sum(approved, 6), "num"],
			 ["الموظفون", len({r[0] for r in approved}), "num"]]
	pending = sum(1 for r in rows if r[7] == LEAVE_STATUS["Open"])
	if pending:
		cards.append(["بانتظار الاعتماد", pending, "num"])
	total = ["الإجمالي (المعتمدة)", None, None, None, None, None, _sum(approved, 6), None] + ([_sum(rows, 8)] if pay else [])
	tables = [
		table("summary", "ملخص حسب نوع الإجازة", [col("نوع الإجازة"), col("عدد الإجازات", "num"), col("الأيام", "num"), col("الموظفون", "num")],
			  sum_rows, total=["الإجمالي", len(approved), _sum(approved, 6), len({r[0] for r in approved})] if sum_rows else None),
		table("leaves", "الإجازات", cols, rows, total=total if rows else None, link=0,
			  note="تظهر الإجازة إذا تقاطعت مع الفترة، بأيامها كاملة." if rows else None),
		table("balances", f"الأرصدة في {to}" + ("" if leave_type else " — الإجازة السنوية"), [
			col("الرقم", "emp"), col("الموظف"), col("القسم"), col("نوع الإجازة"), col("المأخوذ من رصيد السنة", "num"), col("الرصيد المتبقي", "num")],
			bal_rows, link=0, note="للموظفين على رأس العمل. المأخوذ من رصيد السنة الحالية حتى تاريخه وما بعده من إجازات معتمدة."),
	]
	label = " · ".join(x for x in (leave_type, LEAVE_STATUS.get(status) if status else None, dept(department) if department else None) if x)
	return {
		"kind": "leaves", "title": "كشف الإجازات", "subtitle": f"الفترة من {frm} إلى {to}" + (f" · {label}" if label else ""),
		"from_date": str(frm), "to_date": str(to), "info": [], "cards": cards, "tables": tables, "print": _header(company), "wide": True,
	}


def leaves_report_options(company=None):
	company = api._company(company)
	return {
		"leave_types": frappe.get_all("Leave Type", pluck="name", order_by="name"),
		"departments": frappe.get_all("Department", filters={"company": company, "is_group": 0}, pluck="name", order_by="name"),
		"statuses": [{"value": k, "label": v} for k, v in LEAVE_STATUS.items()],
	}


# ------------------------------------------------------------ financial statement
# The employee's account in the books: every GL entry with the employee as
# party on a balance-sheet account (salaries payable, advances, custody,
# accrued allowances...). Expense and income lines that also carry the party
# are the other side of the same entries, so they are left out.

FIN_KINDS = [  # (key, label, words in the account name)
	("salaries", "الرواتب", ("رواتب",)),
	("advances", "السلف", ("سلف",)),
	("custody", "العهد", ("عهد",)),
	("eosb", "نهاية الخدمة", ("نهاية خدمة", "نهاية الخدمة")),
]
FIN_OTHER = ("dues", "مستحقات وبدلات")
VOUCHER = {"Journal Entry": "قيد يومية", "Payment Entry": "سند دفع", "Expense Claim": "مطالبة مصروفات",
		   "Employee Advance": "سلفة", "Salary Slip": "قسيمة راتب", "Payroll Entry": "مسير رواتب", "Period Closing Voucher": "إقفال"}
REMARK_FIX = (("Accrual Journal Entry for salaries from", "استحقاق رواتب من"), ("Payment of salaries from", "صرف رواتب من"),
			  ("salaries", "رواتب"), (" to ", " إلى "), ("Reference #", "مرجع "), (" dated ", " بتاريخ "), ("Note:", ""), ("ملاحظة :", ""), ("ملاحظة:", ""))


def _fin_kind(account_name, root_type):
	for key, label, words in FIN_KINDS:
		if any(w in account_name for w in words):
			return key, label
	if root_type == "Liability" and ("مستحق" in account_name or "بدل" in account_name):
		return FIN_OTHER
	return "other", "أخرى"


def _remark(text, voucher_type):
	text = (text or "").replace("\n", " — ")
	for a, b in REMARK_FIX:
		text = text.replace(a, b)
	text = " ".join(text.split()).strip(" —")
	return (text[:140] + "…") if len(text) > 140 else text or VOUCHER.get(voucher_type, voucher_type)


def financial_options():
	return [{"value": k, "label": l} for k, l, _w in FIN_KINDS] + [{"value": FIN_OTHER[0], "label": FIN_OTHER[1]}, {"value": "other", "label": "أخرى"}]


def financial_statement(employee, from_date=None, to_date=None, kind=None):
	e = frappe.get_doc("Employee", employee)
	frm, to = _period(from_date, to_date, f"{getdate(today()).year}-01-01")
	accounts = {
		a.name: a for a in frappe.db.sql(
			"""select a.name, a.account_name, a.root_type from tabAccount a where a.name in (
				select distinct account from `tabGL Entry` where party_type = 'Employee' and party = %s and is_cancelled = 0)
			and a.root_type in ('Asset', 'Liability', 'Equity')""", employee, as_dict=True)
	}
	for a in accounts.values():
		a.kind, a.kind_label = _fin_kind(a.account_name, a.root_type)
	if kind:
		accounts = {k: a for k, a in accounts.items() if a.kind == kind}
	rows, opening, moves = [], defaultdict(float), []
	if accounts:
		for g in frappe.db.sql(
			"""select posting_date, account, voucher_type, voucher_no, debit, credit, remarks, creation
			from `tabGL Entry` where party_type = 'Employee' and party = %s and is_cancelled = 0 and account in %s
			and posting_date <= %s order by posting_date, creation""", (employee, list(accounts), to), as_dict=True):
			if getdate(g.posting_date) < frm:
				opening[g.account] += flt(g.debit) - flt(g.credit)
			else:
				moves.append(g)
	# summary by account
	summary = []
	for name, a in sorted(accounts.items(), key=lambda x: ([k for k, *_r in FIN_KINDS] + [FIN_OTHER[0], "other"]).index(x[1].kind)):
		dr = sum(flt(g.debit) for g in moves if g.account == name)
		cr = sum(flt(g.credit) for g in moves if g.account == name)
		op = round(opening[name], 2)
		summary.append([a.kind_label, a.account_name, op, round(dr, 2), round(cr, 2), round(op + dr - cr, 2)])
	# movements with a running balance (debit = on the employee)
	bal = round(sum(opening.values()), 2)
	rows.append([str(frm), "", "", "", "رصيد أول المدة", None, None, bal])
	for g in moves:
		a = accounts[g.account]
		bal = round(bal + flt(g.debit) - flt(g.credit), 2)
		rows.append([str(g.posting_date), a.kind_label, VOUCHER.get(g.voucher_type, g.voucher_type), g.voucher_no,
					 _remark(g.remarks, g.voucher_type), flt(g.debit) or None, flt(g.credit) or None, bal])
	by_kind = defaultdict(float)
	for r in summary:
		by_kind[r[0]] += r[5]
	cards = [[label, round(v, 2), "bal"] for label, v in by_kind.items()]
	cards.append(["الرصيد الصافي", bal, "bal"])
	info = [
		["الاسم", e.employee_name], ["الرقم الوظيفي", e.name],
		["رقم الهوية / الإقامة", e.get("custom_id_number") or ""], ["القسم", (e.department or "").rsplit(" - ", 1)[0]],
		["المسمى الوظيفي", e.designation or ""], ["الحالة", EMP_STATUS.get(e.status, e.status)],
	]
	label = {o["value"]: o["label"] for o in financial_options()}.get(kind, "")
	tables = [
		table("accounts", "ملخص الحساب حسب البند", [col("البند"), col("الحساب"), col("رصيد أول المدة", "bal"), col("مدين", "money"),
			col("دائن", "money"), col("الرصيد", "bal")], summary,
			total=["الإجمالي", None, _sum(summary, 2), _sum(summary, 3), _sum(summary, 4), _sum(summary, 5)] if summary else None),
		table("moves", "الحركات", [col("التاريخ", "date"), col("البند"), col("نوع المستند"), col("رقم المستند"), col("البيان"),
			col("مدين", "money"), col("دائن", "money"), col("الرصيد", "bal")], rows,
			total=["الإجمالي", None, None, None, None, _sum(rows, 5), _sum(rows, 6), bal],
			note="المدين ما على الموظف (سلفة، عهدة، صرف راتب له)، والدائن ما له (راتب مستحق، بدل، تسوية). "
				 "الرصيد «عليه» يعني أن الموظف مدين للشركة، و«له» يعني أن الشركة مدينة له. المصدر: القيود المرحّلة في الحسابات."),
	]
	return {
		"kind": "financial", "title": f"كشف حساب مالي — {e.employee_name}",
		"subtitle": f"الفترة من {frm} إلى {to}" + (f" · {label}" if label else ""),
		"from_date": str(frm), "to_date": str(to), "employee": employee, "employee_name": e.employee_name,
		"joining": _d(e.date_of_joining), "info": info, "cards": cards, "tables": tables, "print": _header(e.company), "wide": True,
	}


# ------------------------------------------------------------ attendance month

AR_DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]


def _month_bounds(month):
	start = get_first_day(f"{(month or today())[:7]}-01")
	from frappe.utils import get_last_day

	return start, min(get_last_day(start), getdate(today()))


def _holidays(lists, start, end):
	out = defaultdict(set)
	if lists:
		for h in frappe.get_all("Holiday", filters={"parent": ["in", list(lists)], "holiday_date": ["between", [start, end]]},
								fields=["parent", "holiday_date"]):
			out[h.parent].add(getdate(h.holiday_date))
	return out


def _minutes(t):
	if not t:
		return None
	if hasattr(t, "total_seconds"):
		return int(t.total_seconds() // 60)
	return t.hour * 60 + t.minute


def _late_early(r, shifts):
	"""Minutes late on entry and early on exit, from the shift times."""
	sh = shifts.get(r.shift)
	late = early = 0
	if sh and r.in_time and r.late_entry:
		late = max(_minutes(r.in_time.time()) - _minutes(sh.start_time), 0)
	if sh and r.out_time and r.early_exit:
		early = max(_minutes(sh.end_time) - _minutes(r.out_time.time()), 0)
	return late, early


def _att_rows(filters, start, end):
	return frappe.get_all(
		"Attendance", filters={**filters, "docstatus": 1, "attendance_date": ["between", [start, end]]},
		fields=["employee", "attendance_date", "status", "late_entry", "early_exit", "in_time", "out_time", "shift", "leave_type"],
		order_by="attendance_date", limit=200000,
	)


def _shifts():
	return {s.name: s for s in frappe.get_all("Shift Type", fields=["name", "start_time", "end_time"])}


def attendance_month(company=None, month=None, department=None, only_issues=0):
	company = api._company(company)
	start, end = _month_bounds(month)
	if end < start:
		frappe.throw("الشهر لم يبدأ بعد")
	default_list = frappe.db.get_value("Company", company, "default_holiday_list")
	cond = {"company": company, "date_of_joining": ["<=", end]}
	if department:
		cond["department"] = department
	emps = [e for e in frappe.get_all("Employee", filters=cond, fields=["name", "employee_name", "department", "status", "date_of_joining",
			"relieving_date", "holiday_list"], order_by="employee_name")
			if e.status != "Left" or (e.relieving_date and getdate(e.relieving_date) >= start)]
	by_emp = defaultdict(list)
	for r in _att_rows({"employee": ["in", [e.name for e in emps] or [""]]}, start, end):
		by_emp[r.employee].append(r)
	hol = _holidays({e.holiday_list or default_list for e in emps} - {None}, start, end)
	shifts = _shifts()
	fraction = flt(payroll.settings().late_fraction or 0.25)
	rows = []
	for e in emps:
		first = max(start, getdate(e.date_of_joining))
		last = min(end, getdate(e.relieving_date)) if e.relieving_date else end
		off = hol.get(e.holiday_list or default_list, set())
		work = {getdate(add_days(first, i)) for i in range((last - first).days + 1)} - off
		c = Counter()
		late_min = early_min = 0
		marked = set()
		for r in by_emp.get(e.name, []):
			marked.add(getdate(r.attendance_date))
			flagged = r.status in ("Present", "Half Day", "Work From Home") and (r.late_entry or r.early_exit)
			c[r.status] += 1
			if flagged:
				c["late"] += 1
				lm, em = _late_early(r, shifts)
				late_min += lm
				early_min += em
		unmarked = len(work - marked)
		row = [e.name, (e.employee_name or "").strip(), (e.department or "").rsplit(" - ", 1)[0], len(work),
			   c["Present"] + c["Work From Home"], c["late"], late_min, early_min, c["Absent"], c["On Leave"], c["Half Day"], unmarked,
			   round(c["late"] * fraction, 2)]
		if cint(only_issues) and not (c["late"] or c["Absent"] or unmarked):
			continue
		rows.append(row)
	rows.sort(key=lambda r: (-(r[8] + r[11]), -r[5], r[1]))
	cols = [col("الرقم", "emp"), col("الموظف"), col("القسم"), col("أيام العمل", "num"), col("حضور", "num"), col("تأخير / خروج مبكر", "num"),
			col("دقائق التأخير", "num"), col("دقائق الخروج المبكر", "num"), col("غياب", "num"), col("إجازة", "num"), col("نصف يوم", "num"),
			col("غير مسجّل", "num"), col("خصم التأخير (يوم)", "num")]
	total = ["الإجمالي", None, None] + [round(sum(flt(r[i]) for r in rows), 2) for i in range(3, 13)]
	label = AR_MONTH_NAMES[start.month - 1] + f" {start.year}"
	return {
		"kind": "attendance", "title": f"تقرير الحضور الشهري — {label}",
		"subtitle": f"من {start} إلى {end}" + (f" · {(department or '').rsplit(' - ', 1)[0]}" if department else "")
					+ (" · من لديه تأخير أو غياب فقط" if cint(only_issues) else ""),
		"from_date": str(start), "to_date": str(end), "month": str(start)[:7], "info": [],
		"cards": [["الموظفون", len(rows), "num"], ["أيام الغياب", total[8], "num"], ["أيام التأخير / الخروج المبكر", total[5], "num"],
				  ["دقائق التأخير", total[6], "num"], ["أيام غير مسجّلة", total[11], "num"]],
		"tables": [dict(table("employees", "الموظفون", cols, rows, total=total if rows else None, link=0,
			note=f"أيام العمل = أيام الشهر حتى اليوم بعد استبعاد العطل وما قبل المباشرة. غير مسجّل = يوم عمل بلا سجل حضور. "
				 f"خصم التأخير = عدد أيام التأخير أو الخروج المبكر × {fraction:g} يوم (من الإعدادات). الدقائق من وقت الدخول والخروج مقارنةً بالوردية."),
			drill=f"reports/attendance?month={str(start)[:7]}&employee=")],
		"print": _header(company), "wide": True,
		"departments": frappe.get_all("Department", filters={"company": company, "is_group": 0}, pluck="name", order_by="name"),
	}


AR_MONTH_NAMES = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
ATT_DAY = {"Present": "حاضر", "Absent": "غائب", "On Leave": "إجازة", "Half Day": "نصف يوم", "Work From Home": "عن بُعد"}


def attendance_employee(employee, month=None):
	e = frappe.get_doc("Employee", employee)
	start, end = _month_bounds(month)
	default_list = frappe.db.get_value("Company", e.company, "default_holiday_list")
	hlist = e.holiday_list or default_list
	off = _holidays({hlist} - {None}, start, end).get(hlist, set())
	desc = {}
	if hlist:
		for h in frappe.get_all("Holiday", filters={"parent": hlist, "holiday_date": ["between", [start, end]]}, fields=["holiday_date", "description", "weekly_off"]):
			desc[getdate(h.holiday_date)] = "عطلة أسبوعية" if h.weekly_off else frappe.utils.strip_html(h.description or "عطلة")
	att = {getdate(r.attendance_date): r for r in _att_rows({"employee": employee}, start, end)}
	shifts = _shifts()
	fraction = flt(payroll.settings().late_fraction or 0.25)
	rows, c = [], Counter()
	late_total = early_total = 0
	for i in range((end - start).days + 1):
		day = getdate(add_days(start, i))
		r = att.get(day)
		lm = em = 0
		before = e.date_of_joining and day < getdate(e.date_of_joining)
		after = e.relieving_date and day > getdate(e.relieving_date)
		if r:
			status = ATT_DAY.get(r.status, r.status)
			c[r.status] += 1
			if r.status in ("Present", "Half Day", "Work From Home") and (r.late_entry or r.early_exit):
				c["late"] += 1
				lm, em = _late_early(r, shifts)
				late_total += lm
				early_total += em
				status += " — " + " و".join(x for x in ("متأخر" if r.late_entry else "", "خروج مبكر" if r.early_exit else "") if x)
			if r.leave_type:
				status += f" ({r.leave_type})"
		elif before or after:
			status = "خارج فترة العمل"
		elif day in off:
			status = desc.get(day, "عطلة")
		else:
			status = "غير مسجّل"
			c["unmarked"] += 1
		rows.append([str(day), AR_DAYS[day.weekday()], status,
					 r.in_time.strftime("%H:%M") if r and r.in_time else "", r.out_time.strftime("%H:%M") if r and r.out_time else "",
					 lm or None, em or None])
	label = AR_MONTH_NAMES[start.month - 1] + f" {start.year}"
	return {
		"kind": "attendance_employee", "title": f"كشف حضور {label} — {e.employee_name}", "subtitle": f"من {start} إلى {end}",
		"from_date": str(start), "to_date": str(end), "month": str(start)[:7], "employee": employee, "employee_name": e.employee_name,
		"info": [["الاسم", e.employee_name], ["الرقم الوظيفي", e.name], ["القسم", (e.department or "").rsplit(" - ", 1)[0]], ["المسمى الوظيفي", e.designation or ""]],
		"cards": [["حضور", c["Present"] + c["Work From Home"], "num"], ["تأخير / خروج مبكر", c["late"], "num"], ["دقائق التأخير", late_total, "num"],
				  ["غياب", c["Absent"], "num"], ["إجازة", c["On Leave"], "num"], ["غير مسجّل", c["unmarked"], "num"],
				  ["خصم التأخير (يوم)", round(c["late"] * fraction, 2), "num"]],
		"tables": [table("days", "الأيام", [col("التاريخ", "date"), col("اليوم"), col("الحالة"), col("الدخول"), col("الخروج"),
						 col("دقائق التأخير", "num"), col("دقائق الخروج المبكر", "num")], rows,
						 total=["الإجمالي", None, None, None, None, late_total, early_total])],
		"print": _header(e.company), "compact": True,
	}


# ------------------------------------------------------------ Excel


def to_xlsx(rep):
	from openpyxl import Workbook
	from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
	from openpyxl.utils import get_column_letter

	wb = Workbook()
	wb.remove(wb.active)
	head_fill = PatternFill("solid", fgColor="EEF0FC")
	total_fill = PatternFill("solid", fgColor="F5F6FB")
	thin = Side(style="thin", color="CCCCDD")
	box = Border(left=thin, right=thin, top=thin, bottom=thin)
	bold = Font(bold=True)
	used = set()

	def sheet(title):
		name = title.replace("/", "-")[:31]
		while name in used:
			name = name[:29] + str(len(used))
		used.add(name)
		ws = wb.create_sheet(name)
		ws.sheet_view.rightToLeft = True
		return ws

	def put(ws, r, c, v, kind="text"):
		if kind == "date" and isinstance(v, str) and len(v) == 10 and v[4] == "-":
			v = getdate(v)
		cell = ws.cell(row=r, column=c, value=v)
		if kind == "money":
			cell.number_format = "#,##0.00"
		elif kind == "date":
			cell.number_format = "yyyy-mm-dd"
		elif kind == "num":
			cell.number_format = "#,##0.##"
		elif kind == "bal":
			cell.number_format = '#,##0.00" عليه";#,##0.00" له";0'
		return cell

	# first sheet: heading, info and totals
	ws = sheet("الملخص")
	ws.cell(row=1, column=1, value=rep["print"]["company"]).font = Font(bold=True, size=13)
	ws.cell(row=2, column=1, value=rep["title"]).font = Font(bold=True, size=14, color="2F42DD")
	ws.cell(row=3, column=1, value=rep["subtitle"])
	r = 5
	for k, v, kind in [[i[0], i[1], "text"] for i in rep["info"]] + [[c[0], c[1], c[2]] for c in rep["cards"]]:
		ws.cell(row=r, column=1, value=k).font = bold
		put(ws, r, 2, v, kind).alignment = Alignment(horizontal="right")
		r += 1
	ws.cell(row=r + 1, column=1, value=f"أُعد بواسطة {rep['print']['printed_by']} في {rep['print']['printed_on']}").font = Font(color="777777", size=9)
	ws.column_dimensions["A"].width = 26
	ws.column_dimensions["B"].width = 40

	for t in rep["tables"]:
		ws = sheet(t["title"])
		for c, h in enumerate(t["columns"], 1):
			cell = ws.cell(row=1, column=c, value=h["label"])
			cell.font, cell.fill, cell.border = bold, head_fill, box
			cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
		for i, row in enumerate(t["rows"], 2):
			for c, (h, v) in enumerate(zip(t["columns"], row), 1):
				put(ws, i, c, v, h["kind"]).border = box
		if t.get("total"):
			i = len(t["rows"]) + 2
			for c, (h, v) in enumerate(zip(t["columns"], t["total"]), 1):
				cell = put(ws, i, c, v, h["kind"])
				cell.font, cell.fill, cell.border = bold, total_fill, box
		if t.get("note"):
			ws.cell(row=len(t["rows"]) + (4 if t.get("total") else 3), column=1, value=t["note"]).font = Font(color="777777", size=9)
		for c, h in enumerate(t["columns"], 1):
			width = max([len(str(h["label"]))] + [len(str(row[c - 1] or "")) for row in t["rows"][:300]])
			ws.column_dimensions[get_column_letter(c)].width = min(max(width + 3, 10), 45)
		ws.freeze_panes = "A2"
		if t["rows"]:
			ws.auto_filter.ref = f"A1:{get_column_letter(len(t['columns']))}{len(t['rows']) + 1}"

	out = BytesIO()
	wb.save(out)
	return out.getvalue()
