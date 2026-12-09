# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""A Green Dot Montessori bonafide or leaving certificate, /montessori-certificate?name=…, as issued on
/montessori-documents. The data comes from greendot.montessori_documents.print_context."""

from urllib.parse import quote

import frappe

from greendot.montessori_documents import print_context

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=" + quote(
			"/montessori-certificate?" + frappe.request.query_string.decode()
		)
		raise frappe.Redirect(302)
	try:
		context.update(print_context(frappe.form_dict.get("name")))
	except (frappe.PermissionError, frappe.DoesNotExistError) as e:
		frappe.clear_messages()
		context.error = str(e) or "You can't see this certificate."
