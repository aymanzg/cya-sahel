import os

import frappe

from sahl_hr.api import HR_ROLES

no_cache = 1

PUBLIC = os.path.join(os.path.dirname(os.path.dirname(__file__)), "public", "sahl")


def _version(name):
	try:
		return str(int(os.path.getmtime(os.path.join(PUBLIC, name))))
	except OSError:
		return "0"


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/sahl"
		raise frappe.Redirect
	if not set(HR_ROLES) & set(frappe.get_roles()):
		frappe.throw("هذه الصفحة لفريق الموارد البشرية فقط", frappe.PermissionError)
	context.no_cache = 1
	context.csrf_token = frappe.sessions.get_csrf_token()
	context.css_v = _version("app.css")
	context.js_v = _version("app.js")
	frappe.db.commit()  # keep the csrf token
	return context
