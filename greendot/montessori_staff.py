# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori's staff, at /montessori-staff.

Each member of staff is an ERPNext Employee (HRMS is installed, so payroll can follow later),
ticked "Green Dot Montessori staff", with their branch (empty for the central office) and
designation. Their page has their details and photo, joining date, qualifications, experience,
training, private documents (CV, certificates, appointment letter…), emergency contact, their
login if they have one, and this month's attendance and leave.

Who sees what:
- The director and the central admin: every branch, and can change everything.
- Branch heads and centre heads: their branch's staff, and can change them.
- The accountant: every branch, to look.
- Teachers: their own page only.

Attendance and leave are in montessori_staff_attendance.py.
"""

import base64
import re

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, formatdate, getdate, today

from greendot.attendance import MONTESSORI_COMPANY
from greendot.montessori import (
	ACCOUNTANT,
	ALL_BRANCHES,
	BRANCH,
	BRANCH_FLAG,
	ROLES,
	branches,
	people,
)
from greendot.montessori import can_open as can_open_dashboard
from greendot.montessori_attendance import HEAD_ROLES
from greendot.uploads import shrink_image

STAFF_FLAG = "gd_montessori"  # Employee: Green Dot Montessori staff
TRAINING_FIELD = "gd_trainings"  # Employee: training records (Montessori Staff Training rows)
TRAINING = "Montessori Staff Training"
# Employee: their Montessori login. Not HRMS's user_id, whose every save gives the login the
# Employee role and Desk.
LOGIN_FIELD = "gd_login"
CLASS_FIELD = "gd_classroom"  # Employee: the class they teach (the branch's own class name, e.g. "Daisy")
EDIT_ROLES = HEAD_ROLES  # System Manager, director, central admin, branch and centre heads
VIEW_ROLES = EDIT_ROLES | {ACCOUNTANT}
EVERY_BRANCH_EDIT = {"System Manager", "Montessori Director", "Montessori Central Admin"}
DESIGNATIONS = (
	"Branch Head",
	"Centre Head",
	"Directress",
	"Teacher",
	"Assistant Teacher",
	"Coordinator",
	"Admin",
	"Accountant",
	"Front Office",
	"Ayah",
	"Housekeeping",
	"Driver",
	"Security",
)
DOCUMENT_KINDS = (
	"Photo",
	"CV",
	"Qualification certificate",
	"Experience letter",
	"Appointment letter",
	"ID proof",
	"Police verification",
	"Training certificate",
	"Other",
)
PHOTO_TYPES = {"jpg", "jpeg", "png", "webp"}
DOCUMENT_TYPES = PHOTO_TYPES | {"pdf", "doc", "docx"}
MAX_DOCUMENT_MB = 10
LEVELS = ("Under Graduate", "Graduate", "Post Graduate")
FIELDS = [
	"name",
	"employee_name",
	"first_name",
	"last_name",
	"gender",
	"date_of_birth",
	"date_of_joining",
	"designation",
	"branch",
	"cell_number",
	"personal_email",
	"current_address",
	"blood_group",
	"person_to_be_contacted",
	"relation",
	"emergency_phone_number",
	"status",
	"relieving_date",
	"reason_for_leaving",
	"image",
	LOGIN_FIELD,
	CLASS_FIELD,
]


# --- who -------------------------------------------------------------------------------------


def roles(user=None) -> set:
	return set(frappe.get_roles(user))


def can_view(user=None) -> bool:
	return bool(VIEW_ROLES & roles(user))


def can_edit(user=None) -> bool:
	return bool(EDIT_ROLES & roles(user))


def edits_every_branch(user=None) -> bool:
	return bool(EVERY_BRANCH_EDIT & roles(user))


def sees_every_branch(user=None) -> bool:
	return bool(ALL_BRANCHES & roles(user))


def is_staff(user=None) -> bool:
	return bool(({"System Manager", *ROLES}) & roles(user))


def check_staff():
	if not is_staff():
		frappe.throw(_("This page is for Green Dot Montessori's staff."), frappe.PermissionError)


def my_employee(user=None) -> str | None:
	user = user or frappe.session.user
	return frappe.db.get_value("Employee", {LOGIN_FIELD: user, STAFF_FLAG: 1}, "name")


def check_person(employee, edit=False) -> dict:
	"""The member of staff, if this person may see (or change) them."""
	check_staff()
	e = frappe.db.get_value("Employee", {"name": employee, STAFF_FLAG: 1}, FIELDS, as_dict=True)
	if not e:
		frappe.throw(_("No such member of staff."), frappe.DoesNotExistError)
	if not may_see(e, edit):
		frappe.throw(_("You can't see this member of staff."), frappe.PermissionError)
	return e


def may_see(e, edit=False) -> bool:
	user = frappe.session.user
	if edit:
		if not can_edit():
			return False
		return edits_every_branch() or (bool(e.branch) and e.branch in branches())
	if e.get(LOGIN_FIELD) == user:
		return True
	if not can_view():
		return False
	return sees_every_branch() or (bool(e.branch) and e.branch in branches())


def every_branch() -> list[str]:
	return frappe.get_all(BRANCH, filters={BRANCH_FLAG: 1}, pluck="name", order_by="branch asc")


def company() -> str:
	"""Green Dot Montessori's own company if it has one, else the default (the school's)."""
	if frappe.db.exists("Company", MONTESSORI_COMPANY):
		return MONTESSORI_COMPANY
	return (
		frappe.defaults.get_global_default("company") or frappe.get_all("Company", pluck="name", limit=1)[0]
	)


# --- the list ----------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_page(branch=None, show_left=0):
	check_staff()
	me = my_employee()
	viewer = can_view()
	mine = every_branch() if sees_every_branch() else branches()
	shown = mine if not branch or branch == "all" else [b for b in mine if b == branch]
	if branch and branch != "all" and not shown:
		frappe.throw(_("You can't see the {0} branch.").format(branch), frappe.PermissionError)
	staff = staff_rows(
		shown, central=sees_every_branch() and (not branch or branch == "all"), left=cint(show_left)
	)
	if not viewer:
		staff = [s for s in staff if s["employee"] == me]
	return {
		"viewer": viewer,
		"can_edit": can_edit(),
		"every": edits_every_branch(),
		"branches": mine,
		"branch": branch if branch in mine else "all",
		"designations": designations(),
		"genders": ["Female", "Male", "Other"],
		"blood_groups": ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"],
		"levels": LEVELS,
		"kinds": DOCUMENT_KINDS,
		"staff": staff,
		"birthdays": birthdays(shown, central=sees_every_branch()) if viewer else [],
		"me": me,
		"today": today(),
		"dashboard": can_open_dashboard(),
	}


def staff_rows(branch_list, central=False, left=False) -> list[dict]:
	filters = {STAFF_FLAG: 1, "status": ["in", ["Active", "Left"] if left else ["Active"]]}
	rows = frappe.get_all(
		"Employee",
		filters=filters,
		fields=FIELDS,
		order_by="employee_name asc",
	)
	rows = [r for r in rows if (r.branch in branch_list) or (central and not r.branch)]
	logins = {p["user"]: p["role"] for p in people()}
	return [
		{
			"employee": r.name,
			"name": r.employee_name,
			"designation": r.designation,
			"classroom": r.get(CLASS_FIELD),
			"branch": r.branch or "Central office",
			"mobile": r.cell_number,
			"joined": formatdate(r.date_of_joining, "MMM yyyy") if r.date_of_joining else None,
			"photo": photo_url(r),
			"initials": initials(r.employee_name),
			"left": r.status == "Left",
			"login": short_role(logins.get(r.get(LOGIN_FIELD))),
		}
		for r in rows
	]


def initials(name) -> str:
	return "".join(p[0] for p in (name or "?").split()[:2]).upper()


def short_role(role) -> str | None:
	return role.replace("Montessori ", "") if role else None


def photo_url(e) -> str | None:
	if not e.image:
		return None
	return f"/api/method/greendot.montessori_staff.photo?employee={e.name}"


def designations() -> list[str]:
	used = frappe.get_all(
		"Employee", filters={STAFF_FLAG: 1}, pluck="designation", distinct=True, order_by="designation asc"
	)
	return list(dict.fromkeys([*DESIGNATIONS, *[d for d in used if d]]))


def birthdays(branch_list, central=False, days=7) -> list[dict]:
	"""Staff birthdays from today for a week."""
	rows = frappe.get_all(
		"Employee",
		filters={STAFF_FLAG: 1, "status": "Active", "date_of_birth": ["is", "set"]},
		fields=["name", "employee_name", "date_of_birth", "branch", "cell_number"],
	)
	start = getdate(today())
	out = []
	for r in rows:
		if not (r.branch in branch_list or (central and not r.branch)):
			continue
		dob = getdate(r.date_of_birth)
		try:
			this_year = dob.replace(year=start.year)
		except ValueError:  # 29 February
			this_year = dob.replace(year=start.year, day=28)
		if this_year < start:
			this_year = this_year.replace(year=start.year + 1)
		ahead = date_diff(this_year, start)
		if ahead <= days:
			out.append(
				{
					"employee": r.name,
					"name": r.employee_name,
					"branch": r.branch or "Central office",
					"when": "Today"
					if ahead == 0
					else "Tomorrow"
					if ahead == 1
					else formatdate(this_year, "EEE d MMM"),
					"in_days": ahead,
					"wish": wish_url(r) if ahead == 0 else None,
				}
			)
	return sorted(out, key=lambda b: (b["in_days"], b["name"]))


def wish_url(e) -> str | None:
	from greendot.parent_messages import whatsapp_url

	if not e.cell_number:
		return None
	first = (e.employee_name or "").split()[0]
	return whatsapp_url(
		e.cell_number,
		f"Happy birthday, {first}! Wishing you a lovely year ahead, from all of us at Green Dot Montessori.",
	)


# --- one person ------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_person(employee: str):
	from greendot.montessori_appraisals import for_profile
	from greendot.montessori_staff_attendance import person_leave, person_month

	e = check_person(employee)
	doc = frappe.get_doc("Employee", employee)
	login = (
		next((p for p in people() if p["user"] == e.get(LOGIN_FIELD)), None) if e.get(LOGIN_FIELD) else None
	)
	return {
		"employee": e.name,
		"name": e.employee_name,
		"initials": initials(e.employee_name),
		"photo": photo_url(e),
		"details": {
			"first_name": e.first_name,
			"last_name": e.last_name,
			"gender": e.gender,
			"date_of_birth": str(e.date_of_birth) if e.date_of_birth else "",
			"date_of_joining": str(e.date_of_joining) if e.date_of_joining else "",
			"designation": e.designation or "",
			"classroom": e.get(CLASS_FIELD) or "",
			"branch": e.branch or "",
			"mobile": e.cell_number or "",
			"email": e.personal_email or "",
			"address": e.current_address or "",
			"blood_group": e.blood_group or "",
			"contact_name": e.person_to_be_contacted or "",
			"contact_relation": e.relation or "",
			"contact_mobile": e.emergency_phone_number or "",
		},
		"facts": {
			"joined": formatdate(e.date_of_joining, "d MMM yyyy") if e.date_of_joining else None,
			"service": service_text(e.date_of_joining, e.relieving_date if e.status == "Left" else None),
			"birthday": formatdate(e.date_of_birth, "d MMMM") if e.date_of_birth else None,
			"branch": e.branch or "Central office",
		},
		"left": {
			"date": formatdate(e.relieving_date, "d MMM yyyy") if e.relieving_date else None,
			"reason": e.reason_for_leaving,
		}
		if e.status == "Left"
		else None,
		"education": [
			{
				"qualification": r.qualification or "",
				"level": r.level or "",
				"school": r.school_univ or "",
				"year": r.year_of_passing or "",
				"score": r.class_per or "",
			}
			for r in doc.education
		],
		"experience": [
			{"school": r.company_name or "", "role": r.designation or "", "years": r.total_experience or ""}
			for r in doc.external_work_history
		],
		"training": [
			{
				"title": r.title or "",
				"provider": r.provider or "",
				"date": str(r.on) if r.on else "",
				"date_label": formatdate(r.on, "MMM yyyy") if r.on else "",
				"hours": r.hours or "",
			}
			for r in doc.get(TRAINING_FIELD) or []
		],
		"documents": list_documents(employee),
		"login": {"role": short_role(login["role"]), "mobile": login["mobile"]} if login else None,
		"month": person_month(e),
		"leave": person_leave(employee),
		"appraisals": for_profile(employee),
		"can_edit": may_see(e, edit=True),
		"me": e.get(LOGIN_FIELD) == frappe.session.user,
	}


def service_text(start, end=None) -> str | None:
	if not start:
		return None
	days = date_diff(end or today(), start)
	if days < 0:
		return "Joins " + formatdate(start, "d MMM yyyy")
	years, months = divmod(days // 30, 12)
	if not years and not months:
		return "New this month"
	parts = [
		f"{years} year{'s' if years != 1 else ''}" if years else "",
		f"{months} month{'s' if months != 1 else ''}" if months else "",
	]
	return " ".join(p for p in parts if p) + (" here" if not end else "")


# --- adding and changing ---------------------------------------------------------------------


def clean(value, limit=140) -> str:
	return " ".join(str(value or "").split())[:limit]


def check_mobile(value, label) -> str | None:
	from greendot.logins import parse_mobile

	if not value:
		return None
	number = parse_mobile(value)
	if not number:
		frappe.throw(_("{0}: {1} is not a 10-digit mobile number.").format(label, value))
	return number


def check_date(value, label, past_only=False):
	if not value:
		return None
	day = getdate(value)
	if day.year < 1940 or day > getdate(add_days(today(), 366)):
		frappe.throw(_("{0}: please check the date.").format(label))
	if past_only and day > getdate(today()):
		frappe.throw(_("{0} can't be in the future.").format(label))
	return day


@frappe.whitelist(methods=["POST"])
def save_person(values, employee=None):
	"""Add a member of staff, or correct their details."""
	values = frappe.parse_json(values) if isinstance(values, str) else values or {}
	if employee:
		check_person(employee, edit=True)
	else:
		check_staff()
		if not can_edit():
			frappe.throw(_("Only the heads can add staff."), frappe.PermissionError)
	first, last = clean(values.get("first_name"), 60), clean(values.get("last_name"), 60)
	if not first:
		frappe.throw(_("Type their first name."))
	gender = values.get("gender")
	if gender not in ("Female", "Male", "Other"):
		frappe.throw(_("Choose female, male or other."))
	branch = values.get("branch") or None
	if branch and branch not in (every_branch() if edits_every_branch() else branches()):
		frappe.throw(_("You can't put staff in the {0} branch.").format(branch), frappe.PermissionError)
	if not branch and not edits_every_branch():
		frappe.throw(_("Choose their branch."))
	joined = check_date(values.get("date_of_joining"), _("Joining date"))
	if not joined:
		frappe.throw(_("Type the date they joined."))
	born = check_date(values.get("date_of_birth"), _("Date of birth"), past_only=True)
	if born and date_diff(joined, born) < 16 * 365:
		frappe.throw(_("Please check the date of birth and the joining date."))
	designation = clean(values.get("designation"), 60)
	if not designation:
		frappe.throw(_("Choose what they do."))
	if not frappe.db.exists("Designation", designation):
		frappe.get_doc({"doctype": "Designation", "designation_name": designation}).insert(
			ignore_permissions=True
		)
	mobile = check_mobile(values.get("mobile"), _("Mobile"))
	if mobile:
		taken = frappe.db.get_value(
			"Employee",
			{"cell_number": mobile, STAFF_FLAG: 1, "status": "Active", "name": ["!=", employee or ""]},
			"employee_name",
		)
		if taken:
			frappe.throw(_("{0} already has the mobile {1}.").format(taken, mobile))
	blood = values.get("blood_group") or ""
	if blood and blood not in ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"):
		frappe.throw(_("Choose the blood group from the list."))
	email = clean(values.get("email"), 140)
	if email and not frappe.utils.validate_email_address(email):
		frappe.throw(_("{0} is not an email address.").format(email))

	doc = frappe.get_doc("Employee", employee) if employee else frappe.new_doc("Employee")
	doc.update(
		{
			"first_name": first,
			"last_name": last or None,
			"gender": gender,
			"date_of_birth": born,
			"date_of_joining": joined,
			"designation": designation,
			"branch": branch,
			CLASS_FIELD: clean(values.get("classroom"), 60) or None,
			"cell_number": mobile,
			"personal_email": email or None,
			"current_address": clean(values.get("address"), 300) or None,
			"blood_group": blood,
			"person_to_be_contacted": clean(values.get("contact_name"), 80) or None,
			"relation": clean(values.get("contact_relation"), 40) or None,
			"emergency_phone_number": check_mobile(values.get("contact_mobile"), _("Emergency contact")),
			STAFF_FLAG: 1,
		}
	)
	if not employee:
		doc.update({"company": company(), "status": "Active", "create_user_permission": 0})
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = not born  # the date of birth isn't always known when someone joins
	doc.save()
	link_login(doc)
	return get_person(doc.name)


def link_login(doc):
	"""Link the member of staff to their Montessori login (same mobile number)."""
	if not doc.cell_number:
		return
	user = next((p["user"] for p in people() if p["mobile"] == doc.cell_number), None)
	if (
		user
		and doc.get(LOGIN_FIELD) != user
		and not frappe.db.exists("Employee", {LOGIN_FIELD: user, "name": ["!=", doc.name]})
	):
		frappe.db.set_value("Employee", doc.name, LOGIN_FIELD, user, update_modified=False)


@frappe.whitelist(methods=["POST"])
def save_lists(employee: str, education=None, experience=None, training=None):
	"""Qualifications, experience and training: each list replaces what was there."""
	check_person(employee, edit=True)
	doc = frappe.get_doc("Employee", employee)
	if education is not None:
		rows = frappe.parse_json(education) if isinstance(education, str) else education
		doc.set("education", [])
		for r in rows[:15]:
			if not clean(r.get("qualification")):
				continue
			year = cint(r.get("year"))
			if year and not (1950 <= year <= getdate(today()).year + 1):
				frappe.throw(_("Please check the year: {0}.").format(year))
			doc.append(
				"education",
				{
					"qualification": clean(r.get("qualification"), 100),
					"level": r.get("level") if r.get("level") in LEVELS else None,
					"school_univ": clean(r.get("school"), 140),
					"year_of_passing": year or None,
					"class_per": clean(r.get("score"), 20),
				},
			)
	if experience is not None:
		rows = frappe.parse_json(experience) if isinstance(experience, str) else experience
		doc.set("external_work_history", [])
		for r in rows[:15]:
			if not clean(r.get("school")):
				continue
			doc.append(
				"external_work_history",
				{
					"company_name": clean(r.get("school"), 140),
					"designation": clean(r.get("role"), 80),
					"total_experience": clean(r.get("years"), 30),
				},
			)
	if training is not None:
		rows = frappe.parse_json(training) if isinstance(training, str) else training
		doc.set(TRAINING_FIELD, [])
		for r in rows[:40]:
			if not clean(r.get("title")):
				continue
			hours = frappe.utils.flt(r.get("hours"))
			if hours < 0 or hours > 2000:
				frappe.throw(_("Please check the hours."))
			doc.append(
				TRAINING_FIELD,
				{
					"title": clean(r.get("title"), 140),
					"provider": clean(r.get("provider"), 140),
					"on": check_date(r.get("date"), _("Training date"), past_only=True),
					"hours": hours or None,
				},
			)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.save()
	return get_person(employee)


@frappe.whitelist(methods=["POST"])
def mark_left(employee: str, relieving_date: str, reason=None):
	e = check_person(employee, edit=True)
	day = check_date(relieving_date, _("Last day"))
	if not day:
		frappe.throw(_("Type their last day."))
	if e.date_of_joining and day < getdate(e.date_of_joining):
		frappe.throw(_("The last day can't be before they joined."))
	doc = frappe.get_doc("Employee", employee)
	doc.update({"status": "Left", "relieving_date": day, "reason_for_leaving": clean(reason, 300) or None})
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.save()
	return get_person(employee)


@frappe.whitelist(methods=["POST"])
def mark_current(employee: str):
	check_person(employee, edit=True)
	doc = frappe.get_doc("Employee", employee)
	doc.update({"status": "Active", "relieving_date": None, "reason_for_leaving": None})
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.save()
	return get_person(employee)


# --- documents and photo ---------------------------------------------------------------------


def list_documents(employee) -> list[dict]:
	files = frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Employee", "attached_to_name": employee, "is_folder": 0},
		fields=["name", "file_name", "file_size", "creation"],
		order_by="creation desc",
	)
	out = []
	for f in files:
		kind, _sep, rest = (f.file_name or "").partition(" - ")
		if kind not in DOCUMENT_KINDS:
			kind, rest = "Other", f.file_name
		out.append(
			{
				"file": f.name,
				"kind": kind,
				"name": rest,
				"size": size_text(f.file_size),
				"when": formatdate(f.creation, "d MMM yyyy"),
				"url": f"/api/method/greendot.montessori_staff.document?employee={employee}&file={f.name}",
			}
		)
	return out


def size_text(size) -> str:
	size = cint(size)
	return f"{size / 1024 / 1024:.1f} MB" if size >= 1024 * 1024 else f"{max(1, round(size / 1024))} KB"


@frappe.whitelist(methods=["POST"])
def upload_document(employee: str, kind: str, filename: str, data: str):
	"""Keep a document with the member of staff, private to the school. `data` is base64."""
	check_person(employee, edit=True)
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
		for old in list_documents(employee):
			if old["kind"] == "Photo":
				frappe.delete_doc("File", old["file"], ignore_permissions=True)
	f = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"{kind} - {filename}",
			"attached_to_doctype": "Employee",
			"attached_to_name": employee,
			"is_private": 1,
			"content": content,
		}
	)
	f.flags.ignore_permissions = True
	try:
		f.insert()
	except Exception as e:
		if type(e).__module__.startswith("pypdf"):
			frappe.throw(_("That PDF seems damaged. Save it again as a PDF and upload that."))
		raise
	if kind == "Photo":
		frappe.db.set_value("Employee", employee, "image", f.file_url)
	return get_person(employee)


def staff_file(employee, file):
	if not frappe.db.exists(
		"File", {"name": file, "attached_to_doctype": "Employee", "attached_to_name": employee}
	):
		frappe.throw(_("No such document."), frappe.DoesNotExistError)
	return frappe.get_doc("File", file)


def send(f):
	frappe.local.response.update(
		{
			"type": "download",
			"filename": f.file_name.partition(" - ")[2] or f.file_name,
			"filecontent": f.get_content(),
			"display_content_as": "inline",
		}
	)


@frappe.whitelist(methods=["GET"])
def document(employee: str, file: str):
	check_person(employee)
	send(staff_file(employee, file))


@frappe.whitelist(methods=["GET"])
def photo(employee: str):
	e = check_person(employee)
	name = e.image and frappe.db.get_value(
		"File", {"file_url": e.image, "attached_to_doctype": "Employee", "attached_to_name": employee}
	)
	if not name:
		frappe.throw(_("No photo."), frappe.DoesNotExistError)
	send(frappe.get_doc("File", name))


@frappe.whitelist(methods=["POST"])
def remove_document(employee: str, file: str):
	check_person(employee, edit=True)
	f = staff_file(employee, file)
	if frappe.db.get_value("Employee", employee, "image") == f.file_url:
		frappe.db.set_value("Employee", employee, "image", None)
	frappe.delete_doc("File", f.name, ignore_permissions=True)
	return get_person(employee)
