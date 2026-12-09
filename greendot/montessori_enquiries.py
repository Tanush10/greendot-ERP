# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori's admission enquiries, at /montessori-enquiries.

The same Admission Enquiry as the International School's /enquiries, with its Montessori branch set:
the child, the class (M0 to M4) and year they want, the parent's name and mobile, how they heard
about the school, a status (New, Follow up, Visited, Admitted, Not joining), the next follow-up date
and dated notes. Follow-ups due today, or overdue, come first.

Each branch's head and centre head see their own branch's enquiries; the director and the central
admin see every branch's, and can move an enquiry to another branch (a family that lives nearer
another one). Admit makes the child a Montessori child in the branch's class in one step, as
/montessori-children's "Add a child" does: the parent (reused when a brother or sister is already at
either school), the Student with its Reg. No., the enrolment and the place on the class list. Next
year's classes are made on the first admission into them.

The International School's /enquiries leaves these out (admissions.py), and its Lead Manager link
only brings in International School leads.
"""

import re

import frappe
from frappe import _
from frappe.utils import formatdate, getdate, today, validate_email_address

from greendot import students as office
from greendot.admissions import (
	ADMITTED,
	ENQUIRY,
	FOLLOW_UP_STATUSES,
	NOT_JOINING,
	OPEN,
	SOURCES,
	add_note,
	admission_years,
	default_joining_date,
	enquiry_row,
	siblings,
	year_dates,
)
from greendot.attendance import short_label
from greendot.logins import parse_mobile
from greendot.montessori import (
	ALL_BRANCHES,
	BRANCH_FIELD,
	BRANCH_HEAD,
	CENTRAL_ADMIN,
	CENTRE_HEAD,
	DIRECTOR,
	PROGRAMS,
	REG_FIELD,
	branches,
	group_name,
	make_classes,
)
from greendot.montessori_children import AGES, as_administrator
from greendot.parent_import import fold

ROLES = {"System Manager", DIRECTOR, CENTRAL_ADMIN, BRANCH_HEAD, CENTRE_HEAD}
RELATIONS = ("Father", "Mother", "Others")
LISTED = 300


# --- who may do what --------------------------------------------------------------------------


def can_open(user=None) -> bool:
	return bool(ROLES & set(frappe.get_roles(user)))


def check_open():
	if not can_open():
		frappe.throw(
			_("Only Green Dot Montessori's office and branch heads can open enquiries."),
			frappe.PermissionError,
		)


def every_branch() -> bool:
	return bool(ALL_BRANCHES & set(frappe.get_roles()))


def check_branch(branch):
	if not branch or branch not in branches():
		frappe.throw(_("Choose one of your branches."), frappe.PermissionError)


def enquiry_doc(name):
	"""The enquiry, if it's a Montessori one in this person's branches."""
	check_open()
	branch = frappe.db.get_value(ENQUIRY, name, "branch") if name else None
	if not branch or branch not in branches():
		frappe.throw(_("No such enquiry in your branches."), frappe.DoesNotExistError)
	return frappe.get_doc(ENQUIRY, name)


# --- the page ---------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_page():
	check_open()
	mine = branches()
	return {
		"today": today(),
		"branches": mine,
		"every_branch": every_branch(),
		"can_admit": office_may_admit(),
		"classes": [p for p in PROGRAMS if frappe.db.exists("Program", p)] or list(PROGRAMS),
		"years": admission_years(),
		"sources": SOURCES,
		"relations": RELATIONS,
		"genders": frappe.get_all("Gender", pluck="name", order_by="name asc"),
		"counts": counts(pick(None)),
	}


def pick(branch) -> list[str]:
	"""The branches to show: one of this person's, or all of them."""
	mine = branches()
	if branch and branch != "all":
		check_branch(branch)
		return [branch]
	return mine


@frappe.whitelist(methods=["GET"])
def list_enquiries(view: str = "open", query: str = "", branch=None):
	check_open()
	shown = pick(branch)
	filters = {
		"open": {"status": ["in", OPEN]},
		"admitted": {"status": ADMITTED},
		"not joining": {"status": NOT_JOINING},
	}.get(view, {})
	filters["branch"] = ["in", shown or [""]]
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
		rows.sort(key=lambda r: (r.next_follow_up is None, r.next_follow_up or getdate(today())))
	return {"rows": [row(r) for r in rows], "counts": counts(shown)}


def counts(shown) -> dict:
	base = {"branch": ["in", shown or [""]]}
	by_status = dict(
		frappe.get_all(
			ENQUIRY,
			filters=base,
			fields=["status", {"COUNT": "*", "as": "n"}],
			group_by="status",
			as_list=True,
		)
	)
	return {
		"open": sum(by_status.get(s, 0) for s in OPEN),
		"due": frappe.db.count(ENQUIRY, base | {"status": ["in", OPEN], "next_follow_up": ["<=", today()]}),
		"admitted": by_status.get(ADMITTED, 0),
		"not joining": by_status.get(NOT_JOINING, 0),
		"all": sum(by_status.values()),
	}


def row(r) -> dict:
	out = enquiry_row(r)
	out["class_label"] = r.program or ""
	out["branch"] = r.branch
	out["reg"] = r.admission_number or ""
	return out


def due_count(shown) -> int:
	"""Follow-ups due today or overdue in these branches, for the dashboard."""
	return frappe.db.count(
		ENQUIRY, {"branch": ["in", shown or [""]], "status": ["in", OPEN], "next_follow_up": ["<=", today()]}
	)


# --- one enquiry ------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_enquiry(name: str):
	doc = enquiry_doc(name)
	out = row(doc)
	out["notes"] = [line for line in (doc.notes or "").splitlines() if line.strip()]
	out["siblings"] = siblings(out["mobile"])
	if doc.status == ADMITTED and doc.student:
		group = frappe.db.get_value(
			"Student Group Student",
			{
				"student": doc.student,
				"active": 1,
				"parent": group_name(doc.program, doc.branch, doc.joining_year),
			},
			"parent",
		)
		out["admitted"] = {"student": doc.student, "class_label": short_label(group) if group else ""}
	elif doc.status != ADMITTED:
		out["admit"] = {
			"class_label": f"{doc.program} · {doc.branch} · {doc.joining_year}",
			"reg": next_reg(doc.branch),
			"joining_date": str(default_joining_date(doc.joining_year)),
		}
	return out


def next_reg(branch) -> str:
	"""A suggested Reg. No.: one after the branch's highest, kept in the same form ("RK/045" → "RK/046").

	Only when the branch's numbers end in digits; otherwise blank for the office to type."""
	regs = frappe.get_all(
		"Student", filters={BRANCH_FIELD: branch, REG_FIELD: ["is", "set"]}, pluck=REG_FIELD
	)
	best = None
	for reg in regs:
		m = re.fullmatch(r"(.*?)(\d+)", reg.strip())
		if m and (best is None or int(m[2]) > int(best[2])):
			best = m
	if not best:
		return ""
	number = str(int(best[2]) + 1).zfill(len(best[2]))
	return best[1] + number


# --- noting an enquiry ------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def save_enquiry(
	child_name: str,
	branch: str,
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
	check_open()
	child_name = " ".join((child_name or "").split())[:140]
	parent_name = " ".join((parent_name or "").split())[:140]
	if not child_name:
		frappe.throw(_("Type the child's name."))
	if not parent_name:
		frappe.throw(_("Type the parent's name."))
	check_branch(branch)
	number = parse_mobile(mobile)
	if not number:
		frappe.throw(_("{0} is not a 10-digit mobile number.").format(mobile or _("That")))
	if program not in PROGRAMS:
		frappe.throw(_("Choose the class they want."))
	if joining_year not in admission_years():
		frappe.throw(_("Choose this school year or the next."))
	email = (email or "").strip() or None
	if email and not validate_email_address(email):
		frappe.throw(_("{0} is not an email address.").format(email))
	dob = getdate(date_of_birth) if date_of_birth else None
	if dob:
		check_age(dob)
	if gender and not frappe.db.exists("Gender", gender):
		frappe.throw(_("Choose the gender from the list."))
	day = getdate(next_follow_up) if next_follow_up else None

	if name:
		doc = enquiry_doc(name)
		if doc.status == ADMITTED:
			frappe.throw(
				_("{0} is admitted. Correct their details on the Children page.").format(doc.child_name)
			)
		if branch != doc.branch:
			add_note(doc, _("Moved from {0} to {1}.").format(doc.branch, branch))
	else:
		same = frappe.db.get_value(
			ENQUIRY,
			{"mobile": number, "child_name": child_name, "status": ["in", OPEN], "branch": ["is", "set"]},
			["name", "branch"],
			as_dict=True,
		)
		if same:
			frappe.throw(
				_("{0} from this number is already on the list ({1}, {2}).").format(
					child_name, same.name, same.branch
				)
			)
		doc = frappe.new_doc(ENQUIRY)
		doc.status = "New"
	doc.update(
		{
			"child_name": child_name,
			"branch": branch,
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
			"next_follow_up": day or doc.next_follow_up,
		}
	)
	if note and note.strip():
		add_note(doc, note)
	doc.flags.ignore_permissions = True
	doc.save() if name else doc.insert()
	return get_enquiry(doc.name)


def check_age(dob):
	years = office.age_on(dob, getdate(today()))
	if years not in AGES and not (years == 0 and dob <= getdate(today())):
		frappe.throw(_("That date of birth makes the child {0} years old. Check the year.").format(years))


@frappe.whitelist(methods=["POST"])
def follow_up(name: str, status: str, note=None, next_follow_up=None):
	"""Note a call or visit: the new status, what was said, and when to follow up next."""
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


# --- admitting --------------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def admit(name: str, joining_date: str, date_of_birth=None, gender=None, reg=None):
	"""Make the child a Montessori child in the branch's class for the year, with their parent."""
	from greendot.montessori_import import add_to_group, create_student, enroll
	from greendot.student_import import ensure_student_customer_group

	doc = enquiry_doc(name)
	if doc.status == ADMITTED:
		frappe.throw(_("{0} is already admitted.").format(doc.child_name))
	if not office_may_admit():
		frappe.throw(_("Your login can note enquiries but not admit children."), frappe.PermissionError)
	year = doc.joining_year
	dob = getdate(date_of_birth) if date_of_birth else None
	if dob:
		check_age(dob)
	if gender and not frappe.db.exists("Gender", gender):
		frappe.throw(_("Choose the child's gender."))
	reg = re.sub(r"\s+", "", reg or "")[:40]
	if reg and frappe.db.exists("Student", {REG_FIELD: reg, BRANCH_FIELD: doc.branch}):
		frappe.throw(_("Reg. No. {0} is already a child's at {1}.").format(reg, doc.branch))
	joined = getdate(joining_date) if joining_date else default_joining_date(year)
	start, end = year_dates(year)
	if not start <= joined <= end:
		frappe.throw(
			_("The joining date must be in the {0} school year ({1} to {2}).").format(
				year, formatdate(start, "d MMM yyyy"), formatdate(end, "d MMM yyyy")
			)
		)
	same = [
		s.name
		for s in frappe.get_all(
			"Student", filters={BRANCH_FIELD: doc.branch, "enabled": 1}, fields=["name", "student_name"]
		)
		if fold(s.student_name) == fold(doc.child_name)
	]
	if same:
		frappe.throw(_("{0} is already a child at {1}.").format(doc.child_name, doc.branch))

	key = "mother" if doc.relation == "Mother" else "father"
	nobody = {"name": "", "mobile": None, "other": None, "email": ""}
	parent = {
		"name": doc.parent_name,
		"mobile": parse_mobile(doc.mobile),
		"other": None,
		"email": doc.email or "",
	}
	c = {
		"name": doc.child_name,
		"branch": doc.branch,
		"program": doc.program,
		"reg": reg,
		"dob": str(dob) if dob else None,
		"gender": gender or None,
		"address": "",
		"father": nobody,
		"mother": nobody,
		key: parent,
	}
	with as_administrator():
		make_year(year)
		make_classes(doc.branch, year, [doc.program])
		group = group_name(doc.program, doc.branch, year)
		ensure_student_customer_group()
		student = create_student(c, {})
		if doc.relation == "Others":
			frappe.db.set_value("Student Guardian", {"parent": student}, "relation", "Others")
		enroll(student, c, year, joined)
		# enrolling sets the joining date to the year's start; keep the day they really join
		frappe.db.set_value("Student", student, "joining_date", joined)
		add_to_group(group, [(student, c)])

	doc.update(
		{
			"status": ADMITTED,
			"student": student,
			"admission_number": reg or None,
			"date_of_birth": dob or doc.date_of_birth,
			"gender": gender or doc.gender,
			"next_follow_up": None,
		}
	)
	add_note(
		doc,
		_("Admitted to {0}").format(short_label(group)) + (_(", Reg. No. {0}.").format(reg) if reg else "."),
	)
	doc.flags.ignore_permissions = True
	doc.save()
	office.note_change(student, _("Admitted from enquiry {0} to {1}.").format(doc.name, short_label(group)))
	return get_enquiry(name)


def office_may_admit() -> bool:
	"""Those who add children on /montessori-children (all of this page's roles today)."""
	from greendot.montessori_children import can_edit

	return can_edit()


def make_year(year):
	if frappe.db.exists("Academic Year", year):
		return
	start, end = year_dates(year)
	frappe.get_doc(
		{
			"doctype": "Academic Year",
			"academic_year_name": year,
			"year_start_date": start,
			"year_end_date": end,
		}
	).insert(ignore_permissions=True)


def dashboard_line(shown) -> dict:
	"""For the /montessori dashboard's enquiries tile."""
	return {"due": due_count(shown), "open": counts(shown)["open"]} if can_open() else {}
