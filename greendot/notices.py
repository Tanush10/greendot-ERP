# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""School notices, posted by the office at /notices and shown to parents on /parent.

A notice goes to the whole school or to chosen classes, with an optional photo or PDF (a
circular). Parents see it from the day it is posted until its "show until" date, two weeks
unless the office picks another.
"""

import json

import frappe
from frappe import _
from frappe.utils import add_days, cint, cstr, formatdate, get_fullname, getdate, today

from greendot.attendance import is_office, short_label
from greendot.homework import class_rows, current_classes, plain
from greendot.uploads import attach, is_image, read_upload

NOTICE = "School Notice"
DEFAULT_DAYS = 14
MAX_DAYS = 180


def check_office():
	if not is_office():
		frappe.throw(_("Only the school office can post notices."), frappe.PermissionError)


@frappe.whitelist()
def get_page():
	check_office()
	return {
		"name": get_fullname(frappe.session.user),
		"classes": class_rows(frappe.session.user),
		"today": today(),
		"show_until_default": add_days(today(), DEFAULT_DAYS),
		"latest": add_days(today(), MAX_DAYS),
		"recent": recent_notices(),
	}


@frappe.whitelist(methods=["POST"])
def post(title: str, message: str, whole_school=1, classes=None, show_until: str | None = None):
	check_office()
	title, message = cstr(title).strip(), cstr(message).strip()
	classes = list(dict.fromkeys(json.loads(classes) if isinstance(classes, str) else classes or []))
	whole_school = cint(whole_school)
	if not title:
		frappe.throw(_("Write a title."))
	if len(title) > 120:
		frappe.throw(_("Please keep the title short."))
	if not message:
		frappe.throw(_("Write the notice."))
	if len(message) > 5000:
		frappe.throw(_("The notice is too long. Please keep it under 5,000 characters."))
	if not whole_school:
		if not classes:
			frappe.throw(_("Choose the classes, or send it to the whole school."))
		valid = {g.name for g in current_classes()}
		unknown = [c for c in classes if c not in valid]
		if unknown:
			frappe.throw(_("Not a class this year: {0}").format(", ".join(unknown)))
	until = getdate(show_until) if show_until else getdate(add_days(today(), DEFAULT_DAYS))
	if not (getdate(today()) <= until <= getdate(add_days(today(), MAX_DAYS))):
		frappe.throw(_("'Show until' must be between today and {0} days from now.").format(MAX_DAYS))

	upload = read_upload()
	doc = frappe.get_doc(
		{
			"doctype": NOTICE,
			"title": title,
			"message": message,
			"posted_on": today(),
			"show_until": until,
			"whole_school": whole_school,
			"classes": [] if whole_school else [{"student_group": c} for c in classes],
		}
	).insert(ignore_permissions=True)  # the office was checked above
	if upload:
		attach(upload, NOTICE, doc.name)
	return {"name": doc.name}


@frappe.whitelist(methods=["POST"])
def delete(name: str):
	check_office()
	if frappe.db.exists(NOTICE, name):
		frappe.delete_doc(NOTICE, name, ignore_permissions=True)
	return {"deleted": 1}


def recent_notices() -> list[dict]:
	rows = frappe.get_all(
		NOTICE,
		filters={"posted_on": [">=", add_days(today(), -60)]},
		fields=["name", "title", "message", "posted_on", "show_until", "whole_school", "attachment", "owner"],
		order_by="posted_on desc, creation desc",
		limit=100,
	)
	classes = notice_classes([r.name for r in rows])
	now = getdate(today())
	return [
		{
			"name": r.name,
			"title": plain(r.title),
			"message": plain(r.message),
			"posted_on": formatdate(r.posted_on, "EEE d MMM"),
			"show_until": formatdate(r.show_until, "EEE d MMM") if r.show_until else None,
			"showing": not r.show_until or getdate(r.show_until) >= now,
			"for": "Whole school" if r.whole_school else ", ".join(classes.get(r.name, [])),
			"attachment": r.attachment,
			"by": get_fullname(r.owner),
		}
		for r in rows
	]


def notices_for_class(student_group) -> list[dict]:
	"""What a parent sees: notices showing today, for the whole school or the child's class.
	Green Dot Montessori's children get their own school's circulars instead (montessori_circulars)."""
	if student_group and frappe.db.get_value("Student Group", student_group, "gd_branch"):
		return []
	now = today()
	for_class = frappe.get_all(
		f"{NOTICE} Class",
		filters={"parenttype": NOTICE, "student_group": student_group or ""},
		pluck="parent",
	)
	rows = frappe.get_all(
		NOTICE,
		filters={"posted_on": ["<=", now], "show_until": [">=", now]},
		or_filters={"whole_school": 1, "name": ["in", for_class or [""]]},
		fields=["title", "message", "posted_on", "attachment"],
		order_by="posted_on desc, creation desc",
		limit=10,
	)
	return [
		{
			"title": plain(r.title),
			"message": plain(r.message),
			"posted_on": formatdate(r.posted_on, "d MMM"),
			"attachment": r.attachment,
			"is_image": is_image(r.attachment),
		}
		for r in rows
	]


def notice_classes(names) -> dict:
	out = {}
	for row in frappe.get_all(
		f"{NOTICE} Class",
		filters={"parenttype": NOTICE, "parent": ["in", names or [""]]},
		fields=["parent", "student_group"],
		order_by="idx asc",
	):
		out.setdefault(row.parent, []).append(short_label(row.student_group))
	return out
