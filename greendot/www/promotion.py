# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The /promotion page. The work is in greendot.promotion."""

import frappe

from greendot.promotion import check_role

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/promotion"
		raise frappe.Redirect(302)  # temporary, so browsers don't cache it
	check_role()
	context.title = "Moving up"
	context.no_breadcrumbs = 1
