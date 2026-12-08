# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The /parent-import page. The work is in greendot.parent_import."""

import frappe

from greendot.parent_import import check_role

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/parent-import"
		raise frappe.Redirect(302)  # temporary, so browsers don't cache it
	check_role()
	context.title = "Parents from Entab"
	context.no_breadcrumbs = 1
