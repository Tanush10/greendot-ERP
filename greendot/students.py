# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The office's Students page, /students: find a child, see everything about them, keep it right.

Search by name, admission number or a parent's mobile, or open a class. A child's page shows their
class and roll number, date of birth, parents (and whether they have a login), brothers and sisters,
attendance this year and, for those who see fees, what is owed. From there the office can:

- correct the child's details: name, date of birth, gender, address, roll number;
- correct a parent's name, relation, mobile or email, add the other parent, or remove a wrong link.
  A parent is shared by brothers and sisters, so a change shows for all of them;
- move the child to another section of the same class;
- mark the child as left (transfer certificate, dropped out), or undo that.

Changes are written field by field rather than through Student.save(): saving a Student also renames
its fee Customer, which the office's role may not touch. Each change is noted in a sentence on the
child's timeline (an Info comment), so Desk and this page show who changed what and when.
"""

import html
import re

import frappe
from frappe import _
from frappe.utils import (
	add_days,
	cint,
	escape_html,
	formatdate,
	get_fullname,
	getdate,
	pretty_date,
	strip_html,
	today,
	validate_email_address,
)

from greendot.attendance import INTERNATIONAL, OFFICE_ROLES, current_year, short_label
from greendot.dashboard import can_see_fees, class_order
from greendot.fee_counter import COUNTER_ROLES, dues_by_student, find_students
from greendot.logins import guardians_with_mobile, parse_mobile
from greendot.parent_home import PLACEHOLDER_GUARDIAN, current_classes, display_name
from greendot.parent_portal import INVOICE, PARENT_ROLE
from greendot.student_import import ADMISSION_FIELD

RELATIONS = ("Father", "Mother", "Others")
LEAVING_REASONS = ("Transfer certificate", "Dropped out", "Other")
AGES = range(1, 22)  # a pupil's believable age in years
ADDRESS_FIELDS = ("address_line_1", "address_line_2", "city", "pincode")
LEAVING_DAYS_AHEAD = 31  # a TC may be dated for the end of the month
DETAIL_LABELS = {
	"student_name": "name",
	"date_of_birth": "date of birth",
	"gender": "gender",
	"address_line_1": "address",
	"address_line_2": "address line 2",
	"city": "city",
	"pincode": "PIN code",
}
HISTORY_SHOWN = 6


def check_office():
	if not OFFICE_ROLES & set(frappe.get_roles()):
		frappe.throw(_("This page is for the school office."), frappe.PermissionError)


@frappe.whitelist(methods=["GET"])
def get_page():
	check_office()
	return {
		"today": today(),
		"classes": [{"group": g, "label": short_label(g)} for g in year_groups()],
		"genders": frappe.get_all("Gender", pluck="name", order_by="name asc"),
		"relations": RELATIONS,
		"reasons": LEAVING_REASONS,
		"can_see_fees": can_see_fees(),
	}


# --- finding children -------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def search(query: str):
	check_office()
	return student_rows(find_students(query))[:25]


@frappe.whitelist(methods=["GET"])
def get_class(student_group: str):
	check_office()
	if student_group not in year_groups():
		frappe.throw(_("No such class this year."))
	members = frappe.get_all(
		"Student Group Student",
		filters={"parent": student_group, "parenttype": "Student Group", "active": 1},
		pluck="student",
	)
	return {"group": student_group, "label": short_label(student_group), "students": student_rows(members)}


def student_rows(students) -> list[dict]:
	"""Short rows for a list: in class order and roll number, children who have left last."""
	if not students:
		return []
	rows = frappe.get_all(
		"Student",
		filters={"name": ["in", students]},
		fields=["name", "student_name", "enabled", "date_of_birth", ADMISSION_FIELD],
	)
	classes = current_classes([r.name for r in rows])
	mobiles = first_mobiles([r.name for r in rows])
	order = class_order({c["group"] for c in classes.values()})
	result = []
	for r in rows:
		klass = classes.get(r.name, {})
		result.append(
			{
				"student": r.name,
				"name": display_name(r.student_name),
				"admission_number": r.get(ADMISSION_FIELD),
				"class_label": klass.get("label")
				or ("Left school" if not r.enabled else "No class this year"),
				"roll": klass.get("roll"),
				"enabled": r.enabled,
				"mobile": mobiles.get(r.name),
				"no_birthday": not believable_birth_date(r.date_of_birth),
				"_order": (
					not r.enabled,
					order.get(klass.get("group"), 999),
					klass.get("roll") or 999,
					r.student_name or "",
				),
			}
		)
	result.sort(key=lambda r: r.pop("_order"))
	return result


def first_mobiles(students) -> dict:
	links = frappe.get_all(
		"Student Guardian",
		filters={"parenttype": "Student", "parent": ["in", students]},
		fields=["parent", "guardian"],
		order_by="idx asc",
	)
	numbers = dict(
		frappe.get_all(
			"Guardian",
			filters={"name": ["in", [link.guardian for link in links] or [""]]},
			fields=["name", "mobile_number"],
			as_list=True,
		)
	)
	result = {}
	for link in links:
		mobile = parse_mobile(numbers.get(link.guardian))
		if mobile:
			result.setdefault(link.parent, mobile)
	return result


# --- one child --------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_student(student: str):
	check_office()
	s = student_doc(student)
	klass = current_classes([student]).get(student)
	parents = student_parents(student)
	dob = s.date_of_birth and getdate(s.date_of_birth)
	return {
		"student": s.name,
		"name": display_name(s.student_name),
		"raw_name": s.student_name,
		"admission_number": s.get(ADMISSION_FIELD),
		"enabled": s.enabled,
		"class": klass and {"group": klass["group"], "label": klass["label"], "roll": klass["roll"]},
		"date_of_birth": str(dob) if dob else None,
		"dob_label": formatdate(dob, "d MMMM yyyy") if dob else None,
		"age": age_on(dob, getdate(today())) if dob else None,
		"no_birthday": not believable_birth_date(dob),
		"gender": s.gender,
		"joined": formatdate(s.joining_date, "d MMM yyyy") if s.joining_date else None,
		"address": {f: s.get(f) or "" for f in ADDRESS_FIELDS},
		"left": None
		if s.enabled
		else {
			"date": formatdate(s.date_of_leaving, "d MMM yyyy") if s.date_of_leaving else None,
			"reason": s.reason_for_leaving,
			"certificate": s.leaving_certificate_number,
			"printed": certificate_printed(student, s.leaving_certificate_number),
		},
		"parents": parents,
		"siblings": siblings_of(student, [p["guardian"] for p in parents]),
		"attendance": attendance_this_year(student),
		"fees": fee_summary(student) if can_see_fees() else None,
		"history": history(student),
		"sections": [
			{"group": g, "label": short_label(g)}
			for g in sections_like(klass["group"])
			if g != klass["group"]
		]
		if klass
		else [],
	}


def certificate_printed(student, number) -> str | None:
	"""The Transfer Certificate kept here under that TC number, to print again (Entab's were not kept)."""
	number = str(number or "").strip()
	if not number.isdigit():
		return None
	return frappe.db.get_value(
		"Transfer Certificate", {"student": student, "certificate_number": int(number)}
	)


def student_doc(student):
	s = frappe.db.get_value(
		"Student",
		student,
		[
			"name",
			"student_name",
			"enabled",
			"date_of_birth",
			"gender",
			"joining_date",
			"date_of_leaving",
			"reason_for_leaving",
			"leaving_certificate_number",
			"customer",
			ADMISSION_FIELD,
			*ADDRESS_FIELDS,
		],
		as_dict=True,
	)
	if not s:
		frappe.throw(_("No such student."), frappe.DoesNotExistError)
	return s


def student_parents(student) -> list[dict]:
	links = frappe.get_all(
		"Student Guardian",
		filters={"parenttype": "Student", "parent": student},
		fields=["guardian", "relation"],
		order_by="idx asc",
	)
	guardians = {
		g.name: g
		for g in frappe.get_all(
			"Guardian",
			filters={"name": ["in", [link.guardian for link in links] or [""]]},
			fields=["name", "guardian_name", "mobile_number", "email_address", "user"],
		)
	}
	users = {
		u.name: u
		for u in frappe.get_all(
			"User",
			filters={"name": ["in", [g.user for g in guardians.values() if g.user] or [""]]},
			fields=["name", "enabled", "last_login"],
		)
	}
	result = []
	for link in links:
		g = guardians.get(link.guardian)
		if not g:
			continue
		placeholder = (g.guardian_name or "").startswith(PLACEHOLDER_GUARDIAN)
		user = users.get(g.user)
		result.append(
			{
				"guardian": g.name,
				"name": None if placeholder else display_name(g.guardian_name),
				"raw_name": "" if placeholder else g.guardian_name,
				"relation": link.relation or "",
				"mobile": parse_mobile(g.mobile_number),
				"email": g.email_address or "",
				"login": "signed in"
				if user and user.enabled and user.last_login
				else "made"
				if user and user.enabled
				else None,
			}
		)
	return result


def siblings_of(student, guardians) -> list[dict]:
	"""Other children who share a parent with this one."""
	others = frappe.get_all(
		"Student Guardian",
		filters={"parenttype": "Student", "guardian": ["in", guardians or [""]], "parent": ["!=", student]},
		pluck="parent",
		distinct=True,
	)
	return [
		{"student": r["student"], "name": r["name"], "class_label": r["class_label"], "enabled": r["enabled"]}
		for r in student_rows(others)
	]


def attendance_this_year(student) -> dict:
	year = current_year()
	start = year and frappe.db.get_value("Academic Year", year, "year_start_date")
	if not start:
		return {}
	counts = dict(
		frappe.get_all(
			"Student Attendance",
			filters={"student": student, "docstatus": 1, "date": ["between", [start, today()]]},
			fields=["status", {"COUNT": "*", "as": "count"}],
			group_by="status",
			as_list=True,
		)
	)
	marked = sum(counts.values())
	return {
		"present": counts.get("Present", 0),
		"absent": counts.get("Absent", 0),
		"leave": counts.get("Leave", 0),
		"marked": marked,
		"percent": round(counts.get("Present", 0) * 100 / marked, 1) if marked else None,
	}


def fee_summary(student) -> dict:
	overdue = frappe.db.sql(
		f"""select ifnull(sum(outstanding_amount), 0) from `tab{INVOICE}`
		where docstatus = 1 and student = %s and outstanding_amount > 0 and due_date < %s""",
		(student, today()),
	)[0][0]
	return {
		"owed": dues_by_student([student]).get(student, 0),
		"overdue": overdue,
		"counter": bool(COUNTER_ROLES & set(frappe.get_roles())),
	}


# --- correcting the child ---------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def save_details(
	student: str,
	name: str,
	date_of_birth=None,
	gender=None,
	roll=None,
	address_line_1=None,
	address_line_2=None,
	city=None,
	pincode=None,
):
	"""Correct the child's name, date of birth, gender, address and roll number."""
	check_office()
	s = student_doc(student)
	name = " ".join((name or "").split())
	if not name:
		frappe.throw(_("Type the child's name."))
	dob = getdate(date_of_birth) if date_of_birth else None
	if dob and not believable_birth_date(dob):
		frappe.throw(
			_("That date of birth makes the child {0} years old. Check the year.").format(
				age_on(dob, getdate(today()))
			)
		)
	if gender and not frappe.db.exists("Gender", gender):
		frappe.throw(_("Choose the gender from the list."))
	address = dict(zip(ADDRESS_FIELDS, (address_line_1, address_line_2, city, pincode), strict=True))
	values = {"date_of_birth": dob, "gender": gender or None}
	values.update({f: (address[f] or "").strip()[:140] or None for f in ADDRESS_FIELDS})
	if values["pincode"] and not re.fullmatch(r"\d{6}", values["pincode"]):
		frappe.throw(_("A PIN code has 6 digits."))
	if name != s.student_name:
		values.update({"first_name": name, "middle_name": None, "last_name": None, "student_name": name})

	changed = [
		_("{0} from {1} to {2}").format(label, shown(s.get(field)), shown(values[field]))
		for field, label in DETAIL_LABELS.items()
		if field in values and str(s.get(field) or "") != str(values[field] or "")
	]
	if "student_name" in values:
		rename_student(s, name)
	frappe.db.set_value("Student", student, values)
	if changed:
		note_change(student, _("Changed {0}.").format("; ".join(changed)))
	if roll not in (None, ""):
		set_roll(student, cint(roll))
	return get_student(student)


def rename_student(s, name):
	"""A new name also shows in class lists, enrolments and on the fee account."""
	for doctype in ("Student Group Student", "Program Enrollment"):
		frappe.db.set_value(doctype, {"student": s.name}, "student_name", name)
	if s.customer:
		frappe.db.set_value("Customer", s.customer, "customer_name", name)


def set_roll(student, roll):
	row = this_year_row(student, active=True)
	if not row:
		frappe.throw(_("The child isn't in a class this year, so has no roll number."))
	if roll < 1 or roll > 200:
		frappe.throw(_("Roll numbers run from 1."))
	if roll == row.group_roll_number:
		return
	taken = frappe.db.get_value(
		"Student Group Student",
		{"parent": row.parent, "group_roll_number": roll, "active": 1, "name": ["!=", row.name]},
		"student_name",
	)
	if taken:
		frappe.throw(
			_("Roll {0} in {1} is {2}'s.").format(roll, short_label(row.parent), display_name(taken))
		)
	frappe.db.set_value("Student Group Student", row.name, "group_roll_number", roll)
	note_change(
		student,
		_("Changed roll number in {0} from {1} to {2}.").format(
			short_label(row.parent), row.group_roll_number, roll
		),
	)


# --- parents ----------------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def save_parent(
	student: str, name: str, mobile: str, relation=None, email=None, guardian=None, siblings_too=1
):
	"""Correct a parent (shared with brothers and sisters), or add one to the child.

	A new parent whose number is already saved (the mother of an older child here) is linked, not
	made again. siblings_too also links a new parent to the child's brothers and sisters.
	"""
	check_office()
	change_parent(student, name, mobile, relation, email, guardian, siblings_too)
	return get_student(student)


def change_parent(student, name, mobile, relation=None, email=None, guardian=None, siblings_too=1):
	"""save_parent's work, shared with Green Dot Montessori's children page."""
	student_doc(student)
	name = " ".join((name or "").split())
	if not name:
		frappe.throw(_("Type the parent's name."))
	number = parse_mobile(mobile)
	if not number:
		frappe.throw(_("{0} is not a 10-digit mobile number.").format(mobile or _("That")))
	relation = relation if relation in RELATIONS else None
	email = (email or "").strip() or None
	if email and not validate_email_address(email):
		frappe.throw(_("{0} is not an email address.").format(email))

	linked = [p["guardian"] for p in student_parents(student)]
	if guardian:
		if guardian not in linked:
			frappe.throw(_("That parent isn't linked to this child."))
		before = frappe.db.get_value(
			"Guardian", guardian, ["guardian_name", "mobile_number", "email_address"], as_dict=True
		)
		update_guardian(guardian, name, number, email)
		frappe.db.set_value(
			"Student Guardian", {"guardian": guardian, "parenttype": "Student"}, "relation", relation
		)
		changed = [
			_("{0} from {1} to {2}").format(label, shown(old), shown(new))
			for label, old, new in (
				(_("name"), before.guardian_name, name),
				(_("mobile"), parse_mobile(before.mobile_number), number),
				(_("email"), before.email_address, email),
			)
			if (old or "") != (new or "")
		]
		if changed:
			note_change(
				student,
				_("Changed parent {0}: {1}.").format(display_name(before.guardian_name), "; ".join(changed)),
			)
	else:
		guardian = next(iter(guardians_with_mobile(number)), None)
		if guardian in linked:
			frappe.throw(_("{0} is already a parent of this child.").format(number))
		if guardian:
			current = frappe.db.get_value("Guardian", guardian, "guardian_name") or ""
			if current.startswith(PLACEHOLDER_GUARDIAN):
				update_guardian(guardian, name, number, email)
		else:
			guardian = (
				frappe.get_doc(
					{
						"doctype": "Guardian",
						"guardian_name": name,
						"mobile_number": number,
						"email_address": email,
					}
				)
				.insert(ignore_permissions=True)
				.name
			)
		children = [student]
		if cint(siblings_too):
			children += [s["student"] for s in siblings_of(student, linked) if s["enabled"]]
		for child in children:
			link_guardian(child, guardian, relation)


def update_guardian(guardian, name, number, email):
	doc = frappe.get_doc("Guardian", guardian)
	if number != parse_mobile(doc.mobile_number):
		others = [g for g in guardians_with_mobile(number) if g != guardian]
		if others:
			frappe.throw(
				_("{0} is already saved for another parent ({1}). Add that parent instead.").format(
					number, display_name(frappe.db.get_value("Guardian", others[0], "guardian_name"))
				)
			)
		move_login(doc, number)
	doc.guardian_name = name
	doc.mobile_number = number
	doc.email_address = email
	doc.save(ignore_permissions=True)
	frappe.db.set_value("Student Guardian", {"guardian": guardian}, "guardian_name", name)


def move_login(guardian_doc, number):
	"""A parent's new number: their login follows it, if the login is only a parent's."""
	user = guardian_doc.user
	if not user:
		return
	roles = set(frappe.get_all("Has Role", filters={"parent": user, "parenttype": "User"}, pluck="role"))
	if roles - {PARENT_ROLE}:
		# a teacher who is also a parent: their own login stays; the parent gets a new one when asked
		guardian_doc.user = None
		return
	taken = frappe.db.get_value("User", {"mobile_no": number, "name": ["!=", user]}, "full_name")
	if taken:
		frappe.throw(
			_("{0} already has a login ({1}). Ask the System Manager to sort it out.").format(number, taken)
		)
	frappe.db.set_value("User", user, "mobile_no", number)


def link_guardian(student, guardian, relation):
	if frappe.db.exists(
		"Student Guardian", {"parent": student, "parenttype": "Student", "guardian": guardian}
	):
		return
	idx = frappe.db.count("Student Guardian", {"parent": student, "parenttype": "Student"}) + 1
	frappe.get_doc(
		{
			"doctype": "Student Guardian",
			"parent": student,
			"parenttype": "Student",
			"parentfield": "guardians",
			"idx": idx,
			"guardian": guardian,
			"guardian_name": frappe.db.get_value("Guardian", guardian, "guardian_name"),
			"relation": relation,
		}
	).db_insert()
	name, mobile = frappe.db.get_value("Guardian", guardian, ["guardian_name", "mobile_number"])
	note_change(student, _("Added parent {0} ({1}).").format(display_name(name), parse_mobile(mobile)))


@frappe.whitelist(methods=["POST"])
def remove_parent(student: str, guardian: str):
	"""Unlink a parent from this one child (a wrong link). The parent stays for any other children."""
	check_office()
	unlink_parent(student, guardian)
	return get_student(student)


def unlink_parent(student, guardian):
	student_doc(student)
	row = frappe.db.get_value(
		"Student Guardian", {"parent": student, "parenttype": "Student", "guardian": guardian}
	)
	if not row:
		frappe.throw(_("That parent isn't linked to this child."))
	name = frappe.db.get_value("Guardian", guardian, "guardian_name")
	frappe.db.delete("Student Guardian", {"name": row})
	note_change(student, _("Removed parent {0}.").format(display_name(name)))


# --- class and leaving ------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def move_section(student: str, student_group: str):
	"""Move the child to another section of the same class this year, with the next free roll number."""
	check_office()
	student_doc(student)
	row = this_year_row(student, active=True)
	if not row:
		frappe.throw(_("The child isn't in a class this year."))
	if student_group == row.parent or student_group not in sections_like(row.parent):
		frappe.throw(_("Choose another section of the same class."))
	frappe.db.set_value("Student Group Student", row.name, "active", 0)
	put_in_group(student, student_group)
	program, batch, year = frappe.db.get_value(
		"Student Group", student_group, ["program", "batch", "academic_year"]
	)
	frappe.db.set_value(
		"Program Enrollment",
		{"student": student, "program": program, "academic_year": year, "docstatus": 1},
		"student_batch_name",
		batch,
	)
	note_change(
		student,
		_("Moved from {0} to {1}, roll {2}.").format(
			short_label(row.parent), short_label(student_group), roll_in(student, student_group)
		),
	)
	return get_student(student)


@frappe.whitelist(methods=["POST"])
def mark_left(student: str, date_of_leaving: str, reason: str, certificate_number=None, note=None):
	"""The child has left: off every class list, with the date, reason and TC number kept."""
	check_office()
	s = student_doc(student)
	if not s.enabled:
		frappe.throw(_("{0} is already marked as left.").format(display_name(s.student_name)))
	left_on = getdate(date_of_leaving)
	if left_on > getdate(add_days(today(), LEAVING_DAYS_AHEAD)):
		frappe.throw(_("The leaving date can be at most a month ahead."))
	if s.joining_date and left_on < getdate(s.joining_date):
		frappe.throw(
			_("The leaving date is before the child joined ({0}).").format(formatdate(s.joining_date))
		)
	if reason not in LEAVING_REASONS:
		frappe.throw(_("Choose why the child left."))
	note = " ".join((note or "").split())[:200]
	values = {
		"enabled": 0,
		"date_of_leaving": left_on,
		"reason_for_leaving": reason + (f": {note}" if note else ""),
		"leaving_certificate_number": (certificate_number or "").strip()[:60] or None,
	}
	frappe.db.set_value("Student", student, values)
	for row in this_year_rows(student, active=True):
		frappe.db.set_value("Student Group Student", row.name, "active", 0)
	certificate = values["leaving_certificate_number"]
	note_change(
		student,
		_("Marked as left school on {0}: {1}.").format(
			formatdate(left_on, "d MMM yyyy"), values["reason_for_leaving"]
		)
		+ (" " + _("TC number {0}.").format(certificate) if certificate else ""),
	)
	return get_student(student)


@frappe.whitelist(methods=["POST"])
def mark_current(student: str):
	"""Undo "left": back on this year's class list."""
	check_office()
	s = student_doc(student)
	if s.enabled:
		frappe.throw(_("{0} is already a current student.").format(display_name(s.student_name)))
	rows = this_year_rows(student, active=False)
	if not rows:
		frappe.throw(
			_("{0} wasn't in a class this year. Admit them again instead.").format(
				display_name(s.student_name)
			)
		)
	row = rows[-1]
	values = {
		"enabled": 1,
		"date_of_leaving": None,
		"reason_for_leaving": None,
		"leaving_certificate_number": None,
	}
	frappe.db.set_value("Student", student, values)
	taken = frappe.db.exists(
		"Student Group Student",
		{
			"parent": row.parent,
			"group_roll_number": row.group_roll_number,
			"active": 1,
			"name": ["!=", row.name],
		},
	)
	frappe.db.set_value(
		"Student Group Student",
		row.name,
		{"active": 1, "group_roll_number": next_roll(row.parent) if taken else row.group_roll_number},
	)
	note_change(
		student,
		_("Marked as a current student again, in {0}, roll {1}.").format(
			short_label(row.parent), roll_in(student, row.parent)
		),
	)
	return get_student(student)


def put_in_group(student, group):
	"""List the child in a class: back on their old row if they were there before, else a new one."""
	old = frappe.db.get_value(
		"Student Group Student",
		{"parent": group, "student": student},
		["name", "group_roll_number"],
		as_dict=True,
	)
	if old:
		taken = frappe.db.exists(
			"Student Group Student",
			{
				"parent": group,
				"group_roll_number": old.group_roll_number,
				"active": 1,
				"name": ["!=", old.name],
			},
		)
		frappe.db.set_value(
			"Student Group Student",
			old.name,
			{"active": 1, "group_roll_number": next_roll(group) if taken else old.group_roll_number},
		)
		return
	frappe.get_doc(
		{
			"doctype": "Student Group Student",
			"parent": group,
			"parenttype": "Student Group",
			"parentfield": "students",
			"idx": frappe.db.count("Student Group Student", {"parent": group}) + 1,
			"student": student,
			"student_name": frappe.db.get_value("Student", student, "student_name"),
			"group_roll_number": next_roll(group),
			"active": 1,
		}
	).db_insert()


def next_roll(group) -> int:
	return (
		cint(
			frappe.db.sql(
				"""select max(group_roll_number) from `tabStudent Group Student`
				where parent = %s and parenttype = 'Student Group' and active = 1""",
				group,
			)[0][0]
		)
		+ 1
	)


# --- helpers ----------------------------------------------------------------------------------


def year_groups() -> list[str]:
	groups = frappe.get_all(
		"Student Group",
		filters={
			"academic_year": current_year() or "",
			"group_based_on": "Batch",
			"disabled": 0,
			**INTERNATIONAL,
		},
		pluck="name",
	)
	order = class_order(groups)
	return sorted(groups, key=lambda g: order.get(g, 999))


def sections_like(group) -> list[str]:
	"""This year's sections of the same class (Grade 5-A, 5-B, 5-C), in order."""
	program = frappe.db.get_value("Student Group", group, "program")
	return [
		g for g in year_groups() if frappe.db.get_value("Student Group", g, "program", cache=True) == program
	]


def this_year_rows(student, active: bool) -> list:
	return frappe.get_all(
		"Student Group Student",
		filters={
			"student": student,
			"parenttype": "Student Group",
			"parent": ["in", year_groups() or [""]],
			"active": 1 if active else 0,
		},
		fields=["name", "parent", "group_roll_number"],
		order_by="modified asc",
	)


def this_year_row(student, active: bool):
	rows = this_year_rows(student, active)
	return rows[-1] if rows else None


def age_on(dob, day) -> int:
	return day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))


def believable_birth_date(dob) -> bool:
	return bool(dob) and age_on(getdate(dob), getdate(today())) in AGES


def roll_in(student, group):
	return frappe.db.get_value(
		"Student Group Student", {"parent": group, "student": student, "active": 1}, "group_roll_number"
	)


def shown(value) -> str:
	"""A value as it reads in a note: dates written out, nothing as "blank"."""
	if value in (None, ""):
		return _("blank")
	if hasattr(value, "year") or re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)):
		return formatdate(value, "d MMM yyyy")
	return str(value)


def note_change(student, text):
	"""A sentence on the child's timeline in Desk, with who made the change."""
	frappe.get_doc(
		{
			"doctype": "Comment",
			"comment_type": "Info",
			"reference_doctype": "Student",
			"reference_name": student,
			"content": escape_html(text),
		}
	).insert(ignore_permissions=True)


def history(student) -> list[dict]:
	notes = frappe.get_all(
		"Comment",
		filters={"reference_doctype": "Student", "reference_name": student, "comment_type": "Info"},
		fields=["content", "owner", "creation"],
		order_by="creation desc",
		limit=HISTORY_SHOWN,
	)
	return [
		{
			"text": html.unescape(strip_html(n.content or "")),
			"by": display_name(get_fullname(n.owner)) or n.owner,
			"when": pretty_date(n.creation),
		}
		for n in notes
	]
