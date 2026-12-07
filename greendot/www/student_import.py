# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The /student-import page. The work is in greendot.student_import."""

import frappe

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/student-import"
		raise frappe.Redirect(302)  # temporary, so browsers don't cache it
	frappe.only_for("System Manager")
	context.title = "Student import"
	context.no_breadcrumbs = 1
