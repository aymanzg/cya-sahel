# Copyright (c) 2026, WKKSA and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class SahlEndofService(Document):
	"""A saved end-of-service settlement. Inputs are kept while it is a draft;
	on approval the full calculation is frozen in `snapshot`."""
