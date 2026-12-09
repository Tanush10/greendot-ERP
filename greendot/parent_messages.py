# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Messages to parents on WhatsApp: birthday wishes, absence messages and fee reminders.

The office taps a button on /overview and WhatsApp opens (the app on a phone, WhatsApp Web on a
computer) with the message typed out to the parent's number, ready to send. Once WhatsApp sending
is set up (greendot.whatsapp), the same tap sends it from the school's own number instead. Each is
logged as a Parent Message, so the rest of the office sees "Sent by Ravi, 9:14 am" and nobody sends
it twice.

- Absence: a child marked Absent today (not On leave), from the overview's absent list. Office only.
- Fee reminder: a child who owes fees, from the overview's "Who still owes" list. Accounts and the
  principal (whoever sees fees).
- Birthday: see greendot.birthdays.
"""

import re
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import flt, format_datetime, formatdate, get_fullname, getdate, now_datetime, today

from greendot.attendance import OFFICE_ROLES
from greendot.parent_home import display_name, parent_contacts

MESSAGE = "Parent Message"
BIRTHDAY, ABSENCE, FEE_REMINDER = "Birthday", "Absence", "Fee reminder"
SCHOOL_NAME = "Green Dot International School"


def whatsapp_url(mobile, text) -> str:
	return f"https://wa.me/91{mobile}?text={quote(text)}"


def record(kind, students, day, mobile, amount=None) -> dict:
	for student in students:
		frappe.get_doc(
			{
				"doctype": MESSAGE,
				"kind": kind,
				"student": student,
				"day": day,
				"mobile": mobile,
				"amount": amount,
			}
		).insert(ignore_permissions=True)
	return {"sent_by": sender_name(frappe.session.user), "sent_at": sent_label(now_datetime())}


def sent_messages(kind, students, days) -> dict:
	"""{(student, day, mobile): {by, at, label}}: the latest logged message of each."""
	if not students or not days:
		return {}
	rows = frappe.get_all(
		MESSAGE,
		filters={"kind": kind, "student": ["in", list(students)], "day": ["in", list(days)]},
		fields=["student", "day", "mobile", "owner", "creation"],
		order_by="creation asc",
	)
	names = {}
	result = {}
	for r in rows:
		if r.owner not in names:
			names[r.owner] = sender_name(r.owner)
		result[(r.student, getdate(r.day), r.mobile)] = {
			"by": names[r.owner],
			"at": r.creation,
			"label": sent_label(r.creation),
		}
	return result


def last_messages(kind, students) -> dict:
	"""{student: "Reminded 3 Dec by Lakshmi"}: the latest message of this kind to each child's parents."""
	if not students:
		return {}
	rows = frappe.get_all(
		MESSAGE,
		filters={"kind": kind, "student": ["in", list(students)]},
		fields=["student", "owner", "creation"],
		order_by="creation desc",
	)
	result = {}
	for r in rows:
		if r.student not in result:
			result[r.student] = {
				"by": sender_name(r.owner),
				"label": sent_label(r.creation),
				"date": formatdate(r.creation, "d MMM yyyy"),
			}
	return result


def sent_label(when) -> str:
	"""9:14 am today; 7 Dec, 9:14 am before."""
	same_day = getdate(when) == getdate(today())
	return format_datetime(when, "h:mm a" if same_day else "d MMM, h:mm a")


def sender_name(user) -> str:
	return display_name(get_fullname(user)).split(" ")[0] or user


def check_parent_number(student, mobile):
	numbers = {c["mobile"] for c in parent_contacts([student]).get(student, [])}
	if mobile not in numbers:
		frappe.throw(_("That isn't a parent's number for this child."))


def rupees(amount) -> str:
	"""₹12,50,000: Indian grouping, whole rupees."""
	digits = str(round(flt(amount)))
	if len(digits) > 3:
		digits = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", digits[:-3]) + "," + digits[-3:]
	return "₹" + digits


# --- absence ----------------------------------------------------------------------------------


def can_message_absences() -> bool:
	return bool(OFFICE_ROLES & set(frappe.get_roles()))


def absence_text(name, class_label, day) -> str:
	return (
		f"Dear Parent, {name} of {class_label} is marked absent today, {formatdate(day, 'EEEE d MMMM')}. "
		f"If you weren't expecting this, please let the school know.\n{SCHOOL_NAME}"
	)


@frappe.whitelist(methods=["POST"])
def log_absence(student: str, mobile: str):
	"""Record that an absence message was opened in WhatsApp for this child, to this number."""
	if not can_message_absences():
		frappe.throw(_("Only the school office can message parents."), frappe.PermissionError)
	absent = frappe.db.exists(
		"Student Attendance", {"student": student, "date": today(), "status": "Absent", "docstatus": 1}
	)
	if not absent:
		frappe.throw(_("That child isn't marked absent today. Reload the page."))
	check_parent_number(student, mobile)
	from greendot import whatsapp

	if whatsapp.is_on(whatsapp.ABSENCE):  # sent from the school's number, not opened in WhatsApp
		from greendot.whatsapp_auto import absence_params

		school, branch = whatsapp.school_of(student)
		group = frappe.db.get_value(
			"Student Attendance", absent, ["student_group", "student_name"], as_dict=True
		)
		from greendot.attendance import short_label

		whatsapp.queue(
			whatsapp.ABSENCE,
			mobile,
			absence_params(
				display_name(group.student_name),
				short_label(group.student_group or ""),
				today(),
				school,
				branch,
			),
			student=student,
			school=school,
			branch=branch,
		)
		return whatsapp.sent_by()
	return record(ABSENCE, [student], today(), mobile)


# --- fee reminders ----------------------------------------------------------------------------


def reminder_text(name, class_label, amount, oldest, overdue, school=SCHOOL_NAME) -> str:
	who = f"{name} ({class_label})" if class_label else name
	when = (
		f"has been due since {formatdate(oldest, 'd MMMM yyyy')}"
		if overdue
		else f"is due on {formatdate(oldest, 'd MMMM yyyy')}"
	)
	return (
		f"Dear Parent, a gentle reminder from {school}: {rupees(amount)} in fees for {who} {when}. "
		"Please pay at the school office at the earliest. If you have already paid, please ignore this "
		"message. Thank you."
	)


def reminder(name, class_label, mobile, amount, oldest, overdue_amount, school=SCHOOL_NAME) -> dict | None:
	"""The reminder for one child in the dues list: WhatsApp link to the first parent's number."""
	if not mobile or not oldest:
		return None
	return {
		"mobile": mobile,
		"url": whatsapp_url(
			mobile, reminder_text(name, class_label, amount, oldest, flt(overdue_amount) > 0, school)
		),
	}


@frappe.whitelist(methods=["POST"])
def log_reminder(student: str, mobile: str):
	"""Record that a fee reminder was opened in WhatsApp for this child, to this number."""
	from greendot.dashboard import can_see_fees, student_dues

	branch = frappe.db.get_value("Student", student, "gd_branch")
	if branch:  # Green Dot Montessori: its fee staff, for their branches
		from greendot.montessori_fees import fee_branches

		allowed = branch in fee_branches()
	else:
		allowed = can_see_fees()
	if not allowed:
		frappe.throw(_("Only accounts and the principal can send fee reminders."), frappe.PermissionError)
	owed = student_dues([student])
	if not owed:
		frappe.throw(_("Nothing is owed for this child now. Reload the page."))
	check_parent_number(student, mobile)
	from greendot import whatsapp

	if whatsapp.is_on(whatsapp.FEE_REMINDER):  # sent from the school's number
		from greendot.parent_home import current_classes
		from greendot.whatsapp_auto import reminder_params

		school, branch = whatsapp.school_of(student)
		name = display_name(frappe.db.get_value("Student", student, "student_name"))
		label = (current_classes([student]).get(student) or {}).get("label")
		whatsapp.queue(
			whatsapp.FEE_REMINDER,
			mobile,
			reminder_params(name, label, owed[0].amount, owed[0].oldest, school, branch),
			student=student,
			school=school,
			branch=branch,
			amount=flt(owed[0].amount),
		)
		return whatsapp.sent_by()
	return record(FEE_REMINDER, [student], today(), mobile, amount=flt(owed[0].amount))
