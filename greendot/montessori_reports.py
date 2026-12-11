# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori's Observational Progress Report, at /montessori-reports.

The report is the school's Word template (montessori_activities.py has its activities). Each child
has one report per school year, kept up as the year goes on: the class's two teachers tick, for
each activity, Presented, Memory Exercise (sensorial only) and Has Mastered, and write their notes.
Every tick is saved as it is made. Printing it at any time (a term's end, the year's end) gives the
report as it stands, on that day's date.

The attendance on the report comes from the class register (montessori_attendance): working days are
the days the register was taken, from the child's joining (or the year's start) to the report date.
The teachers can type other numbers in instead.

The printed report (/montessori-report-print) is laid out like the Word template, page by page. The
cover picture and the signatures are not part of the app: the director uploads them here, and
without them the cover has the title only and the signature lines are left for signing by hand.

Who: the class's two teachers, and the heads of its branch (montessori_attendance.check_class).
"""

import base64
import json
import re

import frappe
from frappe import _
from frappe.utils import cint, formatdate, getdate, today

from greendot.attendance import academic_years_on, class_students, current_year, short_label
from greendot.montessori import BRANCH_FIELD, DIRECTOR, branches
from greendot.montessori import can_open as can_open_dashboard
from greendot.montessori_activities import (
	COLUMN_LABELS,
	FOOTNOTE,
	KEY,
	SIGNATURES,
	TAGLINE,
	TITLE,
	WRITTEN,
	all_keys,
	layout,
)
from greendot.montessori_attendance import can_open as can_mark
from greendot.montessori_attendance import (
	check_class,
	class_rows,
	is_head,
	teachers_of,
)
from greendot.uploads import shrink_image

DOCTYPE = "Montessori Progress Report"
SETTINGS = "Montessori Report Settings"
TEXT_FIELDS = {
	"notes_practical": 2000,
	"notes_sensorial": 2000,
	"notes_language": 2000,
	"notes_arithmetic": 2000,
	"art_music_stories": 3000,
	"general_remarks": 3000,
	"guides": 140,
}
PICTURES = {
	"cover": "cover_picture",
	"principal": "principal_signature",
	"coordinator": "coordinator_signature",
}
PICTURE_TYPES = {"jpg", "jpeg", "png", "webp"}
MAX_PICTURE_MB = 5


def check_open():
	if not can_mark():
		frappe.throw(
			_("Progress reports are for Green Dot Montessori's teachers and heads."), frappe.PermissionError
		)


def can_set_pictures() -> bool:
	return bool({"System Manager", DIRECTOR} & set(frappe.get_roles()))


# --- the classes ------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_page():
	"""The classes this person writes reports for, with how far their reports have got."""
	check_open()
	year = current_year()
	head = is_head()
	groups = class_rows(year, branches())
	if not head:
		user = frappe.session.user
		groups = [g for g in groups if user in (g.class_teacher, g.gd_second_teacher)]
	names = [g.name for g in groups] or [""]
	strength = dict(
		frappe.get_all(
			"Student Group Student",
			filters={"parent": ["in", names], "parenttype": "Student Group", "active": 1},
			fields=["parent", {"COUNT": "*", "as": "n"}],
			group_by="parent",
			as_list=True,
		)
	)
	progress = {}
	for r in frappe.get_all(
		DOCTYPE,
		filters={"student_group": ["in", names], "academic_year": year},
		fields=["student_group", "finished"],
	):
		p = progress.setdefault(r.student_group, {"started": 0, "finished": 0})
		p["started"] += 1
		p["finished"] += r.finished
	return {
		"year": year,
		"head": head,
		"dashboard": can_open_dashboard(),
		"classes": [
			{
				"student_group": g.name,
				"label": g.program,
				"branch": g.branch,
				"teachers": g.teachers,
				"children": strength.get(g.name, 0),
				**progress.get(g.name, {"started": 0, "finished": 0}),
			}
			for g in groups
		],
		"pictures": pictures() if can_set_pictures() else None,
	}


@frappe.whitelist(methods=["GET"])
def get_class(student_group):
	info = check_class(student_group)
	reports = {
		r.student: r
		for r in frappe.get_all(
			DOCTYPE,
			filters={
				"academic_year": info.academic_year,
				"student": ["in", [s["student"] for s in class_students(student_group)] or [""]],
			},
			fields=["name", "student", "marks", "finished", "modified"],
		)
	}
	total = len(all_keys())
	children = []
	for s in class_students(student_group):
		r = reports.get(s["student"])
		marks = load_marks(r.marks) if r else {}
		children.append(
			{
				"student": s["student"],
				"name": s["student_name"],
				"roll": s["roll"],
				"presented": sum(1 for v in marks.values() if "p" in v),
				"mastered": sum(1 for v in marks.values() if "h" in v),
				"total": total,
				"finished": bool(r and r.finished),
				"updated": formatdate(r.modified, "d MMM") if r else None,
			}
		)
	return {
		"student_group": student_group,
		"label": info.program,
		"branch": info.get(BRANCH_FIELD),
		"year": info.academic_year,
		"teachers": teachers_of(info),
		"children": children,
	}


# --- one child's report -----------------------------------------------------------------------


def load_marks(text) -> dict:
	try:
		marks = json.loads(text or "{}")
	except ValueError:
		return {}
	return marks if isinstance(marks, dict) else {}


def child_in_class(student, student_group):
	if student not in {s["student"] for s in class_students(student_group)}:
		frappe.throw(_("That child isn't in {0}.").format(short_label(student_group)), frappe.PermissionError)


def report_for(student, student_group, info, create=True):
	"""The child's report for the class's school year, made the first time it's opened."""
	name = frappe.db.get_value(DOCTYPE, {"student": student, "academic_year": info.academic_year})
	if name:
		values = {"student_group": student_group, "branch": info.get(BRANCH_FIELD)}
		current = frappe.db.get_value(DOCTYPE, name, list(values), as_dict=True)
		if any(current[k] != v for k, v in values.items()):  # the child has moved class
			frappe.db.set_value(DOCTYPE, name, values, update_modified=False)
		return frappe.get_doc(DOCTYPE, name)
	if not create:
		return None
	doc = frappe.get_doc(
		{
			"doctype": DOCTYPE,
			"student": student,
			"academic_year": info.academic_year,
			"student_group": student_group,
			"branch": info.get(BRANCH_FIELD),
			"guides": " and ".join(teachers_of(info)) or None,
			"marks": "{}",
		}
	)
	doc.insert(ignore_permissions=True)
	return doc


def check_report(report):
	"""The report and its class, if this person may write it."""
	group = frappe.db.get_value(DOCTYPE, report, "student_group")
	if not group:
		frappe.throw(_("That report wasn't found."), frappe.DoesNotExistError)
	info = check_class(group)
	return frappe.get_doc(DOCTYPE, report), info


def register_attendance(doc, info) -> dict:
	"""From the class register: the days it was taken, and the days this child was there, from the
	child's joining (or the year's start) to the report date."""
	from greendot.montessori_attendance import child_attendance

	year_start = frappe.db.get_value("Academic Year", info.academic_year, "year_start_date")
	joined = frappe.db.get_value("Student", doc.student, "joining_date")
	start = max(getdate(year_start), getdate(joined)) if joined else getdate(year_start)
	end = getdate(doc.report_date or today())
	if end < start:
		return {"working_days": 0, "attended": 0}
	return child_attendance(doc.student, doc.student_group, start, end)


def report_data(doc, info) -> dict:
	auto = register_attendance(doc, info)
	typed = bool(doc.attendance_typed)
	return {
		"report": doc.name,
		"student": doc.student,
		"name": doc.student_name or frappe.db.get_value("Student", doc.student, "student_name"),
		"student_group": doc.student_group,
		"class_label": info.program,
		"branch": info.get(BRANCH_FIELD),
		"academic_year": doc.academic_year,
		"report_date": str(doc.report_date) if doc.report_date else None,
		"report_date_label": formatdate(doc.report_date or today(), "d MMMM yyyy"),
		"guides": doc.guides or " and ".join(teachers_of(info)),
		"marks": load_marks(doc.marks),
		"finished": bool(doc.finished),
		"has_photo": bool(frappe.db.get_value("Student", doc.student, "image")),
		**{f: doc.get(f) or "" for f in TEXT_FIELDS if f != "guides"},
		"attendance_typed": typed,
		"working_days": doc.working_days if typed else auto["working_days"],
		"days_attended": doc.days_attended if typed else auto["attended"],
		"register": auto,
		"updated": frappe.utils.format_datetime(doc.modified, "d MMM, h:mm a") if doc.name else None,
		"updated_by": frappe.utils.get_fullname(doc.modified_by) if doc.name else None,
	}


@frappe.whitelist(methods=["POST"])  # POST: the first opening makes the report
def get_report(student, student_group):
	info = check_class(student_group)
	child_in_class(student, student_group)
	doc = report_for(student, student_group, info)
	return {"report": report_data(doc, info), "layout": layout(), "labels": COLUMN_LABELS}


@frappe.whitelist(methods=["POST"])
def save_mark(report, key, value=""):
	"""One activity's ticks: `value` holds p (presented), m (memory exercise), h (has mastered)."""
	doc, _info = check_report(report)
	allowed = all_keys()
	if key not in allowed:
		frappe.throw(_("Unknown activity: {0}").format(key))
	value = "".join(c for c in "pmh" if c in (value or "") and c in allowed[key])
	marks = load_marks(doc.marks)
	if value:
		marks[key] = value
	else:
		marks.pop(key, None)
	frappe.db.set_value(DOCTYPE, doc.name, "marks", json.dumps(marks, sort_keys=True))
	return {"key": key, "value": value}


@frappe.whitelist(methods=["POST"])
def save_fields(report, values):
	"""The written parts, the report date, the guides, the attendance and Finished."""
	doc, info = check_report(report)
	values = frappe.parse_json(values) if isinstance(values, str) else values or {}
	changes = {}
	for field, value in values.items():
		if field in TEXT_FIELDS:
			lines = (value or "").strip()[: TEXT_FIELDS[field]].splitlines()
			# so that a box fits on its printed page
			most = 34 if field in ("general_remarks", "art_music_stories") else 20
			changes[field] = "\n".join(lines[:most]).strip() or None
		elif field == "report_date":
			day = getdate(value) if value else None
			if day and info.academic_year not in academic_years_on(day):
				frappe.throw(_("The report date must be in the {0} school year.").format(info.academic_year))
			changes[field] = day
		elif field in ("working_days", "days_attended"):
			number = cint(value)
			if number < 0 or number > 366:
				frappe.throw(_("Type a number of days between 0 and 366."))
			changes[field] = number
		elif field in ("attendance_typed", "finished"):
			changes[field] = 1 if value in (1, "1", True, "true") else 0
	if changes.get("working_days") is not None and changes.get("days_attended") is not None:
		if changes["days_attended"] > changes["working_days"]:
			frappe.throw(_("The days the child attended can't be more than the working days."))
	if changes:
		frappe.db.set_value(DOCTYPE, doc.name, changes)
	doc.reload()
	return report_data(doc, info)


# --- printing ---------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def print_data(report=None, student_group=None):
	"""One report, or a whole class's (children without a report yet print with empty boxes)."""
	if report:
		doc, info = check_report(report)
		reports = [report_data(doc, info)]
	elif student_group:
		info = check_class(student_group)
		reports = []
		for s in class_students(student_group):
			doc = report_for(s["student"], student_group, info, create=False)
			if not doc:
				doc = frappe.get_doc(
					{
						"doctype": DOCTYPE,
						"student": s["student"],
						"student_name": s["student_name"],
						"academic_year": info.academic_year,
						"student_group": student_group,
						"marks": "{}",
					}
				)
				doc.name = None
			reports.append(report_data(doc, info))
	else:
		frappe.throw(_("Choose a report or a class."))
	return {
		"reports": reports,
		"layout": layout(),
		"labels": COLUMN_LABELS,
		"key": KEY,
		"footnote": FOOTNOTE,
		"title": TITLE,
		"tagline": TAGLINE,
		"written": [
			{"field": f, "banner": b, "title": t, "color": c, "hint": h} for f, b, t, c, h in WRITTEN
		],
		"signatures": SIGNATURES,
		"pictures": {k: bool(v) for k, v in settings_values().items()},
	}


@frappe.whitelist(methods=["GET"])
def photo(student):
	"""The child's photo for the report, from their profile."""
	check_open()
	branch = frappe.db.get_value("Student", student, BRANCH_FIELD)
	if not branch or branch not in branches():
		frappe.throw(_("That child isn't in your branch."), frappe.PermissionError)
	url = frappe.db.get_value("Student", student, "image")
	name = url and frappe.db.get_value("File", {"file_url": url, "attached_to_name": student})
	if not name:
		frappe.throw(_("No photo."), frappe.DoesNotExistError)
	send(frappe.get_doc("File", name))


@frappe.whitelist(methods=["GET"])
def picture(kind):
	"""The cover picture or a signature, for printing."""
	check_open()
	url = settings_values().get(kind)
	name = url and frappe.db.get_value("File", {"file_url": url, "attached_to_doctype": SETTINGS})
	if not name:
		frappe.throw(_("Not set."), frappe.DoesNotExistError)
	send(frappe.get_doc("File", name))


def send(f):
	frappe.local.response.update(
		{
			"type": "download",
			"filename": f.file_name,
			"filecontent": f.get_content(),
			"display_content_as": "inline",
		}
	)


# --- the cover picture and the signatures (the director) --------------------------------------


def settings_values() -> dict:
	return {k: frappe.db.get_single_value(SETTINGS, field) for k, field in PICTURES.items()}


def pictures() -> dict:
	return {k: bool(v) for k, v in settings_values().items()}


@frappe.whitelist(methods=["POST"])
def upload_picture(kind, filename, data):
	if not can_set_pictures():
		frappe.throw(_("Only the director sets the report's pictures."), frappe.PermissionError)
	if kind not in PICTURES:
		frappe.throw(_("Choose which picture this is."))
	filename = re.sub(r"[\\/:*?\"<>|]+", " ", " ".join((filename or "").split()))[-100:]
	if filename.rsplit(".", 1)[-1].lower() not in PICTURE_TYPES:
		frappe.throw(_("Upload a JPG, PNG or WEBP picture."))
	try:
		content = base64.b64decode((data or "").split(",", 1)[-1], validate=True)
	except Exception:
		frappe.throw(_("That file couldn't be read. Try again."))
	filename, content = shrink_image(filename, content, 2400)  # printed across an A4 page
	if not content or len(content) > MAX_PICTURE_MB * 1024 * 1024:
		frappe.throw(_("Pictures can be at most {0} MB.").format(MAX_PICTURE_MB))
	remove(kind)
	f = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"{kind} - {filename}",
			"attached_to_doctype": SETTINGS,
			"attached_to_name": SETTINGS,
			"attached_to_field": PICTURES[kind],
			"is_private": 1,
			"content": content,
		}
	)
	f.flags.ignore_permissions = True
	f.insert()
	frappe.db.set_single_value(SETTINGS, PICTURES[kind], f.file_url)
	return pictures()


@frappe.whitelist(methods=["POST"])
def remove_picture(kind):
	if not can_set_pictures():
		frappe.throw(_("Only the director sets the report's pictures."), frappe.PermissionError)
	if kind not in PICTURES:
		frappe.throw(_("Choose which picture this is."))
	remove(kind)
	return pictures()


def remove(kind):
	url = settings_values().get(kind)
	if url:
		for name in frappe.get_all(
			"File", filters={"file_url": url, "attached_to_doctype": SETTINGS}, pluck="name"
		):
			frappe.delete_doc("File", name, ignore_permissions=True)
	frappe.db.set_single_value(SETTINGS, PICTURES[kind], None)
