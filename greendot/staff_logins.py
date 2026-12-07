# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Create staff phone logins from Entab's staff export, at /staff-logins.

The office exports staff from Entab as CSV (Teaching and Non Teaching come as separate files) and
uploads them as they are. Each active row (Status "Y") with a mobile number gets a phone login:

- Teaching staff get the Teacher role.
- Two optional columns, added in Excel before uploading, do the rest:
    Role             Teacher, Coordinator, Office, Accountant or Principal (see ROLES). Non-teaching
                     staff only get a login when this is filled in.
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

from greendot.attendance import CLASS_TEACHER_FIELD, academic_years_on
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
	years = [y for y in academic_years_on(frappe.utils.today()) if y]
	year = years[0] if years else None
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
			skipped.append(where | {"reason": "Non-teaching with no Role filled in"})
			continue

		mobile = parse_mobile(r["mobile"])
		if not mobile:
			reason = "No mobile number" if not r["mobile"] else f"'{r['mobile']}' is not a 10-digit mobile"
			errors.append(where | {"reason": reason + ". Add it, or set Status to N to leave them out"})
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
	}
