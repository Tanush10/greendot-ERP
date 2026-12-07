# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Create staff phone logins from Entab's staff export, at /staff-logins.

The office exports staff from Entab as CSV (Teaching and Non Teaching come as separate files) and
uploads them as they are. Each active teaching row (Status "Y") with a mobile number gets a phone
login with the Teacher role. Inactive staff, non-teaching staff and anyone without a mobile number are
left out and listed, without holding up the rest.

Two optional columns, added in Excel before uploading, do more:
    Role             Teacher, Coordinator, Office, Accountant or Principal (see ROLES); gives a
                     non-teaching person a login, or a teacher more access.
    Class Teacher Of the class they mark attendance for, written any way: "Grade 5-A", "G-5-A", "5A",
                     "M-1 Caterpillar", "Caterpillar".

Uploading shows a preview first and changes nothing. Creating returns each new login's temporary
password once, for the office to print as slips; only Frappe's password hash is kept. Uploading the
same file again is safe: existing logins keep their password and just get any new role or class.
"""

import csv
import io

import frappe
from frappe import _

from greendot.attendance import (
	CLASS_TEACHER_FIELD,
	TEACHER_ROLE,
	academic_years_on,
	natural_key,
	school_order,
	short_label,
)
from greendot.logins import make_phone_user, parse_mobile
from greendot.school_structure import find_class

# The Role column's values and the Frappe roles each one gets. Office access levels will be refined
# once we know who does what in the office.
ROLES = {
	"teacher": ["Teacher"],
	"coordinator": ["Teacher"],
	"office": ["Academics User"],
	"admin": ["Academics User"],
	"accountant": ["Accounts User", "Academics User"],
	"principal": ["Education Manager", "Academics User"],
}

# Column names as Entab writes them, plus a few likely variants.
COLUMNS = {
	"name": ["Employee Name", "Name", "Staff Name"],
	"mobile": ["Mobile No", "Mobile", "Mobile Number", "Phone"],
	"category": ["Staff Category", "Category"],
	"status": ["Status"],
	"role": ["Role"],
	"class": ["Class Teacher Of", "Class Teacher", "Class"],
}


@frappe.whitelist(methods=["POST"])
def preview(files):
	"""What creating would do, without changing anything. `files` is a list of {name, text}."""
	frappe.only_for("System Manager")
	return plan(read_rows(files))


@frappe.whitelist(methods=["POST"])
def create(files):
	"""Create the logins and class-teacher links; return each login, with new temporary passwords."""
	frappe.only_for("System Manager")
	result = plan(read_rows(files))
	if result["errors"]:
		frappe.throw(_("Fix the rows marked as problems first, then upload again."))

	logins = []
	for row in result["ready"]:
		user, password = make_phone_user(row["name"], row["mobile"], row["roles"])
		if row["class"]:
			frappe.db.set_value("Student Group", row["class"], CLASS_TEACHER_FIELD, user.name)
		logins.append({**row, "password": password})
	return {"logins": logins, "skipped": result["skipped"]}


@frappe.whitelist()
def get_class_teachers():
	"""This year's classes with their class teacher, and everyone who can be one."""
	frappe.only_for("System Manager")
	year = current_year()
	teacher_users = frappe.get_all(
		"Has Role", filters={"role": TEACHER_ROLE, "parenttype": "User"}, pluck="parent", distinct=True
	)
	teachers = frappe.get_all(
		"User",
		filters={"name": ["in", [u for u in teacher_users if u not in ("Administrator", "Guest")] or [""]], "enabled": 1},
		fields=["name as user", "full_name", "mobile_no"],
		order_by="full_name",
	)
	return {
		"academic_year": year,
		"classes": [
			{"student_group": g.name, "label": short_label(g.name), "class_teacher": g.get(CLASS_TEACHER_FIELD)}
			for g in year_classes(year)
		],
		"teachers": teachers,
	}


@frappe.whitelist(methods=["POST"])
def set_class_teacher(student_group, user=None):
	"""Make `user` the class teacher of `student_group`, or clear it when `user` is empty."""
	frappe.only_for("System Manager")
	if not frappe.db.exists("Student Group", student_group):
		frappe.throw(_("No class called {0}").format(student_group))
	if user and TEACHER_ROLE not in frappe.get_roles(user):
		frappe.throw(_("{0} does not have a teacher login").format(frappe.db.get_value("User", user, "full_name") or user))
	frappe.db.set_value("Student Group", student_group, CLASS_TEACHER_FIELD, user or None)
	return {"student_group": student_group, "class_teacher": user or None}


def current_year():
	years = [y for y in academic_years_on(frappe.utils.today()) if y]
	return years[0] if years else None


def year_classes(year):
	"""The year's class sections in school order (Montessori, then Grade 1 to 10)."""
	if not year:
		return []
	groups = frappe.get_all(
		"Student Group",
		filters={"academic_year": year, "group_based_on": "Batch", "disabled": 0},
		fields=["name", "program", CLASS_TEACHER_FIELD],
	)
	groups.sort(key=lambda g: (school_order(g.program), natural_key(g.name)))
	return groups


def read_rows(files):
	files = frappe.parse_json(files) if isinstance(files, str) else files
	rows = []
	for f in files or []:
		reader = csv.DictReader(io.StringIO((f.get("text") or "").lstrip("﻿")))
		headers = reader.fieldnames or []
		columns = {key: next((h for h in headers if h.strip().lower() in {o.lower() for o in options}), None)
			for key, options in COLUMNS.items()}
		if not columns["name"] or not columns["mobile"]:
			frappe.throw(
				_("{0} needs an 'Employee Name' and a 'Mobile No' column, like Entab's staff export.").format(
					f.get("name") or "The file"
				)
			)
		for number, raw in enumerate(reader, start=2):  # row 1 is the header
			rows.append(
				{"file": f.get("name"), "row": number}
				| {key: (raw.get(col) or "").strip() if col else "" for key, col in columns.items()}
			)
	return rows


def plan(rows):
	"""Sort rows into ready (with roles and class), skipped (and why), and errors to fix."""
	year = current_year()
	ready, skipped, errors = [], [], []
	seen_mobiles, class_claims = {}, {}

	for r in rows:
		where = {"file": r["file"], "row": r["row"], "name": r["name"]}
		if r["status"] and r["status"].upper() not in ("Y", "YES", "ACTIVE"):
			skipped.append(where | {"reason": "Inactive in Entab"})
			continue
		if not r["name"]:
			errors.append(where | {"reason": "No name"})
			continue

		role = r["role"].lower()
		if role and role not in ROLES:
			errors.append(where | {"reason": f"Unknown role '{r['role']}'. Use one of: {', '.join(ROLES)}"})
			continue
		roles = ROLES.get(role) or (ROLES["teacher"] if r["category"].lower() == "teaching" else [])
		if not roles:
			skipped.append(where | {"reason": "Non-teaching staff"})
			continue

		mobile = parse_mobile(r["mobile"])
		if not mobile:
			reason = "No mobile number" if not r["mobile"] else f"'{r['mobile']}' is not a 10-digit mobile"
			skipped.append(where | {"reason": reason + " (add it in Entab, then upload again)"})
			continue
		if mobile in seen_mobiles:
			errors.append(where | {"reason": f"Same mobile number as {seen_mobiles[mobile]}"})
			continue
		seen_mobiles[mobile] = r["name"]

		group = None
		if r["class"]:
			group = find_class(r["class"], year) if year else None
			if not group:
				errors.append(where | {"reason": f"No class called '{r['class']}' this year"})
				continue
			if group in class_claims:
				errors.append(where | {"reason": f"{class_claims[group]} is already class teacher of {r['class']}"})
				continue
			class_claims[group] = r["name"]

		existing = frappe.db.get_value("User", {"mobile_no": mobile}, "full_name")
		ready.append(
			where
			| {"mobile": mobile, "roles": roles, "class": group, "existing": existing}
		)

	return {
		"academic_year": year,
		"ready": ready,
		"skipped": skipped,
		"errors": errors,
		"new": sum(1 for r in ready if not r["existing"]),
		**class_teacher_cover(year, class_claims),
	}


def class_teacher_cover(year, class_claims):
	"""How many of this year's classes will have a class teacher, and which still won't.

	A class counts as covered if this file names its class teacher or one is already set.
	"""
	groups = year_classes(year)
	return {
		"class_count": len(groups),
		"classes_without_teacher": [
			short_label(g.name) for g in groups if g.name not in class_claims and not g.get(CLASS_TEACHER_FIELD)
		],
	}
