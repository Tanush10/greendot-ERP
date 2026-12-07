# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The printable fee receipt, /fee-receipt?name=<Payment Entry>. Staff who can read payments see
any receipt; parents see receipts for their own children (greendot.fee_counter.fee_receipt)."""

from urllib.parse import quote

import frappe

from greendot.fee_counter import fee_receipt

no_cache = 1


def get_context(context):
	name = frappe.form_dict.get("name")
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=" + quote(
			f"/fee-receipt?name={name or ''}"
		)
		raise frappe.Redirect(302)
	context.update(fee_receipt(name, frappe.session.user))
	context.auto_print = frappe.form_dict.get("print") == "1"
