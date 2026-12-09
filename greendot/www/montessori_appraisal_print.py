# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""A Green Dot Montessori staff appraisal to print or save as a PDF, /montessori-appraisal-print?name=….
The data comes from greendot.montessori_appraisals."""

from urllib.parse import quote

import frappe
from frappe.utils import formatdate, today

from greendot.montessori_appraisals import get_appraisal_doc, payload

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=" + quote(
			"/montessori-appraisal-print?" + frappe.request.query_string.decode()
		)
		raise frappe.Redirect(302)
	try:
		doc, reviewer, subject = get_appraisal_doc(frappe.form_dict.get("name"))
		a = payload(doc, reviewer, subject)
		if not a["can_print"]:
			raise frappe.PermissionError("This appraisal can be printed once it has been shared.")
	except (frappe.PermissionError, frappe.DoesNotExistError) as e:
		frappe.clear_messages()
		context.error = str(e) or "You can't see this appraisal."
		return
	context.a = a
	context.printed = formatdate(today(), "d MMMM yyyy")
