# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""What a parent may read: their own children's invoices, homework and notices, nobody else's.

Parents (the Guardian role) get read access in install.py to Sales Invoice (for the fees and the
invoice print), Homework and School Notice (for their attachments). The hooks here narrow that to
their own children: invoices for their children, homework for their children's classes, and
notices for the whole school or those classes. The tables inside an invoice (items, payment
schedule) follow the invoice: Frappe checks them against it. Staff are left alone: for invoices,
anyone whose other roles already read them (accounts, the office); for homework and notices,
teachers and the office, who see them all.
"""

import frappe
from education.education.api import get_guardians_for_user
from frappe.utils.caching import request_cache

from greendot.attendance import OFFICE_ROLES, TEACHER_ROLE, current_year

PARENT_ROLE = "Guardian"
INVOICE = "Sales Invoice"
HOMEWORK = "Homework"
NOTICE = "School Notice"


@request_cache
def is_parent_only(user) -> bool:
	"""True for a parent login with no other role that can read invoices."""
	roles = set(frappe.get_roles(user))
	if PARENT_ROLE not in roles:
		return False
	readers = set(
		frappe.get_all("Custom DocPerm", filters={"parent": INVOICE, "permlevel": 0, "read": 1}, pluck="role")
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
	return True  # no objection: the usual role permissions decide (these hooks can only deny)


def invoice_query(user=None, doctype=None):
	"""`permission_query_conditions` hook for Sales Invoice lists."""
	user = user or frappe.session.user
	if not is_parent_only(user):
		return ""
	return f"`tab{INVOICE}`.`student` in ({in_list(children_of(user))})"


def in_list(values) -> str:
	return ", ".join(frappe.db.escape(v) for v in values) or "NULL"


# --- homework and notices -----------------------------------------------------------------------


@request_cache
def is_family_only(user) -> bool:
	"""True for a parent login that isn't also a teacher or office login."""
	roles = set(frappe.get_roles(user))
	return PARENT_ROLE in roles and not roles & (OFFICE_ROLES | {TEACHER_ROLE})


@request_cache
def children_classes(user) -> tuple[str, ...]:
	"""This year's classes (Student Groups) that the user's children are in."""
	children, year = children_of(user), current_year()
	if not children or not year:
		return ()
	groups = frappe.get_all(
		"Student Group",
		filters={"group_based_on": "Batch", "academic_year": year, "disabled": 0},
		pluck="name",
	)
	return tuple(
		frappe.get_all(
			"Student Group Student",
			filters={
				"parenttype": "Student Group",
				"parent": ["in", groups or [""]],
				"student": ["in", children],
				"active": 1,
			},
			pluck="parent",
			distinct=True,
		)
	)


def homework_permission(doc, ptype=None, user=None, debug=False):
	"""`has_permission` hook for Homework: a parent may open only their children's classes' homework."""
	user = user or frappe.session.user
	if is_family_only(user):
		return doc.get("student_group") in children_classes(user)
	return True


def homework_query(user=None, doctype=None):
	user = user or frappe.session.user
	if not is_family_only(user):
		return ""
	return f"`tab{HOMEWORK}`.`student_group` in ({in_list(children_classes(user))})"


def notice_permission(doc, ptype=None, user=None, debug=False):
	"""`has_permission` hook for School Notice: whole-school notices, or ones for a child's class."""
	user = user or frappe.session.user
	if is_family_only(user):
		mine = set(children_classes(user))
		return (bool(doc.get("whole_school")) and has_international_child(user)) or any(
			row.student_group in mine for row in doc.get("classes") or []
		)
	return True


@request_cache
def has_international_child(user) -> bool:
	"""A whole-school notice is the International School's: not for Green Dot Montessori's families."""
	classes = children_classes(user)
	return bool(
		classes
		and frappe.get_all(
			"Student Group", filters={"name": ["in", classes], "gd_branch": ["is", "not set"]}, limit=1
		)
	)


def notice_query(user=None, doctype=None):
	user = user or frappe.session.user
	if not is_family_only(user):
		return ""
	whole = f"`tab{NOTICE}`.`whole_school` = 1 or " if has_international_child(user) else ""
	return (
		f"({whole}`tab{NOTICE}`.`name` in (select `parent` from "
		f"`tab{NOTICE} Class` where `student_group` in ({in_list(children_classes(user))})))"
	)
