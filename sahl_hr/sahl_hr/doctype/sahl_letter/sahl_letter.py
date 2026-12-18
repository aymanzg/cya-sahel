# Copyright (c) 2026, WKKSA and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class SahlLetter(Document):
	"""An issued letter. Its text is frozen when issued, so a reprint is
	always identical; a wrong letter is cancelled and a new one issued."""
