# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The /report-cards page. The data comes from greendot.report_cards; this only makes sure someone is logged in."""

import frappe

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/report-cards"
		raise frappe.Redirect(302)  # temporary, so browsers don't cache it
