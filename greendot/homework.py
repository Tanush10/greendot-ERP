# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Homework, posted by teachers from their phone at /homework and shown to parents on /parent.

Any teacher may post for any class, since subject teachers set homework for classes they aren't
class teacher of; their own class comes first in the list. The same homework can go to several
classes at once (5-A, 5-B and 5-C), with an optional photo of the worksheet or a PDF. Teachers
can delete what they posted; the office can delete anything. There is no approval step.
"""

import html
import json

import frappe
from frappe import _
from frappe.utils import add_days, cstr, formatdate, get_fullname, getdate, today

from greendot.attendance import (
	CLASS_TEACHER_FIELD,
	INTERNATIONAL,
	OFFICE_ROLES,
	TEACHER_ROLE,
	current_year,
	holidays_between,
	is_office,
	natural_key,
	school_order,
	short_label,
)
from greendot.uploads import attach, is_image, read_upload

HOMEWORK = "Homework"
COMMON_SUBJECTS = [
	"English", "Hindi", "Kannada", "Mathematics", "Science", "Social Science", "EVS",
	"Computer Science", "General Knowledge", "Art", "Music",
]  # fmt: skip
RECENT_DAYS = 14
MAX_DAYS_AHEAD = 60


def check_can_post():
	if not (set(frappe.get_roles()) & (OFFICE_ROLES | {TEACHER_ROLE})):
		frappe.throw(_("Only teachers and the office can post homework."), frappe.PermissionError)


@frappe.whitelist()
def get_page():
	"""Everything the /homework page needs: the classes, subjects, and what was posted lately."""
	check_can_post()
	user = frappe.session.user
	return {
		"name": get_fullname(user),
		"office": is_office(),
		"teacher": TEACHER_ROLE in frappe.get_roles(),
		"classes": class_rows(user),
		"subjects": subjects(user),
		"today": today(),
		"due_default": str(next_school_day()),
		"latest_due": str(add_days(today(), MAX_DAYS_AHEAD)),
		"recent": recent_posts(user),
	}


@frappe.whitelist(methods=["POST"])
def post(classes, subject: str, details: str, due_date: str | None = None):
	"""Post the same homework to one or more classes, with the uploaded file if there is one."""
	check_can_post()
	classes = list(dict.fromkeys(json.loads(classes) if isinstance(classes, str) else classes or []))
	subject, details = cstr(subject).strip(), cstr(details).strip()
	if not classes:
		frappe.throw(_("Choose at least one class."))
	if not subject:
		frappe.throw(_("Write the subject."))
	if len(subject) > 60:
		frappe.throw(_("Please keep the subject short."))
	if not details:
		frappe.throw(_("Write the homework."))
	if len(details) > 3000:
		frappe.throw(_("The homework is too long. Please keep it under 3,000 characters."))
	valid = {g.name for g in current_classes()}
	unknown = [c for c in classes if c not in valid]
	if unknown:
		frappe.throw(_("Not a class this year: {0}").format(", ".join(unknown)))
	due = getdate(due_date) if due_date else None
	if due and not (getdate(today()) <= due <= getdate(add_days(today(), MAX_DAYS_AHEAD))):
		frappe.throw(_("The due date must be between today and {0} days from now.").format(MAX_DAYS_AHEAD))

	upload = read_upload()
	for student_group in classes:
		doc = frappe.get_doc(
			{
				"doctype": HOMEWORK,
				"student_group": student_group,
				"subject": subject,
				"details": details,
				"given_on": today(),
				"due_date": due,
			}
		).insert(ignore_permissions=True)  # who may post was checked above
		if upload:
			attach(upload, HOMEWORK, doc.name)
	return {"posted": len(classes)}


@frappe.whitelist(methods=["POST"])
def delete(names):
	"""Delete homework posted by mistake: your own, or anyone's for the office."""
	check_can_post()
	names = json.loads(names) if isinstance(names, str) else names or []
	office = is_office()
	for name in names:
		owner = frappe.db.get_value(HOMEWORK, name, "owner")
		if not owner:
			continue
		if owner != frappe.session.user and not office:
			frappe.throw(_("You can delete only homework you posted."), frappe.PermissionError)
		frappe.delete_doc(HOMEWORK, name, ignore_permissions=True)  # its attachment goes with it
	return {"deleted": len(names)}


# --- for the page and for parents ---------------------------------------------------------------


def current_classes() -> list[dict]:
	"""This year's classes, in school order."""
	groups = frappe.get_all(
		"Student Group",
		filters={"group_based_on": "Batch", "academic_year": current_year() or "", "disabled": 0, **INTERNATIONAL},
		fields=["name", "program", "batch", CLASS_TEACHER_FIELD],
	)
	groups.sort(key=lambda g: (school_order(g.program), natural_key(g.name)))
	return groups


def class_rows(user) -> list[dict]:
	"""Classes grouped by grade, for the page's class picker: Grade 5 → A, B, C."""
	rows = {}
	for g in current_classes():
		label = short_label(g.name)
		section = g.batch or label
		program = g.program or label
		rows.setdefault(program, []).append(
			{
				"student_group": g.name,
				"label": label,
				"section": section,
				"mine": g[CLASS_TEACHER_FIELD] == user,
			}
		)
	return [{"program": program, "classes": classes} for program, classes in rows.items()]


def subjects(user) -> list[str]:
	used = frappe.get_all(
		HOMEWORK, filters={"owner": user}, pluck="subject", order_by="creation desc", limit=40
	)
	return list(dict.fromkeys([*map(plain, used), *COMMON_SUBJECTS]))


def recent_posts(user) -> list[dict]:
	"""Homework from the last two weeks: the teacher's own, or everyone's for the office. The same
	homework sent to several classes is shown once, with all its classes."""
	filters = {"given_on": [">=", add_days(today(), -RECENT_DAYS)]}
	if not is_office():
		filters["owner"] = user
	rows = frappe.get_all(
		HOMEWORK,
		filters=filters,
		fields=["name", "student_group", "subject", "details", "given_on", "due_date", "attachment", "owner"],
		order_by="given_on desc, creation desc",
		limit=300,
	)
	posts = {}
	for r in rows:
		key = (r.owner, r.subject, r.details, r.given_on, r.due_date)
		post = posts.setdefault(
			key,
			{
				"names": [],
				"classes": [],
				"subject": plain(r.subject),
				"details": plain(r.details),
				"given_on": nice_date(r.given_on),
				"due": nice_date(r.due_date) if r.due_date else None,
				"attachment": r.attachment,
				"by": get_fullname(r.owner),
				"mine": r.owner == user,
			},
		)
		post["names"].append(r.name)
		post["classes"].append(short_label(r.student_group))
	for post in posts.values():
		post["classes"].sort(key=natural_key)
	return list(posts.values())


def plain(value) -> str:
	"""Text as the teacher typed it. Frappe cleans any text with < or > in it when saving, so the office's
	screens can't run a script someone typed in; that turns "&" into "&amp;". The pages here show text as
	text (escaped), so undo it for them."""
	return html.unescape(value or "")


def homework_for_class(student_group) -> list[dict]:
	"""What a parent sees: homework given in the last week, and anything due from today on."""
	start = add_days(today(), -7)
	rows = frappe.get_all(
		HOMEWORK,
		filters={"student_group": student_group},
		or_filters={"given_on": [">=", start], "due_date": [">=", today()]},
		fields=["name", "subject", "details", "given_on", "due_date", "attachment"],
		order_by="given_on desc, creation desc",
		limit=40,
	)
	days = {}
	for r in rows:
		days.setdefault(r.given_on, []).append(
			{
				"subject": plain(r.subject),
				"details": plain(r.details),
				"due": nice_date(r.due_date) if r.due_date else None,
				"attachment": r.attachment,
				"is_image": is_image(r.attachment),
			}
		)
	return [{"day": day_label(day), "items": items} for day, items in days.items()]


def next_school_day(after=None):
	day = getdate(after or today())
	holidays = holidays_between(add_days(day, 1), add_days(day, 15))
	for _i in range(15):
		day = getdate(add_days(day, 1))
		if day not in holidays:
			return day
	return getdate(add_days(after or today(), 1))


def nice_date(value) -> str:
	return formatdate(value, "EEE d MMM")


def day_label(value) -> str:
	day = getdate(value)
	now = getdate(today())
	if day == now:
		return "Today"
	if day == getdate(add_days(now, -1)):
		return "Yesterday"
	return formatdate(day, "EEEE d MMMM")
