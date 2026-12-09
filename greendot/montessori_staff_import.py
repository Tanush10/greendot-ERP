# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Bring Green Dot Montessori's staff in from the school's branch-wise staff list, on /montessori-staff.

The list ("Branch wise Teachers details") is one sheet with a column per branch: the branch's name at
the top ("Bellandur branch", "RK Township", "AECS BRANCH:"), then groups of cells with blank cells or
blank rows between them. A group headed by a role ("Centre head", "Ayah:") is people with that role;
a role and a name in one cell ("Centre Head: <name>") works too. A group headed by anything else is
a class, by the branch's own name for it ("Daisy:", "Bumble Bees"), and the people under it are that
class's teachers: each gets the role Teacher and the class on their page.

The list has names only, so each person is added with their branch, role and class. Their gender,
birthday, joining date and mobile are filled in on their page later (the mobile gives them a login).
Uploading shows what would change and changes nothing. Bringing it in adds who is missing, fills in
the role and class of people already on the staff who have none, and takes off staff entries named
after one of the list's classes that have no mobile and no login: an earlier version of this upload
took the class headings for people. It can be uploaded again. Only the director, the central admin
and the System Manager can do this.
"""

import re

import frappe
from frappe import _

from greendot.calendar_load import match_branch
from greendot.montessori_import import read_workbook
from greendot.montessori_staff import (
	CLASS_FIELD,
	DESIGNATIONS,
	LOGIN_FIELD,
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
	"""Add who is missing, fill in roles and classes, and take off class names taken for people."""
	check_import()
	result = plan(read_workbook(file))
	if not (result["add"] or result["update"] or result["remove"]):
		frappe.throw(_("The staff already match the list."))
	for p in result["add"]:
		doc = frappe.new_doc("Employee")
		first, _sep, last = p["name"].partition(" ")
		doc.update(
			{
				"first_name": first,
				"last_name": last or None,
				"branch": p["branch"],
				"designation": p["role"],
				CLASS_FIELD: p["classroom"],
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
	for p in result["update"]:
		ensure_designation(p["role"])
		frappe.db.set_value(
			"Employee", p["employee"], {"designation": p["role"], CLASS_FIELD: p["classroom"]}
		)
	for p in result["remove"]:
		take_off(p["employee"])
	done = {"added": len(result["add"]), "updated": len(result["update"]), "removed": len(result["remove"])}
	return done | summary(plan(read_workbook(file)))


def take_off(employee):
	"""Delete a staff entry that was a class name; if something already points at it, mark it left."""
	try:
		frappe.delete_doc("Employee", employee, ignore_permissions=True)
	except frappe.LinkExistsError:
		frappe.db.set_value(
			"Employee",
			employee,
			{
				"status": "Left",
				"relieving_date": frappe.utils.today(),
				"reason_for_leaving": "A class name from the staff list, not a person",
			},
		)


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


def groups_in(rows, start, column) -> list[list[str]]:
	"""The column's groups of cells under the branch name: runs of filled cells, split by a blank
	cell or a blank row (the workbook reader leaves blank rows out, so a gap in row numbers is one)."""
	groups, current, last = [], [], None
	for number, values in rows[start + 1 :]:
		value = values[column] if column < len(values) else None
		text = clean(value, 140) if value not in (None, "") else ""
		if (not text or (last is not None and number != last + 1)) and current:
			groups.append(current)
			current = []
		if text:
			current.append(text)
		last = number
	if current:
		groups.append(current)
	return groups


def people_of(group) -> tuple[str | None, list[tuple[str, str | None]]]:
	"""(class name or None, [(name, role)]) for one group of cells."""
	role, classroom, people = None, None, []
	for i, text in enumerate(group):
		found, rest = role_of(text)
		if found and not rest:
			role = found  # a role on its own names the role of the people under it
		elif found:
			people.append((rest, found))
		elif i == 0 and (len(group) > 1 or text.endswith(":")):
			classroom = class_name(text)  # any other heading is a class, with its teachers under it
			role = "Teacher"
		else:
			people.append((text, role))
	return classroom, people


def class_name(text) -> str:
	text = " ".join(text.rstrip(" :-").split())
	return text.title() if text.isupper() else text


def plan(sheets) -> dict:
	branches = every_branch()
	staff = frappe.get_all(
		"Employee",
		filters={STAFF_FLAG: 1, "status": "Active"},
		fields=["name", "employee_name", "branch", "designation", CLASS_FIELD, "cell_number", LOGIN_FIELD],
	)
	here = {(s.branch or "", fold(s.employee_name)): s for s in staff}
	add, already, update, remove, unknown, groups = [], [], [], [], [], {}
	for sheet in sheets:
		rows = sheet["rows"]
		for start, column, title in columns_of(rows):
			branch = match_branch(title.rstrip(":"), branches)
			g = groups.setdefault(
				title,
				{
					"title": title,
					"branch": branch,
					"people": 0,
					"add": 0,
					"already": 0,
					"heads": 0,
					"classes": 0,
				},
			)
			if not branch:
				unknown.append(title)
			seen, classes = set(), set()
			for group in groups_in(rows, start, column):
				classroom, people = people_of(group)
				if classroom:
					classes.add(fold(classroom))
					g["classes"] += 1
				for name, who in people:
					if not re.search(r"[A-Za-z]", name) or fold(name) in seen:
						continue
					seen.add(fold(name))
					g["people"] += 1
					if who in ("Centre Head", "Branch Head"):
						g["heads"] += 1
					if not branch:
						continue
					role = who if who in DESIGNATIONS else None
					person = {"name": name, "branch": branch, "role": role, "classroom": classroom}
					found = here.get((branch, fold(name)))
					if not found:
						g["add"] += 1
						add.append(person)
						continue
					g["already"] += 1
					already.append(person)
					if (role and not found.designation) or (classroom and not found.get(CLASS_FIELD)):
						update.append(
							person
							| {
								"employee": found.name,
								"role": found.designation or role,
								"classroom": found.get(CLASS_FIELD) or classroom,
							}
						)
			if branch:  # class names an earlier upload took for people, with no mobile or login since
				remove += [
					{"employee": s.name, "branch": branch}
					for (b, folded), s in here.items()
					if b == branch
					and folded in classes
					and folded not in seen
					and not s.cell_number
					and not s.get(LOGIN_FIELD)
				]
	if len(add) > MOST:
		frappe.throw(_("The list has more than {0} people; is it the right file?").format(MOST))
	return {
		"add": add,
		"already": already,
		"update": update,
		"remove": remove,
		"unknown": unknown,
		"groups": list(groups.values()),
	}


def summary(result) -> dict:
	return {
		"groups": result["groups"],
		"add": len(result["add"]),
		"already": len(result["already"]),
		"update": len(result["update"]),
		"remove": len(result["remove"]),
		"unknown": result["unknown"],
		"branches": every_branch(),
	}
