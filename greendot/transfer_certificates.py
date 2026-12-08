# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Transfer certificates (TCs): issued from a child's page on /students, printed at /tc.

The certificate is the school's own printed form: 15 points, with the school's DISE code, the
admission number and the child's STS number at the top. The form comes filled in from what is saved
here (gender, parents, date of birth, date joined, class); the office checks it, adds what only they
know (STS number, caste, subjects, promotion) and issues it. Issuing numbers it on from the last TC
number, Entab's included (Parents from Entab saves those), keeps what was printed as a Transfer
Certificate, and takes the child off the class lists.
"""

from datetime import date

import frappe
from frappe import _
from frappe.utils import add_days, formatdate, getdate, in_words, today

from greendot.attendance import OFFICE_ROLES
from greendot.dashboard import can_see_fees
from greendot.fee_counter import dues_by_student
from greendot.parent_home import PLACEHOLDER_GUARDIAN, current_classes
from greendot.student_import import ADMISSION_FIELD
from greendot.students import (
	LEAVING_DAYS_AHEAD,
	certificate_printed,
	mark_left,
	note_change,
	student_doc,
)

DOCTYPE = "Transfer Certificate"  # students.certificate_printed
REASON = "Transfer certificate"  # students.LEAVING_REASONS
DISE_CODE = "29200404502"  # the school's UDISE code, printed on its TC form
# The school's form, in its order and words: the numbered points the form and the print use.
POINTS = (
	("pupil_name", "Name of Student"),
	("gender", "Gender"),
	("mother_name", "Name of Mother"),
	("father_name", "Name of Father"),
	("date_of_birth", "Date of Birth"),
	("nationality", "Nationality"),
	("caste", "Caste"),
	("first_admission", "Date of first admission to the School & Class"),
	("class_last_studied", "Class in which the student last studied"),
	("subjects", "Subjects Studied at the School"),
	("promotion", "Whether qualified for promotion to higher class? If YES, to which class"),
	("issued_on", "Date of issue of Transfer Certificate"),
	("conduct", "General Character and Conduct"),
	("reason", "Reason for leaving the school"),
	("remarks", "Any other remarks"),
)
# Also on the office's form, not numbered: the STS number prints at the top, the leaving date doesn't.
EXTRA = (("sts_number", "STS Number"), ("left_on", "Date struck off the rolls"))
DATES = ("date_of_birth", "left_on", "issued_on")
LONG = ("subjects", "remarks")  # a few lines each; the rest fit on one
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
		"extra": [{"field": f, "label": label} for f, label in EXTRA],
		"dates": DATES,
		"long": LONG,
		"needed": NEEDED,
		"values": prefill(s),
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


def prefill(s) -> dict:
	parents = parent_names(s.name)
	klass = current_classes([s.name]).get(s.name)
	program = (klass and frappe.db.get_value("Student Group", klass["group"], "program")) or last_program(
		s.name
	)
	day = today()
	return {
		"sts_number": "",
		"pupil_name": s.student_name,
		"gender": s.gender or "",
		"mother_name": parents.get("Mother") or "",
		"father_name": parents.get("Father") or "",
		"date_of_birth": str(s.date_of_birth) if s.date_of_birth else "",
		"nationality": "Indian",
		"caste": "",  # not brought over from Entab; the office writes it if the family wants it shown
		"first_admission": first_admission(s),
		"class_last_studied": class_in_words(program),
		"subjects": "",
		"promotion": "",
		"issued_on": day,
		"conduct": "Good",
		"reason": "Parent's request",
		"remarks": "",
		"left_on": str(s.date_of_leaving) if not s.enabled and s.date_of_leaving else day,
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
	for field, label in POINTS + EXTRA:
		limit = 500 if field in LONG else 140
		value = " ".join(str(values.get(field) or "").split())[:limit]
		if field in DATES:
			try:
				value = date.fromisoformat(value).isoformat() if value else None  # the form's date pickers
			except ValueError:
				frappe.throw(_("{0}: not a date.").format(label))
		out[field] = value
	missing = [label for field, label in POINTS + EXTRA if field in NEEDED and not out[field]]
	if missing:
		frappe.throw(_("Fill in: {0}.").format("; ".join(missing)))
	if getdate(out["issued_on"]) > getdate(today()):
		frappe.throw(_("The date of issue can't be in the future."))
	if getdate(out["left_on"]) > getdate(add_days(today(), LEAVING_DAYS_AHEAD)):
		frappe.throw(_("The leaving date can be at most a month ahead."))
	if s.joining_date and getdate(out["left_on"]) < getdate(s.joining_date):
		frappe.throw(_("The leaving date is before the child joined."))
	return out


# --- printing -----------------------------------------------------------------------------------


def print_points(doc) -> list[dict]:
	"""The 15 points as printed: dates as dd/mm/yyyy, the birthday in words too."""
	rows = []
	for field, label in POINTS:
		value = doc.get(field)
		if field in DATES and value:
			value = formatdate(value, "dd/MM/yyyy") + (
				f" ({date_in_words(value)})" if field == "date_of_birth" else ""
			)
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
		"sts_number": doc.sts_number,
		"dise_code": DISE_CODE,
		"pupil_name": doc.pupil_name,
		"student": doc.student,
		"points": print_points(doc),
		"long": sum(len(doc.get(f) or "") for f in LONG) > 300,  # printed smaller to stay on one page
	}
