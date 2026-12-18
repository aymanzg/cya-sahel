"""What the installer creates and replaces. Kept in one place so preflight,
install and uninstall agree."""

MODULE = "Sahl HR"

UNIFIED_STRUCTURE = "الراتب الموحد"

# Server scripts whose job the engine takes over (days and payable days).
# Only these, by name: every other script stays as it is.
REPLACED_SERVER_SCRIPTS = (
	"Create salary slip from payroll",
	"Update salary slip if any changes happen",
	"emp. end contract",  # renewed every contract by one year; sahl_hr.contracts renews by the contract's length
)

# Earnings: (abbr, condition, formula). The components already exist at CYA,
# with their accounts (staff on admin expenses, workers on production cost).
EARNINGS = (
	("P", 'sahl_category == "staff"', "base / 30 * sahl_payable_days"),
	("CH", 'sahl_category == "staff"', "custom_housing / 30 * sahl_payable_days"),
	("T", 'sahl_category == "staff"', "custom_transportation / 30 * sahl_payable_days"),
	("V", 'sahl_category == "staff"', "variable / 30 * sahl_payable_days"),
	("P2", 'sahl_category == "worker"', "base / 30 * sahl_payable_days"),
	("CH_1", 'sahl_category == "worker"', "custom_housing / 30 * sahl_payable_days"),
	("T_1", 'sahl_category == "worker"', "custom_transportation / 30 * sahl_payable_days"),
	("V_1", 'sahl_category == "worker"', "variable / 30 * sahl_payable_days"),
)

GOSI_COMPONENT = "التأمينات الاجتماعية"
GOSI_ABBR = "GOSI"
GOSI_CONDITION = "sahl_gosi_rate > 0"
GOSI_FORMULA = "sahl_gosi_base * sahl_gosi_rate / 100 * sahl_gosi_days / 30"
# The new GOSI component posts to the same accounts as this existing one.
GOSI_ACCOUNT_SOURCE_ABBR = "T92"

# Starting rates. The Saudi new-system 10.75% row from July 2026 is left out on
# purpose until it is checked against the GOSI invoice; add it from the
# "Sahl GOSI Rate" list when confirmed.
GOSI_RATES = (
	("Saudi - Old", "2000-01-01", 9.75, 11.75, "المسجّلون قبل 3 يوليو 2024"),
	("Saudi - New", "2024-07-03", 9.75, 11.75, "المسجّلون من 3 يوليو 2024"),
	("Saudi - New", "2025-07-01", 10.25, 12.25, "كما هو مطبّق حالياً، يُطابَق مع فاتورة التأمينات"),
	("Non-Saudi", "2000-01-01", 0, 2, "أخطار مهنية تدفعها الشركة فقط"),
)

WORKER_GRADE_HINT = "عامل"  # a grade whose name contains this is a worker
SICK_LEAVE_HINT = "مرض"  # a leave type whose name contains this is sick leave
