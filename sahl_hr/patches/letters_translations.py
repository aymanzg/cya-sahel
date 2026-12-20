"""Letters in the employee's language: translations for the standard templates."""


def execute():
	from sahl_hr import letter_i18n, letters

	letters.ensure_setup()
	letter_i18n.seed_translations()
