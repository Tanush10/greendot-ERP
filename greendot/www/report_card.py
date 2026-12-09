# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The printable report cards, /report-card: a class's (?class=…&exam=… or &term=Term I) for the
office and the class teacher, or one child's (?student=…) for their parent once published. The data
comes from greendot.report_cards.print_context."""

from urllib.parse import quote

import frappe

from greendot.report_cards import print_context

no_cache = 1


def get_context(context):
	form = frappe.form_dict
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=" + quote(
			"/report-card?" + frappe.request.query_string.decode()
		)
		raise frappe.Redirect(302)
	context.update(
		print_context(
			student_group=form.get("class"),
			exam=form.get("exam"),
			term=form.get("term"),
			student=form.get("student"),
		)
	)
	context.cover = context.kind == "term" and form.get("cover") != "0"
	context.auto_print = form.get("print") == "1"
	context.query = frappe.request.query_string.decode()
