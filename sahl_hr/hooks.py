app_name = "sahl_hr"
app_title = "Sahl HR"
app_publisher = "WKKSA"
app_description = "Saudi HR and payroll engine on top of HRMS, with a simple interface"
app_email = "apps@wkksa.com"
app_license = "mit"

required_apps = ["erpnext", "hrms"]

add_to_apps_screen = [
	{
		"name": "sahl_hr",
		"logo": "/assets/sahl_hr/images/sahl-logo.svg",
		"title": "سهل HR",
		"route": "/sahl",
		"has_permission": "sahl_hr.api.can_open_app",
	}
]

after_install = "sahl_hr.setup.install.after_install"
before_uninstall = "sahl_hr.setup.install.before_uninstall"

override_doctype_class = {
	"Salary Slip": "sahl_hr.overrides.salary_slip.SahlSalarySlip",
}

doc_events = {
	"Employee": {
		"validate": "sahl_hr.payroll.set_gosi_group_if_missing",
	},
	"Leave Application": {
		"on_submit": ["sahl_hr.advances.on_leave_submit", "sahl_hr.leave_accrual.on_leave_change"],
		"on_cancel": "sahl_hr.leave_accrual.on_leave_change",
	},
}

# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "sahl_hr",
# 		"logo": "/assets/sahl_hr/logo.png",
# 		"title": "Sahl HR",
# 		"route": "/sahl_hr",
# 		"has_permission": "sahl_hr.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/sahl_hr/css/sahl_hr.css"
# app_include_js = "/assets/sahl_hr/js/sahl_hr.js"

# include js, css files in header of web template
# web_include_css = "/assets/sahl_hr/css/sahl_hr.css"
# web_include_js = "/assets/sahl_hr/js/sahl_hr.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "sahl_hr/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "sahl_hr/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "sahl_hr.utils.jinja_methods",
# 	"filters": "sahl_hr.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "sahl_hr.install.before_install"
# after_install = "sahl_hr.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "sahl_hr.uninstall.before_uninstall"
# after_uninstall = "sahl_hr.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "sahl_hr.utils.before_app_install"
# after_app_install = "sahl_hr.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "sahl_hr.utils.before_app_uninstall"
# after_app_uninstall = "sahl_hr.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "sahl_hr.notifications.get_notification_config"

# Awesome Bar
# -----------
# Extra search results: list of dicts with label, description, route, index.
# route: ["List", "ToDo"], "/desk/docs/some/page", or "https://example.com"
# awesomebar_search = ["sahl_hr.search.awesomebar_results"]

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

scheduler_events = {
	"daily": ["sahl_hr.contracts.roll_contract_ends", "sahl_hr.leave_accrual.daily"],
}

after_migrate = ["sahl_hr.setup.install.after_migrate"]

after_request = ["sahl_hr.security.add_headers"]

# scheduler_events = {
# 	"all": [
# 		"sahl_hr.tasks.all"
# 	],
# 	"daily": [
# 		"sahl_hr.tasks.daily"
# 	],
# 	"hourly": [
# 		"sahl_hr.tasks.hourly"
# 	],
# 	"weekly": [
# 		"sahl_hr.tasks.weekly"
# 	],
# 	"monthly": [
# 		"sahl_hr.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "sahl_hr.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "sahl_hr.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "sahl_hr.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["sahl_hr.utils.before_request"]
# after_request = ["sahl_hr.utils.after_request"]

# Job Events
# ----------
# before_job = ["sahl_hr.utils.before_job"]
# after_job = ["sahl_hr.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"sahl_hr.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

