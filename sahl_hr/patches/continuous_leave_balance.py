"""The annual leave becomes one continuous balance (sahl_hr.leave_accrual)."""


def execute():
	from sahl_hr import leave_accrual

	leave_accrual.make_open_ended()
