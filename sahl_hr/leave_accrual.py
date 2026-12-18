"""Annual leave accrual by the month (Saudi Labour Law, Article 109).

The employee earns 21 days a year (1.75 a month), and 30 days a year
(2.5 a month) once five years of service are complete or when the employee's
leave policy grants 30 days.

Sahl keeps one continuous balance per employee for the annual leave type:
a single Leave Allocation (flag sahl_managed) that runs to OPEN_END, so a
leave never splits at the turn of a year and no year has to be opened again.
It starts with the accrual (1 January 2027), or the day after an earlier
allocation that runs past that ends, with the unused balance of the previous
allocation carried. It is created by opening the year, or by the first
month's accrual. There is no cap on the balance. At each month end the month's days are added with a leave ledger
entry, as HRMS does for earned leave, and sahl_accrued_to records the month.

The carried balance is booked as the allocation's carry-forward ledger entry
but the allocation is not flagged carry_forward: HRMS would then refuse every
leave in December once next year is opened. Instead the carried balance is
re-synced when a leave of the previous period is approved or cancelled.
"""

import frappe
from frappe.utils import add_days, cint, date_diff, flt, get_first_day, get_last_day, getdate, today

from sahl_hr import payroll

FLAG = "sahl_managed"
OPEN_END = "2099-12-31"  # the continuous annual balance has no year end
MARK = "sahl_accrued_to"
FIELDS = ["name", "employee", "leave_type", "from_date", "to_date", "new_leaves_allocated", "total_leaves_allocated",
		  "unused_leaves", FLAG, MARK]


# ---------------------------------------------------------------- rules

def rules():
	s = payroll.settings()
	return frappe._dict(
		enabled=cint(s.get("leave_accrual_enabled")),
		start=getdate(s.get("accrual_start") or "2027-01-01"),
		short=flt(s.get("annual_days_short")) or 21,
		long=flt(s.get("annual_days_long")) or 30,
		years=flt(s.get("long_service_years")) or 5,
	)


def annual_types():
	sick = set(payroll.sick_leave_types())
	return [
		lt.name for lt in frappe.get_all("Leave Type", fields=["name", "is_ppl", "fraction_of_daily_salary_per_leave"])
		if lt.is_ppl and flt(lt.fraction_of_daily_salary_per_leave) == 0 and lt.name not in sick
	]


_type_days = {}


def type_days(leave_type):
	"""Days a year the leave policies grant for this type (21 or 30)."""
	if leave_type not in _type_days:
		_type_days[leave_type] = flt(frappe.db.sql(
			"select max(annual_allocation) from `tabLeave Policy Detail` where leave_type=%s", leave_type)[0][0])
	return _type_days[leave_type]


def service_years(joining, on):
	return date_diff(on, joining) / 365.25 if joining else 0


def employee_type(employee, joining, r, types):
	"""The annual leave type of the employee's latest allocation, else by service."""
	last = frappe.get_all(
		"Leave Allocation", filters={"employee": employee, "docstatus": 1, "leave_type": ["in", types]},
		pluck="leave_type", order_by="to_date desc", limit=1,
	)
	if last:
		return last[0]
	want = r.long if service_years(joining, today()) >= r.years else r.short
	return next((t for t in types if type_days(t) == want), types[0] if types else None)


def days_per_year(leave_type, joining, on, r):
	if service_years(joining, on) >= r.years or type_days(leave_type) >= r.long:
		return r.long
	return r.short


def month_share(joining, relieving, month_end):
	"""Fraction of the month the employee was in service."""
	start, end = get_first_day(month_end), getdate(month_end)
	a = max(start, getdate(joining)) if joining else start
	b = min(end, getdate(relieving)) if relieving else end
	return 0 if b < a else (date_diff(b, a) + 1) / (date_diff(end, start) + 1)


# ---------------------------------------------------------------- allocations

def allocation_on(employee, leave_type, day):
	rows = frappe.get_all(
		"Leave Allocation",
		filters={"employee": employee, "leave_type": leave_type, "docstatus": 1,
				 "from_date": ["<=", day], "to_date": [">=", day]},
		fields=FIELDS, order_by="from_date desc", limit=1,
	)
	return rows[0] if rows else None


def _previous(employee, leave_type, before):
	rows = frappe.get_all(
		"Leave Allocation",
		filters={"employee": employee, "leave_type": leave_type, "docstatus": 1, "to_date": ["<", before]},
		fields=["name", "from_date", "to_date"], order_by="to_date desc", limit=1,
	)
	return rows[0] if rows else None


def _start_in_year(employee, leave_type, year):
	"""First day of the year not covered by an earlier allocation."""
	jan = getdate(f"{year}-01-01")
	prev = _previous(employee, leave_type, f"{year}-12-31")
	return max(jan, add_days(prev.to_date, 1)) if prev else jan


def carry_for(employee, leave_type, from_date):
	"""Unused balance of the allocation before from_date (annual types only)."""
	from hrms.hr.doctype.leave_allocation.leave_allocation import get_unused_leaves

	prev = _previous(employee, leave_type, from_date)
	if not prev:
		return 0
	if getdate(prev.to_date) < getdate(add_days(from_date, -1)) and expired(prev.name):
		return 0  # ended before this one starts and HRMS already expired it: the employee's balance is 0
	return max(flt(get_unused_leaves(employee, leave_type, prev.from_date, prev.to_date), 2), 0)


def expired(allocation_name):
	return bool(frappe.db.exists("Leave Ledger Entry", {"transaction_type": "Leave Allocation", "transaction_name": allocation_name,
														"is_expired": 1, "docstatus": 1}))


def _create(employee, leave_type, from_date, to_date, new_leaves, carry=0, accrued_to=None, note=None):
	"""Submitted allocation of new_leaves plus a carried balance booked as a
	carry-forward ledger entry (see the module note)."""
	from hrms.hr.doctype.leave_ledger_entry.leave_ledger_entry import create_leave_ledger_entry

	new_leaves, carry = flt(new_leaves, 2), flt(carry, 2)
	if new_leaves + carry <= 0:
		return None
	a = frappe.get_doc({
		"doctype": "Leave Allocation", "employee": employee, "leave_type": leave_type,
		"from_date": from_date, "to_date": to_date, "carry_forward": 0,
		"new_leaves_allocated": new_leaves + carry,
		"description": note or "سهل: رصيد السنة",
		FLAG: 1, MARK: accrued_to,
	})
	a.flags.ignore_permissions = True
	a.insert()
	a.submit()
	if carry:
		frappe.db.sql(
			"""update `tabLeave Ledger Entry` set leaves=%s where transaction_type='Leave Allocation'
			and transaction_name=%s and is_carry_forward=0""", (new_leaves, a.name))
		a.unused_leaves, a.new_leaves_allocated = carry, new_leaves
		frappe.db.set_value("Leave Allocation", a.name, {"unused_leaves": carry, "new_leaves_allocated": new_leaves},
							update_modified=False)
		create_leave_ledger_entry(a, dict(leaves=carry, from_date=a.from_date, to_date=a.to_date, is_carry_forward=1))
		prev = _previous(employee, leave_type, from_date)
		if prev:
			frappe.db.set_value("Leave Allocation", prev.name, "carry_forwarded_leaves_count", carry, update_modified=False)
	return a


def _add_leaves(allocation, leaves, month_end):
	from hrms.hr.utils import create_additional_leave_ledger_entry

	leaves = flt(leaves, 2)
	if leaves:
		a = frappe.get_doc("Leave Allocation", allocation.name)
		frappe.db.set_value("Leave Allocation", a.name, {
			"new_leaves_allocated": flt(a.new_leaves_allocated + leaves, 2),
			"total_leaves_allocated": flt(a.total_leaves_allocated + leaves, 2),
		}, update_modified=False)
		create_additional_leave_ledger_entry(a, leaves, month_end)
	frappe.db.set_value("Leave Allocation", allocation.name, MARK, month_end, update_modified=False)


def sync_carry(allocation_name):
	"""Bring the carried balance in line with the previous period."""
	from hrms.hr.doctype.leave_ledger_entry.leave_ledger_entry import create_leave_ledger_entry

	a = frappe.get_doc("Leave Allocation", allocation_name)
	if not a.get(FLAG) or a.leave_type not in annual_types():
		return 0
	want = carry_for(a.employee, a.leave_type, a.from_date)
	diff = flt(want - flt(a.unused_leaves), 2)
	if not diff:
		return 0
	entry = frappe.db.get_value(
		"Leave Ledger Entry",
		{"transaction_type": "Leave Allocation", "transaction_name": a.name, "is_carry_forward": 1, "docstatus": 1}, "name")
	if entry:
		frappe.db.set_value("Leave Ledger Entry", entry, "leaves", want, update_modified=False)
	else:
		create_leave_ledger_entry(a, dict(leaves=want, from_date=a.from_date, to_date=a.to_date, is_carry_forward=1))
	frappe.db.set_value("Leave Allocation", a.name, {
		"unused_leaves": want, "total_leaves_allocated": flt(a.total_leaves_allocated + diff, 2)}, update_modified=False)
	prev = _previous(a.employee, a.leave_type, a.from_date)
	if prev:
		frappe.db.set_value("Leave Allocation", prev.name, "carry_forwarded_leaves_count", want, update_modified=False)
	a.add_comment("Info", f"سهل: تعديل الرصيد المُرحَّل من {flt(a.unused_leaves):g} إلى {want:g} بعد تغيّر إجازات الفترة السابقة")
	return diff


# ---------------------------------------------------------------- open a year

def _employees(company=None):
	filters = {"status": "Active"}
	if company:
		filters["company"] = company
	return frappe.get_all("Employee", filters=filters,
						  fields=["name", "employee_name", "company", "date_of_joining", "relieving_date"], order_by="name")


def _fixed_types(employee, year, annual):
	"""Other leave types (marriage, bereavement, sick...) the employee holds
	in the previous year, with the same entitlement."""
	return frappe.get_all(
		"Leave Allocation",
		filters={"employee": employee, "docstatus": 1, "leave_type": ["not in", annual],
				 "from_date": ["<=", f"{year - 1}-12-31"], "to_date": [">=", f"{year - 1}-01-01"]},
		fields=["leave_type", "max(new_leaves_allocated) as days"], group_by="leave_type",
	)


def year_plan(year, company=None):
	r = rules()
	types = annual_types()
	jan = getdate(f"{year}-01-01")
	rows = []
	for e in _employees(company):
		lt = employee_type(e.name, e.date_of_joining, r, types)
		if not lt:
			continue
		cur = allocation_on(e.name, lt, jan)
		start = _start_in_year(e.name, lt, year)
		has_history = bool(_previous(e.name, lt, add_days(f"{year}-12-31", 1)))
		row = frappe._dict(
			employee=e.name, employee_name=e.employee_name, leave_type=lt,
			monthly=flt(days_per_year(lt, e.date_of_joining, add_days(jan, 30), r) / 12, 2),
			years=round(service_years(e.date_of_joining, jan), 1),
			opened=bool(cur and cur.get(FLAG)),
			covered_to=str(cur.to_date) if cur and not cur.get(FLAG) else None,
			starts=str(start), history=has_history,
			carry=(flt(cur.unused_leaves) if cur and cur.get(FLAG) else carry_for(e.name, lt, start)) if has_history else 0,
			reaches_long=type_days(lt) < r.long and service_years(e.date_of_joining, f"{year}-12-31") >= r.years,
		)
		rows.append(row)
	long_rate = flt(r.long / 12, 2)
	return frappe._dict(
		year=year, rules=r, employees=len(rows),
		opened=sum(1 for x in rows if x.opened),
		carry_total=flt(sum(x.carry for x in rows), 2), with_carry=sum(1 for x in rows if x.carry > 0),
		short=sum(1 for x in rows if x.monthly < long_rate), long=sum(1 for x in rows if x.monthly >= long_rate),
		covered=[x for x in rows if x.covered_to],
		no_history=[x for x in rows if not x.history],
		reaches_long=[x for x in rows if x.reaches_long],
		top_carry=sorted((x for x in rows if x.carry > 0), key=lambda x: -x.carry)[:10],
	)


def open_year(year, company=None):
	"""Create the year's allocations: the annual type with the carried balance
	(employees with nothing to carry get theirs from the first accrual), and
	the fixed types (marriage, bereavement...) with last year's entitlement."""
	types = annual_types()
	r = rules()
	made = frappe._dict(annual=0, fixed=0, nothing_to_carry=0, covered=0, errors=[])
	end = f"{year}-12-31"
	for e in _employees(company):
		lt = employee_type(e.name, e.date_of_joining, r, types)
		if not lt:
			continue
		frappe.db.savepoint("sahl_open_year")
		try:
			start = _start_in_year(e.name, lt, year)
			if start > getdate(end) or allocation_on(e.name, lt, start):
				made.covered += 1
			else:
				carry = carry_for(e.name, lt, start)
				if _create(e.name, lt, start, OPEN_END, 0, carry, accrued_to=max(add_days(start, -1), add_days(r.start, -1)),
						   note=f"سهل: الرصيد المستمر — مُرحَّل {carry:g} يوم، ويُضاف الاستحقاق الشهري"):
					made.annual += 1
				else:
					made.nothing_to_carry += 1
			for f in _fixed_types(e.name, year, types):
				# a whole year only: one that runs into the year is renewed next year
				if flt(f.days) > 0 and _start_in_year(e.name, f.leave_type, year) == getdate(f"{year}-01-01") \
						and not allocation_on(e.name, f.leave_type, f"{year}-01-01"):
					_create(e.name, f.leave_type, f"{year}-01-01", end, f.days, note=f"سهل: رصيد {year}")
					made.fixed += 1
		except Exception as ex:
			frappe.db.rollback(save_point="sahl_open_year")
			made.errors.append({"employee": e.name, "employee_name": e.employee_name,
								"error": frappe.utils.strip_html(str(ex))[:200]})
	return made


# ---------------------------------------------------------------- monthly accrual

def _month_ends(after, upto):
	"""Month ends m with after < m <= upto."""
	out, m = [], get_last_day(add_days(after, 1))
	while m <= getdate(upto):
		out.append(m)
		m = get_last_day(add_days(m, 1))
	return out


def accrue_employee(e, on, r, types):
	"""Add every ended month not added yet. Returns [(month_end, days)]."""
	lt = employee_type(e.name, e.date_of_joining, r, types)
	if not lt or not e.date_of_joining:
		return []
	floor = max(add_days(r.start, -1), add_days(get_first_day(e.date_of_joining), -1))
	done = []
	for m in _month_ends(floor, on):
		a = allocation_on(e.name, lt, m)
		if a and not a.get(FLAG):
			continue  # granted up front by an earlier allocation
		start = getdate(a.from_date) if a else _start_in_year(e.name, lt, m.year)
		if start > m or (a and a.get(MARK) and getdate(a.get(MARK)) >= m):
			continue
		# a month the previous allocation partly covered counts from the new start
		since = max(getdate(e.date_of_joining), start)
		days = flt(days_per_year(lt, e.date_of_joining, m, r) / 12 * month_share(since, e.relieving_date, m), 2)
		if a:
			_add_leaves(a, days, m)
		else:
			if not days:
				continue
			_create(e.name, lt, start, OPEN_END, days, carry_for(e.name, lt, start), accrued_to=m,
					note="سهل: الرصيد المستمر مع الاستحقاق الشهري")
		done.append((str(m), days))
	return done


def accrue(on=None, company=None):
	r = rules()
	if not r.enabled:
		return {}
	on = getdate(on or today())
	types = annual_types()
	out = {}
	for e in _employees(company):
		frappe.db.savepoint("sahl_accrue")
		try:
			d = accrue_employee(e, on, r, types)
			if d:
				out[e.name] = d
		except Exception:
			frappe.db.rollback(save_point="sahl_accrue")
			frappe.log_error(title=f"Sahl leave accrual {e.name}")
	return out


def daily():
	"""Scheduler: monthly accrual and carried-balance sync."""
	if not rules().enabled:
		return
	accrue()
	for name in frappe.get_all(
		"Leave Allocation", filters={"docstatus": 1, FLAG: 1, "unused_leaves": [">", 0],
									 "to_date": [">=", today()]}, pluck="name"):
		sync_carry(name)
	frappe.db.commit()


def on_leave_change(doc, method=None):
	"""A leave in a period already carried forward changes the carried balance."""
	if doc.leave_type not in annual_types():
		return
	for name in frappe.get_all(
		"Leave Allocation",
		filters={"employee": doc.employee, "leave_type": doc.leave_type, "docstatus": 1, FLAG: 1,
				 "from_date": [">", doc.from_date]}, pluck="name"):
		sync_carry(name)


# ---------------------------------------------------------------- background job

def run_open_year(year, company, user):
	key = f"sahl_open_year:{company}:{year}"
	frappe.set_user(user)
	try:
		res = open_year(int(year), company)
		res.accrued = len(accrue(company=company))
		frappe.db.commit()
		state = {"state": "done", "finished": str(frappe.utils.now_datetime()), **res}
	except Exception as ex:
		frappe.db.rollback()
		frappe.log_error(title="Sahl open leave year")
		state = {"state": "failed", "error": str(ex)[:300]}
	frappe.cache.set_value(key, frappe.as_json(state), expires_in_sec=86400)


# ---------------------------------------------------------------- continuous balance

def make_open_ended():
	"""Stretch the yearly annual allocations Sahl made to OPEN_END: the
	allocation and its ledger entries (allocation, carried, monthly)."""
	types = annual_types()
	if not types or not frappe.get_meta("Leave Allocation").has_field(FLAG):
		return 0
	names = frappe.get_all("Leave Allocation", pluck="name", filters={
		"docstatus": 1, FLAG: 1, "leave_type": ["in", types], "to_date": ["between", ["2027-01-01", "2098-12-31"]]})
	for chunk in (names[i:i + 500] for i in range(0, len(names), 500)):
		frappe.db.sql("update `tabLeave Allocation` set to_date=%s where name in %s", (OPEN_END, chunk))
		frappe.db.sql("""update `tabLeave Ledger Entry` set to_date=%s where transaction_type='Leave Allocation'
			and transaction_name in %s and docstatus=1""", (OPEN_END, chunk))
	return len(names)
