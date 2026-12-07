# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The /attendance page. The data comes from greendot.attendance; this only makes sure someone is logged in."""

import frappe

from greendot.parent_portal import children_of

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/attendance"
		raise frappe.Redirect(302)  # temporary, so browsers don't cache it
	context.title = "Attendance"
	context.no_breadcrumbs = 1
	# A teacher who is also a parent can reach their children's page from here.
	context.has_children = bool(children_of(frappe.session.user))
