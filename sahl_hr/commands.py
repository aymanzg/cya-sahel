import click
from frappe.commands import get_site, pass_context


@click.command("sahl-preflight")
@pass_context
def sahl_preflight(context):
	"""Show what installing Sahl HR would change on this site. Writes nothing."""
	import frappe

	from sahl_hr.setup.plan import build_plan, format_plan

	site = get_site(context)
	frappe.init(site=site)
	frappe.connect()
	try:
		if "sahl_hr" in frappe.get_installed_apps():
			click.echo(upgrade_report())
		else:
			click.echo("Sahl HR is NOT installed on this site: install-app would run this plan.\n")
			click.echo(format_plan(build_plan()))
	finally:
		frappe.db.rollback()
		frappe.destroy()


def upgrade_report():
	"""What migrating this site to the new code would change. Reads only."""
	import frappe
	from frappe.modules.patch_handler import get_all_patches

	out = ["Sahl HR is installed. Migrating to the new code will:"]
	done = set(frappe.get_all("Patch Log", pluck="patch"))
	pending = [p for p in get_all_patches() if p.startswith("sahl_hr.") and p not in done]
	out.append(f"- run {len(pending)} Sahl patch(es): {', '.join(pending) or 'none'}")
	others = [p for p in get_all_patches() if not p.startswith("sahl_hr.") and p.split(" ")[0] not in done and p not in done]
	out.append(f"- other apps' pending patches that migrate would ALSO run: {len(others)} {', '.join(others[:8])}")
	new = [d for d in ("Sahl End of Service",) if not frappe.db.table_exists(d)]
	out.append(f"- create table(s): {', '.join(new) or 'none (already there)'}")

	types = [t for t in frappe.get_all("Leave Type", filters={"is_ppl": 1, "fraction_of_daily_salary_per_leave": 0}, pluck="name")]
	has_flag = frappe.get_meta("Leave Allocation").has_field("sahl_managed")
	stretch = frappe.db.count("Leave Allocation", {"docstatus": 1, "sahl_managed": 1, "leave_type": ["in", types or [""]],
		"to_date": ["between", ["2027-01-01", "2098-12-31"]]}) if has_flag else 0
	out.append(f"- continuous leave balance: stretch {stretch} Sahl annual allocation(s) to 2099-12-31 (balances unchanged)")
	hr2027 = frappe.db.count("Leave Allocation", {"docstatus": 1, "leave_type": ["in", types or [""]], "to_date": [">=", "2027-01-01"],
		**({"sahl_managed": 0} if has_flag else {})})
	out.append(f"- annual allocations made outside Sahl that reach 2027: {hr2027} (left as they are)")

	s = frappe.db.get_singles_dict("Sahl HR Settings")
	out.append(f"\nSettings: engine={s.get('enable_engine')} leave_accrual={s.get('leave_accrual_enabled')} "
			   f"accrual_start={s.get('accrual_start')} advance_postpone={s.get('postpone_advance_on_leave')}")
	from sahl_hr.setup import constants as C
	active = frappe.get_all("Server Script", filters={"name": ["in", list(C.REPLACED_SERVER_SCRIPTS)], "disabled": 0}, pluck="name")
	out.append(f"Server scripts after_migrate would disable: {', '.join(active) or 'none'}")
	try:
		frappe.set_user("Administrator")
		busy = [j.job_name for j in frappe.get_list("RQ Job", filters={"status": ["in", ["started", "queued"]]}, fields=["job_name"], limit=50)]
		out.append(f"Background jobs queued/running now: {len(busy)} {', '.join(busy[:5])}")
	except Exception as ex:
		out.append(f"Background jobs: could not read ({ex})")
	out.append(f"Versions: " + ", ".join(f"{a} {frappe.get_attr(a + '.__version__')}" for a in ("frappe", "erpnext", "hrms")))
	return "\n".join(out)


commands = [sahl_preflight]
