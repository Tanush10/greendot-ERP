# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The /montessori-fee-import page. The work is in greendot.montessori_fee_import."""

import frappe

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/montessori-fee-import"
		raise frappe.Redirect(302)
	from greendot.montessori_fee_import import check_role

	check_role()
	context.title = "Montessori fees"
	context.no_breadcrumbs = 1
