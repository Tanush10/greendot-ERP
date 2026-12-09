# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The school overview, /overview: one page for the principal, the office and accounts.

For a chosen day (today unless another is picked): attendance across the school, which classes
haven't been marked (with the class teacher's number) and who is absent (with a parent's
number); the fees collected that day, that month and that school year, month by month and by
mode. Always as of now: what is still owed, class by class, with the list of who owes what.
Plus how much the new system is being used: homework, notices, and parents and teachers who
have signed in.

The office (Academics User) sees attendance and activity; fees are shown to accounts, the
principal (Education Manager) and System Managers.
"""

from datetime import date

import frappe
from frappe import _
from frappe.utils import add_days, add_months, flt, formatdate, get_fullname, getdate, today

from greendot.attendance import (
	CLASS_TEACHER_FIELD,
	INTERNATIONAL,
	OFFICE_ROLES,
	TEACHER_ROLE,
	academic_years_on,
	count_by,
	holiday_on,
	natural_key,
	school_order,
	short_label,
)
from greendot.fee_counter import COUNTER_ROLES, PAYMENT
from greendot.fee_import import IMPORT_ROLES, paid_in_entab
from greendot.logins import parse_mobile
from greendot.parent_home import current_classes, display_name, parent_contacts
from greendot.parent_messages import (
	ABSENCE,
	FEE_REMINDER,
	absence_text,
	can_message_absences,
	last_messages,
	reminder,
	sent_messages,
	whatsapp_url,
)
from greendot.parent_portal import INVOICE, PARENT_ROLE
from greendot.student_import import ADMISSION_FIELD

VIEW_ROLES = OFFICE_ROLES | COUNTER_ROLES
FEE_ROLES = COUNTER_ROLES | {"Education Manager"}
NO_CLASS = "__none__"  # dues of students with no class this year (most have left)


def check_view():
	if not VIEW_ROLES & set(frappe.get_roles()):
		frappe.throw(_("This page is for the school office."), frappe.PermissionError)


def can_open_overview() -> bool:
	return bool(VIEW_ROLES & set(frappe.get_roles()))


def home_page(user) -> str | None:
	"""Where the logo and "/" go: the overview for anyone who can see it (checked first, as
	Administrator and some office staff also have the Teacher role), else the class register or the
	parents' page."""
	from greendot.montessori import TEACHER as MONTESSORI_TEACHER
	from greendot.montessori import can_open as can_open_montessori

	roles = set(frappe.get_roles(user))
	montessori = can_open_montessori(user)
	if VIEW_ROLES & roles:
		return "schools" if montessori else "overview"
	if montessori:
		return "montessori"
	if MONTESSORI_TEACHER in roles:
		return "montessori-attendance"
	if "Teacher" in roles:
		return "attendance"
	if PARENT_ROLE in roles:
		return "parent"
	return None


def can_see_fees() -> bool:
	return bool(FEE_ROLES & set(frappe.get_roles()))


@frappe.whitelist(methods=["GET"])
def get_overview(day: str | None = None):
	check_view()
	roles = set(frappe.get_roles())
	day = pick_day(day)
	return {
		"name": get_fullname(frappe.session.user),
		"today": today(),
		"day": str(day),
		"is_today": day == getdate(today()),
		"day_label": formatdate(day, "EEEE, d MMMM yyyy"),
		"earliest": str(add_days(today(), -400)),
		"attendance": attendance_overview(day),
		"fees": fee_overview(day) if roles & FEE_ROLES else None,
		"activity": activity(),
		"links": links(roles),
		"whatsapp": whatsapp_flags(),
		"health": health_banner(),
	}


def health_banner() -> dict | None:
	from greendot.health import banner

	return banner()


def whatsapp_flags() -> dict:
	"""Which message buttons send from the school's number instead of opening WhatsApp."""
	from greendot.whatsapp import flags

	return flags()


def pick_day(value) -> date:
	"""The day asked for, kept between about a year ago and today."""
	try:
		day = getdate(value) if value else getdate(today())
	except Exception:
		day = getdate(today())
	return min(max(day, getdate(add_days(today(), -400))), getdate(today()))


# --- attendance -------------------------------------------------------------------------------


def attendance_overview(day) -> dict:
	groups = frappe.get_all(
		"Student Group",
		filters={
			"disabled": 0,
			"group_based_on": "Batch",
			"academic_year": ["in", academic_years_on(day)],
			**INTERNATIONAL,
		},
		fields=["name", "program", CLASS_TEACHER_FIELD],
	)
	groups.sort(key=lambda g: (school_order(g.program), natural_key(g.name)))
	names = [g.name for g in groups] or [""]
	strength = count_by(
		"Student Group Student",
		{"parent": ["in", names], "parenttype": "Student Group", "active": 1},
		"parent",
	)
	counts = {}
	for row in frappe.get_all(
		"Student Attendance",
		filters={"student_group": ["in", names], "date": day, "docstatus": 1},
		fields=["student_group", "status", {"COUNT": "*", "as": "count"}],
		group_by="student_group, status",
	):
		counts.setdefault(row.student_group, {})[row.status] = row.count
	teachers = {
		u.name: u
		for u in frappe.get_all(
			"User",
			filters={
				"name": ["in", [g[CLASS_TEACHER_FIELD] for g in groups if g[CLASS_TEACHER_FIELD]] or [""]]
			},
			fields=["name", "full_name", "mobile_no"],
		)
	}

	classes = []
	for g in groups:
		c = counts.get(g.name, {})
		teacher = teachers.get(g[CLASS_TEACHER_FIELD])
		marked = sum(c.values())
		classes.append(
			{
				"student_group": g.name,
				"label": short_label(g.name),
				"teacher": display_name(teacher.full_name) if teacher else None,
				"teacher_mobile": parse_mobile(teacher.mobile_no) if teacher else None,
				"strength": strength.get(g.name, 0),
				"present": c.get("Present", 0),
				"absent": c.get("Absent", 0),
				"leave": c.get("Leave", 0),
				"marked": marked > 0,
			}
		)

	present = sum(c["present"] for c in classes)
	absent = sum(c["absent"] for c in classes)
	leave = sum(c["leave"] for c in classes)
	marked_students = present + absent + leave
	return {
		"holiday": holiday_on(day),
		"classes": classes,
		"class_count": len(classes),
		"marked_classes": sum(1 for c in classes if c["marked"]),
		"students": sum(c["strength"] for c in classes),
		"present": present,
		"absent": absent,
		"leave": leave,
		"percent": round(present * 100 / marked_students, 1) if marked_students else None,
		"away": absentees(day, names),
		"can_message": day == getdate(today()) and can_message_absences(),
	}


def absentees(day, groups) -> list[dict]:
	"""Absent and on-leave students, class by class, each with a parent's number to call.

	The absent ones (not those on leave, whose parents asked for it) also get a WhatsApp message to
	that number, and who sent it if someone has."""
	rows = frappe.get_all(
		"Student Attendance",
		filters={
			"student_group": ["in", groups],
			"date": day,
			"docstatus": 1,
			"status": ["in", ["Absent", "Leave"]],
		},
		fields=["student", "student_name", "student_group", "status"],
	)
	mobiles = parent_mobiles([r.student for r in rows])
	sent = {
		student: info
		for (student, _day, _mobile), info in sent_messages(
			ABSENCE, [r.student for r in rows if r.status == "Absent"], [day]
		).items()
	}
	order = {g: i for i, g in enumerate(groups)}
	by_class = {}
	for r in sorted(rows, key=lambda r: (order.get(r.student_group, 999), r.student_name or "")):
		mobile = (mobiles.get(r.student) or [None])[0]
		name = display_name(r.student_name)
		by_class.setdefault(r.student_group, []).append(
			{
				"student": r.student,
				"name": name,
				"status": r.status,
				"mobile": mobile,
				"message": {
					"url": whatsapp_url(mobile, absence_text(name, short_label(r.student_group), day)),
					"sent": sent.get(r.student),
				}
				if mobile and r.status == "Absent"
				else None,
			}
		)
	return [{"label": short_label(g), "students": s} for g, s in by_class.items()]


def parent_mobiles(students) -> dict:
	"""{student: [mobile, ...]} from their parents, in the order the parents were added."""
	return {s: [c["mobile"] for c in contacts] for s, contacts in parent_contacts(students).items()}


# --- fees -------------------------------------------------------------------------------------

# Fee payments: submitted receipts against students' bills. Other receipts in the books aren't fees,
# and Green Dot Montessori's (children with a branch) are counted on its own fees page.
FEE_RECEIPTS = f"""
	from `tab{PAYMENT}` pe
	where pe.docstatus = 1 and pe.payment_type = 'Receive' and exists (
		select 1 from `tab{PAYMENT} Reference` ref join `tab{INVOICE}` si on si.name = ref.reference_name
			join `tabStudent` st on st.name = si.student
		where ref.parent = pe.name and ref.reference_doctype = '{INVOICE}' and ifnull(st.gd_branch, '') = '')
"""


def collected(start, end) -> float:
	return flt(
		frappe.db.sql(
			f"select sum(pe.paid_amount) {FEE_RECEIPTS} and pe.posting_date between %(start)s and %(end)s",
			{"start": start, "end": end},
		)[0][0]
	)


def year_start(day) -> date:
	start = frappe.db.get_value(
		"Academic Year",
		{"year_start_date": ["<=", day], "year_end_date": [">=", day]},
		"year_start_date",
	)
	if start:
		return getdate(start).replace(day=1)
	return date(day.year if day.month >= 4 else day.year - 1, 4, 1)  # April to March


def fee_overview(day) -> dict:
	start = year_start(day)
	month_start = day.replace(day=1)
	months = []
	by_month = dict(
		frappe.db.sql(
			f"""select date_format(pe.posting_date, '%%Y-%%m'), sum(pe.paid_amount) {FEE_RECEIPTS}
			and pe.posting_date between %(start)s and %(end)s group by 1""",
			{"start": start, "end": add_days(add_months(start, 12), -1)},
		)
	)
	for i in range(12):
		m = getdate(add_months(start, i))
		months.append(
			{
				"label": formatdate(m, "MMM"),
				"name": formatdate(m, "MMMM yyyy"),
				"amount": flt(by_month.get(m.strftime("%Y-%m"))),
				"future": m > month_start,
				"current": m == month_start,
			}
		)
	modes = frappe.db.sql(
		f"""select ifnull(pe.mode_of_payment, 'Other') as mode, sum(pe.paid_amount) as amount, count(*) as count
		{FEE_RECEIPTS} and pe.posting_date between %(start)s and %(end)s group by 1 order by 2 desc""",
		{"start": month_start, "end": day},
		as_dict=True,
	)
	receipts_today = frappe.db.sql(
		f"select count(*) {FEE_RECEIPTS} and pe.posting_date = %(day)s", {"day": day}
	)[0][0]
	return {
		"day": collected(day, day),
		"receipts_day": receipts_today,
		"month": collected(month_start, day),
		"month_name": formatdate(day, "MMMM"),
		"year": collected(start, day),
		"year_in_entab": paid_in_entab(start, day),  # before the move; not receipts here
		"year_name": f"{start.year}-{str(start.year + 1)[-2:]}",
		"months": months,
		"modes": [{"mode": m.mode, "amount": flt(m.amount), "count": m.count} for m in modes],
		"dues": dues_overview(),
	}


# Green Dot Montessori's children (they have a branch) are not in the school's dues list
MONTESSORI_OFF = "and student not in (select name from `tabStudent` where ifnull(gd_branch, '') != '')"


def student_dues(students=None) -> list[dict]:
	"""Every student who owes something now (or just these): the total and the oldest due date.
	The whole school's list leaves out Green Dot Montessori's children."""
	return frappe.db.sql(
		f"""select student, sum(outstanding_amount) as amount, min(due_date) as oldest,
			sum(case when due_date < %(today)s then outstanding_amount else 0 end) as overdue
		from `tab{INVOICE}`
		where docstatus = 1 and outstanding_amount > 0 and ifnull(student, '') != ''
			{"and student in %(students)s" if students is not None else MONTESSORI_OFF}
		group by student""",
		{"today": today(), "students": tuple(students or [""])},
		as_dict=True,
	)


def dues_overview() -> dict:
	rows = student_dues()
	classes = current_classes([r.student for r in rows])
	by_class = {}
	for r in rows:
		group = classes.get(r.student, {}).get("group") or NO_CLASS
		c = by_class.setdefault(group, {"amount": 0, "overdue": 0, "students": 0})
		c["amount"] += flt(r.amount)
		c["overdue"] += flt(r.overdue)
		c["students"] += 1
	order = class_order([g for g in by_class if g != NO_CLASS])
	return {
		"total": sum(flt(r.amount) for r in rows),
		"overdue": sum(flt(r.overdue) for r in rows),
		"students": len(rows),
		"classes": [
			{
				"student_group": g,
				"label": "No class this year" if g == NO_CLASS else short_label(g),
				**c,
			}
			for g, c in sorted(by_class.items(), key=lambda kv: order.get(kv[0], 999))
		],
	}


@frappe.whitelist(methods=["GET"])
def get_dues(student_group: str | None = None):
	"""Who owes what: in one class, or (with no class given) the whole school, for the download."""
	check_view()
	if not can_see_fees():
		frappe.throw(_("Only accounts and the principal can see fees."), frappe.PermissionError)
	rows = student_dues()
	classes = current_classes([r.student for r in rows])
	if student_group:
		rows = [r for r in rows if (classes.get(r.student, {}).get("group") or NO_CLASS) == student_group]
	info = {
		s.name: s
		for s in frappe.get_all(
			"Student",
			filters={"name": ["in", [r.student for r in rows] or [""]]},
			fields=["name", "student_name", "enabled", ADMISSION_FIELD],
		)
	}
	guardians = frappe.get_all(
		"Student Guardian",
		filters={"parenttype": "Student", "parent": ["in", [r.student for r in rows] or [""]]},
		fields=["parent", "guardian_name"],
		order_by="idx asc",
	)
	parent_names = {}
	for g in guardians:
		if g.guardian_name and not g.guardian_name.startswith("Parent of "):
			parent_names.setdefault(g.parent, display_name(g.guardian_name))
	mobiles = parent_mobiles([r.student for r in rows])
	reminded = last_messages(FEE_REMINDER, [r.student for r in rows])
	now = getdate(today())
	result = []
	for r in rows:
		s = info.get(r.student) or {}
		klass = classes.get(r.student, {})
		name = display_name(s.get("student_name"))
		result.append(
			{
				"student": r.student,
				"name": name,
				"admission_number": s.get(ADMISSION_FIELD),
				"class_label": klass.get("label") or ("Left school" if not s.get("enabled") else ""),
				"roll": klass.get("roll"),
				"amount": flt(r.amount),
				"overdue": flt(r.overdue) > 0,
				"oldest": formatdate(r.oldest, "d MMM yyyy") if r.oldest else None,
				"days": (now - getdate(r.oldest)).days if r.oldest and getdate(r.oldest) < now else 0,
				"parent": parent_names.get(r.student),
				"mobiles": mobiles.get(r.student, []),
				"reminder": reminder(
					name,
					klass.get("label"),
					(mobiles.get(r.student) or [None])[0],
					r.amount,
					r.oldest,
					r.overdue,
				),
				"reminded": reminded.get(r.student),
			}
		)
	order = class_order({c.get("group") for c in classes.values() if c.get("group")})
	result.sort(
		key=lambda x: (
			order.get(classes.get(x["student"], {}).get("group"), 999),
			x["roll"] or 999,
			x["name"],
		)
	)
	return result


def class_order(groups) -> dict:
	"""{student group: position} in school order: Montessori, then Grade 1 to 10, A to E."""
	programs = dict(
		frappe.get_all(
			"Student Group",
			filters={"name": ["in", list(groups) or [""]]},
			fields=["name", "program"],
			as_list=True,
		)
	)
	ordered = sorted(groups, key=lambda g: (school_order(programs.get(g)), natural_key(g)))
	return {g: i for i, g in enumerate(ordered)}


# --- is the new system being used ------------------------------------------------------------


def activity() -> dict:
	week_start = add_days(today(), -6)
	homework_classes = frappe.get_all(
		"Homework", filters={"given_on": [">=", week_start]}, pluck="student_group", distinct=True
	)
	parent_users = frappe.get_all(
		"Has Role", filters={"role": PARENT_ROLE, "parenttype": "User"}, pluck="parent", distinct=True
	)
	teacher_users = frappe.get_all(
		"Has Role", filters={"role": TEACHER_ROLE, "parenttype": "User"}, pluck="parent", distinct=True
	)

	def signed_in(users):
		users = [u for u in users if u not in ("Administrator", "Guest")]
		if not users:
			return 0, 0
		rows = frappe.get_all(
			"User", filters={"name": ["in", users], "enabled": 1}, fields=["name", "last_login"]
		)
		return len(rows), sum(1 for r in rows if r.last_login)

	parents, parents_in = signed_in(parent_users)
	teachers, teachers_in = signed_in(teacher_users)
	return {
		"homework_posts": frappe.db.count("Homework", {"given_on": [">=", week_start]}),
		"homework_classes": len(homework_classes),
		"notices_showing": frappe.db.count(
			"School Notice", {"posted_on": ["<=", today()], "show_until": [">=", today()]}
		),
		"parents": frappe.db.count("Guardian"),
		"parents_with_login": frappe.db.count("Guardian", {"user": ["is", "set"]}),
		"parent_logins": parents,
		"parents_signed_in": parents_in,
		"teacher_logins": teachers,
		"teachers_signed_in": teachers_in,
	}


def whatsapp_page() -> bool:
	from greendot.whatsapp import can_open

	return can_open()


def links(roles) -> list[dict]:
	from greendot.montessori import TEACHER as MONTESSORI_TEACHER
	from greendot.montessori import can_open as can_open_montessori

	office = bool(roles & OFFICE_ROLES)
	montessori = can_open_montessori()
	items = [
		(roles & COUNTER_ROLES, "/fee-counter", "Fee counter", "Take fees, print receipts"),
		(office, "/students", "Students", "Find a child, fix details"),
		(office, "/parent-logins", "Parent logins", "Print login slips by class"),
		(office, "/enquiries", "Admissions", "Enquiries and new admissions"),
		(office, "/notices", "Notices", "Post to parents"),
		(whatsapp_page(), "/whatsapp", "WhatsApp", "Messages sent, replies, setup"),
		("System Manager" in roles, "/health", "ERP checks", "Is everything running?"),
		(office, "/homework", "Homework", "See or post homework"),
		(office, "/attendance", "Attendance", "Mark or correct a class"),
		(office, "/report-cards", "Report cards", "Results, printing, exams"),
		(office, "/marks", "Marks", "Enter or correct marks"),
		("System Manager" in roles, "/student-import", "Student import", "From Entab's class lists"),
		("System Manager" in roles, "/promotion", "Moving up", "Put every child into next year's class"),
		("System Manager" in roles, "/parent-import", "Parents from Entab", "Fathers, mothers and addresses"),
		(roles & IMPORT_ROLES, "/fee-import", "Fees from Entab", "Bring this year's fees over"),
		("System Manager" in roles, "/staff-logins", "Staff logins", "Logins and passwords"),
		(montessori, "/schools", "Switch school", "Green Dot Montessori"),
		(True, "/desk", "Desk", "Everything else"),
	]
	return [{"url": url, "title": title, "hint": hint} for show, url, title, hint in items if show]
