# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Parent login slips, class by class: /parent-logins.

The office picks a class and sees every family's login: signed in, made but never used, or none.
It ticks the parents who need a slip (by default, those with no login) and prints A4 cut-out slips,
one per parent, with all their children, their mobile number, a temporary password and a QR code
that opens the parents' page. Passwords are shown only on these slips and are not kept anywhere.

A parent who already has a login gets a new password on the slip, and the old one stops working.
A parent whose number is also a staff login (a teacher who is also a parent) keeps their staff
password: the office can't change staff passwords, and the slip tells them to use theirs.

Each slip is noted on the parent's record (an Info comment), so the page shows "Slip printed on …".
"""

import base64
import io
import json
from urllib.parse import urlsplit

import frappe
import pyqrcode
from frappe import _
from frappe.utils import cint, formatdate, get_fullname, get_url
from frappe.utils.password import update_password

from greendot.attendance import short_label
from greendot.logins import make_guardian_login, make_temporary_password, parse_mobile
from greendot.parent_home import PLACEHOLDER_GUARDIAN, current_classes, display_name
from greendot.parent_portal import PARENT_ROLE
from greendot.students import check_office, year_groups

SLIP_NOTE = "Login slip printed"
MOST_SLIPS = 150  # parents in one go; a class has at most about 80
RELATION_ORDER = {"Father": 0, "Mother": 1}


@frappe.whitelist(methods=["GET"])
def get_page():
	check_office()
	return {"classes": [{"group": g, "label": short_label(g)} for g in year_groups()]}


@frappe.whitelist(methods=["GET"])
def get_class(student_group: str):
	"""The class's families in roll order, each with its parents' login status."""
	check_office()
	if student_group not in year_groups():
		frappe.throw(_("Choose a class from this year."))
	rows = frappe.get_all(
		"Student Group Student",
		filters={"parent": student_group, "active": 1},
		fields=["student", "student_name", "group_roll_number"],
		order_by="group_roll_number asc, student_name asc",
	)
	enabled = set(
		frappe.get_all(
			"Student", filters={"name": ["in", [r.student for r in rows] or [""]], "enabled": 1}, pluck="name"
		)
	)
	rows = [r for r in rows if r.student in enabled]
	return {
		"group": student_group,
		"title": short_label(student_group),
		"families": families(rows),
	}


@frappe.whitelist(methods=["GET"])
def get_family(student: str):
	"""One child's family, for a parent who comes to the office for a new slip."""
	check_office()
	s = frappe.db.get_value("Student", student, ["name", "student_name", "enabled"], as_dict=True)
	if not s:
		frappe.throw(_("No such student."), frappe.DoesNotExistError)
	klass = current_classes([student]).get(student) or {}
	row = frappe._dict(student=s.name, student_name=s.student_name, group_roll_number=klass.get("roll"))
	return {
		"group": None,
		"title": display_name(s.student_name),
		"families": families([row]),
	}


def families(rows) -> list[dict]:
	"""Children who share the same parents are one family (twins in one class)."""
	links = frappe.get_all(
		"Student Guardian",
		filters={"parenttype": "Student", "parent": ["in", [r.student for r in rows] or [""]]},
		fields=["parent", "guardian", "relation", "idx"],
		order_by="idx asc",
	)
	by_student = {}
	for link in links:
		by_student.setdefault(link.parent, []).append(link)
	status = login_status({link.guardian for link in links})

	result = {}
	for r in rows:
		parents = sorted(
			by_student.get(r.student, []), key=lambda link: (RELATION_ORDER.get(link.relation, 2), link.idx)
		)
		key = tuple(sorted(link.guardian for link in parents)) or (r.student,)
		family = result.setdefault(
			key,
			{
				"children": [],
				"parents": [
					dict(status[link.guardian], relation=link.relation or "")
					for link in parents
					if link.guardian in status
				],
			},
		)
		family["children"].append(
			{"student": r.student, "name": display_name(r.student_name), "roll": r.group_roll_number}
		)
	return list(result.values())


def login_status(guardians) -> dict:
	"""For each guardian: name, mobile and login status, and when their last slip was printed.

	status is "signed in", "made" (never used), "none", "staff" (their number is a staff login,
	which the office can't reset) or "no mobile".
	"""
	rows = frappe.get_all(
		"Guardian",
		filters={"name": ["in", list(guardians) or [""]]},
		fields=["name", "guardian_name", "mobile_number", "user"],
	)
	mobiles = {g.name: parse_mobile(g.mobile_number) for g in rows}
	users_by_mobile = dict(
		frappe.get_all(
			"User",
			filters={"mobile_no": ["in", [m for m in mobiles.values() if m] or [""]]},
			fields=["mobile_no", "name"],
			as_list=True,
		)
	)
	user_of = {g.name: g.user or users_by_mobile.get(mobiles[g.name]) for g in rows}
	users = {
		u.name: u
		for u in frappe.get_all(
			"User",
			filters={"name": ["in", [u for u in user_of.values() if u] or [""]]},
			fields=["name", "enabled", "last_login"],
		)
	}
	staff = staff_users(users)
	slips = last_slips([g.name for g in rows])

	result = {}
	for g in rows:
		user = users.get(user_of[g.name])
		if not mobiles[g.name]:
			status = "no mobile"
		elif user and user.name in staff:
			status = "staff"
		elif user and g.user == user.name and user.enabled:
			status = "signed in" if user.last_login else "made"
		else:
			status = "none"
		result[g.name] = {
			"guardian": g.name,
			"name": parent_label(g.guardian_name),
			"mobile": mobiles[g.name],
			"status": status,
			"slip": slips.get(g.name),
		}
	return result


def staff_users(users) -> set:
	"""Logins with any role beyond a parent's: their passwords aren't the office's to change."""
	roles = frappe.get_all(
		"Has Role",
		filters={"parenttype": "User", "parent": ["in", list(users) or [""]], "role": ["!=", PARENT_ROLE]},
		pluck="parent",
	)
	return set(roles)


def last_slips(guardians) -> dict:
	notes = frappe.get_all(
		"Comment",
		filters={
			"reference_doctype": "Guardian",
			"reference_name": ["in", guardians or [""]],
			"comment_type": "Info",
			"content": ["like", SLIP_NOTE + "%"],
		},
		fields=["reference_name", "owner", "creation"],
		order_by="creation desc",
	)
	result = {}
	for n in notes:
		result.setdefault(
			n.reference_name,
			_("Slip printed {0} by {1}").format(
				formatdate(n.creation, "d MMM"), display_name(get_fullname(n.owner)).split(" ")[0]
			),
		)
	return result


def parent_label(name) -> str | None:
	"""None for the import's stand-in "Parent of …" names."""
	name = name or ""
	return None if name.startswith(PLACEHOLDER_GUARDIAN) else display_name(name)


# --- making the slips -------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def make_slips(guardians):
	"""Make or reset the chosen parents' logins and return one slip each, with the password.

	Two parent records with the same number share one login, so they get one slip between them.
	"""
	check_office()
	if isinstance(guardians, str):
		guardians = json.loads(guardians)
	guardians = list(dict.fromkeys(g for g in guardians or [] if isinstance(g, str)))
	if not guardians:
		frappe.throw(_("Tick the parents who need a slip."))
	if len(guardians) > MOST_SLIPS:
		frappe.throw(_("Print at most {0} slips at a time.").format(MOST_SLIPS))

	status = login_status(guardians)
	missing = [g for g in guardians if g not in status]
	if missing:
		frappe.throw(_("A parent on the list no longer exists. Open the class again."))
	no_number = [status[g] for g in guardians if status[g]["status"] == "no mobile"]
	if no_number:
		frappe.throw(
			_("{0} has no mobile number. Add it on the Students page first.").format(
				no_number[0]["name"] or _("A parent")
			)
		)

	by_mobile = {}
	for g in guardians:
		by_mobile.setdefault(status[g]["mobile"], []).append(g)
	children = children_of(guardians)
	slips = []
	for mobile, same in by_mobile.items():
		password, kind = give_login(same, mobile)
		for g in same:
			note_slip(g, kind)
		names = [status[g]["name"] for g in same if status[g]["name"]]
		kids = list({c["student"]: c for g in same for c in children.get(g, [])}.values())
		slips.append(
			{
				"name": names[0] if names else None,
				"mobile": mobile,
				"password": password,
				"kind": kind,
				"children": kids,
			}
		)
	url = get_url("/parent")
	return {"site": urlsplit(url).netloc, "url": url, "qr": qr_code(url), "slips": slips}


def give_login(guardians, mobile):
	"""Make or reset the login for one mobile number; return (temporary password, kind).

	kind is "new", "reset" (the old password stops working) or "staff": the number is a staff login,
	whose password stays as it is; the parent records are linked to it so it opens the parents' page.
	"""
	user = frappe.db.get_value("User", {"mobile_no": mobile}, ["name", "enabled"], as_dict=True)
	if not user:
		new_user, password = make_guardian_login(guardians[0])
		for g in guardians[1:]:
			frappe.db.set_value("Guardian", g, "user", new_user.name)
		return password, "new"

	if not frappe.db.exists("Has Role", {"parenttype": "User", "parent": user.name, "role": PARENT_ROLE}):
		# one role row, rather than User.save(): the office may not edit users, least of all staff
		frappe.get_doc(
			{
				"doctype": "Has Role",
				"parenttype": "User",
				"parentfield": "roles",
				"parent": user.name,
				"role": PARENT_ROLE,
			}
		).db_insert()
		frappe.clear_cache(user=user.name)
	for g in guardians:
		frappe.db.set_value("Guardian", g, "user", user.name)
	if user.name in staff_users({user.name: user}):
		return None, "staff"
	password = make_temporary_password()
	update_password(user.name, password)
	if not cint(user.enabled):
		frappe.db.set_value("User", user.name, "enabled", 1)
	return password, "reset"


def children_of(guardians) -> dict:
	"""Each guardian's current children, with their classes, for the slip."""
	links = frappe.get_all(
		"Student Guardian",
		filters={"parenttype": "Student", "guardian": ["in", guardians]},
		fields=["parent", "guardian"],
	)
	students = {
		s.name: s
		for s in frappe.get_all(
			"Student",
			filters={"name": ["in", [link.parent for link in links] or [""]], "enabled": 1},
			fields=["name", "student_name"],
		)
	}
	classes = current_classes(list(students))
	result = {}
	for link in links:
		s = students.get(link.parent)
		if s:
			result.setdefault(link.guardian, []).append(
				{
					"student": s.name,
					"name": display_name(s.student_name),
					"class_label": (classes.get(s.name) or {}).get("label") or "",
				}
			)
	return result


def note_slip(guardian, kind):
	what = {"new": _("new login"), "reset": _("new password"), "staff": _("uses their staff login")}[kind]
	frappe.get_doc(
		{
			"doctype": "Comment",
			"comment_type": "Info",
			"reference_doctype": "Guardian",
			"reference_name": guardian,
			"content": f"{SLIP_NOTE}: {what}.",
		}
	).insert(ignore_permissions=True)


def qr_code(url) -> str:
	"""The parents' page as a QR code, an SVG data URI that prints sharp."""
	buf = io.BytesIO()
	pyqrcode.create(url, error="M").svg(buf, scale=1, omithw=True, xmldecl=False, svgns=True, quiet_zone=0)
	return "data:image/svg+xml;base64," + base64.b64encode(buf.getvalue()).decode()
