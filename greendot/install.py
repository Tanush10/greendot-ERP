# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Site setup the greendot app needs. Runs on install and on every migrate, so it is safe to repeat."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.permissions import add_permission, update_permission_property

from greendot.attendance import CLASS_TEACHER_FIELD, TEACHER_ROLE
from greendot.fee_counter import CHEQUE_BANK_FIELD, setup_payment_modes
from greendot.logins import configure_phone_login
from greendot.montessori import BRANCH_FIELD, BRANCH_FLAG, REG_FIELD, SECOND_TEACHER_FIELD
from greendot.montessori import ROLES as MONTESSORI_ROLES
from greendot.montessori_attendance import EARLY_FIELD, LATE_FIELD
from greendot.montessori_staff import CLASS_FIELD, LOGIN_FIELD, STAFF_FLAG, TRAINING, TRAINING_FIELD
from greendot.parent_portal import HOMEWORK, INVOICE, NOTICE, PARENT_ROLE
from greendot.student_import import ADMISSION_FIELD

LOGO = "/assets/greendot/images/logo.png"  # the school's logo, trimmed; the dot alone is the favicon
FAVICON = "/assets/greendot/images/favicon.png"


def after_install():
	setup_site()


def after_migrate():
	setup_site()


def setup_site():
	configure_phone_login()
	make_roles()
	make_custom_fields()
	setup_payment_modes()  # Cash, Cheque, UPI and Online for the fee counter
	from greendot import montessori_company

	montessori_company.setup()  # Green Dot Montessori's own books
	from greendot import calendar_load

	calendar_load.load_all()  # the school's printed calendars: holidays and events, once each
	from greendot import report_cards

	report_cards.setup_year()  # the year's usual exams, for the report cards
	brand_site()
	add_indexes()
	# Students don't log in; parents and staff do, with their mobile numbers (logins.py).
	frappe.db.set_single_value("Education Settings", "user_creation_skip", 1)


# Columns the pages look rows up by, on tables that grow every year. Without an index the database
# reads the whole table for each lookup (a parent's page, a child's class, a child's marks).
INDEXES = [
	("Guardian", ["user"]),  # a parent's own page
	("Guardian", ["mobile_number"]),  # finding a parent by mobile (logins, imports)
	("Student", ["gd_branch"]),  # every Montessori page, by branch
	("Student Group Student", ["student"]),  # a child's class
	("Program Enrollment", ["student"]),  # a child's enrolments
	("Exam Mark", ["student"]),  # a child's marks on the report card
	("Montessori Circular Read", ["reader"]),  # what a parent has read
	("Montessori Circular Read", ["student"]),
]


def add_indexes():
	for doctype, fields in INDEXES:
		if frappe.db.table_exists(doctype) and all(frappe.db.has_column(doctype, f) for f in fields):
			frappe.db.add_index(doctype, fields)


def brand_site():
	"""The school's logo on the login page, the back office and the website pages, and its dot as the
	browser tab's icon. Only empty settings (or Frappe's own name) are filled, so a logo chosen in
	Website Settings stays."""
	wanted = {
		"app_name": "Green Dot",
		"app_logo": LOGO,
		"splash_image": LOGO,
		"favicon": FAVICON,
		"brand_html": f'<img src="{LOGO}" alt="Green Dot International School" style="height:36px">',
	}
	settings = frappe.get_single("Website Settings")
	missing = {field: value for field, value in wanted.items() if settings.get(field) in (None, "", "Frappe")}
	if missing:
		settings.update(missing)
		settings.save(ignore_permissions=True)


def make_roles():
	# Green Dot Montessori's people use the simple pages too; montessori.py says who sees what.
	for role in MONTESSORI_ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 0}).insert(
				ignore_permissions=True
			)
	# Teachers use the simple pages (/attendance), not the back office, so the role has no desk access.
	if not frappe.db.exists("Role", TEACHER_ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": TEACHER_ROLE, "desk_access": 0}).insert(
			ignore_permissions=True
		)
	# Read access to classes; attendance.py narrows it to the teacher's own classes.
	if not frappe.db.exists(
		"Custom DocPerm", {"parent": "Student Group", "role": TEACHER_ROLE, "permlevel": 0}
	):
		add_permission("Student Group", TEACHER_ROLE, 0)
	# Green Dot Montessori's staff too (Education checks it when attendance is saved); attendance.py
	# narrows it to their own branches' classes.
	for role in MONTESSORI_ROLES:
		if not frappe.db.exists("Custom DocPerm", {"parent": "Student Group", "role": role, "permlevel": 0}):
			add_permission("Student Group", role, 0)
	# Parents see their children's fees in the portal and download the invoices; parent_portal.py
	# narrows this to their own children.
	if not frappe.db.exists("Custom DocPerm", {"parent": INVOICE, "role": PARENT_ROLE, "permlevel": 0}):
		add_permission(INVOICE, PARENT_ROLE, 0)
		update_permission_property(INVOICE, PARENT_ROLE, 0, "print", 1)
	# Teachers and parents read homework and notices (parents: their children's classes only, see
	# parent_portal.py), which their attachments need. Posting goes through homework.py and notices.py.
	for doctype in (HOMEWORK, NOTICE):
		for role in (TEACHER_ROLE, PARENT_ROLE):
			if not frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": role, "permlevel": 0}):
				add_permission(doctype, role, 0)


def make_custom_fields():
	montessori_branch = {
		"fieldname": BRANCH_FIELD,
		"label": "Montessori Branch",
		"fieldtype": "Link",
		"options": "Branch",
		"in_standard_filter": 1,
		"description": "Green Dot Montessori: the branch. Empty for the International School.",
	}
	create_custom_fields(
		{
			"Branch": [
				{
					"fieldname": BRANCH_FLAG,
					"label": "Green Dot Montessori branch",
					"fieldtype": "Check",
					"insert_after": "branch",
				},
				{
					"fieldname": "gd_active",
					"label": "Open",
					"fieldtype": "Check",
					"default": "1",
					"insert_after": BRANCH_FLAG,
				},
				{
					"fieldname": "gd_address",
					"label": "Address",
					"fieldtype": "Small Text",
					"insert_after": "gd_active",
				},
				{
					"fieldname": "gd_phone",
					"label": "Phone",
					"fieldtype": "Data",
					"insert_after": "gd_address",
				},
				{
					"fieldname": "gd_bank_account",
					"label": "Fees paid into",
					"fieldtype": "Link",
					"options": "Account",
					"insert_after": "gd_phone",
					"description": "Green Dot Montessori: the bank ledger the branch's cheque, UPI and online "
					"fees go into (the fee counter). Cash goes to the cash account.",
				},
			],
			"Student": [
				montessori_branch | {"insert_after": ADMISSION_FIELD},
				{
					"fieldname": REG_FIELD,
					"label": "Montessori Reg. No.",
					"fieldtype": "Data",
					"insert_after": BRANCH_FIELD,
					"depends_on": BRANCH_FIELD,
					"in_standard_filter": 1,
					"description": "Green Dot Montessori's registration number.",
				},
				# a child's care, kept on the Montessori children page (both schools can use them)
				{
					"fieldname": "gd_allergies",
					"label": "Allergies",
					"fieldtype": "Small Text",
					"insert_after": "blood_group",
				},
				{
					"fieldname": "gd_medical_notes",
					"label": "Medical conditions and medicines",
					"fieldtype": "Small Text",
					"insert_after": "gd_allergies",
				},
				{
					"fieldname": "gd_doctor",
					"label": "Family doctor",
					"fieldtype": "Data",
					"insert_after": "gd_medical_notes",
				},
				{
					"fieldname": "gd_emergency_contacts",
					"label": "Emergency contacts",
					"fieldtype": "Table",
					"options": "Emergency Contact",
					"insert_after": "gd_doctor",
				},
				{
					"fieldname": "gd_previous_school",
					"label": "Previous school",
					"fieldtype": "Data",
					"insert_after": "gd_emergency_contacts",
				},
			],
			"Student Group": [
				montessori_branch | {"insert_after": CLASS_TEACHER_FIELD},
				{
					"fieldname": SECOND_TEACHER_FIELD,
					"label": "Second Teacher",
					"fieldtype": "Link",
					"options": "User",
					"insert_after": BRANCH_FIELD,
					"depends_on": BRANCH_FIELD,
					"description": "Green Dot Montessori: each class has two teachers. Both mark attendance "
					"and write the progress reports.",
				},
			],
			# Green Dot Montessori's register also notes late arrivals and early pick-ups
			"Student Attendance": [
				{
					"fieldname": LATE_FIELD,
					"label": "Came late",
					"fieldtype": "Check",
					"insert_after": "status",
					"allow_on_submit": 1,
				},
				{
					"fieldname": EARLY_FIELD,
					"label": "Picked up early",
					"fieldtype": "Check",
					"insert_after": LATE_FIELD,
					"allow_on_submit": 1,
				},
			],
		},
		update=True,
	)
	create_custom_fields(
		{
			"Employee": [
				{
					"fieldname": STAFF_FLAG,
					"label": "Green Dot Montessori staff",
					"fieldtype": "Check",
					"insert_after": "branch",
					"in_standard_filter": 1,
					"description": "Shown on /montessori-staff. An empty branch is the central office.",
				},
				{
					"fieldname": LOGIN_FIELD,
					"label": "Green Dot Montessori login",
					"fieldtype": "Link",
					"options": "User",
					"insert_after": STAFF_FLAG,
					"depends_on": STAFF_FLAG,
					"description": "Linked by mobile number. Used for their own page and leave requests.",
				},
				{
					"fieldname": CLASS_FIELD,
					"label": "Class",
					"fieldtype": "Data",
					"insert_after": LOGIN_FIELD,
					"depends_on": STAFF_FLAG,
					"description": "The class they teach, by the branch's own name for it (e.g. Daisy).",
				},
				{
					"fieldname": TRAINING_FIELD,
					"label": "Training",
					"fieldtype": "Table",
					"options": TRAINING,
					"insert_after": "external_work_history",
				},
			],
		},
		update=True,
	)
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
			],
			"Student": [
				{
					"fieldname": ADMISSION_FIELD,
					"label": "Admission Number",
					"fieldtype": "Data",
					"insert_after": "enabled",
					"unique": 1,
					"in_list_view": 1,
					"in_standard_filter": 1,
					"description": "As in Entab, e.g. 035/GDISM/2026-27.",
				}
			],
			"Payment Entry": [
				{
					"fieldname": CHEQUE_BANK_FIELD,
					"label": "Cheque Drawn On",
					"fieldtype": "Data",
					"insert_after": "reference_date",
					"depends_on": "eval:doc.mode_of_payment=='Cheque'",
					"description": "The family's bank, as written at the fee counter. Printed on the receipt.",
				}
			],
		},
		update=True,
	)
