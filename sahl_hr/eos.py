"""End-of-service award and final settlement (مخالصة نهائية).

The award follows the Saudi Labor Law the way Qiwa's calculator applies it:
Art. 84 (half a month's wage for each of the first five years, a full month
for each year after, fractions pro rata), Art. 85 (resignation: nothing under
two years, a third from two to five, two thirds from five to ten, all from
ten), Art. 87 (full award on force majeure or for a woman within six months
of marriage / three of childbirth), Art. 80 (no award), Art. 81 (full award).

The settlement adds the unused annual leave (Art. 111), the days worked after
the last salary slip, and every balance on the employee's account in the books
(advances, custody, accrued salaries and allowances) from the financial
statement, plus any manual lines. It only calculates: nothing is written."""

from __future__ import annotations

from dateutil.relativedelta import relativedelta

import frappe
from frappe.utils import add_days, flt, getdate, today

from sahl_hr import api, payroll, reports

FIXED, OPEN = "fixed", "open"
CONTRACTS = {FIXED: "محدد المدة", OPEN: "غير محدد المدة"}

# key: (label, contracts it applies to, rule, legal basis)
REASONS = {
	"contract_end": ("انتهاء مدة العقد", (FIXED,), "full", "المادة 84"),
	"agreement": ("اتفاق الطرفين على إنهاء العقد", (FIXED, OPEN), "full", "المادة 84"),
	"employer": ("إنهاء صاحب العمل للعقد (لغير حالات المادة 80)", (FIXED, OPEN), "full", "المادة 84"),
	"resign": ("استقالة العامل", (OPEN,), "resign", "المادة 85"),
	"worker_fixed": ("إنهاء العامل للعقد قبل نهاية مدته (لغير حالات المادة 81)", (FIXED,), "none", "المادة 85"),
	"art81": ("ترك العامل العمل لأحد حالات المادة 81", (FIXED, OPEN), "full", "المادة 81"),
	"force": ("ترك العامل العمل لقوة قاهرة", (FIXED, OPEN), "full", "المادة 87"),
	"marriage": ("إنهاء العاملة العقد خلال 6 أشهر من الزواج أو 3 أشهر من الوضع", (FIXED, OPEN), "full", "المادة 87"),
	"retire": ("بلوغ سن التقاعد", (FIXED, OPEN), "full", "المادة 74"),
	"death": ("وفاة العامل أو عجزه الكلي", (FIXED, OPEN), "full", "المادة 84"),
	"art80": ("فسخ صاحب العمل للعقد وفق المادة 80", (FIXED, OPEN), "none", "المادة 80"),
	"probation": ("إنهاء العقد خلال فترة التجربة", (FIXED, OPEN), "none", "المادة 54"),
}
LWP_GRACE_DAYS = 20  # Art. 116: unpaid leave beyond 20 days is not counted as service


def options():
	return {
		"contracts": [{"value": k, "label": v} for k, v in CONTRACTS.items()],
		"reasons": [{"value": k, "label": r[0], "contracts": list(r[1]), "basis": r[3]} for k, r in REASONS.items()],
	}


def award(wage, years, rule):
	"""(full award under Art. 84, fraction applied, award due, lines)."""
	first = min(years, 5)
	rest = max(years - 5, 0)
	full = round(wage / 2 * first + wage * rest, 2)
	if rule == "none":
		fraction = 0
	elif rule == "resign":
		fraction = 0 if years < 2 else 1 / 3 if years < 5 else 2 / 3 if years < 10 else 1
	else:
		fraction = 1
	return full, fraction, round(full * fraction, 2), first, rest


def _duration(start, end, minus_days=0):
	end = add_days(end, 1 - minus_days)  # inclusive of the last day
	d = relativedelta(getdate(end), getdate(start))
	return d.years, d.months, d.days


def _wage(employee, day):
	s = frappe.get_all(
		"Salary Structure Assignment", filters={"employee": employee, "docstatus": 1, "from_date": ["<=", day]},
		fields=["base", "custom_housing", "custom_transportation", "variable"], order_by="from_date desc", limit=1,
	)
	if not s:
		return 0, {}
	parts = {"الأساسي": flt(s[0].base), "السكن": flt(s[0].custom_housing), "النقل": flt(s[0].custom_transportation), "بدلات أخرى": flt(s[0].variable)}
	return round(sum(parts.values()), 2), parts


def _lwp_excess(employee, start, end):
	types = frappe.get_all("Leave Type", filters={"is_lwp": 1}, pluck="name")
	if not types:
		return 0, []
	rows = frappe.get_all(
		"Leave Application",
		filters={"employee": employee, "docstatus": 1, "status": "Approved", "leave_type": ["in", types],
				 "from_date": ["<=", end], "to_date": [">=", start]},
		fields=["leave_type", "from_date", "to_date", "total_leave_days"], order_by="from_date",
	)
	out = []
	for r in rows:
		days = (min(getdate(r.to_date), getdate(end)) - max(getdate(r.from_date), getdate(start))).days + 1
		extra = max(days - LWP_GRACE_DAYS, 0)
		if extra:
			out.append([str(r.from_date), str(r.to_date), days, extra])
	return sum(x[3] for x in out), out


def _leave_days(employee, end):
	"""Remaining annual leave on the last day, from the allocation in force."""
	annual = set(api._annual_types())
	rows = frappe.db.sql(
		"""select la.leave_type, sum(l.leaves) bal
		from `tabLeave Allocation` la
		join `tabLeave Ledger Entry` l on l.employee = la.employee and l.leave_type = la.leave_type and l.docstatus = 1
			and l.is_expired = 0 and l.from_date between la.from_date and la.to_date
		where la.docstatus = 1 and la.employee = %s and %s between la.from_date and la.to_date
		group by la.leave_type""", (employee, end), as_dict=True)
	return round(sum(flt(r.bal) for r in rows if r.leave_type in annual), 2)


def _unpaid_from(employee, start, end):
	"""Payable days after the last salary slip: a full month counts 30, a part
	month its calendar days; unpaid leave and absences are taken out."""
	import calendar

	last = frappe.db.sql(
		"select max(end_date) from `tabSalary Slip` where employee = %s and docstatus < 2 and end_date <= %s", (employee, end))[0][0]
	frm, end = getdate(add_days(last, 1) if last else start), getdate(end)
	if frm > end:
		return frm, 0, last, 0
	off = set()
	lwp = frappe.get_all("Leave Type", filters={"is_lwp": 1}, pluck="name")
	for r in frappe.get_all("Leave Application", filters={"employee": employee, "docstatus": 1, "status": "Approved",
			"leave_type": ["in", lwp or [""]], "from_date": ["<=", end], "to_date": [">=", frm]}, fields=["from_date", "to_date"]):
		day = max(getdate(r.from_date), frm)
		while day <= min(getdate(r.to_date), end):
			off.add(day)
			day = getdate(add_days(day, 1))
	off.update(getdate(d) for d in frappe.get_all("Attendance", filters={"employee": employee, "docstatus": 1, "status": "Absent",
			"attendance_date": ["between", [frm, end]]}, pluck="attendance_date"))
	days, cur = 0, frm
	while cur <= end:
		month_end = getdate(f"{cur.year}-{cur.month:02d}-{calendar.monthrange(cur.year, cur.month)[1]}")
		seg_end = min(month_end, end)
		span = (seg_end - cur).days + 1
		full = cur.day == 1 and seg_end == month_end
		base = 30 if full else span
		days += max(base - sum(1 for x in off if cur <= x <= seg_end), 0)
		cur = getdate(add_days(seg_end, 1))
	return frm, days, last, len(off)


def settlement(employee, end_date=None, reason=None, contract=None, wage=None, leave_days=None, unpaid_days=None,
			   exclude_lwp=1, extra=None):
	e = frappe.get_doc("Employee", employee)
	if not e.date_of_joining:
		frappe.throw("لا يوجد تاريخ مباشرة للموظف")
	start = getdate(e.date_of_joining)
	end = getdate(end_date or e.relieving_date or today())
	if end < start:
		frappe.throw("تاريخ نهاية الخدمة قبل تاريخ المباشرة")
	saudi = (e.get("custom_nationality") or "") == "السعودية" or (e.get("custom_id_number") or "").startswith("1")

	# contract type: non-Saudis are on fixed terms; a Saudi's renewed fixed
	# contract becomes open-ended after four years (Art. 55).
	served_years = (end - start).days / 365
	default_contract = OPEN if saudi and served_years >= 4 else FIXED
	contract = contract if contract in CONTRACTS else default_contract
	default_reason = "contract_end" if contract == FIXED else "agreement"
	reason = reason if reason in REASONS and contract in REASONS[reason][1] else default_reason
	label, _c, rule, basis = REASONS[reason]

	computed_wage, parts = _wage(employee, end)
	wage = flt(wage) if wage not in (None, "") else computed_wage
	excess, lwp_rows = _lwp_excess(employee, start, end)
	excluded = excess if frappe.utils.cint(exclude_lwp) else 0
	service_days = (end - start).days + 1 - excluded
	years = service_days / 365
	full, fraction, due, first, rest = award(wage, years, rule)
	y, m, d = _duration(start, end, excluded)

	computed_leave = _leave_days(employee, end)
	leave_days = flt(leave_days) if leave_days not in (None, "") else max(computed_leave, 0)
	daily = wage / 30
	leave_amount = round(daily * leave_days, 2)

	unpaid_start, computed_unpaid, last_slip, off_days = _unpaid_from(employee, start, end)
	unpaid_days = flt(unpaid_days) if unpaid_days not in (None, "") else computed_unpaid
	unpaid_amount = round(daily * unpaid_days, 2)

	# --- award table
	award_rows = [
		["مدة الخدمة", f"من {start} إلى {end}" + (f" بعد استبعاد {excluded:g} يوماً" if excluded else ""), None],
		["المدة بالسنوات", f"{y} سنة و{m} شهر و{d} يوم = {years:.4f} سنة", None],
		["الأجر الشهري الأخير", " + ".join(f"{k} {v:,.2f}" for k, v in parts.items() if v) if wage == computed_wage and parts else "أُدخل يدوياً", wage],
		["عن السنوات الخمس الأولى", f"{first:.4f} سنة × نصف الأجر ({wage / 2:,.2f})", round(wage / 2 * first, 2)],
		["عما زاد على خمس سنوات", f"{rest:.4f} سنة × الأجر ({wage:,.2f})", round(wage * rest, 2)],
		["المكافأة الكاملة (المادة 84)", "", full],
		["سبب انتهاء العلاقة", f"{label} — {basis}", None],
		["النسبة المستحقة", {0: "لا يستحق", 1: "كاملة"}.get(fraction, "ثلث المكافأة" if abs(fraction - 1 / 3) < 1e-9 else "ثلثا المكافأة"), None],
		["مكافأة نهاية الخدمة المستحقة", "", due],
	]

	# --- settlement lines: [item, detail, for the employee, on the employee]
	lines = [
		["مكافأة نهاية الخدمة", f"{label}", due, None],
		["بدل رصيد الإجازات", f"{leave_days:g} يوم × الأجر اليومي {daily:,.2f}", leave_amount or None, None],
		["أجر الأيام الأخيرة", (f"{unpaid_days:g} يوم من {unpaid_start}" if unpaid_days else "لا توجد أيام مستحقة بعد آخر قسيمة")
		 + (f"، بعد خصم {off_days} يوم غياب أو إجازة بدون أجر" if off_days and unpaid_days == computed_unpaid else "")
		 + (f" (آخر قسيمة حتى {last_slip})" if last_slip else ""), unpaid_amount or None, None],
	]
	fin = reports.financial_statement(employee, str(start), str(end))
	provision = 0.0
	for kind_label, account, _op, _dr, _cr, bal in fin["tables"][0]["rows"]:
		if abs(bal) < 0.005:
			continue
		if kind_label == "نهاية الخدمة":
			provision += bal  # an accounting provision, replaced by the award above
			continue
		lines.append([f"{kind_label}: {account}", "رصيد الحساب في الدفاتر", round(-bal, 2) if bal < 0 else None, round(bal, 2) if bal > 0 else None])
	for x in frappe.parse_json(extra) if extra else []:
		amt = flt(x.get("amount"))
		if not amt or not (x.get("label") or "").strip():
			continue
		add = x.get("type") != "deduct"
		lines.append([x["label"].strip()[:80], "بند يدوي", amt if add else None, None if add else amt])
	plus = round(sum(flt(r[2]) for r in lines), 2)
	minus = round(sum(flt(r[3]) for r in lines), 2)
	net = round(plus - minus, 2)

	info = [
		["الاسم", e.employee_name], ["الرقم الوظيفي", e.name], ["رقم الهوية / الإقامة", e.get("custom_id_number") or ""],
		["الجنسية", e.get("custom_nationality") or ""], ["المسمى الوظيفي", e.designation or ""],
		["القسم", (e.department or "").rsplit(" - ", 1)[0]], ["تاريخ المباشرة", str(start)], ["تاريخ نهاية الخدمة", str(end)],
		["نوع العقد", CONTRACTS[contract]], ["سبب الانتهاء", label],
	]
	notes = [
		"الأجر = الأجر الفعلي الأخير (الأساسي والبدلات الثابتة)، والأجر اليومي = الشهري ÷ 30.",
		"السنة = 365 يوماً، وكسور السنة تُحسب بنسبتها.",
	]
	if excluded:
		notes.append(f"استُبعد من مدة الخدمة {excluded:g} يوماً: ما زاد على {LWP_GRACE_DAYS} يوماً من كل إجازة بدون أجر (المادة 116).")
	elif excess:
		notes.append(f"يوجد {excess:g} يوماً من إجازات بدون أجر زادت على {LWP_GRACE_DAYS} يوماً ولم تُستبعد.")
	if provision:
		notes.append(f"رصيد مخصص نهاية الخدمة في الدفاتر ({abs(provision):,.2f}) لم يدخل في المخالصة لأن المكافأة محسوبة أعلاه.")
	tables = [
		reports.table("award", "حساب مكافأة نهاية الخدمة", [reports.col("البند"), reports.col("الحساب"), reports.col("المبلغ", "money")],
					  award_rows, note=" ".join(notes)),
		reports.table("settlement", "المخالصة النهائية", [reports.col("البند"), reports.col("التفاصيل"), reports.col("للموظف", "money"),
					  reports.col("على الموظف", "money")], lines, total=["الإجمالي", None, plus, minus],
					  note=(f"الصافي المستحق للموظف: {net:,.2f} ريال — {api._amount_words_ar(net)}." if net >= 0 else
							f"الصافي على الموظف للشركة: {-net:,.2f} ريال — {api._amount_words_ar(-net)}.")
						   + " الأرصدة من القيود المرحّلة على حساب الموظف حتى تاريخ نهاية الخدمة (العهد، السلف، الرواتب والبدلات المستحقة)."),
	]
	if lwp_rows:
		tables.append(reports.table("lwp", "إجازات بدون أجر زادت على 20 يوماً", [reports.col("من", "date"), reports.col("إلى", "date"),
							reports.col("أيامها", "num"), reports.col("الزائد", "num")], lwp_rows))
	return {
		"kind": "eos", "title": f"مخالصة نهائية ومكافأة نهاية الخدمة — {e.employee_name}",
		"subtitle": f"نهاية الخدمة في {end} · {label}", "employee": employee, "employee_name": e.employee_name,
		"from_date": str(start), "to_date": str(end), "info": info,
		"cards": [["مدة الخدمة (سنة)", round(years, 2), "num"], ["مكافأة نهاية الخدمة", due, "money"], ["بدل الإجازات", leave_amount, "money"],
				  ["صافي المخالصة", -net, "bal"]],
		"tables": tables, "print": reports._header(e.company), "sign": True,
		"calc": {
			"start": str(start), "end": str(end), "excluded": excluded, "duration": [y, m, d], "years": round(years, 4),
			"wage": wage, "parts": parts if wage == computed_wage else {}, "first": round(first, 4), "rest": round(rest, 4),
			"first_amount": round(wage / 2 * first, 2), "rest_amount": round(wage * rest, 2), "full": full, "fraction": fraction,
			"fraction_label": award_rows[7][1], "due": due, "reason_label": label, "basis": basis, "contract_label": CONTRACTS[contract],
			"lines": lines, "plus": plus, "minus": minus, "net": net,
			"net_words": api._amount_words_ar(abs(net)), "notes": notes,
			"id_number": e.get("custom_id_number") or "", "nationality": e.get("custom_nationality") or "",
			"designation": e.designation or "", "department": (e.department or "").rsplit(" - ", 1)[0],
		},
		"inputs": {"end_date": str(end), "reason": reason, "contract": contract, "wage": wage, "computed_wage": computed_wage,
				   "leave_days": leave_days, "computed_leave": computed_leave, "unpaid_days": unpaid_days,
				   "computed_unpaid": computed_unpaid, "exclude_lwp": 1 if excluded or frappe.utils.cint(exclude_lwp) else 0,
				   "lwp_excess": excess, "extra": frappe.parse_json(extra) if extra else [], "net": net},
	}


# ------------------------------------------------------------ saved settlements
DT = "Sahl End of Service"
INPUT_KEYS = ("end_date", "reason", "contract", "wage", "leave_days", "unpaid_days", "exclude_lwp", "extra")
STATUS_AR = {"Draft": "مسودة", "Approved": "معتمدة", "Cancelled": "ملغاة"}


def _meta(doc):
	return {"name": doc.name, "status": doc.status, "status_label": STATUS_AR.get(doc.status, doc.status),
			"approved_by": frappe.db.get_value("User", doc.approved_by, "full_name") if doc.approved_by else None,
			"approved_on": str(doc.approved_on or "")[:16], "created": str(doc.creation)[:10]}


def load(name):
	"""A saved settlement: the frozen calculation once approved, else recalculated from its inputs."""
	doc = frappe.get_doc(DT, name)
	if doc.status != "Draft" and doc.snapshot:
		rep = frappe.parse_json(doc.snapshot)
	else:
		rep = settlement(doc.employee, **_inputs(doc.inputs))
	rep["doc"] = _meta(doc)
	return rep


def _inputs(raw):
	d = frappe.parse_json(raw) if raw else {}
	out = {k: d.get(k) for k in INPUT_KEYS if d.get(k) not in (None, "")}
	if isinstance(out.get("extra"), list):
		out["extra"] = frappe.as_json(out["extra"])
	return out


def _fill(doc, rep, inputs):
	c, e = rep["calc"], frappe.get_cached_doc("Employee", rep["employee"])
	doc.update({
		"employee": rep["employee"], "employee_name": rep["employee_name"], "company": e.company,
		"department": c["department"], "end_date": c["end"], "reason": rep["inputs"]["reason"], "reason_label": c["reason_label"],
		"contract": rep["inputs"]["contract"], "wage": c["wage"], "service_years": c["years"], "award": c["due"],
		"leave_amount": rep["cards"][2][1], "last_days_amount": next((flt(l[2]) for l in c["lines"] if l[0] == "أجر الأيام الأخيرة"), 0),
		"net": c["net"], "inputs": frappe.as_json(inputs),
	})


def save(employee=None, inputs=None, name=None):
	inputs = frappe.parse_json(inputs) if isinstance(inputs, str) else (inputs or {})
	inputs = {k: inputs.get(k) for k in INPUT_KEYS if inputs.get(k) not in (None, "")}
	if name:
		doc = frappe.get_doc(DT, name)
		if doc.status != "Draft":
			frappe.throw("المخالصة معتمدة أو ملغاة ولا يمكن تعديلها")
		employee = doc.employee
	else:
		existing = frappe.db.get_value(DT, {"employee": employee, "status": ["in", ["Draft", "Approved"]]}, ["name", "status"], as_dict=True)
		if existing and existing.status == "Approved":
			frappe.throw(f"توجد مخالصة معتمدة لهذا الموظف ({existing.name}). ألغِ اعتمادها أولاً لإنشاء غيرها.")
		doc = frappe.get_doc(DT, existing.name) if existing else frappe.new_doc(DT)
	rep = settlement(employee, **_inputs(frappe.as_json(inputs)))
	_fill(doc, rep, inputs)
	doc.status = "Draft"
	doc.flags.ignore_permissions = True
	doc.save()
	return doc.name


def approve(name):
	doc = frappe.get_doc(DT, name)
	if doc.status != "Draft":
		frappe.throw("المخالصة ليست مسودة")
	rep = settlement(doc.employee, **_inputs(doc.inputs))
	_fill(doc, rep, frappe.parse_json(doc.inputs) if doc.inputs else {})
	doc.update({"status": "Approved", "snapshot": frappe.as_json(rep), "approved_by": frappe.session.user, "approved_on": frappe.utils.now_datetime()})
	doc.flags.ignore_permissions = True
	doc.save()
	return doc.name


def cancel(name):
	doc = frappe.get_doc(DT, name)
	if doc.status == "Draft":
		frappe.delete_doc(DT, name, ignore_permissions=True)
		return None
	doc.status = "Cancelled"
	doc.flags.ignore_permissions = True
	doc.save()
	return doc.name


def overview(company=None, year=None):
	"""Everything about end of service in one place: who needs a settlement and the saved ones."""
	company = api._company(company)
	year = int(year or getdate(today()).year)
	y0, y1 = f"{year}-01-01", f"{year}-12-31"
	open_emps = set(frappe.get_all(DT, filters={"status": ["in", ["Draft", "Approved"]]}, pluck="employee"))
	leaving = frappe.db.sql(
		"""select name, employee_name, department, designation, status, date_of_joining, relieving_date, resignation_letter_date
		from tabEmployee where company = %(c)s and (
			(status = 'Left' and relieving_date between %(y0)s and %(y1)s)
			or (status != 'Left' and (relieving_date is not null or resignation_letter_date is not null)))
		order by coalesce(relieving_date, resignation_letter_date) desc""", {"c": company, "y0": y0, "y1": y1}, as_dict=True)
	pending = []
	for r in leaving:
		if r.name in open_emps:
			continue
		r.department = (r.department or "").rsplit(" - ", 1)[0]
		r.kind = "left" if r.status == "Left" else "leaving"
		pending.append(r)
	saved = frappe.get_all(
		DT, filters={"company": company, "end_date": ["between", [y0, y1]]},
		fields=["name", "employee", "employee_name", "department", "end_date", "reason_label", "service_years", "award", "net", "status", "approved_on"],
		order_by="end_date desc, modified desc", limit=1000,
	)
	approved = [x for x in saved if x.status == "Approved"]
	return {
		"year": year, "pending": pending, "saved": saved,
		"totals": {"pending": len(pending), "drafts": sum(1 for x in saved if x.status == "Draft"), "approved": len(approved),
				   "award": round(sum(flt(x.award) for x in approved), 2), "net": round(sum(flt(x.net) for x in approved), 2)},
	}
