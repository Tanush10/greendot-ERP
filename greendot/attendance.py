# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Daily attendance, ticked by the class teacher on their phone at /attendance.

Each class (Student Group) has a Class Teacher field. That teacher sees only their own class, starts
with everyone Present, taps the absent students and saves. They can fix the last week; anything older
goes through the office. Office staff see every class and which ones have not been marked yet.

Records are Education's own Student Attendance documents, so its reports and the parent portal show
them. Changing a saved day cancels the old record and amends it, which keeps the history.
"""

import json
import re

import frappe
from frappe import _
from frappe.utils import date_diff, format_datetime, getdate, strip_html, today

from greendot.school_structure import PROGRAM_ORDER

CLASS_TEACHER_FIELD = "class_teacher"
TEACHER_ROLE = "Teacher"
OFFICE_ROLES = {"System Manager", "Academics User", "Education Manager"}
TEACHER_DAYS_BACK = 7
STATUSES = ("Present", "Absent", "Leave")
# Green Dot Montessori's classes and children have a branch; the International School's pages leave them out.
INTERNATIONAL = {"gd_branch": ["is", "not set"]}
MONTESSORI_COMPANY = "Green Dot Montessori"  # its own books and holiday list (montessori_company.py)


@frappe.whitelist()
def get_classes(date: str | None = None):
	"""The classes this user may mark, each with its attendance for the date."""
	date = getdate(date or today())
	office = is_office()
	filters = {
		"disabled": 0,
		"group_based_on": "Batch",
		"academic_year": ["in", academic_years_on(date)],
		**INTERNATIONAL,
	}
	if not office:
		filters[CLASS_TEACHER_FIELD] = frappe.session.user

	groups = frappe.get_all("Student Group", filters=filters, fields=["name", "program", CLASS_TEACHER_FIELD])
	groups.sort(key=lambda g: (school_order(g.program), natural_key(g.name)))
	names = [g.name for g in groups]
	strength = count_by(
		"Student Group Student",
		{"parent": ["in", names], "parenttype": "Student Group", "active": 1},
		"parent",
	)
	marked = {}
	for row in frappe.get_all(
		"Student Attendance",
		filters={"student_group": ["in", names], "date": date, "docstatus": 1},
		fields=["student_group", "status", {"COUNT": "*", "as": "count"}],
		group_by="student_group, status",
	):
		marked.setdefault(row.student_group, {})[row.status] = row.count

	teachers = {g[CLASS_TEACHER_FIELD] for g in groups if g[CLASS_TEACHER_FIELD]}
	teacher_names = dict(
		frappe.get_all(
			"User", filters={"name": ["in", list(teachers)]}, fields=["name", "full_name"], as_list=True
		)
	)
	classes = [
		{
			"student_group": g.name,
			"label": short_label(g.name),
			"class_teacher": teacher_names.get(g[CLASS_TEACHER_FIELD]),
			"strength": strength.get(g.name, 0),
			"counts": marked.get(g.name, {}),
		}
		for g in groups
	]
	return {
		"date": str(date),
		"today": today(),
		"holiday": holiday_on(date),
		"office": office,
		"days_back": None if office else TEACHER_DAYS_BACK,
		"classes": classes,
	}


@frappe.whitelist()
def get_class_attendance(student_group: str, date: str | None = None):
	"""The class register for one day: every student, with the status saved so far, and birthdays."""
	from greendot.birthdays import class_birthdays  # birthdays builds on this module

	date = check_can_mark(student_group, date)
	saved = dict(
		frappe.get_all(
			"Student Attendance",
			filters={"student_group": student_group, "date": date, "docstatus": 1},
			fields=["student", "status"],
			as_list=True,
		)
	)
	last = frappe.get_all(
		"Student Attendance",
		filters={"student_group": student_group, "date": date, "docstatus": 1},
		fields=["modified", "modified_by"],
		order_by="modified desc",
		limit=1,
	)
	return {
		"student_group": student_group,
		"label": short_label(student_group),
		"date": str(date),
		"holiday": holiday_on(date),
		"students": [{**s, "status": saved.get(s["student"])} for s in class_students(student_group)],
		"saved_at": format_datetime(last[0].modified, "d MMM, h:mm a") if last else None,
		"saved_by": frappe.utils.get_fullname(last[0].modified_by) if last else None,
		"birthdays": class_birthdays(student_group, date),
	}


@frappe.whitelist(methods=["POST"])
def save_class_attendance(student_group: str, date: str, absent=None, leave=None):
	"""Save a day's register. Students not listed as absent or on leave are present."""
	date = check_can_mark(student_group, date)
	if holiday := holiday_on(date):
		frappe.throw(_("{0} is a holiday ({1}). There is no attendance to mark.").format(date, holiday))

	absent, leave = set(as_list(absent)), set(as_list(leave))
	students = class_students(student_group)
	unknown = (absent | leave) - {s["student"] for s in students}
	if unknown:
		frappe.throw(
			_("These students are not in {0}: {1}").format(student_group, ", ".join(sorted(unknown)))
		)

	counts = dict.fromkeys(STATUSES, 0)
	for s in students:
		status = "Absent" if s["student"] in absent else "Leave" if s["student"] in leave else "Present"
		counts[status] += 1
		set_status(s["student"], student_group, date, status)
	return counts


def set_status(student, student_group, date, status):
	existing = frappe.db.get_value(
		"Student Attendance",
		{"student": student, "student_group": student_group, "date": date, "docstatus": 1},
		["name", "status"],
		as_dict=True,
	)
	if existing and existing.status == status:
		return
	if existing:
		old = frappe.get_doc("Student Attendance", existing.name)
		old.flags.ignore_permissions = True
		old.cancel()
	# The teacher's right to mark this class was checked in check_can_mark.
	doc = frappe.get_doc(
		{
			"doctype": "Student Attendance",
			"student": student,
			"student_group": student_group,
			"date": date,
			"status": status,
			"amended_from": existing.name if existing else None,
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	doc.submit()


def check_can_mark(student_group, date):
	"""The class teacher may mark their class for the last week; the office may mark any class, any day."""
	date = getdate(date or today())
	if not frappe.db.exists("Student Group", student_group):
		frappe.throw(_("Class {0} not found.").format(student_group), frappe.DoesNotExistError)
	if date > getdate(today()):
		frappe.throw(_("Attendance can't be marked for a future date."))
	if is_office():
		return date
	if frappe.db.get_value("Student Group", student_group, CLASS_TEACHER_FIELD) != frappe.session.user:
		frappe.throw(_("You are not the class teacher of {0}.").format(student_group), frappe.PermissionError)
	if date_diff(today(), date) > TEACHER_DAYS_BACK:
		frappe.throw(
			_("Teachers can change the last {0} days only. Ask the office to change older days.").format(
				TEACHER_DAYS_BACK
			)
		)
	return date


def class_students(student_group):
	return frappe.get_all(
		"Student Group Student",
		filters={"parent": student_group, "parenttype": "Student Group", "active": 1},
		fields=["student", "student_name", "group_roll_number as roll"],
		order_by="group_roll_number asc, student_name asc",
	)


def holiday_on(date) -> str | None:
	from education.education.doctype.student_attendance.student_attendance import get_holiday_list

	description = frappe.db.get_value(
		"Holiday", {"parent": get_holiday_list(), "holiday_date": date}, "description"
	)
	return strip_html(description or "").strip() or ("Holiday" if description is not None else None)


def montessori_company() -> str | None:
	"""Green Dot Montessori's company, once it is made (it has its own holiday list)."""
	return MONTESSORI_COMPANY if frappe.db.exists("Company", MONTESSORI_COMPANY) else None


def student_company(student) -> str | None:
	"""The company whose holiday list a child follows: Montessori's for a Montessori branch's child,
	else None (the school's)."""
	return montessori_company() if frappe.db.get_value("Student", student, "gd_branch") else None


def holidays_between(start, end, company=None) -> dict:
	"""{date: {description, weekly_off}} from a company's holiday list (the school's if none is given;
	Green Dot Montessori has its own); none if it isn't set up."""
	company = (
		company or frappe.defaults.get_global_default("company") or frappe.db.get_value("Company", {}, "name")
	)
	holiday_list = company and frappe.get_cached_value("Company", company, "default_holiday_list")
	if not holiday_list:
		return {}
	rows = frappe.get_all(
		"Holiday",
		filters={"parent": holiday_list, "holiday_date": ["between", [start, end]]},
		fields=["holiday_date", "description", "weekly_off"],
	)
	return {
		getdate(r.holiday_date): {
			"description": re.sub(r"<[^>]+>", "", r.description or "").strip() or "Holiday",
			"weekly_off": r.weekly_off,
		}
		for r in rows
	}


def academic_years_on(date) -> list[str]:
	return frappe.get_all(
		"Academic Year",
		filters={"year_start_date": ["<=", date], "year_end_date": [">=", date]},
		pluck="name",
	) or [""]


def current_year() -> str | None:
	"""The academic year today falls in, e.g. "2026-27"; None if none is set up."""
	return academic_years_on(today())[0] or None


def is_office(user=None) -> bool:
	return bool(OFFICE_ROLES & set(frappe.get_roles(user)))


# --- who may read a class ----------------------------------------------------------------------
# The Teacher role can read Student Groups (install.py), which Education's own checks need when a
# teacher saves attendance. These two hooks narrow that to the classes they are class teacher of.


def is_teacher_only(user) -> bool:
	roles = set(frappe.get_roles(user))
	return TEACHER_ROLE in roles and not OFFICE_ROLES & roles


def montessori_branches(user) -> list[str] | None:
	"""For someone with a Green Dot Montessori role (and no office role): the Montessori branches
	whose classes they may read. None for everyone else."""
	from greendot.montessori import ROLES as MONTESSORI_ROLES
	from greendot.montessori import branches

	roles = set(frappe.get_roles(user))
	if not set(MONTESSORI_ROLES) & roles or ({"System Manager"} | OFFICE_ROLES) & roles:
		return None
	return branches(user)


def student_group_permission(doc, ptype=None, user=None, debug=False):
	"""`has_permission` hook for Student Group: an International School teacher reads their own
	classes, Montessori staff their branches' classes (someone can be both)."""
	user = user or frappe.session.user
	teacher, montessori = is_teacher_only(user), montessori_branches(user)
	if not teacher and montessori is None:
		return True  # no objection: the usual role permissions decide (these hooks can only deny)
	return bool(
		(teacher and doc.get(CLASS_TEACHER_FIELD) == user)
		or (montessori is not None and doc.get("gd_branch") in montessori)
	)


def student_group_query(user=None, doctype=None):
	"""`permission_query_conditions` hook for Student Group lists."""
	user = user or frappe.session.user
	teacher, montessori = is_teacher_only(user), montessori_branches(user)
	allowed = []
	if teacher:
		allowed.append(f"`tabStudent Group`.`{CLASS_TEACHER_FIELD}` = {frappe.db.escape(user)}")
	if montessori is not None:
		values = ", ".join(frappe.db.escape(b) for b in montessori) or "''"
		allowed.append(f"`tabStudent Group`.`gd_branch` in ({values})")
	return " or ".join(f"({a})" for a in allowed) if allowed else ""


def short_label(student_group) -> str:
	"""'Grade 5-A (2026-27)' -> 'Grade 5-A'."""
	return re.sub(r"\s*\([^)]*\)$", "", student_group)


def school_order(program) -> int:
	"""Montessori first, then Grade 1 to 10; anything else last."""
	return PROGRAM_ORDER.index(program) if program in PROGRAM_ORDER else len(PROGRAM_ORDER)


def natural_key(text):
	"""Sort Grade 2 before Grade 10."""
	return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]


def count_by(doctype, filters, field):
	return dict(
		frappe.get_all(
			doctype,
			filters=filters,
			fields=[field, {"COUNT": "*", "as": "count"}],
			group_by=field,
			as_list=True,
		)
	)


def as_list(value):
	if not value:
		return []
	if isinstance(value, str):
		value = json.loads(value)
	return list(value)
