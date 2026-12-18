# Copyright (c) 2026, WKKSA and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class SahlLetterTemplate(Document):
	"""A letter text with {{placeholders}}; see sahl_hr.letters."""
