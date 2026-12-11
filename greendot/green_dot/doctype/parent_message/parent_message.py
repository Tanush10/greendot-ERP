# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.query_builder import Interval
from frappe.query_builder.functions import Now


class ParentMessage(Document):
	@staticmethod
	def clear_old_logs(days=365):
		"""Called by Frappe's daily log clean-up (Log Settings; the number of days is set there)."""
		table = frappe.qb.DocType("Parent Message")
		frappe.db.delete(table, filters=(table.creation < (Now() - Interval(days=days))))
