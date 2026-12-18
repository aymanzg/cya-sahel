"""Engine rules with hand-worked examples. No database needed:

    python -m unittest sahl_hr.tests.test_engine
"""

import unittest
from datetime import date, timedelta

from sahl_hr.engine import days, gosi, sick


def nov(d):
	return date(2026, 11, d)


class TestSalaryDays(unittest.TestCase):
	"""Same results as the CYA server scripts these rules replace."""

	def full(self, month_days, lwp=0, absent=0, late=0, start=date(2026, 10, 1)):
		end = start + timedelta(days=month_days - 1)
		return days.salary_days(days.Period(start, end), month_days, lwp, absent, late)

	def test_31_day_month_without_missed_days_pays_30(self):
		self.assertEqual(self.full(31).payable_days, 30)

	def test_february_without_missed_days_pays_30(self):
		self.assertEqual(self.full(28, start=date(2027, 2, 1)).payable_days, 30)

	def test_30_day_month_absence_is_deducted_from_30(self):
		self.assertEqual(self.full(30, absent=2).payable_days, 28)

	def test_31_day_month_absence_is_deducted_from_30(self):
		r = self.full(31, absent=3)
		self.assertEqual(r.payable_days, 27)
		self.assertEqual(r.payment_days, 28)

	def test_31_day_month_unpaid_leave_only_counts_calendar_days(self):
		self.assertEqual(self.full(31, lwp=5).payable_days, 26)

	def test_31_day_month_under_15_days_counts_calendar_days(self):
		self.assertEqual(self.full(31, absent=20).payable_days, 11)

	def test_late_arrivals_count_as_quarter_days(self):
		self.assertEqual(self.full(30, late=0.75).payable_days, 29.25)

	def test_nothing_worked_pays_nothing(self):
		self.assertEqual(self.full(30, absent=30).payable_days, 0)

	def test_joiner_mid_month_with_one_absence(self):
		# an employee who joined on 22/11 and was absent on 26/11
		p = days.Period(nov(1), nov(30), joining=nov(22))
		r = days.salary_days(p, 30, 0, 1, 0)
		self.assertEqual(r.working_days, 9)
		self.assertEqual(r.payable_days, 8)

	def test_leaver_paid_for_days_in_service(self):
		p = days.Period(date(2026, 8, 1), date(2026, 8, 31), leaving=date(2026, 8, 14))
		self.assertEqual(days.salary_days(p, 31, 0, 0, 0).payable_days, 14)


class TestGosiDays(unittest.TestCase):
	def test_full_month_is_30_whatever_the_absence(self):
		self.assertEqual(days.gosi_days(days.Period(date(2026, 10, 1), date(2026, 10, 31))), 30)

	def test_joiner_counts_from_joining_date(self):
		self.assertEqual(days.gosi_days(days.Period(nov(1), nov(30), joining=nov(22))), 9)

	def test_leaver_counts_to_last_working_day(self):
		p = days.Period(date(2026, 8, 1), date(2026, 8, 31), leaving=date(2026, 8, 14))
		self.assertEqual(days.gosi_days(p), 14)

	def test_joiner_on_second_day_of_31_day_month_is_capped_at_30(self):
		p = days.Period(date(2026, 12, 1), date(2026, 12, 31), joining=date(2026, 12, 2))
		self.assertEqual(days.gosi_days(p), 30)


class TestGosiAmounts(unittest.TestCase):
	RATES = [
		gosi.GosiRate(gosi.SAUDI_OLD, date(2000, 1, 1), 9.75, 11.75),
		gosi.GosiRate(gosi.SAUDI_NEW, date(2024, 7, 3), 9.75, 11.75),
		gosi.GosiRate(gosi.SAUDI_NEW, date(2025, 7, 1), 10.25, 12.25),
		gosi.GosiRate(gosi.SAUDI_NEW, date(2026, 7, 1), 10.75, 12.75),
		gosi.GosiRate(gosi.NON_SAUDI, date(2000, 1, 1), 0, 2),
	]

	def test_joiner_with_absence_pays_234(self):
		base = gosi.contribution_base(7000, 1000)
		self.assertEqual(gosi.employee_contribution(base, 9.75, 9), 234.0)

	def test_leaver_with_absence_before_leaving_pays_182(self):
		self.assertEqual(gosi.employee_contribution(4000, 9.75, 14), 182.0)

	def test_base_is_capped(self):
		self.assertEqual(gosi.contribution_base(40000, 10000), 45000)

	def test_new_system_rate_moves_on_its_effective_date(self):
		june = gosi.rate_on(self.RATES, gosi.SAUDI_NEW, date(2026, 6, 30))
		july = gosi.rate_on(self.RATES, gosi.SAUDI_NEW, date(2026, 7, 31))
		self.assertEqual((june.employee_rate, july.employee_rate), (10.25, 10.75))

	def test_old_system_keeps_its_rate(self):
		self.assertEqual(gosi.rate_on(self.RATES, gosi.SAUDI_OLD, date(2026, 12, 31)).employee_rate, 9.75)

	def test_groups_come_from_existing_employee_fields(self):
		self.assertEqual(gosi.derive_group("National ID", 1), gosi.SAUDI_OLD)
		self.assertEqual(gosi.derive_group("National ID", 0), gosi.SAUDI_NEW)
		self.assertEqual(gosi.derive_group("Iqama", 1), gosi.NON_SAUDI)
		self.assertEqual(gosi.derive_group(None, 0), gosi.NON_SAUDI)

	def test_non_saudi_employee_pays_nothing(self):
		rate = gosi.rate_on(self.RATES, gosi.NON_SAUDI, date(2026, 12, 31))
		self.assertEqual(gosi.employee_contribution(8000, rate.employee_rate, 30), 0)


class TestSickStages(unittest.TestCase):
	def run_days(self, first, count):
		return [first + timedelta(days=i) for i in range(count)]

	def test_day_31_is_paid_three_quarters(self):
		got = sick.classify_sick_days(self.run_days(date(2026, 1, 1), 31))
		self.assertEqual(got[date(2026, 1, 31)].paid_fraction, 0.75)
		self.assertEqual(got[date(2026, 1, 30)].paid_fraction, 1.0)

	def test_stage_change_inside_one_leave(self):
		# 25 earlier sick days, then a 10-day leave: days 26-30 full, 31-35 at 3/4
		earlier = self.run_days(date(2026, 1, 1), 25)
		leave = self.run_days(date(2026, 6, 1), 10)
		got = sick.classify_sick_days(earlier + leave)
		unpaid = sum(got[d].unpaid_fraction for d in leave)
		self.assertAlmostEqual(unpaid, 1.25)

	def test_day_91_to_120_unpaid_and_beyond_too(self):
		got = sick.classify_sick_days(self.run_days(date(2026, 1, 1), 125))
		self.assertEqual(got[date(2026, 1, 1) + timedelta(days=90)].paid_fraction, 0.0)
		self.assertEqual(got[date(2026, 1, 1) + timedelta(days=124)].paid_fraction, 0.0)

	def test_scattered_days_are_added_up(self):
		dates = self.run_days(date(2026, 2, 1), 10) + self.run_days(date(2026, 5, 1), 21)
		got = sick.classify_sick_days(dates)
		self.assertEqual(got[date(2026, 5, 21)].number_in_year, 31)
		self.assertEqual(got[date(2026, 5, 21)].paid_fraction, 0.75)

	def test_new_sick_year_starts_after_365_days(self):
		dates = self.run_days(date(2025, 1, 1), 40) + [date(2026, 1, 1)]
		got = sick.classify_sick_days(dates)
		self.assertEqual(got[date(2026, 1, 1)].number_in_year, 1)
		self.assertEqual(got[date(2026, 1, 1)].paid_fraction, 1.0)

	def test_stage_changes_reported_inside_period(self):
		# 10 Jan is sick day 1, so 9 Feb is day 31: first day at three-quarter pay
		got = sick.classify_sick_days(self.run_days(date(2026, 1, 10), 31))
		changes = sick.stage_changes(got, date(2026, 2, 1), date(2026, 2, 28))
		self.assertEqual([c.day for c in changes], [date(2026, 2, 9)])


if __name__ == "__main__":
	unittest.main()
