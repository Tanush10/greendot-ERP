# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Admissions, /enquiries: enquiries from the first call until the child is admitted.

The office notes each family that asks about admission (an Admission Enquiry): the child, the class
and year they want, the parent's name and mobile, and how they heard about the school. Each
enquiry has a status (New, Follow up, Visited, Admitted, Not joining), a next follow-up date, and
dated notes. The page puts the follow-ups due today, or overdue, at the top.

Admit makes the child a student in one step: the parent (reusing their record if a brother or sister
is already here, so the parent's login shows both children), the Student with the next admission
number, the enrolment in the class and year, and a place on the class list with the next roll
number. Admission numbers run per school year, from 001, in two series as Entab's do:
"001/GDIS/2027-28" for Grades 1-10 and "001/GDISM/2027-28" for Montessori. Numbers from 900 up
are a separate run in Entab's data, so the next number is suggested after the highest below 900;
the office can type another.

A child can be admitted for this school year or the next. Next year's Academic Year and classes
are created on the first admission into it, the same way create_school_structure makes them.
"""

import re

import frappe
from frappe import _
from frappe.utils import add_days, cint, formatdate, getdate, today, validate_email_address

from greendot.attendance import current_year, short_label
from greendot.leads import after_admit
from greendot.logins import LOGIN_DOMAIN, guardians_with_mobile, parse_mobile
from greendot.parent_home import PLACEHOLDER_GUARDIAN, current_classes, display_name
from greendot.parent_messages import sender_name
from greendot.school_structure import MONTESSORI, PROGRAM_ORDER, create_school_structure, school_classes
from greendot.student_import import ADMISSION_FIELD, ensure_student_customer_group, slug
from greendot.students import RELATIONS, age_on, check_office, note_change, put_in_group

ENQUIRY = "Admission Enquiry"
OPEN = ("New", "Follow up", "Visited")
ADMITTED, NOT_JOINING = "Admitted", "Not joining"
SOURCES = ("Walk-in", "Phone call", "Website", "Facebook / Instagram", "Referral", "Other")
FOLLOW_UP_STATUSES = (*OPEN, NOT_JOINING)
SEPARATE_RUN = 900  # admission numbers from here up are a separate run in Entab's data
AGES_AT_JOINING = range(1, 18)
LISTED = 300  # enquiries shown at once


# --- the page ---------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_page():
	check_office()
	return {
		"today": today(),
		"classes": [{"program": p, "label": program_label(p)} for p in PROGRAM_ORDER],
		"years": admission_years(),
		"sources": SOURCES,
		"relations": RELATIONS,
		"genders": frappe.get_all("Gender", pluck="name", order_by="name asc"),
		"counts": counts(),
	}


@frappe.whitelist(methods=["GET"])
def list_enquiries(view: str = "open", query: str = ""):
	check_office()
	filters = {
		"open": {"status": ["in", OPEN]},
		"admitted": {"status": ADMITTED},
		"not joining": {"status": NOT_JOINING},
	}.get(view, {})
	filters["branch"] = ["is", "not set"]  # Green Dot Montessori's are on /montessori-enquiries
	or_filters = None
	query = " ".join((query or "").split())
	if query:
		mobile = re.sub(r"\D", "", query)
		or_filters = {"child_name": ["like", f"%{query}%"], "parent_name": ["like", f"%{query}%"]}
		if len(mobile) >= 4:
			or_filters["mobile"] = ["like", f"%{mobile[-10:]}%"]
	rows = frappe.get_all(
		ENQUIRY,
		filters=filters,
		or_filters=or_filters,
		fields=["*"],
		order_by="creation desc",
		limit=LISTED,
	)
	if view == "open":
		# follow-ups due first, then the rest by date, then the newest without a date
		rows.sort(key=lambda r: (r.next_follow_up is None, r.next_follow_up or getdate(today())))
	return {"rows": [enquiry_row(r) for r in rows], "counts": counts()}


def counts() -> dict:
	ours = {"branch": ["is", "not set"]}
	by_status = dict(
		frappe.get_all(
			ENQUIRY,
			filters=ours,
			fields=["status", {"COUNT": "*", "as": "n"}],
			group_by="status",
			as_list=True,
		)
	)
	due = frappe.db.count(ENQUIRY, ours | {"status": ["in", OPEN], "next_follow_up": ["<=", today()]})
	return {
		"open": sum(by_status.get(s, 0) for s in OPEN),
		"due": due,
		"admitted": by_status.get(ADMITTED, 0),
		"not joining": by_status.get(NOT_JOINING, 0),
	}


def enquiry_row(r) -> dict:
	follow = getdate(r.next_follow_up) if r.next_follow_up else None
	now = getdate(today())
	is_open = r.status in OPEN
	return {
		"name": r.name,
		"child_name": r.child_name,
		"class_label": program_label(r.program),
		"program": r.program,
		"year": r.joining_year,
		"parent_name": r.parent_name,
		"relation": r.relation or "",
		"mobile": parse_mobile(r.mobile) or r.mobile,
		"email": r.email or "",
		"date_of_birth": str(r.date_of_birth) if r.date_of_birth else None,
		"dob_label": formatdate(r.date_of_birth, "d MMM yyyy") if r.date_of_birth else None,
		"gender": r.gender or "",
		"previous_school": r.previous_school or "",
		"source": r.source or "",
		"status": r.status,
		"next_follow_up": str(follow) if follow else None,
		"follow_up_label": follow_up_label(follow, now) if follow and is_open else None,
		"due": bool(is_open and follow and follow <= now),
		"asked": formatdate(r.creation, "d MMM yyyy"),
		"student": r.student,
		"admission_number": r.admission_number,
		"from_lead_manager": bool(r.get("lead_id")),
		"lead_status": r.get("lead_status") or "",
	}


def follow_up_label(day, now) -> str:
	if day == now:
		return _("Follow up today")
	if day < now:
		return _("Follow-up overdue, {0}").format(formatdate(day, "d MMM"))
	if day == getdate(add_days(now, 1)):
		return _("Follow up tomorrow")
	return _("Follow up {0}").format(formatdate(day, "d MMM"))


def program_label(program) -> str:
	""" "Grade 5", or "M-1 Caterpillar" for the Montessori classes."""
	return f"{program} {MONTESSORI[program]}" if program in MONTESSORI else program or ""


def admission_years() -> list[str]:
	"""This school year and the next: "2026-27", "2027-28"."""
	this = current_year()
	if not this:
		day = getdate(today())
		start = day.year if day.month >= 4 else day.year - 1
		this = year_name(start)
	return [this, year_after(this)]


def year_name(start: int) -> str:
	return f"{start}-{str(start + 1)[2:]}"


def year_after(name: str) -> str:
	return year_name(int(name[:4]) + 1)


# --- one enquiry ------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_enquiry(name: str):
	check_office()
	doc = enquiry_doc(name)
	row = enquiry_row(doc)
	row["notes"] = [line for line in (doc.notes or "").splitlines() if line.strip()]
	row["siblings"] = siblings(row["mobile"])
	if doc.status == ADMITTED and doc.student:
		group = frappe.db.get_value(
			"Student Group Student",
			{"student": doc.student, "active": 1, "parent": ["in", sections(doc.program, doc.joining_year)]},
			"parent",
		)
		row["admitted"] = {"student": doc.student, "class_label": short_label(group) if group else ""}
	elif doc.status != ADMITTED:
		row["admit"] = {
			"sections": [
				{"group": g, "label": short_label(g)} for g in sections(doc.program, doc.joining_year)
			],
			"admission_number": next_admission_number(doc.program, doc.joining_year),
			"joining_date": str(default_joining_date(doc.joining_year)),
		}
	return row


def enquiry_doc(name):
	if not frappe.db.exists(ENQUIRY, name):
		frappe.throw(_("No such enquiry."), frappe.DoesNotExistError)
	if frappe.db.get_value(ENQUIRY, name, "branch"):
		frappe.throw(_("That is a Green Dot Montessori enquiry, on the Montessori enquiries page."))
	return frappe.get_doc(ENQUIRY, name)


def siblings(mobile) -> list[dict]:
	"""Children already at the school whose parent has this number."""
	guardians = guardians_with_mobile(mobile) if parse_mobile(mobile) else []
	if not guardians:
		return []
	students = frappe.get_all(
		"Student",
		filters={
			"name": [
				"in",
				frappe.get_all(
					"Student Guardian",
					filters={"parenttype": "Student", "guardian": ["in", guardians]},
					pluck="parent",
				)
				or [""],
			],
			"enabled": 1,
		},
		fields=["name", "student_name"],
	)
	classes = current_classes([s.name for s in students])
	return [
		{
			"student": s.name,
			"name": display_name(s.student_name),
			"class_label": (classes.get(s.name) or {}).get("label") or "",
		}
		for s in students
	]


def sections(program, year) -> list[str]:
	return [group for p, _abbr, _section, group in school_classes(year) if p == program]


def series(program) -> str:
	return "GDISM" if program in MONTESSORI else "GDIS"


def next_admission_number(program, year) -> str:
	used = frappe.get_all(
		"Student", filters={ADMISSION_FIELD: ["like", f"%/{series(program)}/{year}"]}, pluck=ADMISSION_FIELD
	)
	numbers = [cint(n.split("/")[0]) for n in used if n.split("/")[0].isdigit()]
	below = [n for n in numbers if n < SEPARATE_RUN]
	return f"{(max(below) if below else 0) + 1:03d}/{series(program)}/{year}"


def year_dates(year):
	start = int(year[:4])
	return getdate(f"{start}-04-01"), getdate(f"{start + 1}-03-31")


def default_joining_date(year):
	start, end = year_dates(year)
	now = getdate(today())
	return now if start <= now <= end else start


# --- noting an enquiry ------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def save_enquiry(
	child_name: str,
	program: str,
	joining_year: str,
	parent_name: str,
	mobile: str,
	name=None,
	date_of_birth=None,
	gender=None,
	previous_school=None,
	relation=None,
	email=None,
	source=None,
	next_follow_up=None,
	note=None,
):
	"""A new enquiry, or corrections to one that isn't admitted yet."""
	check_office()
	child_name = " ".join((child_name or "").split())
	parent_name = " ".join((parent_name or "").split())
	if not child_name:
		frappe.throw(_("Type the child's name."))
	if not parent_name:
		frappe.throw(_("Type the parent's name."))
	number = parse_mobile(mobile)
	if not number:
		frappe.throw(_("{0} is not a 10-digit mobile number.").format(mobile or _("That")))
	if program not in PROGRAM_ORDER:
		frappe.throw(_("Choose the class they want."))
	if joining_year not in admission_years():
		frappe.throw(_("Choose this school year or the next."))
	email = (email or "").strip() or None
	if email and not validate_email_address(email):
		frappe.throw(_("{0} is not an email address.").format(email))
	dob = getdate(date_of_birth) if date_of_birth else None
	if dob:
		check_age(dob, joining_year)
	if gender and not frappe.db.exists("Gender", gender):
		frappe.throw(_("Choose the gender from the list."))

	if name:
		doc = enquiry_doc(name)
		if doc.status == ADMITTED:
			frappe.throw(
				_("{0} is admitted. Correct their details on the Students page.").format(doc.child_name)
			)
	else:
		same = frappe.db.get_value(
			ENQUIRY,
			{"mobile": number, "child_name": child_name, "status": ["in", OPEN]},
			"name",
		)
		if same:
			frappe.throw(_("{0} from this number is already on the list ({1}).").format(child_name, same))
		doc = frappe.new_doc(ENQUIRY)
	doc.update(
		{
			"child_name": child_name,
			"program": program,
			"joining_year": joining_year,
			"parent_name": parent_name,
			"mobile": number,
			"date_of_birth": dob,
			"gender": gender or None,
			"previous_school": (previous_school or "").strip()[:140] or None,
			"relation": relation if relation in RELATIONS else None,
			"email": email,
			"source": source if source in SOURCES else None,
			"next_follow_up": getdate(next_follow_up) if next_follow_up else doc.next_follow_up,
		}
	)
	if note and note.strip():
		add_note(doc, note)
	doc.flags.ignore_permissions = True
	doc.save() if name else doc.insert()
	return get_enquiry(doc.name)


@frappe.whitelist(methods=["POST"])
def follow_up(name: str, status: str, note=None, next_follow_up=None):
	"""Note a call or visit: the new status, what was said, and when to follow up next."""
	check_office()
	doc = enquiry_doc(name)
	if doc.status == ADMITTED:
		frappe.throw(_("{0} is already admitted.").format(doc.child_name))
	if status not in FOLLOW_UP_STATUSES:
		frappe.throw(_("Choose what happened."))
	day = getdate(next_follow_up) if next_follow_up and status != NOT_JOINING else None
	if day and day < getdate(today()):
		frappe.throw(_("The next follow-up can't be in the past."))
	if status == NOT_JOINING and not (note or "").strip():
		frappe.throw(_("Note why they aren't joining."))
	if status != doc.status:
		add_note(
			doc,
			_("{0} → {1}.").format(doc.status, status)
			+ (" " + note.strip() if note and note.strip() else ""),
		)
	elif note and note.strip():
		add_note(doc, note)
	doc.status = status
	doc.next_follow_up = day
	doc.flags.ignore_permissions = True
	doc.save()
	return get_enquiry(name)


def add_note(doc, text):
	text = " ".join(text.split())[:500]
	line = f"{formatdate(today(), 'd MMM yyyy')} · {sender_name(frappe.session.user)}: {text}"
	doc.notes = f"{doc.notes.rstrip()}\n{line}" if doc.notes else line


def check_age(dob, year):
	start, _end = year_dates(year)
	if age_on(dob, start) not in AGES_AT_JOINING and age_on(dob, getdate(today())) not in AGES_AT_JOINING:
		frappe.throw(
			_("That date of birth makes the child {0} years old. Check the year.").format(
				age_on(dob, getdate(today()))
			)
		)


# --- admitting --------------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def admit(
	name: str,
	student_group: str,
	admission_number: str,
	joining_date: str,
	date_of_birth: str,
	gender: str,
):
	"""Make the child a student: parent, Student, enrolment and class list, in one go."""
	check_office()
	doc = enquiry_doc(name)
	if doc.status == ADMITTED:
		frappe.throw(_("{0} is already admitted.").format(doc.child_name))
	year = doc.joining_year
	if student_group not in sections(doc.program, year):
		frappe.throw(_("Choose a section of {0} for {1}.").format(program_label(doc.program), year))
	admission_number = " ".join((admission_number or "").split())
	if not admission_number:
		frappe.throw(_("Type the admission number."))
	taken = frappe.db.get_value("Student", {ADMISSION_FIELD: admission_number}, "student_name")
	if taken:
		frappe.throw(
			_("Admission number {0} is already {1}'s.").format(admission_number, display_name(taken))
		)
	if not date_of_birth:
		frappe.throw(_("Type the child's date of birth."))
	dob = getdate(date_of_birth)
	check_age(dob, year)
	if not gender or not frappe.db.exists("Gender", gender):
		frappe.throw(_("Choose the child's gender."))
	joined = getdate(joining_date) if joining_date else default_joining_date(year)
	start, end = year_dates(year)
	if not start <= joined <= end:
		frappe.throw(
			_("The joining date must be in the {0} school year ({1} to {2}).").format(
				year, formatdate(start, "d MMM yyyy"), formatdate(end, "d MMM yyyy")
			)
		)

	make_year(year, student_group)
	guardian = parent_for(doc)
	student = make_student(doc, admission_number, dob, gender, joined, guardian)
	enroll(student, doc.program, year, student_group, joined)
	put_in_group(student, student_group)

	doc.update(
		{
			"status": ADMITTED,
			"student": student,
			"admission_number": admission_number,
			"date_of_birth": dob,
			"gender": gender,
			"next_follow_up": None,
		}
	)
	add_note(
		doc, _("Admitted to {0}, admission no. {1}.").format(short_label(student_group), admission_number)
	)
	doc.flags.ignore_permissions = True
	doc.save()
	note_change(student, _("Admitted from enquiry {0} to {1}.").format(doc.name, short_label(student_group)))
	after_admit(doc.name)
	return get_enquiry(name)


def make_year(year, student_group):
	"""Next year's Academic Year and classes, made on its first admission."""
	if frappe.db.exists("Student Group", student_group):
		return
	if not frappe.db.exists("Academic Year", year):
		start, end = year_dates(year)
		frappe.get_doc(
			{
				"doctype": "Academic Year",
				"academic_year_name": year,
				"year_start_date": start,
				"year_end_date": end,
			}
		).insert(ignore_permissions=True)
	create_school_structure(year, ignore_permissions=True)


def parent_for(doc) -> str:
	"""The parent's record: the one already saved for this number (a brother or sister is here), else new."""
	guardian = next(iter(guardians_with_mobile(doc.mobile)), None)
	if guardian:
		current = frappe.db.get_value("Guardian", guardian, "guardian_name") or ""
		if current.startswith(PLACEHOLDER_GUARDIAN):
			frappe.db.set_value("Guardian", guardian, "guardian_name", doc.parent_name)
			frappe.db.set_value("Student Guardian", {"guardian": guardian}, "guardian_name", doc.parent_name)
		return guardian
	return (
		frappe.get_doc(
			{
				"doctype": "Guardian",
				"guardian_name": doc.parent_name,
				"mobile_number": doc.mobile,
				"email_address": doc.email,
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


def make_student(doc, admission_number, dob, gender, joined, guardian) -> str:
	ensure_student_customer_group()
	student = frappe.get_doc(
		{
			"doctype": "Student",
			"first_name": doc.child_name,
			ADMISSION_FIELD: admission_number,
			# Frappe needs a unique email; a stand-in that can never receive mail, as the import makes.
			"student_email_id": f"{slug(admission_number)}@students.{LOGIN_DOMAIN}",
			"enabled": 1,
			"date_of_birth": dob,
			"joining_date": joined,
			"gender": gender,
			"guardians": [
				{
					"guardian": guardian,
					"guardian_name": frappe.db.get_value("Guardian", guardian, "guardian_name"),
					"relation": doc.relation or None,
				}
			],
		}
	)
	student.flags.ignore_permissions = True
	student.insert()
	return student.name


def enroll(student, program, year, student_group, joined):
	enrolment = frappe.get_doc(
		{
			"doctype": "Program Enrollment",
			"student": student,
			"program": program,
			"academic_year": year,
			"student_batch_name": frappe.db.get_value("Student Group", student_group, "batch"),
			"enrollment_date": joined,
		}
	)
	enrolment.flags.ignore_permissions = True
	enrolment.insert()
	enrolment.submit()
	# enrolling sets the joining date to the year's start; keep the day they really join
	frappe.db.set_value("Student", student, "joining_date", joined)
