"""Work out what the installer will do, without writing anything.

Used by both `bench sahl-preflight` (prints it) and the installer (executes it),
so what preflight shows is exactly what install does.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import frappe
from frappe.utils import add_days, get_first_day, getdate, nowdate

from sahl_hr.engine import gosi
from sahl_hr.setup import constants as C


@dataclass
class Assignment:
	employee: str
	employee_name: str
	source: str  # Salary Structure Assignment copied from
	from_date: str
	# "new": a new assignment from the cutover date, the old one stays.
	# "replace": the latest assignment already starts on or after cutover, so it
	# is cancelled and the unified one takes its date (no slip uses it yet).
	mode: str = "new"


@dataclass
class CompanyPlan:
	company: str
	structure_name: str
	template_structure: str | None
	cutover: str
	assignments: list[Assignment] = field(default_factory=list)
	without_assignment: list[str] = field(default_factory=list)
	draft_slips: int = 0


@dataclass
class Plan:
	companies: list[CompanyPlan] = field(default_factory=list)
	errors: list[str] = field(default_factory=list)
	warnings: list[str] = field(default_factory=list)
	info: list[str] = field(default_factory=list)
	scripts_to_disable: list[str] = field(default_factory=list)
	gosi_groups: dict[str, int] = field(default_factory=dict)
	worker_grades: list[str] = field(default_factory=list)
	sick_leave_types: list[str] = field(default_factory=list)
	employees_without_grade: list[str] = field(default_factory=list)

	@property
	def ok(self) -> bool:
		return not self.errors


def latest_assignments(company: str) -> list[frappe._dict]:
	return frappe.db.sql(
		"""select ssa.name, ssa.employee, e.employee_name, ssa.salary_structure, ssa.from_date
		from `tabSalary Structure Assignment` ssa
		join `tabEmployee` e on e.name = ssa.employee
		where ssa.docstatus = 1 and ssa.company = %(company)s and e.status = 'Active'
		and ssa.from_date = (
			select max(x.from_date) from `tabSalary Structure Assignment` x
			where x.employee = ssa.employee and x.docstatus = 1 and x.company = %(company)s)
		order by ssa.employee""",
		{"company": company},
		as_dict=True,
	)


def cutover_date(company: str) -> str:
	"""First day after the last submitted salary slip period of the company."""
	last_end = frappe.db.sql(
		"select max(end_date) from `tabSalary Slip` where docstatus = 1 and company = %s", company
	)[0][0]
	if last_end:
		return str(add_days(getdate(last_end), 1))
	return str(get_first_day(nowdate()))


def structure_name_for(company: str, first: bool) -> str:
	if first:
		return C.UNIFIED_STRUCTURE
	abbr = frappe.get_cached_value("Company", company, "abbr")
	return f"{C.UNIFIED_STRUCTURE} - {abbr}"


def build_plan() -> Plan:
	plan = Plan()

	settings = frappe.get_cached_doc("Payroll Settings")
	if settings.payroll_based_on != "Attendance":
		plan.warnings.append(
			f"Payroll Settings: payroll is based on '{settings.payroll_based_on}'. The engine's "
			"sick leave and partial pay corrections apply to attendance-based payroll."
		)

	others = [
		path for path in frappe.get_hooks("override_doctype_class").get("Salary Slip", [])
		if not path.startswith("sahl_hr.")
	]
	if others:
		plan.errors.append(f"Another app already overrides Salary Slip: {', '.join(others)}")

	# Components the unified structure uses.
	abbrs = [a for a, _, _ in C.EARNINGS] + [C.GOSI_ACCOUNT_SOURCE_ABBR]
	found = dict(
		frappe.db.sql(
			"select salary_component_abbr, name from `tabSalary Component` where salary_component_abbr in %s",
			[abbrs],
		)
	)
	for abbr in abbrs:
		if abbr not in found:
			plan.errors.append(f"Salary component with abbreviation '{abbr}' not found")

	companies = frappe.db.sql_list(
		"""select distinct ssa.company from `tabSalary Structure Assignment` ssa
		join `tabEmployee` e on e.name = ssa.employee
		where ssa.docstatus = 1 and e.status = 'Active' order by ssa.company"""
	)
	active_by_company = dict(
		frappe.db.sql("select company, count(*) from `tabEmployee` where status = 'Active' group by company")
	)

	for i, company in enumerate(companies):
		rows = latest_assignments(company)
		cutover = cutover_date(company)
		template = rows and max(
			{r.salary_structure for r in rows}, key=lambda s: sum(1 for r in rows if r.salary_structure == s)
		)
		cp = CompanyPlan(company, structure_name_for(company, i == 0), template or None, cutover)
		for r in rows:
			if getdate(r.from_date) >= getdate(cutover):
				cp.assignments.append(
					Assignment(r.employee, r.employee_name, r.name, str(getdate(r.from_date)), "replace")
				)
			else:
				cp.assignments.append(Assignment(r.employee, r.employee_name, r.name, cutover))

		with_ssa = {r.employee for r in rows}
		cp.without_assignment = frappe.get_all(
			"Employee",
			filters={"status": "Active", "company": company, "name": ["not in", list(with_ssa) or [""]]},
			pluck="name",
		)
		cp.draft_slips = frappe.db.count(
			"Salary Slip", {"docstatus": 0, "company": company, "start_date": [">=", cutover]}
		)
		if cp.draft_slips:
			plan.warnings.append(
				f"{company}: {cp.draft_slips} draft salary slips from {cutover}. "
				"Delete and recreate them after install so they use the unified structure."
			)
		if cp.without_assignment:
			plan.warnings.append(
				f"{company}: {len(cp.without_assignment)} active employees have no salary structure "
				f"assignment and are skipped: {', '.join(cp.without_assignment[:10])}"
			)
		plan.companies.append(cp)

	for company, count in active_by_company.items():
		if company not in companies:
			plan.warnings.append(f"{company}: {count} active employees, none with a salary structure assignment")

	plan.scripts_to_disable = frappe.get_all(
		"Server Script", filters={"name": ["in", list(C.REPLACED_SERVER_SCRIPTS)], "disabled": 0}, pluck="name"
	)

	has_id_type = frappe.get_meta("Employee").has_field("custom_id_type")
	has_old_flag = frappe.get_meta("Employee").has_field("custom_is_old_gosi")
	if not has_id_type:
		plan.warnings.append("Employee has no custom_id_type field: every employee will be Non-Saudi for GOSI")
	fields = ["name"] + (["custom_id_type"] if has_id_type else []) + (["custom_is_old_gosi"] if has_old_flag else [])
	for e in frappe.get_all("Employee", filters={"status": "Active"}, fields=fields):
		group = gosi.derive_group(e.get("custom_id_type"), e.get("custom_is_old_gosi"))
		plan.gosi_groups[group] = plan.gosi_groups.get(group, 0) + 1

	plan.worker_grades = [g for g in frappe.get_all("Employee Grade", pluck="name") if C.WORKER_GRADE_HINT in g]
	plan.sick_leave_types = [t for t in frappe.get_all("Leave Type", pluck="name") if C.SICK_LEAVE_HINT in t]
	if not plan.sick_leave_types:
		plan.warnings.append("No sick leave type found by name: sick leave stages will not apply until set")

	plan.employees_without_grade = frappe.get_all(
		"Employee", filters={"status": "Active", "grade": ["is", "not set"]}, pluck="name"
	)
	if plan.employees_without_grade:
		plan.warnings.append(
			f"{len(plan.employees_without_grade)} active employees have no grade and will be paid as staff: "
			f"{', '.join(plan.employees_without_grade[:10])}"
		)

	plan.info.append("Unified structure assignments copy each employee's latest amounts unchanged.")
	return plan


def format_plan(plan: Plan) -> str:
	lines = ["Sahl HR install preflight", "=" * 26, ""]
	for cp in plan.companies:
		lines += [
			f"Company: {cp.company}",
			f"  Structure to create: {cp.structure_name} (settings copied from '{cp.template_structure}')",
			f"  Effective from: {cp.cutover}",
			f"  Employees moved to it: {len(cp.assignments)}",
		]
		replaced = [a for a in cp.assignments if a.mode == "replace"]
		if replaced:
			lines.append(
				f"  Of which replaced on their own later date (assignment already starts after cutover): {len(replaced)}"
			)
		lines.append("")
	lines.append(f"Server scripts to disable: {', '.join(plan.scripts_to_disable) or 'none'}")
	lines.append("GOSI groups (active employees): " + ", ".join(f"{k}: {v}" for k, v in sorted(plan.gosi_groups.items())))
	lines.append(f"Worker grades: {', '.join(plan.worker_grades) or 'none'}")
	lines.append(f"Sick leave types: {', '.join(plan.sick_leave_types) or 'none'}")
	lines.append("")
	for title, items in (("ERRORS (install will stop)", plan.errors), ("Warnings", plan.warnings), ("Notes", plan.info)):
		if items:
			lines.append(title + ":")
			lines += [f"  - {x}" for x in items]
			lines.append("")
	lines.append("Result: " + ("ready to install" if plan.ok else "fix the errors above first"))
	return "\n".join(lines)
