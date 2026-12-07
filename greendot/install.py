# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Site setup the greendot app needs. Runs on install and on every migrate, so it is safe to repeat."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.permissions import add_permission

from greendot.attendance import CLASS_TEACHER_FIELD, TEACHER_ROLE
from greendot.logins import configure_phone_login


def after_install():
	setup_site()


def after_migrate():
	setup_site()


def setup_site():
	configure_phone_login()
	make_roles()
	make_custom_fields()


def make_roles():
	# Teachers use the simple pages (/attendance), not the back office, so the role has no desk access.
	if not frappe.db.exists("Role", TEACHER_ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": TEACHER_ROLE, "desk_access": 0}).insert(
			ignore_permissions=True
		)
	# Read access to classes; attendance.py narrows it to the teacher's own classes.
	if not frappe.db.exists("Custom DocPerm", {"parent": "Student Group", "role": TEACHER_ROLE, "permlevel": 0}):
		add_permission("Student Group", TEACHER_ROLE, 0)


def make_custom_fields():
	create_custom_fields(
		{
			"Student Group": [
				{
					"fieldname": CLASS_TEACHER_FIELD,
					"label": "Class Teacher",
					"fieldtype": "Link",
					"options": "User",
					"insert_after": "batch",
					"description": "This teacher marks the class's attendance at /attendance.",
				}
			]
		},
		update=True,
	)
