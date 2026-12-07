# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""What a parent may see in the parent portal (/edu-portal).

The portal's Fees page lists the child's invoices, which needs read access to Sales Invoice.
Parents (the Guardian role) get read and print access in install.py; the hooks here narrow it to
their own children's invoices, so one family can never open another's. The tables inside an
invoice (items, payment schedule) follow the invoice: Frappe checks them against it. Staff whose
other roles already read invoices (accounts, the office) are left alone.
"""

import frappe
from education.education.api import get_guardians_for_user
from frappe.utils.caching import request_cache

PARENT_ROLE = "Guardian"
INVOICE = "Sales Invoice"


@request_cache
def is_parent_only(user) -> bool:
	"""True for a parent login with no other role that can read invoices."""
	roles = set(frappe.get_roles(user))
	if PARENT_ROLE not in roles:
		return False
	readers = set(
		frappe.get_all(
			"Custom DocPerm", filters={"parent": INVOICE, "permlevel": 0, "read": 1}, pluck="role"
		)
	)
	return not (roles - {PARENT_ROLE}) & readers


@request_cache
def children_of(user) -> tuple[str, ...]:
	guardians = get_guardians_for_user(user)
	if not guardians:
		return ()
	return tuple(
		frappe.get_all(
			"Student Guardian",
			filters={"parenttype": "Student", "guardian": ["in", guardians]},
			pluck="parent",
			distinct=True,
		)
	)


def invoice_permission(doc, ptype=None, user=None, debug=False):
	"""`has_permission` hook for Sales Invoice: a parent may open only their children's invoices."""
	user = user or frappe.session.user
	if is_parent_only(user):
		return doc.get("student") in children_of(user)
	return None  # no opinion: the usual role permissions decide


def invoice_query(user=None, doctype=None):
	"""`permission_query_conditions` hook for Sales Invoice lists."""
	user = user or frappe.session.user
	if not is_parent_only(user):
		return ""
	return f"`tab{INVOICE}`.`student` in ({in_list(children_of(user))})"


def in_list(values) -> str:
	return ", ".join(frappe.db.escape(v) for v in values) or "NULL"
