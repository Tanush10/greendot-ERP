# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori: the second school, with its branches, in the same ERP and the same logins.

One database for both schools. A Montessori branch is an ERPNext Branch ticked "Green Dot Montessori
branch"; each branch has its classes (M0 to M4) for each school year, as Student Groups
named "M1 · Whitefield (2026-27)". A Montessori child is a Student whose branch is set.

Who sees what (the roles are Frappe roles, given on /montessori-setup):
- Montessori Director and Montessori Central Admin: every branch (System Managers too).
- Montessori Accountant: every branch's fees and reports.
- Montessori Branch Head, Centre Head and Teacher: only their branch, set as a User Permission on
  Branch, which also limits what they see in Desk.
- Parents: their own child, as at the International School.

Someone with both schools (the director, the office) gets a choice of school when they log in (/schools).
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, formatdate, getdate, today

from greendot.attendance import academic_years_on, current_year

BRANCH = "Branch"
BRANCH_FLAG = "gd_montessori"  # Branch: a Green Dot Montessori branch
BRANCH_FIELD = "gd_branch"  # Student and Student Group: the Montessori branch
REG_FIELD = "gd_reg_no"  # Student: the Montessori school's registration number
# Student Group: a Montessori class has two teachers, the Class Teacher and this one
SECOND_TEACHER_FIELD = "gd_second_teacher"
# As the school writes them: M0 (the youngest) to M4. The International School's are M-0 to M-4.
CLASSES = (("M0", "M0"), ("M1", "M1"), ("M2", "M2"), ("M3", "M3"), ("M4", "M4"))
PROGRAMS = tuple(p for p, _a in CLASSES)

DIRECTOR = "Montessori Director"
CENTRAL_ADMIN = "Montessori Central Admin"
BRANCH_HEAD = "Montessori Branch Head"
CENTRE_HEAD = "Montessori Centre Head"
TEACHER = "Montessori Teacher"
ACCOUNTANT = "Montessori Accountant"
ROLES = (DIRECTOR, CENTRAL_ADMIN, BRANCH_HEAD, CENTRE_HEAD, TEACHER, ACCOUNTANT)
ROLE_LABELS = {
	DIRECTOR: "Director: all branches, all reports and settings",
	CENTRAL_ADMIN: "Central admin: all branches, day to day",
	BRANCH_HEAD: "Branch head: their branch",
	CENTRE_HEAD: "Centre head: their branch's children and staff",
	TEACHER: "Teacher: their classes",
	ACCOUNTANT: "Accountant: fees and money reports, all branches",
}
ALL_BRANCHES = {"System Manager", DIRECTOR, CENTRAL_ADMIN, ACCOUNTANT}
DASHBOARD_ROLES = ALL_BRANCHES | {BRANCH_HEAD, CENTRE_HEAD}
BRANCH_ROLES = {BRANCH_HEAD, CENTRE_HEAD, TEACHER}


# --- who can see what -------------------------------------------------------------------------


def can_open(user=None) -> bool:
	return bool(DASHBOARD_ROLES & set(frappe.get_roles(user)))


def check_dashboard():
	if not can_open():
		frappe.throw(_("Only Green Dot Montessori's office can open this page."), frappe.PermissionError)


def check_setup():
	frappe.only_for(("System Manager", DIRECTOR))


def branches(user=None) -> list[str]:
	"""The Montessori branches this person may see."""
	user = user or frappe.session.user
	every = frappe.get_all(
		BRANCH, filters={BRANCH_FLAG: 1, "gd_active": 1}, pluck="name", order_by="branch asc"
	)
	if ALL_BRANCHES & set(frappe.get_roles(user)):
		return every
	allowed = set(
		frappe.get_all("User Permission", filters={"user": user, "allow": BRANCH}, pluck="for_value")
	)
	return [b for b in every if b in allowed]


def pick_branches(branch=None) -> list[str]:
	mine = branches()
	if branch and branch != "all":
		if branch not in mine:
			frappe.throw(_("You can't see the {0} branch.").format(branch), frappe.PermissionError)
		return [branch]
	return mine


# --- classes ----------------------------------------------------------------------------------


def group_name(program, branch, year) -> str:
	return f"{program} · {branch} ({year})"


def branch_classes(year, branch_list) -> list[dict]:
	"""This year's classes in these branches, M0 first."""
	rows = frappe.get_all(
		"Student Group",
		filters={"academic_year": year, BRANCH_FIELD: ["in", branch_list or [""]], "disabled": 0},
		fields=["name", "program", BRANCH_FIELD + " as branch"],
	)
	order = {p: i for i, p in enumerate(PROGRAMS)}
	return sorted(rows, key=lambda r: (r.branch, order.get(r.program, 99)))


def make_classes(branch, year, programs, ignore_permissions=True) -> int:
	"""This branch's classes for the year; returns how many were new."""
	made = 0
	if not frappe.db.exists("Student Batch Name", branch):
		frappe.get_doc({"doctype": "Student Batch Name", "batch_name": branch}).insert(
			ignore_permissions=ignore_permissions
		)
	for program, abbreviation in CLASSES:
		if program not in programs:
			continue
		if not frappe.db.exists("Program", program):
			frappe.get_doc(
				{"doctype": "Program", "program_name": program, "program_abbreviation": abbreviation}
			).insert(ignore_permissions=ignore_permissions)
		name = group_name(program, branch, year)
		if frappe.db.exists("Student Group", name):
			frappe.db.set_value("Student Group", name, "disabled", 0)
			continue
		frappe.get_doc(
			{
				"doctype": "Student Group",
				"student_group_name": name,
				"group_based_on": "Batch",
				"academic_year": year,
				"program": program,
				"batch": branch,
				BRANCH_FIELD: branch,
			}
		).insert(ignore_permissions=ignore_permissions)
		made += 1
	return made


# --- the central dashboard (/montessori) ------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_dashboard(branch=None, day=None):
	check_dashboard()
	day = getdate(day) if day else getdate(today())
	mine = branches()
	shown = pick_branches(branch)
	year = (academic_years_on(day) or [current_year()])[0]
	rows = [branch_row(b, year, day) for b in shown]
	students = sum(r["students"] for r in rows)
	marked = sum(r["marked"] for r in rows)
	present = sum(r["present"] for r in rows)
	return {
		"day": str(day),
		"day_label": formatdate(day, "EEEE, d MMMM yyyy"),
		"year": year,
		"branches": [{"name": b, "label": b} for b in mine],
		"branch": branch if branch in mine else "all",
		"totals": {
			"students": students,
			"staff": sum(r["staff"] for r in rows),
			"attendance": round(100 * present / marked) if marked else None,
			"marked": marked,
			"classes": sum(r["classes"] for r in rows),
			"classes_marked": sum(r["classes_marked"] for r in rows),
			"enquiries": new_enquiries(shown, day),
		},
		"rows": rows,
		"events": upcoming_events(shown, day),
		"staff_today": staff_today(shown, day),
		"birthdays": staff_birthdays(shown),
		"links": links(),
		"can_set_up": bool({"System Manager", DIRECTOR} & set(frappe.get_roles())),
		"has_international": international_access(),
		"health": health_banner(),
	}


def health_banner() -> dict | None:
	from greendot.health import banner

	return banner()


def staff_today(shown, day) -> dict:
	"""The day's staff attendance in these branches, and leave waiting for an answer."""
	staff = frappe.get_all(
		"Employee",
		filters={"branch": ["in", shown or [""]], "gd_montessori": 1, "status": "Active"},
		pluck="name",
	)
	marks = frappe.get_all(
		"Attendance",
		filters={"employee": ["in", staff or [""]], "attendance_date": day, "docstatus": 1},
		pluck="status",
	)
	return {
		"marked": len(marks),
		"present": sum(1 for m in marks if m in ("Present", "Half Day")),
		"away": sum(1 for m in marks if m in ("Absent", "On Leave")),
		"waiting": frappe.db.count(
			"Montessori Staff Leave", {"branch": ["in", shown or [""]], "status": "Pending"}
		),
	}


def staff_birthdays(shown) -> list[dict]:
	from greendot.montessori_staff import birthdays

	return birthdays(shown, central=bool(ALL_BRANCHES & set(frappe.get_roles())))


def branch_row(branch, year, day) -> dict:
	groups = [r.name for r in branch_classes(year, [branch])]
	students = frappe.db.count("Student", {BRANCH_FIELD: branch, "enabled": 1})
	marks = frappe.get_all(
		"Student Attendance",
		filters={"student_group": ["in", groups or [""]], "date": day, "docstatus": 1},
		fields=["status", "student_group"],
	)
	present = sum(1 for m in marks if m.status == "Present")
	return {
		"branch": branch,
		"students": students,
		"staff": frappe.db.count("Employee", {"branch": branch, "status": "Active"}),
		"classes": len(groups),
		"classes_marked": len({m.student_group for m in marks}),
		"marked": len(marks),
		"present": present,
		"absent": sum(1 for m in marks if m.status == "Absent"),
		"leave": sum(1 for m in marks if m.status == "Leave"),
		"attendance": round(100 * present / len(marks)) if marks else None,
	}


def new_enquiries(shown, day) -> dict:
	"""Montessori enquiries this month: by branch where it's known."""
	start = day.replace(day=1)
	base = {"program": ["in", PROGRAMS], "creation": [">=", start]}
	everything = frappe.get_all("Admission Enquiry", filters=base, fields=["branch", "status"])
	seen_all = set(shown) == set(branches()) and ALL_BRANCHES & set(frappe.get_roles())
	mine = [e for e in everything if e.branch in shown or (seen_all and not e.branch)]
	from greendot.montessori_enquiries import due_count

	return {
		"month": formatdate(start, "MMMM"),
		"count": len(mine),
		"admitted": sum(1 for e in mine if e.status == "Admitted"),
		"due": due_count(shown),
	}


def upcoming_events(shown, day) -> list[dict]:
	"""The next four weeks: events for both schools or Montessori, for all branches or these."""
	until = add_days(day, 28)
	rows = frappe.get_all(
		"School Event",
		filters={
			"school": ["in", ["Both schools", "Green Dot Montessori"]],
			"starts_on": ["<=", until],
		},
		or_filters={"ends_on": [">=", day], "starts_on": [">=", day]},
		fields=["title", "starts_on", "ends_on", "branch"],
		order_by="starts_on asc",
		limit=40,
	)
	out = []
	for r in rows:
		if r.branch and r.branch not in shown:
			continue
		end = r.ends_on or r.starts_on
		if getdate(end) < day:
			continue
		when = formatdate(r.starts_on, "d MMM")
		if r.ends_on and r.ends_on != r.starts_on:
			when += " to " + formatdate(r.ends_on, "d MMM")
		out.append({"when": when, "title": r.title, "branch": r.branch or _("All branches")})
	return out[:10]


def links() -> list[dict]:
	out = [
		{"url": "/montessori-children", "title": "Children", "hint": "Profiles, parents, health, documents"},
		{
			"url": "/montessori-attendance",
			"title": "Attendance",
			"hint": "Registers, class teachers, month summary",
		},
		{"url": "/montessori-calendar", "title": "Calendar", "hint": "Events, holidays and closed days"},
		{
			"url": "/montessori-reports",
			"title": "Progress reports",
			"hint": "Observational reports for each child",
		},
		{
			"url": "/montessori-circulars",
			"title": "Circulars",
			"hint": "To parents and staff, who has read them",
		},
		{
			"url": "/montessori-documents",
			"title": "Documents",
			"hint": "Policies, forms, certificates, who's missing papers",
		},
		{
			"url": "/montessori-staff",
			"title": "Staff",
			"hint": "Profiles, qualifications, training, documents",
		},
		{
			"url": "/montessori-staff-attendance",
			"title": "Staff attendance and leave",
			"hint": "The day's register, leave requests, month summary",
		},
	]
	from greendot.montessori_staff import can_edit as reviews_staff

	if reviews_staff():
		out.append(
			{
				"url": "/montessori-appraisals",
				"title": "Staff appraisals",
				"hint": "Self-reviews, ratings, goals for next year",
			}
		)
	from greendot.montessori_analytics import can_open as can_open_reports
	from greendot.montessori_enquiries import can_open as can_open_enquiries
	from greendot.montessori_fees import can_view as can_view_fees

	if can_open_enquiries():
		out.insert(
			1,
			{
				"url": "/montessori-enquiries",
				"title": "Enquiries",
				"hint": "Families asking about admission, follow-ups, admit",
			},
		)

	if can_view_fees():
		out.append(
			{
				"url": "/montessori-fees",
				"title": "Fees",
				"hint": "Collected, owed by each branch and class, reminders",
			}
		)
	if can_open_reports():
		out.append(
			{
				"url": "/montessori-analytics",
				"title": "Reports",
				"hint": "Branch-wise and all branches, Excel and PDF",
			}
		)
	from greendot.whatsapp import can_open as can_open_whatsapp

	if can_open_whatsapp():
		out.append(
			{
				"url": "/whatsapp",
				"title": "WhatsApp",
				"hint": "Messages sent to parents, replies, setup",
			}
		)
	if {"System Manager", DIRECTOR} & set(frappe.get_roles()):
		out.append(
			{
				"url": "/montessori-setup",
				"title": "Branches and logins",
				"hint": "Branches, classes, who sees what",
			}
		)
	if "System Manager" in frappe.get_roles():
		out.append(
			{
				"url": "/montessori-import",
				"title": "Bring in children",
				"hint": "From the school's master workbook",
			}
		)
	if {"System Manager", "Accounts Manager", ACCOUNTANT} & set(frappe.get_roles()):
		out.append(
			{
				"url": "/montessori-fee-import",
				"title": "Bring in fees",
				"hint": "This year's fees and payments from the master workbook",
			}
		)
	if international_access():
		out.append({"url": "/schools", "title": "Switch school", "hint": "Green Dot International School"})
	return out


def international_access() -> bool:
	from greendot.dashboard import can_open_overview

	return can_open_overview()


# --- choosing a school (/schools) -------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_schools():
	from greendot.dashboard import can_open_overview

	out = []
	if can_open_overview():
		year = current_year()
		out.append(
			{
				"key": "international",
				"name": "Green Dot International School",
				"url": "/overview",
				"line": _("Grades 1 to 10 and its Montessori classes"),
				"students": frappe.db.count("Student", {"enabled": 1, BRANCH_FIELD: ["is", "not set"]})
				if year
				else 0,
			}
		)
	if can_open():
		mine = branches()
		out.append(
			{
				"key": "montessori",
				"name": "Green Dot Montessori",
				"url": "/montessori",
				"line": _("{0} branches").format(len(mine)) if len(mine) != 1 else mine[0],
				"students": frappe.db.count("Student", {"enabled": 1, BRANCH_FIELD: ["in", mine or [""]]}),
			}
		)
	if not out:
		frappe.throw(_("Your login doesn't open either school's office pages."), frappe.PermissionError)
	return {"schools": out}


# --- setting up (/montessori-setup) -----------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_setup():
	check_setup()
	year = current_year()
	years = [y for y in [year, next_year(year)] if y]
	rows = frappe.get_all(
		BRANCH,
		filters={BRANCH_FLAG: 1},
		fields=["name", "gd_address", "gd_phone", "gd_active"],
		order_by="branch asc",
	)
	for r in rows:
		r["classes"] = {y: [c.program for c in branch_classes(y, [r.name])] for y in years}
		r["students"] = frappe.db.count("Student", {BRANCH_FIELD: r.name, "enabled": 1})
	return {
		"years": years,
		"classes": PROGRAMS,
		"branches": rows,
		"roles": [{"role": r, "label": ROLE_LABELS[r], "branch": r in BRANCH_ROLES} for r in ROLES],
		"people": people(),
		"sample": bool(frappe.conf.developer_mode),
		"sample_count": frappe.db.count("Student", {"student_email_id": ["like", "%@sample.invalid"]}),
	}


def next_year(year):
	if not year:
		return None
	start = int(year[:4]) + 1
	return f"{start}-{str(start + 1)[2:]}"


@frappe.whitelist(methods=["POST"])
def save_branch(branch, address=None, phone=None, active=1, rename_from=None):
	check_setup()
	branch = " ".join((branch or "").split())[:60]
	if not branch:
		frappe.throw(_("Type the branch's name."))
	if rename_from:
		if not frappe.db.get_value(BRANCH, rename_from, BRANCH_FLAG):
			frappe.throw(_("No such branch."))
		if branch != rename_from:
			frappe.throw(_("A branch's name can't be changed once it has classes; add a new branch instead."))
		doc = frappe.get_doc(BRANCH, branch)
	elif frappe.db.exists(BRANCH, branch):
		doc = frappe.get_doc(BRANCH, branch)
		if doc.get(BRANCH_FLAG):
			frappe.throw(_("There is already a branch called {0}.").format(branch))
	else:
		doc = frappe.new_doc(BRANCH)
		doc.branch = branch
	doc.update(
		{
			BRANCH_FLAG: 1,
			"gd_address": (address or "").strip()[:300] or None,
			"gd_phone": (phone or "").strip()[:40] or None,
			"gd_active": cint(active),
		}
	)
	doc.flags.ignore_permissions = True
	doc.save()
	return get_setup()


@frappe.whitelist(methods=["POST"])
def save_classes(branch, year, programs):
	"""Tick which classes a branch has in a year. Unticking a class with children in it is refused."""
	check_setup()
	if not frappe.db.get_value(BRANCH, branch, BRANCH_FLAG):
		frappe.throw(_("No such branch."))
	if year not in get_setup()["years"]:
		frappe.throw(_("Choose this school year or the next."))
	programs = frappe.parse_json(programs) if isinstance(programs, str) else programs or []
	programs = [p for p in programs if p in PROGRAMS]
	ensure_year(year)
	make_classes(branch, year, programs)
	for c in branch_classes(year, [branch]):
		if c.program in programs:
			continue
		if frappe.db.count("Student Group Student", {"parent": c.name, "active": 1}):
			frappe.throw(_("{0} has children in it, so it stays.").format(c.name))
		frappe.db.set_value("Student Group", c.name, "disabled", 1)
	return get_setup()


def ensure_year(year):
	if frappe.db.exists("Academic Year", year):
		return
	start = int(year[:4])
	frappe.get_doc(
		{
			"doctype": "Academic Year",
			"academic_year_name": year,
			"year_start_date": f"{start}-04-01",
			"year_end_date": f"{start + 1}-03-31",
		}
	).insert(ignore_permissions=True)


def people() -> list[dict]:
	"""Everyone with a Montessori role, and the branch each is limited to."""
	users = frappe.get_all(
		"Has Role",
		filters={"role": ["in", ROLES], "parenttype": "User"},
		fields=["parent", "role"],
	)
	by_user = {}
	for u in users:
		by_user.setdefault(u.parent, []).append(u.role)
	out = []
	for user, roles in by_user.items():
		name, mobile, enabled = frappe.db.get_value("User", user, ["full_name", "mobile_no", "enabled"])
		if not enabled:
			continue
		out.append(
			{
				"user": user,
				"name": name,
				"mobile": mobile,
				"role": next(r for r in ROLES if r in roles),
				"branches": frappe.get_all(
					"User Permission", filters={"user": user, "allow": BRANCH}, pluck="for_value"
				),
			}
		)
	return sorted(out, key=lambda p: (ROLES.index(p["role"]), (p["name"] or "").lower()))


@frappe.whitelist(methods=["POST"])
def save_person(full_name, mobile, role, branch=None):
	"""Give someone a Montessori login (their mobile number), or change their role or branch."""
	from greendot.logins import make_phone_user, parse_mobile

	check_setup()
	full_name = " ".join((full_name or "").split())
	number = parse_mobile(mobile)
	if not full_name:
		frappe.throw(_("Type their name."))
	if not number:
		frappe.throw(_("{0} is not a 10-digit mobile number.").format(mobile or _("That")))
	if role not in ROLES:
		frappe.throw(_("Choose what they do."))
	if role in BRANCH_ROLES and not frappe.db.get_value(BRANCH, branch, BRANCH_FLAG):
		frappe.throw(_("Choose their branch."))
	user, password = make_phone_user(full_name, number, [role])
	# one Montessori role at a time
	user.remove_roles(*[r for r in ROLES if r != role])
	user.add_roles(role)
	for name in frappe.get_all("User Permission", filters={"user": user.name, "allow": BRANCH}, pluck="name"):
		frappe.delete_doc("User Permission", name, ignore_permissions=True)
	if role in BRANCH_ROLES:
		frappe.get_doc(
			{
				"doctype": "User Permission",
				"user": user.name,
				"allow": BRANCH,
				"for_value": branch,
				"apply_to_all_doctypes": 1,
			}
		).insert(ignore_permissions=True)
	return {"setup": get_setup(), "mobile": number, "name": full_name, "temporary_password": password}


@frappe.whitelist(methods=["POST"])
def remove_person(user):
	check_setup()
	if user in ("Administrator", frappe.session.user):
		frappe.throw(_("You can't take your own access away here."))
	doc = frappe.get_doc("User", user)
	doc.remove_roles(*ROLES)
	for name in frappe.get_all("User Permission", filters={"user": user, "allow": BRANCH}, pluck="name"):
		frappe.delete_doc("User Permission", name, ignore_permissions=True)
	return get_setup()


# --- sample children, to try it on a laptop (developer mode only) -----------------------------

SAMPLE_NAMES = (
	"Aarav",
	"Diya",
	"Vivaan",
	"Anika",
	"Reyansh",
	"Saanvi",
	"Kabir",
	"Myra",
	"Arjun",
	"Ira",
	"Advik",
	"Kiara",
	"Shaurya",
	"Navya",
	"Atharv",
	"Pari",
	"Ayaan",
	"Riya",
	"Dhruv",
	"Tara",
)
SAMPLE_SURNAMES = ("Sample", "Example", "Trial")


@frappe.whitelist(methods=["POST"])
def add_sample():
	check_setup()
	if not frappe.conf.developer_mode:
		frappe.throw(_("Sample children are only for a laptop copy of the ERP."))
	year = current_year()
	n = 0
	for b in branches():
		for c in branch_classes(year, [b]):
			for i in range(6):
				first = SAMPLE_NAMES[(n + i * 3) % len(SAMPLE_NAMES)]
				n += 1
				student = frappe.get_doc(
					{
						"doctype": "Student",
						"first_name": first,
						"last_name": SAMPLE_SURNAMES[n % 3],
						"gender": "Female" if n % 2 else "Male",
						"date_of_birth": f"{int(year[:4]) - 2 - PROGRAMS.index(c.program)}-0{1 + n % 9}-1{n % 9}",
						"joining_date": f"{year[:4]}-06-01",
						"student_email_id": f"sample{n}@sample.invalid",
						BRANCH_FIELD: b,
					}
				).insert(ignore_permissions=True)
				group = frappe.get_doc("Student Group", c.name)
				group.append(
					"students",
					{
						"student": student.name,
						"student_name": student.student_name,
						"group_roll_number": len(group.students) + 1,
						"active": 1,
					},
				)
				group.flags.ignore_permissions = True
				group.flags.ignore_validate = True
				group.save()
	return get_setup()


@frappe.whitelist(methods=["POST"])
def remove_sample():
	check_setup()
	for s in frappe.get_all(
		"Student", filters={"student_email_id": ["like", "%@sample.invalid"]}, pluck="name"
	):
		frappe.db.delete("Student Group Student", {"student": s})
		frappe.db.delete("Student Attendance", {"student": s})
		frappe.delete_doc("Student", s, ignore_permissions=True, force=True)
	return get_setup()
