from hrms.payroll.doctype.salary_slip.salary_slip import SalarySlip

from sahl_hr import payroll


class SahlSalarySlip(SalarySlip):
	"""HRMS Salary Slip with the Sahl engine. With the engine switched off in
	Sahl HR Settings every method falls back to plain HRMS."""

	def get_working_days_details(self, lwp=None, for_preview=0):
		super().get_working_days_details(lwp=lwp, for_preview=for_preview)
		if not for_preview and payroll.engine_enabled():
			payroll.apply_days(self)

	def calculate_lwp_ppl_and_absent_days_based_on_attendance(
		self, holidays, daily_wages_fraction_for_half_day, consider_marked_attendance_on_holidays
	):
		if not payroll.engine_enabled():
			return super().calculate_lwp_ppl_and_absent_days_based_on_attendance(
				holidays, daily_wages_fraction_for_half_day, consider_marked_attendance_on_holidays
			)
		return payroll.lwp_and_absent_from_attendance(
			self, holidays, daily_wages_fraction_for_half_day, consider_marked_attendance_on_holidays
		)

	def get_data_for_eval(self):
		data, default_data = super().get_data_for_eval()
		if payroll.engine_enabled():
			payroll.add_formula_values(self, data, default_data)
		return data, default_data
