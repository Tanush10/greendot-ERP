# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The /parent page. The data comes from greendot.parent_home; this only makes sure someone is logged in."""

import frappe

from greendot.parent_home import parent_home

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/parent"
		raise frappe.Redirect(302)  # temporary, so browsers don't cache it
	form = frappe.form_dict
	context.update(parent_home(frappe.session.user, form.get("student"), form.get("month")))
