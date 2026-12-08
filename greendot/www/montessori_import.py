# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The /montessori-import page. The work is in greendot.montessori_import."""

import frappe

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/montessori-import"
		raise frappe.Redirect(302)
	frappe.only_for("System Manager")
	context.title = "Montessori children"
	context.no_breadcrumbs = 1
