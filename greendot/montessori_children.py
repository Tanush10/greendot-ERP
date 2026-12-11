# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori's children, at /montessori-children.

Find a child by name, Reg. No. or a parent's mobile, or open a class. A child's page has their
details, parents, emergency contacts, health (blood group, allergies, conditions and medicines,
family doctor), documents and photo, previous school, attendance and recent changes. From there:

- correct the details, parents, emergency contacts and health;
- keep documents (birth certificate, photo, previous school's records…), private to the school;
- move the child to another class, or another branch (for those who see more than one);
- mark the child as withdrawn, or undo it;
- add a new child to a class.

Everyone sees only their own branches (montessori.branches). The director, central admin, branch
heads and centre heads can change things; teachers and the accountant can look.

Changes are written field by field and noted on the child's timeline, as on the International
School's /students page, whose parent helpers this shares.
"""

import base64
import re
from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils import add_days, cint, formatdate, getdate, today

from greendot import students as office
from greendot.attendance import current_year, short_label
from greendot.logins import guardians_with_mobile, parse_mobile
from greendot.montessori import (
	ACCOUNTANT,
	BRANCH_FIELD,
	BRANCH_HEAD,
	CENTRAL_ADMIN,
	CENTRE_HEAD,
	DIRECTOR,
	PROGRAMS,
	REG_FIELD,
	TEACHER,
	branch_classes,
	branches,
)
from greendot.montessori import can_open as can_open_dashboard
from greendot.parent_home import current_classes, display_name
from greendot.parent_import import fold
from greendot.uploads import shrink_image

EDIT_ROLES = {"System Manager", DIRECTOR, CENTRAL_ADMIN, BRANCH_HEAD, CENTRE_HEAD}
VIEW_ROLES = EDIT_ROLES | {TEACHER, ACCOUNTANT}
LEAVING_REASONS = (
	"Withdrawn",
	"Transferred to another school",
	"Moved to Green Dot International School",
	"Other",
)
DOCUMENT_KINDS = (
	"Photo",
	"Birth certificate",
	"Previous school records",
	"Medical record",
	"Address proof",
	"Other",
)
DOCUMENT_TYPES = {"pdf", "jpg", "jpeg", "png", "webp", "heic"}
PHOTO_TYPES = {"jpg", "jpeg", "png", "webp"}
MAX_DOCUMENT_MB = 8
MAX_CONTACTS = 4
AGES = range(1, 10)  # a Montessori child's believable age in years
CONTACTS = "gd_emergency_contacts"
CARE_LABELS = {
	"blood_group": "blood group",
	"gd_allergies": "allergies",
	"gd_medical_notes": "medical conditions and medicines",
	"gd_doctor": "family doctor",
}
DETAIL_LABELS = {
	"student_name": "name",
	REG_FIELD: "Reg. No.",
	"date_of_birth": "date of birth",
	"gender": "gender",
	"joining_date": "joining date",
	"gd_previous_school": "previous school",
	"address_line_1": "address",
	"address_line_2": "address line 2",
	"city": "city",
	"pincode": "PIN code",
}


# --- who may do what --------------------------------------------------------------------------


def can_view(user=None) -> bool:
	return bool(VIEW_ROLES & set(frappe.get_roles(user)))


def can_edit() -> bool:
	return bool(EDIT_ROLES & set(frappe.get_roles()))


def check_view():
	if not can_view():
		frappe.throw(_("This page is for Green Dot Montessori's staff."), frappe.PermissionError)


def check_edit():
	if not can_edit():
		frappe.throw(
			_("Your login can look at children's records but not change them."), frappe.PermissionError
		)


def check_child(student, edit=False) -> str:
	"""The child's branch, if this person may see (or change) the child."""
	check_edit() if edit else check_view()
	branch = frappe.db.get_value("Student", student, BRANCH_FIELD)
	if not branch or branch not in branches():
		frappe.throw(_("That child isn't in your branch."), frappe.PermissionError)
	return branch


def my_classes() -> list:
	"""This year's classes in this person's branches, in branch then class order."""
	return branch_classes(current_year(), branches())


def check_class(group):
	if group not in {c.name for c in my_classes()}:
		frappe.throw(_("That class isn't in your branch this year."), frappe.PermissionError)


# --- the page ---------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_page():
	check_view()
	classes = my_classes()
	counts = dict(
		frappe.get_all(
			"Student Group Student",
			filters={"parent": ["in", [c.name for c in classes] or [""]], "active": 1},
			fields=["parent", {"COUNT": "*", "as": "count"}],
			group_by="parent",
			as_list=True,
		)
	)
	by_branch = {b: [] for b in branches()}
	for c in classes:
		by_branch.setdefault(c.branch, []).append(
			{"group": c.name, "program": c.program, "children": counts.get(c.name, 0)}
		)
	return {
		"today": today(),
		"year": current_year(),
		"can_edit": can_edit(),
		"branches": [{"branch": b, "classes": cs} for b, cs in by_branch.items()],
		"genders": frappe.get_all("Gender", pluck="name", order_by="name asc"),
		"relations": office.RELATIONS,
		"reasons": LEAVING_REASONS,
		"kinds": DOCUMENT_KINDS,
		"blood_groups": [
			g for g in (frappe.get_meta("Student").get_options("blood_group") or "").split("\n") if g
		],
		"max_mb": MAX_DOCUMENT_MB,
		"dashboard": can_open_dashboard(),
	}


@frappe.whitelist(methods=["GET"])
def search(query: str):
	check_view()
	query = " ".join(str(query or "").split())[:60]
	if len(query) < 2:
		return []
	found = set()
	mobile = parse_mobile(query)
	if mobile:
		found.update(
			frappe.get_all(
				"Student Guardian",
				filters={"parenttype": "Student", "guardian": ["in", guardians_with_mobile(mobile) or [""]]},
				pluck="parent",
			)
		)
	found.update(
		frappe.get_all("Student", filters={REG_FIELD: ["like", f"%{query}%"]}, pluck="name", limit=20)
	)
	words = [w for w in re.split(r"[\s.]+", query) if w]
	found.update(
		frappe.get_all(
			"Student", filters=[["student_name", "like", f"%{w}%"] for w in words], pluck="name", limit=40
		)
	)
	mine = frappe.get_all(
		"Student",
		filters={"name": ["in", list(found) or [""]], BRANCH_FIELD: ["in", branches() or [""]]},
		pluck="name",
	)
	return child_rows(mine)[:25]


@frappe.whitelist(methods=["GET"])
def get_class(student_group: str):
	check_view()
	check_class(student_group)
	members = frappe.get_all(
		"Student Group Student", filters={"parent": student_group, "active": 1}, pluck="student"
	)
	return {"group": student_group, "label": short_label(student_group), "children": child_rows(members)}


def child_rows(students) -> list[dict]:
	if not students:
		return []
	rows = frappe.get_all(
		"Student",
		filters={"name": ["in", students]},
		fields=[
			"name",
			"student_name",
			"enabled",
			"date_of_birth",
			REG_FIELD + " as reg",
			BRANCH_FIELD + " as branch",
			"gd_allergies",
		],
	)
	classes = current_classes([r.name for r in rows])
	mobiles = office.first_mobiles([r.name for r in rows])
	order = {p: i for i, p in enumerate(PROGRAMS)}
	out = []
	for r in rows:
		klass = classes.get(r.name, {})
		program = (klass.get("label") or "").split(" · ")[0]
		out.append(
			{
				"student": r.name,
				"name": display_name(r.student_name),
				"reg": r.reg,
				"class_label": klass.get("label")
				or ("Withdrawn" if not r.enabled else f"No class · {r.branch}"),
				"roll": klass.get("roll"),
				"enabled": r.enabled,
				"mobile": mobiles.get(r.name),
				"no_birthday": not believable(r.date_of_birth),
				"allergies": bool((r.gd_allergies or "").strip()),
				"_order": (
					not r.enabled,
					r.branch or "",
					order.get(program, 99),
					klass.get("roll") or 999,
					r.student_name,
				),
			}
		)
	out.sort(key=lambda r: r.pop("_order"))
	return out


# --- one child --------------------------------------------------------------------------------

CHILD_FIELDS = (
	"name",
	"student_name",
	"enabled",
	"date_of_birth",
	"gender",
	"joining_date",
	"date_of_leaving",
	"reason_for_leaving",
	"customer",
	"image",
	"blood_group",
	"gd_allergies",
	"gd_medical_notes",
	"gd_doctor",
	"gd_previous_school",
	REG_FIELD,
	BRANCH_FIELD,
	*office.ADDRESS_FIELDS,
)


def child_doc(student):
	s = frappe.db.get_value("Student", student, CHILD_FIELDS, as_dict=True)
	if not s:
		frappe.throw(_("No such child."), frappe.DoesNotExistError)
	return s


@frappe.whitelist(methods=["GET"])
def get_child(student: str):
	branch = check_child(student)
	s = child_doc(student)
	klass = current_classes([student]).get(student)
	parents = office.student_parents(student)
	dob = s.date_of_birth and getdate(s.date_of_birth)
	mine = set(branches())
	siblings = office.siblings_of(student, [p["guardian"] for p in parents])
	sibling_branch = dict(
		frappe.get_all(
			"Student",
			filters={"name": ["in", [x["student"] for x in siblings] or [""]]},
			fields=["name", BRANCH_FIELD],
			as_list=True,
		)
	)
	documents = list_documents(student)
	photo = next((d for d in documents if d["kind"] == "Photo" and d["photo"]), None)
	return {
		"student": s.name,
		"name": display_name(s.student_name),
		"raw_name": s.student_name,
		"reg": s.get(REG_FIELD) or "",
		"branch": branch,
		"enabled": s.enabled,
		"class": klass and {"group": klass["group"], "label": klass["label"], "roll": klass["roll"]},
		"date_of_birth": str(dob) if dob else None,
		"dob_label": formatdate(dob, "d MMMM yyyy") if dob else None,
		"age": age_text(dob) if dob else None,
		"no_birthday": not believable(dob),
		"gender": s.gender,
		"joining_date": str(s.joining_date) if s.joining_date else None,
		"joined": formatdate(s.joining_date, "d MMM yyyy") if s.joining_date else None,
		"previous_school": s.gd_previous_school or "",
		"address": {f: s.get(f) or "" for f in office.ADDRESS_FIELDS},
		"care": {
			"blood_group": s.blood_group or "",
			"allergies": s.gd_allergies or "",
			"medical_notes": s.gd_medical_notes or "",
			"doctor": s.gd_doctor or "",
		},
		"contacts": contacts_of(student),
		"left": None
		if s.enabled
		else {
			"date": formatdate(s.date_of_leaving, "d MMM yyyy") if s.date_of_leaving else None,
			"reason": s.reason_for_leaving,
		},
		"parents": parents,
		"siblings": [
			x
			| {
				"can_open": sibling_branch.get(x["student"]) in mine,
				"international": not sibling_branch.get(x["student"]),
			}
			for x in siblings
		],
		"attendance": office.attendance_this_year(student),
		"documents": documents,
		"photo": photo and photo["file"],
		"history": office.history(student),
		"moves": [
			{"group": c.name, "label": short_label(c.name)}
			for c in my_classes()
			if not klass or c.name != klass["group"]
		],
	}


def contacts_of(student) -> list[dict]:
	return frappe.get_all(
		"Emergency Contact",
		filters={"parent": student, "parenttype": "Student", "parentfield": CONTACTS},
		fields=["contact_name as name", "relation", "mobile"],
		order_by="idx asc",
	)


def age_text(dob) -> str:
	"""'4 years 2 months'."""
	day = getdate(today())
	months = (day.year - dob.year) * 12 + day.month - dob.month - (day.day < dob.day)
	years, months = divmod(max(months, 0), 12)
	parts = [f"{years} year{'s' if years != 1 else ''}"] if years else []
	if months or not years:
		parts.append(f"{months} month{'s' if months != 1 else ''}")
	return " ".join(parts)


def believable(dob) -> bool:
	return bool(dob) and office.age_on(getdate(dob), getdate(today())) in AGES


# --- correcting the child ---------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def save_details(
	student: str,
	name: str,
	reg=None,
	date_of_birth=None,
	gender=None,
	joining_date=None,
	previous_school=None,
	address_line_1=None,
	address_line_2=None,
	city=None,
	pincode=None,
):
	check_child(student, edit=True)
	s = child_doc(student)
	name = " ".join((name or "").split())[:140]
	if not name:
		frappe.throw(_("Type the child's name."))
	dob = getdate(date_of_birth) if date_of_birth else None
	if dob and not believable(dob):
		frappe.throw(
			_("That date of birth makes the child {0} years old. Check the year.").format(
				office.age_on(dob, getdate(today()))
			)
		)
	if gender and not frappe.db.exists("Gender", gender):
		frappe.throw(_("Choose boy or girl from the list."))
	joined = getdate(joining_date) if joining_date else None
	if joined and (joined > getdate(add_days(today(), 92)) or (dob and joined < dob)):
		frappe.throw(_("Check the joining date."))
	values = {
		REG_FIELD: re.sub(r"\s+", "", reg or "")[:40] or None,
		"date_of_birth": dob,
		"gender": gender or None,
		"joining_date": joined,
		"gd_previous_school": " ".join((previous_school or "").split())[:140] or None,
	}
	address = dict(zip(office.ADDRESS_FIELDS, (address_line_1, address_line_2, city, pincode), strict=True))
	values.update({f: (address[f] or "").strip()[:140] or None for f in office.ADDRESS_FIELDS})
	if values["pincode"] and not re.fullmatch(r"\d{6}", values["pincode"]):
		frappe.throw(_("A PIN code has 6 digits."))
	if name != s.student_name:
		values.update({"first_name": name, "middle_name": None, "last_name": None, "student_name": name})
	changed = changes(s, values, DETAIL_LABELS)
	if "student_name" in values:
		office.rename_student(s, name)
	frappe.db.set_value("Student", student, values)
	if changed:
		office.note_change(student, _("Changed {0}.").format("; ".join(changed)))
	return get_child(student)


@frappe.whitelist(methods=["POST"])
def save_care(student: str, blood_group=None, allergies=None, medical_notes=None, doctor=None, contacts=None):
	"""Health and emergency contacts. `contacts` is a JSON list of {name, relation, mobile}."""
	check_child(student, edit=True)
	s = child_doc(student)
	groups = (frappe.get_meta("Student").get_options("blood_group") or "").split("\n")
	if blood_group and blood_group not in groups:
		frappe.throw(_("Choose the blood group from the list."))
	values = {
		"blood_group": blood_group or None,
		"gd_allergies": (allergies or "").strip()[:1000] or None,
		"gd_medical_notes": (medical_notes or "").strip()[:1000] or None,
		"gd_doctor": " ".join((doctor or "").split())[:140] or None,
	}
	rows = []
	for c in frappe.parse_json(contacts) if isinstance(contacts, str) else contacts or []:
		contact_name = " ".join(str(c.get("name") or "").split())[:140]
		mobile = parse_mobile(c.get("mobile"))
		if not contact_name and not c.get("mobile"):
			continue
		if not contact_name:
			frappe.throw(_("Type the name of each emergency contact."))
		if not mobile:
			frappe.throw(_("{0}'s mobile isn't a 10-digit number.").format(contact_name))
		if any(r["mobile"] == mobile for r in rows):
			continue  # the same person typed twice
		rows.append(
			{
				"contact_name": contact_name,
				"relation": " ".join(str(c.get("relation") or "").split())[:60],
				"mobile": mobile,
			}
		)
	if len(rows) > MAX_CONTACTS:
		frappe.throw(_("Keep at most {0} emergency contacts.").format(MAX_CONTACTS))

	changed = changes(s, values, CARE_LABELS)
	before = [(c.name, c.relation or "", c.mobile) for c in contacts_of(student)]
	after = [(r["contact_name"], r["relation"], r["mobile"]) for r in rows]
	frappe.db.set_value("Student", student, values)
	if before != after:
		frappe.db.delete(
			"Emergency Contact", {"parent": student, "parenttype": "Student", "parentfield": CONTACTS}
		)
		for idx, r in enumerate(rows, start=1):
			frappe.get_doc(
				r
				| {
					"doctype": "Emergency Contact",
					"parent": student,
					"parenttype": "Student",
					"parentfield": CONTACTS,
					"idx": idx,
				}
			).db_insert()
		changed.append(
			_("emergency contacts to {0}").format(", ".join(f"{n} ({m})" for n, _r, m in after) or _("none"))
		)
	if changed:
		office.note_change(student, _("Changed {0}.").format("; ".join(changed)))
	return get_child(student)


def changes(s, values, labels) -> list[str]:
	return [
		_("{0} from {1} to {2}").format(label, office.shown(s.get(field)), office.shown(values[field]))
		for field, label in labels.items()
		if field in values and str(s.get(field) or "") != str(values[field] or "")
	]


@frappe.whitelist(methods=["POST"])
def save_parent(
	student: str, name: str, mobile: str, relation=None, email=None, guardian=None, siblings_too=1
):
	check_child(student, edit=True)
	office.change_parent(student, name, mobile, relation, email, guardian, siblings_too)
	return get_child(student)


@frappe.whitelist(methods=["POST"])
def remove_parent(student: str, guardian: str):
	check_child(student, edit=True)
	office.unlink_parent(student, guardian)
	return get_child(student)


# --- class, branch and leaving ----------------------------------------------------------------


def year_rows(student, active: bool) -> list:
	"""The child's rows in this year's Montessori classes (any branch)."""
	groups = frappe.get_all(
		"Student Group",
		filters={"academic_year": current_year() or "", BRANCH_FIELD: ["is", "set"]},
		pluck="name",
	)
	return frappe.get_all(
		"Student Group Student",
		filters={"student": student, "parent": ["in", groups or [""]], "active": 1 if active else 0},
		fields=["name", "parent", "group_roll_number"],
		order_by="modified asc",
	)


@frappe.whitelist(methods=["POST"])
def move_class(student: str, student_group: str):
	"""Another class this year, in this branch or (for those who see it) another branch."""
	branch = check_child(student, edit=True)
	check_class(student_group)
	if not frappe.db.get_value("Student", student, "enabled"):
		frappe.throw(_("Mark the child as current again first."))
	rows = year_rows(student, active=True)
	if any(r.parent == student_group for r in rows):
		frappe.throw(_("The child is already in that class."))
	for r in rows:
		frappe.db.set_value("Student Group Student", r.name, "active", 0)
	office.put_in_group(student, student_group)
	program, batch, year, new_branch = frappe.db.get_value(
		"Student Group", student_group, ["program", "batch", "academic_year", BRANCH_FIELD]
	)
	enrolment = frappe.db.get_value(
		"Program Enrollment",
		{"student": student, "academic_year": year, "docstatus": 1},
		"name",
		order_by="creation desc",
	)
	if enrolment:
		frappe.db.set_value(
			"Program Enrollment", enrolment, {"program": program, "student_batch_name": batch}
		)
	else:
		from greendot.montessori_import import enroll

		enroll(
			student,
			{"program": program, "branch": batch},
			year,
			frappe.db.get_value("Academic Year", year, "year_start_date"),
		)
	if new_branch != branch:
		frappe.db.set_value("Student", student, BRANCH_FIELD, new_branch)
	before = ", ".join(short_label(r.parent) for r in rows) or _("no class")
	office.note_change(
		student,
		_("Moved from {0} to {1}, roll {2}.").format(
			before, short_label(student_group), office.roll_in(student, student_group)
		),
	)
	return get_child(student)


@frappe.whitelist(methods=["POST"])
def mark_left(student: str, date_of_leaving: str, reason: str, note=None):
	check_child(student, edit=True)
	s = child_doc(student)
	if not s.enabled:
		frappe.throw(_("{0} is already marked as withdrawn.").format(display_name(s.student_name)))
	left_on = getdate(date_of_leaving)
	if left_on > getdate(add_days(today(), office.LEAVING_DAYS_AHEAD)):
		frappe.throw(_("The leaving date can be at most a month ahead."))
	if s.joining_date and left_on < getdate(s.joining_date):
		frappe.throw(
			_("The leaving date is before the child joined ({0}).").format(formatdate(s.joining_date))
		)
	if reason not in LEAVING_REASONS:
		frappe.throw(_("Choose why the child left."))
	note = " ".join((note or "").split())[:200]
	reason_text = reason + (f": {note}" if note else "")
	frappe.db.set_value(
		"Student", student, {"enabled": 0, "date_of_leaving": left_on, "reason_for_leaving": reason_text}
	)
	for row in year_rows(student, active=True):
		frappe.db.set_value("Student Group Student", row.name, "active", 0)
	office.note_change(
		student, _("Marked as withdrawn on {0}: {1}.").format(formatdate(left_on, "d MMM yyyy"), reason_text)
	)
	return get_child(student)


@frappe.whitelist(methods=["POST"])
def mark_current(student: str):
	check_child(student, edit=True)
	s = child_doc(student)
	if s.enabled:
		frappe.throw(_("{0} is already a current child.").format(display_name(s.student_name)))
	rows = year_rows(student, active=False)
	if not rows:
		frappe.throw(
			_("{0} wasn't in a class this year. Add them as a new child instead.").format(
				display_name(s.student_name)
			)
		)
	row = rows[-1]
	frappe.db.set_value(
		"Student", student, {"enabled": 1, "date_of_leaving": None, "reason_for_leaving": None}
	)
	office.put_in_group(student, row.parent)
	office.note_change(
		student,
		_("Marked as a current child again, in {0}, roll {1}.").format(
			short_label(row.parent), office.roll_in(student, row.parent)
		),
	)
	return get_child(student)


@frappe.whitelist(methods=["POST"])
def add_child(
	student_group: str,
	name: str,
	date_of_birth=None,
	gender=None,
	reg=None,
	father_name=None,
	father_mobile=None,
	mother_name=None,
	mother_mobile=None,
):
	"""A new child in a class this year, with their father and mother (by mobile)."""
	from greendot.montessori_import import add_to_group, create_student, enroll
	from greendot.student_import import ensure_student_customer_group

	check_edit()
	check_class(student_group)
	name = " ".join((name or "").split())[:140]
	if not name:
		frappe.throw(_("Type the child's name."))
	program, branch, year = frappe.db.get_value(
		"Student Group", student_group, ["program", BRANCH_FIELD, "academic_year"]
	)
	dob = getdate(date_of_birth) if date_of_birth else None
	if dob and not believable(dob):
		frappe.throw(
			_("That date of birth makes the child {0} years old. Check the year.").format(
				office.age_on(dob, getdate(today()))
			)
		)
	if gender and not frappe.db.exists("Gender", gender):
		frappe.throw(_("Choose boy or girl from the list."))
	same = [
		s.name
		for s in frappe.get_all(
			"Student", filters={BRANCH_FIELD: branch, "enabled": 1}, fields=["name", "student_name"]
		)
		if fold(s.student_name) == fold(name)
	]
	if same:
		frappe.throw(_("{0} is already a child at {1}.").format(name, branch))
	parents = {}
	for key, parent_name, mobile in (
		("father", father_name, father_mobile),
		("mother", mother_name, mother_mobile),
	):
		number = parse_mobile(mobile) if mobile else None
		if mobile and not number:
			frappe.throw(_("{0} is not a 10-digit mobile number.").format(mobile))
		parents[key] = {
			"name": " ".join((parent_name or "").split())[:140],
			"mobile": number,
			"other": None,
			"email": "",
		}
	if parents["father"]["mobile"] and parents["father"]["mobile"] == parents["mother"]["mobile"]:
		parents["mother"]["mobile"] = None
	c = {
		"name": name,
		"branch": branch,
		"program": program,
		"reg": re.sub(r"\s+", "", reg or "")[:40],
		"dob": str(dob) if dob else None,
		"gender": gender or None,
		"address": "",
		**parents,
	}
	with as_administrator():
		ensure_student_customer_group()
		student = create_student(c, {})
		enroll(student, c, year, frappe.db.get_value("Academic Year", year, "year_start_date"))
		# enrolling sets the joining date to the year's start; this child joins today
		frappe.db.set_value("Student", student, "joining_date", today())
		add_to_group(student_group, [(student, c)])
	office.note_change(student, _("Added to {0}.").format(short_label(student_group)))
	return get_child(student)


@contextmanager
def as_administrator():
	"""Saving a new Student makes its fee account (a Customer) in Education's own code, which checks
	the person's permission to make customers. Montessori roles have none, so after this page's own
	checks the child is made as Administrator; the change note still names the person."""
	user = frappe.session.user
	frappe.set_user("Administrator")
	try:
		yield
	finally:
		frappe.set_user(user)


# --- documents --------------------------------------------------------------------------------


def list_documents(student) -> list[dict]:
	files = frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Student", "attached_to_name": student, "is_folder": 0},
		fields=["name", "file_name", "file_size", "creation", "owner"],
		order_by="creation desc",
	)
	out = []
	for f in files:
		kind, _sep, rest = (f.file_name or "").partition(" - ")
		if kind not in DOCUMENT_KINDS:
			kind, rest = "Other", f.file_name
		ext = (f.file_name or "").rsplit(".", 1)[-1].lower()
		out.append(
			{
				"file": f.name,
				"kind": kind,
				"name": rest,
				"size": size_text(f.file_size),
				"when": formatdate(f.creation, "d MMM yyyy"),
				"photo": ext in PHOTO_TYPES,
			}
		)
	return out


def size_text(size) -> str:
	size = cint(size)
	return f"{size / 1024 / 1024:.1f} MB" if size >= 1024 * 1024 else f"{max(1, round(size / 1024))} KB"


@frappe.whitelist(methods=["POST"])
def upload_document(student: str, kind: str, filename: str, data: str):
	"""Keep a document with the child, private to the school. `data` is the file in base64."""
	check_child(student, edit=True)
	if kind not in DOCUMENT_KINDS:
		frappe.throw(_("Choose what the document is."))
	filename = re.sub(r"[\\/:*?\"<>|]+", " ", " ".join((filename or "").split()))[-100:]
	ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
	allowed = PHOTO_TYPES if kind == "Photo" else DOCUMENT_TYPES
	if ext not in allowed:
		frappe.throw(_("Upload a {0} file.").format(", ".join(sorted(allowed)).upper()))
	try:
		content = base64.b64decode((data or "").split(",", 1)[-1], validate=True)
	except Exception:
		frappe.throw(_("That file couldn't be read. Try again."))
	if not content:
		frappe.throw(_("That file is empty."))
	filename, content = shrink_image(filename, content, 1200 if kind == "Photo" else 2000)
	if len(content) > MAX_DOCUMENT_MB * 1024 * 1024:
		frappe.throw(_("Files can be at most {0} MB.").format(MAX_DOCUMENT_MB))
	if kind == "Photo":
		for old in list_documents(student):
			if old["kind"] == "Photo":
				frappe.delete_doc("File", old["file"], ignore_permissions=True)
	f = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"{kind} - {filename}",
			"attached_to_doctype": "Student",
			"attached_to_name": student,
			"is_private": 1,
			"content": content,
		}
	)
	f.flags.ignore_permissions = True
	try:
		f.insert()
	except Exception as e:
		if type(e).__module__.startswith("pypdf"):  # Frappe checks PDFs as they are saved
			frappe.throw(_("That PDF seems damaged. Save it again as a PDF and upload that."))
		raise
	if kind == "Photo":
		frappe.db.set_value("Student", student, "image", f.file_url)
	office.note_change(student, _("Added a document: {0} ({1}).").format(kind, filename))
	return get_child(student)


def child_file(student, file):
	if not frappe.db.exists(
		"File", {"name": file, "attached_to_doctype": "Student", "attached_to_name": student}
	):
		frappe.throw(_("No such document."), frappe.DoesNotExistError)
	return frappe.get_doc("File", file)


@frappe.whitelist(methods=["GET"])
def document(student: str, file: str):
	"""The document itself, to view in the browser (photos and PDFs) or download."""
	check_child(student)
	f = child_file(student, file)
	frappe.local.response.update(
		{
			"type": "download",
			"filename": f.file_name.partition(" - ")[2] or f.file_name,
			"filecontent": f.get_content(),
			"display_content_as": "inline",
		}
	)


@frappe.whitelist(methods=["POST"])
def remove_document(student: str, file: str):
	check_child(student, edit=True)
	f = child_file(student, file)
	if frappe.db.get_value("Student", student, "image") == f.file_url:
		frappe.db.set_value("Student", student, "image", None)
	frappe.delete_doc("File", f.name, ignore_permissions=True)
	office.note_change(student, _("Removed a document: {0}.").format(f.file_name))
	return get_child(student)
