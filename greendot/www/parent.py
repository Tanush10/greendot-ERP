# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The /parent page. The data comes from greendot.parent_home and greendot.school_calendar; this only
makes sure someone is logged in."""

import frappe

from greendot.parent_home import parent_home
from greendot.school_calendar import upcoming_for_parents

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/parent"
		raise frappe.Redirect(302)  # temporary, so browsers don't cache it
	form = frappe.form_dict
	context.update(parent_home(frappe.session.user, form.get("student"), form.get("month")))
	if context.child:
		# here, not in parent_home: the calendar imports the overview. The child's own school, branch
		# and classes decide which events and holidays they see.
		context.events = upcoming_for_parents(context.child["name"], context.child["class_label"])
