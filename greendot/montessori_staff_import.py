# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Bring Green Dot Montessori's staff in from the school's branch-wise staff list, on /montessori-staff.

The list ("Branch wise Teachers details") is one sheet with a column per branch: the branch's name at
the top ("Bellandur branch", "RK Township", "AECS BRANCH:"), then "Centre head" and the centre head's
name, then the rest of the branch's staff, in groups with blank rows between. A cell that is a role
on its own ("Teachers", "Ayah:") names the role of the people under it, up to the next blank row; a
role and a name in one cell ("Centre Head: <name>") works too.

The list has names only, so each person is added with their branch and, for a centre head, their
designation. Their gender, birthday, joining date, role and mobile are filled in on their page later
(the mobile gives them a login). Uploading shows what would be added and changes nothing; adding
skips anyone already on the staff in that branch under the same name, so the list can be uploaded
again. Only the director, the central admin and the System Manager can do this.
"""

import re

import frappe
from frappe import _

from greendot.calendar_load import match_branch
from greendot.montessori_import import read_workbook
from greendot.montessori_staff import (
	DESIGNATIONS,
	STAFF_FLAG,
	check_staff,
	clean,
	company,
	edits_every_branch,
	every_branch,
)
from greendot.parent_import import fold

ROLE_WORDS = {
	"centre head": "Centre Head",
	"center head": "Centre Head",
	"branch head": "Branch Head",
	"head": "Centre Head",
	"teacher": "Teacher",
	"teachers": "Teacher",
	"class teacher": "Teacher",
	"assistant teacher": "Assistant Teacher",
	"assistant teachers": "Assistant Teacher",
	"asst teacher": "Assistant Teacher",
	"directress": "Directress",
	"coordinator": "Coordinator",
	"admin": "Admin",
	"accountant": "Accountant",
	"front office": "Front Office",
	"ayah": "Ayah",
	"ayahs": "Ayah",
	"aaya": "Ayah",
	"helper": "Ayah",
	"helpers": "Ayah",
	"housekeeping": "Housekeeping",
}
HEAD_ROW_LIMIT = 10  # the branch names are in one of the first rows
MOST = 500


def check_import():
	check_staff()
	if not edits_every_branch():
		frappe.throw(
			_("Only the director or the central admin can bring in the staff list."), frappe.PermissionError
		)


@frappe.whitelist(methods=["POST"])
def preview(file):
	"""Who the list would add, branch by branch, without changing anything."""
	check_import()
	return summary(plan(read_workbook(file)))


@frappe.whitelist(methods=["POST"])
def start(file):
	"""Add everyone the list has who isn't on the staff yet."""
	check_import()
	result = plan(read_workbook(file))
	if not result["add"]:
		frappe.throw(_("There is no one new to add."))
	made = []
	for p in result["add"]:
		doc = frappe.new_doc("Employee")
		first, _sep, last = p["name"].partition(" ")
		doc.update(
			{
				"first_name": first,
				"last_name": last or None,
				"branch": p["branch"],
				"designation": p["role"],
				"company": company(),
				"status": "Active",
				"create_user_permission": 0,
				STAFF_FLAG: 1,
			}
		)
		ensure_designation(p["role"])
		doc.flags.ignore_permissions = True
		doc.flags.ignore_mandatory = True  # the list has no gender, birthday or joining date
		doc.insert()
		made.append(doc.name)
	return {"added": len(made)} | summary(plan(read_workbook(file)))


def ensure_designation(name):
	if name and not frappe.db.exists("Designation", name):
		frappe.get_doc({"doctype": "Designation", "designation_name": name}).insert(ignore_permissions=True)


# --- reading the list ----------------------------------------------------------------------------


def role_of(text) -> tuple[str | None, str]:
	"""("Centre Head", "<name>") for "Centre Head: <name>"; (role, "") for a role on its own."""
	head, _sep, tail = text.partition(":")
	words = re.sub(r"[^a-z ]", " ", head.lower())
	words = " ".join(words.split())
	if words in ROLE_WORDS:
		return ROLE_WORDS[words], clean(tail, 140)
	return None, text


def columns_of(rows) -> list[tuple[int, int, str]]:
	"""[(row index, column, branch name)] for the row of branch names: the first with three or more
	cells of text."""
	for i, (_number, values) in enumerate(rows[:HEAD_ROW_LIMIT]):
		cells = [(c, clean(v, 80)) for c, v in enumerate(values) if isinstance(v, str) and clean(v, 80)]
		if len(cells) >= 3:
			return [(i, c, text) for c, text in cells]
	return []


def plan(sheets) -> dict:
	branches = every_branch()
	staff = frappe.get_all(
		"Employee", filters={STAFF_FLAG: 1, "status": "Active"}, fields=["employee_name", "branch"]
	)
	here = {(s.branch or "", fold(s.employee_name)) for s in staff}
	add, already, unknown, groups = [], [], [], {}
	for sheet in sheets:
		rows = sheet["rows"]
		for start, column, title in columns_of(rows):
			branch = match_branch(title.rstrip(":"), branches)
			g = groups.setdefault(
				title, {"title": title, "branch": branch, "people": 0, "add": 0, "already": 0, "heads": 0}
			)
			if not branch:
				unknown.append(title)
			role, seen = None, set()
			for _number, values in rows[start + 1 :]:
				value = values[column] if column < len(values) else None
				text = clean(value, 140) if value not in (None, "") else ""
				if not text:
					role = None if role != "Centre Head" else role  # a blank row ends a role's group
					continue
				found, rest = role_of(text)
				if found and not rest:
					role = found
					continue
				name = rest if found else text
				who = found or role
				if who == "Centre Head" and role == "Centre Head" and not found:
					role = None  # the head label names one person
				if not re.search(r"[A-Za-z]", name) or fold(name) in seen:
					continue
				seen.add(fold(name))
				g["people"] += 1
				if who in ("Centre Head", "Branch Head"):
					g["heads"] += 1
				if not branch:
					continue
				person = {"name": name, "branch": branch, "role": who if who in DESIGNATIONS else None}
				if (branch, fold(name)) in here:
					g["already"] += 1
					already.append(person)
				else:
					g["add"] += 1
					add.append(person)
	if len(add) > MOST:
		frappe.throw(_("The list has more than {0} people; is it the right file?").format(MOST))
	return {"add": add, "already": already, "unknown": unknown, "groups": list(groups.values())}


def summary(result) -> dict:
	return {
		"groups": result["groups"],
		"add": len(result["add"]),
		"already": len(result["already"]),
		"unknown": result["unknown"],
		"branches": every_branch(),
	}
