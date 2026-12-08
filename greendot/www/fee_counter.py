# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The /fee-counter page. The data comes from greendot.fee_counter; this only makes sure someone is logged in."""

import frappe

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		montessori = frappe.form_dict.get("school") == "montessori"  # Green Dot Montessori's counter
		frappe.local.flags.redirect_location = "/login?redirect-to=/fee-counter" + (
			"%3Fschool%3Dmontessori" if montessori else ""
		)
		raise frappe.Redirect(302)  # temporary, so browsers don't cache it
