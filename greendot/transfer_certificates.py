# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Transfer certificates (TCs): issued from a child's page on /students, printed at /tc.

The certificate follows the CBSE transfer certificate's 24 points until the school's own form is copied.
The form comes filled in from what is saved here (parents, date joined, date of birth, class, fees,
attendance); the office checks it, adds what only they know (subjects, last examination, conduct) and
issues it. Issuing numbers it on from the last TC number, Entab's included (Parents from Entab saves
those), keeps what was printed as a Transfer Certificate, and takes the child off the class lists.
"""

from datetime import date

import frappe
from frappe import _
from frappe.utils import add_days, flt, formatdate, getdate, in_words, today

from greendot.attendance import OFFICE_ROLES
from greendot.dashboard import can_see_fees
from greendot.fee_counter import INVOICE, dues_by_student
from greendot.parent_home import PLACEHOLDER_GUARDIAN, current_classes
from greendot.student_import import ADMISSION_FIELD
from greendot.students import (
	LEAVING_DAYS_AHEAD,
	attendance_this_year,
	certificate_printed,
	mark_left,
	note_change,
	student_doc,
)

DOCTYPE = "Transfer Certificate"  # students.certificate_printed
REASON = "Transfer certificate"  # students.LEAVING_REASONS
DATES = ("date_of_birth", "applied_on", "left_on", "issued_on")
NUMBERS = ("working_days", "days_present")
LONG = ("subjects", "activities", "remarks")  # a few lines each; the rest fit on one
# The 24 points of the CBSE transfer certificate, in its order: the form and the print use these.
POINTS = (
	("pupil_name", "Name of pupil"),
	("mother_name", "Mother's name"),
	("father_name", "Father's or guardian's name"),
	("nationality", "Nationality"),
	("category", "Whether the pupil belongs to SC / ST / OBC"),
	("first_admission", "Date of first admission in the school, with class"),
	("date_of_birth", "Date of birth as in the admission register (in figures and words)"),
	("class_last_studied", "Class in which the pupil last studied (in figures and words)"),
	("last_exam", "School or board annual examination last taken, with result"),
	("failed", "Whether failed; if so, once or twice in the same class"),
	("subjects", "Subjects studied"),
	("promotion", "Whether qualified for promotion to the higher class; if so, to which class"),
	("dues_paid_up_to", "Month up to which the pupil has paid school dues"),
	("concession", "Any fee concession availed of; if so, its nature"),
	("working_days", "Total working days in the academic session"),
	("days_present", "Total working days the pupil was present"),
	("ncc", "Whether NCC cadet, Boy Scout or Girl Guide (give details)"),
	("activities", "Games played or extra-curricular activities taken part in"),
	("conduct", "General conduct"),
	("applied_on", "Date of application for the certificate"),
	("left_on", "Date the pupil's name was struck off the rolls"),
	("issued_on", "Date of issue of the certificate"),
	("reason", "Reason for leaving the school"),
	("remarks", "Any other remarks"),
)
NEEDED = ("pupil_name", "left_on", "issued_on", "reason")
ORDINALS = (
	"First Second Third Fourth Fifth Sixth Seventh Eighth Ninth Tenth Eleventh Twelfth Thirteenth "
	"Fourteenth Fifteenth Sixteenth Seventeenth Eighteenth Nineteenth Twentieth Twenty-first "
	"Twenty-second Twenty-third Twenty-fourth Twenty-fifth Twenty-sixth Twenty-seventh Twenty-eighth "
	"Twenty-ninth Thirtieth Thirty-first"
).split()


def check_office():
	if not OFFICE_ROLES & set(frappe.get_roles()):
		frappe.throw(_("Transfer certificates are for the school office."), frappe.PermissionError)


# --- endpoints ----------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_form(student: str):
	"""The certificate filled in from what is saved, and what to check before issuing it."""
	check_office()
	s = student_doc(student)
	issued = None if s.enabled else certificate_printed(student, s.leaving_certificate_number)
	owed = dues_by_student([student]).get(student, 0)
	return {
		"points": [{"field": f, "label": label} for f, label in POINTS],
		"dates": DATES,
		"numbers": NUMBERS,
		"needed": NEEDED,
		"values": prefill(s, owed),
		"number": next_number(),
		"issued": issued,
		"left_with": None if s.enabled else s.leaving_certificate_number,
		"owed": owed if can_see_fees() else bool(owed),
	}


@frappe.whitelist(methods=["POST"])
def issue(student: str, values, despite_dues=0):
	"""Number and keep the certificate, and take the child off the class lists; returns its print link."""
	check_office()
	s = student_doc(student)
	if not s.enabled and s.leaving_certificate_number:
		frappe.throw(
			_("This child already has TC number {0}. Print it again instead.").format(
				s.leaving_certificate_number
			)
		)
	if dues_by_student([student]).get(student, 0) > 0 and not int(despite_dues or 0):
		frappe.throw(_("Fees are still owed. Take them at the fee counter first, or issue the TC anyway."))
	values = clean(values, s)

	doc = frappe.get_doc({"doctype": DOCTYPE, "student": student, **values})
	doc.admission_number = s.get(ADMISSION_FIELD)
	for _attempt in range(3):  # two people issuing at the same moment get different numbers
		doc.certificate_number = next_number()
		try:
			doc.insert(ignore_permissions=True)
			break
		except frappe.DuplicateEntryError:
			frappe.db.rollback()
	else:
		frappe.throw(_("Could not number the certificate. Please try again."))

	number = str(doc.certificate_number)
	if s.enabled:
		mark_left(student, values["left_on"], REASON, number, values["reason"])
	else:
		frappe.db.set_value(
			"Student",
			student,
			{"leaving_certificate_number": number, "date_of_leaving": values["left_on"]},
		)
		note_change(student, _("TC number {0} issued.").format(number))
	return {"name": doc.name, "number": doc.certificate_number, "url": f"/tc?name={doc.name}"}


# --- filling it in ------------------------------------------------------------------------------


def prefill(s, owed) -> dict:
	parents = parent_names(s.name)
	klass = current_classes([s.name]).get(s.name)
	program = (klass and frappe.db.get_value("Student Group", klass["group"], "program")) or last_program(
		s.name
	)
	attendance = attendance_this_year(s.name)
	day = today()
	left_on = str(s.date_of_leaving) if not s.enabled and s.date_of_leaving else day
	return {
		"pupil_name": s.student_name,
		"mother_name": parents.get("Mother") or "",
		"father_name": parents.get("Father") or "",
		"nationality": "Indian",
		"category": "",
		"first_admission": first_admission(s),
		"date_of_birth": str(s.date_of_birth) if s.date_of_birth else "",
		"class_last_studied": class_in_words(program),
		"last_exam": "",
		"failed": "No",
		"subjects": "",
		"promotion": "",
		"dues_paid_up_to": "" if owed else formatdate(left_on, "MMMM yyyy"),  # nothing owed up to leaving
		"concession": concession(s.name),
		"working_days": attendance.get("marked") or "",
		"days_present": attendance.get("present") if attendance.get("marked") else "",
		"ncc": "No",
		"activities": "",
		"conduct": "Good",
		"applied_on": day,
		"left_on": left_on,
		"issued_on": day,
		"reason": "Parent's request",
		"remarks": "",
	}


def parent_names(student) -> dict:
	"""{"Father": name, "Mother": name}, as saved (Entab's capitals), from the child's first such links."""
	names = {}
	for link in frappe.get_all(
		"Student Guardian",
		filters={"parenttype": "Student", "parent": student, "relation": ["in", ["Father", "Mother"]]},
		fields=["relation", "guardian_name"],
		order_by="idx asc",
	):
		if link.guardian_name and not link.guardian_name.startswith(PLACEHOLDER_GUARDIAN):
			names.setdefault(link.relation, link.guardian_name)
	return names


def first_admission(s) -> str:
	"""The date the child joined, with the class, where the first enrolment here is from that year."""
	if not s.joining_date:
		return ""
	joined = getdate(s.joining_date)
	text = formatdate(joined, "dd/MM/yyyy")
	first = frappe.get_all(
		"Program Enrollment",
		filters={"student": s.name, "docstatus": 1},
		fields=["program", "academic_year"],
		order_by="enrollment_date asc",
		limit=1,
	)
	if first:
		start, end = frappe.db.get_value(
			"Academic Year", first[0].academic_year, ["year_start_date", "year_end_date"]
		) or (None, None)
		if start and end and getdate(start) <= joined <= getdate(end):
			text += ", " + class_in_words(first[0].program)
	return text


def last_program(student) -> str | None:
	rows = frappe.get_all(
		"Program Enrollment",
		filters={"student": student, "docstatus": 1},
		pluck="program",
		order_by="enrollment_date desc",
		limit=1,
	)
	return rows[0] if rows else None


def class_in_words(program) -> str:
	"""Grade 5 -> "Grade 5 (Fifth)"; Montessori classes as they are."""
	if not program:
		return ""
	number = program.removeprefix("Grade ").strip()
	if number.isdigit() and 1 <= int(number) <= 12:
		return f"{program} ({ORDINALS[int(number) - 1]})"
	return program


def date_in_words(day) -> str:
	"""12 March 2014 -> "Twelfth March Two Thousand Fourteen"."""
	day = getdate(day)
	year = in_words(day.year).replace(" and ", " ").title()
	return f"{ORDINALS[day.day - 1]} {formatdate(day, 'MMMM')} {year}"


def concession(student) -> str:
	given = flt(
		frappe.db.sql(
			f"""select sum(discount_amount) from `tab{INVOICE}`
			where docstatus = 1 and student = %s and discount_amount > 0""",
			student,
		)[0][0]
	)
	return f"Yes, ₹{given:,.0f}" if given else "No"


def next_number() -> int:
	"""One more than the highest TC number so far: Entab's (saved on the students) and ours."""
	numbers = [
		int(n)
		for n in frappe.get_all(
			"Student",
			filters={"leaving_certificate_number": ["is", "set"]},
			pluck="leaving_certificate_number",
		)
		if str(n).strip().isdigit()
	]
	numbers += frappe.get_all(DOCTYPE, pluck="certificate_number")
	return max(numbers, default=0) + 1


def clean(values, s) -> dict:
	"""The office's form, checked: known points only, dates that make sense."""
	values = frappe.parse_json(values) if isinstance(values, str) else values
	if not isinstance(values, dict):
		frappe.throw(_("The certificate's details are missing."))
	out = {}
	for field, label in POINTS:
		limit = 500 if field in LONG else 140
		value = " ".join(str(values.get(field) or "").split())[:limit]
		if field in DATES:
			try:
				value = date.fromisoformat(value).isoformat() if value else None  # the form's date pickers
			except ValueError:
				frappe.throw(_("{0}: not a date.").format(label))
		elif field in NUMBERS:
			value = int(value) if value.isdigit() else None
		out[field] = value
	missing = [label for field, label in POINTS if field in NEEDED and not out[field]]
	if missing:
		frappe.throw(_("Fill in: {0}.").format("; ".join(missing)))
	if getdate(out["issued_on"]) > getdate(today()):
		frappe.throw(_("The date of issue can't be in the future."))
	if getdate(out["left_on"]) > getdate(add_days(today(), LEAVING_DAYS_AHEAD)):
		frappe.throw(_("The leaving date can be at most a month ahead."))
	if out["applied_on"] and getdate(out["applied_on"]) > getdate(out["issued_on"]):
		frappe.throw(_("The application can't be after the date of issue."))
	if s.joining_date and getdate(out["left_on"]) < getdate(s.joining_date):
		frappe.throw(_("The leaving date is before the child joined."))
	return out


# --- printing -----------------------------------------------------------------------------------


def print_points(doc) -> list[dict]:
	"""The 24 points as printed: dates as dd/mm/yyyy, the birthday in words too."""
	rows = []
	for field, label in POINTS:
		value = doc.get(field)
		if field in DATES and value:
			value = formatdate(value, "dd/MM/yyyy") + (
				f" ({date_in_words(value)})" if field == "date_of_birth" else ""
			)
		elif field in NUMBERS:
			value = "" if value in (None, "") else str(value)
		rows.append({"label": label, "value": value or ""})
	return rows


def print_context(name) -> dict:
	"""What /tc prints: the certificate as it was issued."""
	check_office()
	if not name or not frappe.db.exists(DOCTYPE, name):
		frappe.throw(_("No such transfer certificate."), frappe.DoesNotExistError)
	doc = frappe.get_doc(DOCTYPE, name)
	return {
		"number": doc.certificate_number,
		"admission_number": doc.admission_number,
		"pupil_name": doc.pupil_name,
		"student": doc.student,
		"points": print_points(doc),
		"long": sum(len(doc.get(f) or "") for f in LONG) > 220,  # printed smaller to stay on one page
	}
