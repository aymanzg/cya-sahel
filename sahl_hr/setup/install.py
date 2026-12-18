"""Install and uninstall. Install executes the preflight plan; every change it
makes is written to Sahl Install Log so uninstall can reverse it. Nothing is
deleted on install."""

from __future__ import annotations

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from sahl_hr.engine import gosi
from sahl_hr.setup import constants as C
from sahl_hr.setup.plan import Assignment, CompanyPlan, build_plan, format_plan

CUSTOM_FIELDS = {
	"Employee": [
		{
			"fieldname": "sahl_gosi_group",
			"label": "GOSI Group",
			"fieldtype": "Select",
			"options": "\n" + "\n".join(gosi.GROUPS),
			"insert_after": "grade",
			"description": "Filled automatically from ID type and old-GOSI flag; change only if wrong",
			"module": C.MODULE,
		},
		{"fieldname": "sahl_contract_years", "label": "Contract Years", "fieldtype": "Int", "default": "1",
		 "insert_after": "contract_end_date", "description": "Contract renews every this many years; sets the contract end date", "module": C.MODULE},
		{"fieldname": "sahl_contract_start", "label": "Contract Start", "fieldtype": "Date", "insert_after": "sahl_contract_years",
		 "description": "Leave empty to use the joining date", "module": C.MODULE},
		{"fieldname": "sahl_qiwa_section", "label": "Qiwa Contract", "fieldtype": "Section Break", "insert_after": "sahl_contract_start",
		 "collapsible": 1, "module": C.MODULE},
		{"fieldname": "sahl_qiwa_contract_id", "label": "Qiwa Contract ID", "fieldtype": "Data", "read_only": 1, "insert_after": "sahl_qiwa_section", "module": C.MODULE},
		{"fieldname": "sahl_qiwa_contract_type", "label": "Qiwa Contract Type", "fieldtype": "Data", "read_only": 1, "insert_after": "sahl_qiwa_contract_id", "module": C.MODULE},
		{"fieldname": "sahl_qiwa_status", "label": "Qiwa Contract Status", "fieldtype": "Data", "read_only": 1, "insert_after": "sahl_qiwa_contract_type", "module": C.MODULE},
		{"fieldname": "sahl_qiwa_column", "fieldtype": "Column Break", "insert_after": "sahl_qiwa_status", "module": C.MODULE},
		{"fieldname": "sahl_qiwa_created", "label": "Qiwa Created", "fieldtype": "Date", "read_only": 1, "insert_after": "sahl_qiwa_column", "module": C.MODULE},
		{"fieldname": "sahl_qiwa_updated", "label": "Qiwa Last Updated", "fieldtype": "Date", "read_only": 1, "insert_after": "sahl_qiwa_created", "module": C.MODULE},
		{"fieldname": "sahl_qiwa_imported", "label": "Qiwa Imported On", "fieldtype": "Datetime", "read_only": 1, "insert_after": "sahl_qiwa_updated", "module": C.MODULE},
	],
	"Employee Advance": [
		{"fieldname": "sahl_installments", "label": "Installments", "fieldtype": "Int", "insert_after": "advance_amount",
		 "description": "Monthly salary deductions created when the advance is approved in Sahl HR", "module": C.MODULE},
		{"fieldname": "sahl_deduct_from", "label": "Deduct From", "fieldtype": "Date", "insert_after": "sahl_installments", "module": C.MODULE},
	],
	"Leave Allocation": [
		{"fieldname": "sahl_managed", "label": "Managed by Sahl HR", "fieldtype": "Check", "read_only": 1, "insert_after": "carry_forward",
		 "description": "Yearly allocation with monthly accrual from Sahl HR", "module": C.MODULE},
		{"fieldname": "sahl_accrued_to", "label": "Accrued To", "fieldtype": "Date", "read_only": 1, "insert_after": "sahl_managed",
		 "module": C.MODULE},
	],
	"Leave Application": [
		{"fieldname": "sahl_leave_pay", "label": "Leave Pay Advanced", "fieldtype": "Currency", "read_only": 1, "insert_after": "total_leave_days",
		 "description": "Leave salary paid before the leave from Sahl HR", "module": C.MODULE},
		{"fieldname": "sahl_leave_pay_entry", "label": "Leave Pay Entry", "fieldtype": "Link", "options": "Journal Entry", "read_only": 1,
		 "insert_after": "sahl_leave_pay", "module": C.MODULE},
	],
	"Salary Slip": [
		{"fieldname": "sahl_section", "label": "Sahl HR", "fieldtype": "Section Break", "insert_after": "payment_days", "collapsible": 1, "module": C.MODULE},
		{"fieldname": "sahl_category", "label": "Category", "fieldtype": "Data", "read_only": 1, "insert_after": "sahl_section", "module": C.MODULE},
		{"fieldname": "sahl_payable_days", "label": "Payable Days", "fieldtype": "Float", "read_only": 1, "insert_after": "sahl_category", "module": C.MODULE},
		{"fieldname": "sahl_gosi_days", "label": "GOSI Days", "fieldtype": "Float", "read_only": 1, "insert_after": "sahl_payable_days", "module": C.MODULE},
		{"fieldname": "sahl_column", "fieldtype": "Column Break", "insert_after": "sahl_gosi_days", "module": C.MODULE},
		{"fieldname": "sahl_gosi_group", "label": "GOSI Group", "fieldtype": "Data", "read_only": 1, "insert_after": "sahl_column", "module": C.MODULE},
		{"fieldname": "sahl_gosi_rate", "label": "GOSI Employee Rate", "fieldtype": "Percent", "read_only": 1, "insert_after": "sahl_gosi_group", "module": C.MODULE},
	],
}


def log(action, doctype, name, fieldname=None, old=None, new=None):
	frappe.get_doc(
		{
			"doctype": "Sahl Install Log",
			"action": action,
			"ref_doctype": doctype,
			"ref_name": name,
			"fieldname": fieldname,
			"old_value": None if old is None else str(old),
			"new_value": None if new is None else str(new),
		}
	).insert(ignore_permissions=True)


# ---------------------------------------------------------------- install


def after_install():
	plan = build_plan()
	print(format_plan(plan))
	if not plan.ok:
		frappe.throw("Sahl HR install stopped:\n" + "\n".join(plan.errors))

	make_custom_fields()
	try:
		seed_settings(plan)
		seed_gosi_rates()
		fill_gosi_groups()
		component = ensure_gosi_component()
		for cp in plan.companies:
			structure = create_structure(cp, component)
			for a in cp.assignments:
				assign(a, structure, cp.company)
		disable_replaced_scripts(plan)
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		raise
	print("Sahl HR installed. Changes are listed in Sahl Install Log.")


def after_migrate():
	"""Updates of an installed app: new fields, and server scripts that a new
	version replaces (logged, so uninstall turns them back on)."""
	if not frappe.db.exists("Sahl Install Log", {"action": "created"}):
		return  # not installed through after_install (e.g. a fresh site mid-install)
	make_custom_fields()
	for name in frappe.get_all(
		"Server Script", filters={"name": ["in", list(C.REPLACED_SERVER_SCRIPTS)], "disabled": 0}, pluck="name"
	):
		doc = frappe.get_doc("Server Script", name)
		doc.disabled = 1
		doc.save(ignore_permissions=True)
		log("disabled", "Server Script", name, "disabled", 0, 1)
	_default_new_settings()
	frappe.db.commit()


# Settings added after the first release: their defaults on an installed site.
NEW_SETTING_DEFAULTS = {
	"postpone_advance_on_leave": 1,
	"leave_accrual_enabled": 1, "accrual_start": "2027-01-01",
	"annual_days_short": 21, "annual_days_long": 30, "long_service_years": 5,
}


def _default_new_settings():
	doctype = "Sahl HR Settings"
	have = set(frappe.db.sql_list("select field from tabSingles where doctype=%s", doctype))
	for field, value in NEW_SETTING_DEFAULTS.items():
		if field not in have:
			frappe.db.set_single_value(doctype, field, value)


def make_custom_fields():
	before = set(frappe.get_all("Custom Field", filters={"fieldname": ["like", "sahl_%"]}, pluck="name"))
	create_custom_fields(CUSTOM_FIELDS, update=True)
	for name in frappe.get_all("Custom Field", filters={"fieldname": ["like", "sahl_%"]}, pluck="name"):
		if name not in before:
			log("created", "Custom Field", name)
	frappe.db.commit()  # DDL commits anyway; keep the log rows with it


def seed_settings(plan):
	s = frappe.get_single("Sahl HR Settings")
	s.enable_engine = 1
	s.postpone_advance_on_leave = 1
	s.leave_accrual_enabled = 1
	s.accrual_start = "2027-01-01"
	s.annual_days_short, s.annual_days_long, s.long_service_years = 21, 30, 5
	s.default_category = "staff"
	s.set("grade_categories", [{"grade": g, "category": "worker"} for g in plan.worker_grades])
	s.set("sick_leave_types", [{"leave_type": t} for t in plan.sick_leave_types])
	s.save(ignore_permissions=True)


def seed_gosi_rates():
	if frappe.db.count("Sahl GOSI Rate"):
		return
	for group, from_date, employee_rate, employer_rate, note in C.GOSI_RATES:
		frappe.get_doc(
			{
				"doctype": "Sahl GOSI Rate",
				"gosi_group": group,
				"from_date": from_date,
				"employee_rate": employee_rate,
				"employer_rate": employer_rate,
				"note": note,
			}
		).insert(ignore_permissions=True)


def fill_gosi_groups():
	meta = frappe.get_meta("Employee")
	fields = ["name"] + [f for f in ("custom_id_type", "custom_is_old_gosi") if meta.has_field(f)]
	for e in frappe.get_all("Employee", filters={"sahl_gosi_group": ["is", "not set"]}, fields=fields):
		group = gosi.derive_group(e.get("custom_id_type"), e.get("custom_is_old_gosi"))
		frappe.db.set_value("Employee", e.name, "sahl_gosi_group", group, update_modified=False)


def ensure_gosi_component() -> str:
	if frappe.db.exists("Salary Component", C.GOSI_COMPONENT):
		return C.GOSI_COMPONENT
	source = frappe.db.get_value("Salary Component", {"salary_component_abbr": C.GOSI_ACCOUNT_SOURCE_ABBR})
	accounts = frappe.get_all(
		"Salary Component Account", filters={"parent": source}, fields=["company", "account"]
	)
	doc = frappe.get_doc(
		{
			"doctype": "Salary Component",
			"salary_component": C.GOSI_COMPONENT,
			"salary_component_abbr": C.GOSI_ABBR,
			"type": "Deduction",
			"depends_on_payment_days": 0,
			"description": "GOSI employee share, calculated by Sahl HR",
			"accounts": accounts,
		}
	).insert(ignore_permissions=True)
	log("created", "Salary Component", doc.name)
	return doc.name


def component_by_abbr(abbr: str) -> str:
	return frappe.db.get_value("Salary Component", {"salary_component_abbr": abbr})


def create_structure(cp: CompanyPlan, gosi_component: str) -> str:
	if frappe.db.exists("Salary Structure", {"name": cp.structure_name, "docstatus": 1}):
		return cp.structure_name

	template = frappe.get_doc("Salary Structure", cp.template_structure) if cp.template_structure else None
	doc = frappe.new_doc("Salary Structure")
	doc.company = cp.company
	doc.is_active = "Yes"
	doc.payroll_frequency = (template and template.payroll_frequency) or "Monthly"
	doc.currency = (template and template.currency) or frappe.get_cached_value("Company", cp.company, "default_currency")
	if template:
		for f in ("mode_of_payment", "payment_account", "leave_encashment_amount_per_day", "max_benefits"):
			if template.get(f):
				doc.set(f, template.get(f))
	for abbr, condition, formula in C.EARNINGS:
		doc.append(
			"earnings",
			{
				"salary_component": component_by_abbr(abbr),
				"abbr": abbr,
				"amount_based_on_formula": 1,
				"condition": condition,
				"formula": formula,
				"depends_on_payment_days": 0,
			},
		)
	doc.append(
		"deductions",
		{
			"salary_component": gosi_component,
			"abbr": C.GOSI_ABBR,
			"amount_based_on_formula": 1,
			"condition": C.GOSI_CONDITION,
			"formula": C.GOSI_FORMULA,
			"depends_on_payment_days": 0,
		},
	)
	doc.insert(ignore_permissions=True, set_name=cp.structure_name)
	doc.submit()
	log("created", "Salary Structure", doc.name)
	return doc.name


COPIED_SSA_FIELDS = (
	"currency", "base", "variable", "custom_housing", "custom_transportation",
	"payroll_payable_account", "income_tax_slab", "leave_encashment_amount_per_day",
)


def assign(a: Assignment, structure: str, company: str):
	src = frappe.get_doc("Salary Structure Assignment", a.source)
	if a.mode == "replace":
		src.flags.ignore_permissions = True
		src.cancel()
		log("cancelled", "Salary Structure Assignment", src.name)

	new = frappe.new_doc("Salary Structure Assignment")
	new.employee = a.employee
	new.salary_structure = structure
	new.company = company
	new.from_date = a.from_date
	for f in COPIED_SSA_FIELDS:
		if new.meta.has_field(f) and src.get(f) is not None:
			new.set(f, src.get(f))
	for row in src.get("payroll_cost_centers") or []:
		new.append("payroll_cost_centers", {"cost_center": row.cost_center, "percentage": row.percentage})
	new.insert(ignore_permissions=True)
	new.submit()
	log("created", "Salary Structure Assignment", new.name, "copied_from", src.name)


def disable_replaced_scripts(plan):
	for name in plan.scripts_to_disable:
		doc = frappe.get_doc("Server Script", name)
		doc.disabled = 1
		doc.save(ignore_permissions=True)
		log("disabled", "Server Script", name, "disabled", 0, 1)


# -------------------------------------------------------------- uninstall


def before_uninstall():
	"""Reverse the install log, newest first."""
	if not frappe.db.table_exists("Sahl Install Log"):
		return
	kept = []
	for entry in frappe.get_all(
		"Sahl Install Log", filters={"reversed": 0}, fields=["*"], order_by="creation desc"
	):
		done = reverse(entry, kept)
		if done:
			frappe.db.set_value("Sahl Install Log", entry.name, "reversed", 1)
	frappe.db.commit()
	if kept:
		print("Kept because submitted salary slips use them:\n  " + "\n  ".join(kept))


def reverse(entry, kept) -> bool:
	dt, name = entry.ref_doctype, entry.ref_name
	if not frappe.db.exists(dt, name):
		return True

	if dt == "Server Script" and entry.action == "disabled":
		doc = frappe.get_doc(dt, name)
		doc.disabled = int(entry.old_value or 0)
		doc.save(ignore_permissions=True)

	elif dt == "Salary Structure Assignment" and entry.action == "created":
		doc = frappe.get_doc(dt, name)
		used = frappe.db.exists(
			"Salary Slip",
			{
				"employee": doc.employee,
				"salary_structure": doc.salary_structure,
				"docstatus": 1,
				"start_date": [">=", doc.from_date],
			},
		)
		if used:
			kept.append(f"{name} ({doc.employee})")
			return False
		if doc.docstatus == 1:
			doc.flags.ignore_permissions = True
			doc.cancel()

	elif dt == "Salary Structure Assignment" and entry.action == "cancelled":
		old = frappe.get_doc(dt, name)
		again = frappe.copy_doc(old)
		again.amended_from = old.name
		again.insert(ignore_permissions=True)
		again.submit()

	elif dt == "Salary Structure" and entry.action == "created":
		frappe.db.set_value(dt, name, "is_active", "No")

	elif dt == "Custom Field" and entry.action == "created":
		frappe.delete_doc(dt, name, ignore_permissions=True, force=True)

	# Salary Component: kept, salary slips may reference it.
	return True
