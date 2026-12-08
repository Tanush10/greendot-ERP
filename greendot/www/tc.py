# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The printable transfer certificate, /tc?name=TC-220. For the school office
(greendot.transfer_certificates)."""

from urllib.parse import quote

import frappe

from greendot.transfer_certificates import print_context

no_cache = 1


def get_context(context):
	name = frappe.form_dict.get("name")
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=" + quote(f"/tc?name={name or ''}")
		raise frappe.Redirect(302)
	context.update(print_context(name))
	context.auto_print = frappe.form_dict.get("print") == "1"
