# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori's daily attendance, at /montessori-attendance.

Every Montessori class has two teachers: the Class Teacher and the Second Teacher on its Student
Group. Either of them marks the class on their phone, for today or the last week. Everyone starts
present; they tap the absent children (or leave) and can tick who came late and who was picked up
early. Branch heads, centre heads, the central admin and the director mark any class in their
branches, any day of the school year, and set each class's two teachers.

A day is closed when it is on Green Dot Montessori's holiday list (its company's; the school's until
that company is made), or on the Montessori calendar ticked
"Branches closed" (for every branch or one). No attendance is taken then.

Each class has a month register (one column a day, downloadable as a spreadsheet), and the heads
have a month summary of every class in their branches. The progress report counts the days a
class's register was taken as its working days (child_attendance).

The records are Education's own Student Attendance, as at the International School; changing a
saved day cancels and amends the old record, so the history is kept.
"""

import calendar

import frappe
from frappe import _
from frappe.utils import add_days, date_diff, format_datetime, formatdate, getdate, today

from greendot.attendance import (
	CLASS_TEACHER_FIELD,
	STATUSES,
	TEACHER_DAYS_BACK,
	academic_years_on,
	as_list,
	class_students,
	holidays_between,
	montessori_company,
	set_status,
	short_label,
)
from greendot.montessori import (
	BRANCH_FIELD,
	BRANCH_HEAD,
	BRANCH_ROLES,
	CENTRAL_ADMIN,
	CENTRE_HEAD,
	DIRECTOR,
	PROGRAMS,
	SECOND_TEACHER_FIELD,
	TEACHER,
	branch_classes,
	branches,
	people,
	pick_branches,
)
from greendot.montessori import can_open as can_open_dashboard

LATE_FIELD = "gd_late"  # Student Attendance: came late
EARLY_FIELD = "gd_left_early"  # Student Attendance: picked up early
HEAD_ROLES = {"System Manager", DIRECTOR, CENTRAL_ADMIN, BRANCH_HEAD, CENTRE_HEAD}
MARK_ROLES = HEAD_ROLES | {TEACHER}
TEACHER_FIELDS = (CLASS_TEACHER_FIELD, SECOND_TEACHER_FIELD)
LETTER = {"Present": "P", "Absent": "A", "Leave": "L"}


# --- who may do what --------------------------------------------------------------------------


def can_open(user=None) -> bool:
	return bool(MARK_ROLES & set(frappe.get_roles(user)))


def is_head(user=None) -> bool:
	return bool(HEAD_ROLES & set(frappe.get_roles(user)))


def check_open():
	if not can_open():
		frappe.throw(_("This page is for Green Dot Montessori's teachers and heads."), frappe.PermissionError)


def check_head():
	if not is_head():
		frappe.throw(_("Only the branch's head can do this."), frappe.PermissionError)


def class_info(student_group):
	return frappe.db.get_value(
		"Student Group",
		student_group,
		["name", "program", "academic_year", BRANCH_FIELD, *TEACHER_FIELDS],
		as_dict=True,
	)


def teaches(info, user=None) -> bool:
	user = user or frappe.session.user
	return user in {info.get(f) for f in TEACHER_FIELDS}


def check_class(student_group, head=False):
	"""The class, if this person may see it: a head of its branch, or one of its two teachers."""
	check_head() if head else check_open()
	info = class_info(student_group)
	if not info or not info.get(BRANCH_FIELD):
		frappe.throw(_("Class {0} not found.").format(student_group), frappe.DoesNotExistError)
	if info.get(BRANCH_FIELD) not in branches():
		frappe.throw(_("That class isn't in your branch."), frappe.PermissionError)
	if not is_head() and not teaches(info):
		frappe.throw(_("You don't teach {0}.").format(short_label(student_group)), frappe.PermissionError)
	return info


def check_day(info, date):
	"""A day this person may mark: not in the future, in the class's school year, and for a teacher
	within the last week."""
	date = getdate(date or today())
	if date > getdate(today()):
		frappe.throw(_("Attendance can't be marked for a future date."))
	if info.academic_year not in academic_years_on(date):
		frappe.throw(
			_("{0} isn't in the {1} school year.").format(formatdate(date, "d MMM yyyy"), info.academic_year)
		)
	if not is_head() and date_diff(today(), date) > TEACHER_DAYS_BACK:
		frappe.throw(
			_(
				"Teachers can change the last {0} days only. Ask your branch head to change older days."
			).format(TEACHER_DAYS_BACK)
		)
	return date


# --- closed days ------------------------------------------------------------------------------


def closed_between(branch, start, end) -> dict:
	"""{date: why} for the days a branch is closed: the holiday list, and Montessori calendar
	events ticked "Branches closed" for every branch or this one."""
	start, end = getdate(start), getdate(end)
	out = {day: h["description"] for day, h in holidays_between(start, end, montessori_company()).items()}
	events = frappe.get_all(
		"School Event",
		filters={"school": "Green Dot Montessori", "closed": 1, "starts_on": ["<=", end]},
		fields=["title", "starts_on", "ends_on", "branch"],
	)
	for e in events:
		if e.branch and e.branch != branch:
			continue
		day, last = max(getdate(e.starts_on), start), min(getdate(e.ends_on or e.starts_on), end)
		while day <= last:
			out.setdefault(day, e.title)
			day = add_days(day, 1)
	return out


def closed_on(branch, date) -> str | None:
	date = getdate(date)
	return closed_between(branch, date, date).get(date)


# --- the day's classes ------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_classes(date=None, branch=None):
	"""The classes this person marks (a teacher: their own; a head: every class in the branch),
	each with how the day's register stands."""
	check_open()
	date = getdate(date or today())
	head = is_head()
	mine = branches()
	shown = pick_branches(branch) if head else mine
	year = academic_years_on(date)[0]
	groups = class_rows(year, shown)
	if not head:
		groups = [g for g in groups if teaches(g)]
	names = [g.name for g in groups] or [""]
	counts, flags = {}, {}
	for r in frappe.get_all(
		"Student Attendance",
		filters={"student_group": ["in", names], "date": date, "docstatus": 1},
		fields=["student_group", "status", LATE_FIELD, EARLY_FIELD],
	):
		counts.setdefault(r.student_group, dict.fromkeys(STATUSES, 0))[r.status] += 1
		f = flags.setdefault(r.student_group, {"late": 0, "early": 0})
		f["late"] += r.get(LATE_FIELD) or 0
		f["early"] += r.get(EARLY_FIELD) or 0
	strength = class_strength(names)
	closed = {b: closed_on(b, date) for b in {g.branch for g in groups}}
	return {
		"date": str(date),
		"date_label": formatdate(date, "EEEE, d MMMM"),
		"today": today(),
		"head": head,
		"days_back": None if head else TEACHER_DAYS_BACK,
		"year": year,
		"branches": mine if head else [],
		"branch": branch if head and branch in mine else "all",
		"classes": [
			{
				"student_group": g.name,
				"label": g.program,
				"branch": g.branch,
				"teachers": g.teachers,
				"teacher_users": [g.get(f) for f in TEACHER_FIELDS],
				"strength": strength.get(g.name, 0),
				"counts": counts.get(g.name),
				"late": flags.get(g.name, {}).get("late", 0),
				"early": flags.get(g.name, {}).get("early", 0),
				"closed": closed.get(g.branch),
			}
			for g in groups
		],
		"staff": branch_staff(shown) if head else {},
		"months": year_months(year),
		"dashboard": can_open_dashboard(),
	}


def class_rows(year, branch_list) -> list:
	"""This year's classes with both teachers' names, in branch and class order."""
	order = {p: i for i, p in enumerate(PROGRAMS)}
	rows = frappe.get_all(
		"Student Group",
		filters={"academic_year": year, BRANCH_FIELD: ["in", branch_list or [""]], "disabled": 0},
		fields=["name", "program", "academic_year", BRANCH_FIELD + " as branch", *TEACHER_FIELDS],
	)
	users = {r.get(f) for r in rows for f in TEACHER_FIELDS if r.get(f)}
	names = dict(
		frappe.get_all(
			"User", filters={"name": ["in", list(users) or [""]]}, fields=["name", "full_name"], as_list=True
		)
	)
	for r in rows:
		r["teachers"] = [names.get(r.get(f)) or r.get(f) for f in TEACHER_FIELDS if r.get(f)]
	return sorted(rows, key=lambda r: (r.branch, order.get(r.program, 99)))


def class_strength(names) -> dict:
	return dict(
		frappe.get_all(
			"Student Group Student",
			filters={"parent": ["in", names], "parenttype": "Student Group", "active": 1},
			fields=["parent", {"COUNT": "*", "as": "count"}],
			group_by="parent",
			as_list=True,
		)
	)


def branch_staff(branch_list) -> dict:
	"""{branch: [{user, name, role}]}: who can be a class's teacher (the branch's teachers and heads)."""
	out = {b: [] for b in branch_list}
	for p in people():
		if p["role"] not in BRANCH_ROLES:
			continue
		for b in p["branches"]:
			if b in out:
				out[b].append({"user": p["user"], "name": p["name"], "role": p["role"]})
	for staff in out.values():
		staff.sort(key=lambda s: (s["role"] != TEACHER, (s["name"] or "").lower()))
	return out


@frappe.whitelist(methods=["POST"])
def save_teachers(student_group, first=None, second=None):
	"""A class's two teachers (either may be left empty). Heads of the class's branch only."""
	info = check_class(student_group, head=True)
	branch = info.get(BRANCH_FIELD)
	allowed = {s["user"] for s in branch_staff([branch])[branch]}
	picked = [first or None, second or None]
	for user in picked:
		if user and user not in allowed:
			frappe.throw(
				_(
					"{0} isn't one of the {1} branch's teachers. Give them a login on Branches and logins first."
				).format(user, branch)
			)
	if picked[0] and picked[0] == picked[1]:
		frappe.throw(_("Choose two different teachers."))
	frappe.db.set_value("Student Group", student_group, dict(zip(TEACHER_FIELDS, picked, strict=True)))
	return {"teachers": teachers_of(info)}


def teachers_of(info) -> list[str]:
	"""The class's teachers' names, Class Teacher first."""
	users = frappe.db.get_value("Student Group", info.name, TEACHER_FIELDS)
	return [frappe.utils.get_fullname(u) for u in users if u]


# --- one class's register for a day -----------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_register(student_group, date=None):
	from greendot.birthdays import class_birthdays

	info = check_class(student_group)
	date = check_day(info, date)
	saved = {
		r.student: r
		for r in frappe.get_all(
			"Student Attendance",
			filters={"student_group": student_group, "date": date, "docstatus": 1},
			fields=["student", "status", LATE_FIELD, EARLY_FIELD, "modified", "modified_by"],
		)
	}
	last = max(saved.values(), key=lambda r: r.modified, default=None)
	teachers = teachers_of(info)
	return {
		"student_group": student_group,
		"label": info.program,
		"branch": info.get(BRANCH_FIELD),
		"teachers": teachers,
		"date": str(date),
		"date_label": formatdate(date, "EEEE, d MMMM"),
		"closed": closed_on(info.get(BRANCH_FIELD), date),
		"students": [
			{
				**s,
				"status": saved[s["student"]].status if s["student"] in saved else None,
				"late": bool(saved[s["student"]].get(LATE_FIELD)) if s["student"] in saved else False,
				"early": bool(saved[s["student"]].get(EARLY_FIELD)) if s["student"] in saved else False,
			}
			for s in class_students(student_group)
		],
		"saved_at": format_datetime(last.modified, "d MMM, h:mm a") if last else None,
		"saved_by": frappe.utils.get_fullname(last.modified_by) if last else None,
		"birthdays": class_birthdays(student_group, date),
	}


@frappe.whitelist(methods=["POST"])
def save_register(student_group, date, absent=None, leave=None, late=None, early=None):
	"""Save a day: children not listed as absent or on leave are present. Late and early pick-up
	count only for children who were present."""
	info = check_class(student_group)
	date = check_day(info, date)
	if why := closed_on(info.get(BRANCH_FIELD), date):
		frappe.throw(
			_("The branch is closed on {0} ({1}). There is no attendance to take.").format(
				formatdate(date, "d MMM"), why
			)
		)
	absent, leave, late, early = (set(as_list(x)) for x in (absent, leave, late, early))
	students = class_students(student_group)
	unknown = (absent | leave | late | early) - {s["student"] for s in students}
	if unknown:
		frappe.throw(
			_("These children are not in {0}: {1}").format(
				short_label(student_group), ", ".join(sorted(unknown))
			)
		)
	counts = dict.fromkeys(STATUSES, 0) | {"late": 0, "early": 0}
	for s in students:
		child = s["student"]
		status = "Absent" if child in absent else "Leave" if child in leave else "Present"
		set_status(child, student_group, date, status)
		marks = {
			LATE_FIELD: int(status == "Present" and child in late),
			EARLY_FIELD: int(status == "Present" and child in early),
		}
		record = frappe.db.get_value(
			"Student Attendance",
			{"student": child, "student_group": student_group, "date": date, "docstatus": 1},
			["name", LATE_FIELD, EARLY_FIELD],
			as_dict=True,
		)
		if record and any((record.get(k) or 0) != v for k, v in marks.items()):
			frappe.db.set_value("Student Attendance", record.name, marks)
		counts[status] += 1
		counts["late"] += marks[LATE_FIELD]
		counts["early"] += marks[EARLY_FIELD]
	return counts


# --- a class's month ---------------------------------------------------------------------------


def month_bounds(month) -> tuple:
	"""'2026-07' -> (1 July, 31 July)."""
	try:
		year, number = (int(x) for x in (month or "").split("-")[:2])
		start = getdate(f"{year}-{number:02d}-01")
	except Exception:
		start = getdate(today()).replace(day=1)
	end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
	return start, end


def year_months(year) -> list[dict]:
	"""The school year's months up to this one, newest first: [{month: '2026-07', label: 'July 2026'}]."""
	dates = frappe.db.get_value("Academic Year", year, ["year_start_date", "year_end_date"]) if year else None
	if not dates:
		return []
	day, last = getdate(dates[0]).replace(day=1), min(getdate(dates[1]), getdate(today()))
	out = []
	while day <= last:
		out.append({"month": day.strftime("%Y-%m"), "label": formatdate(day, "MMMM yyyy")})
		day = month_bounds(day.strftime("%Y-%m"))[1]
		day = add_days(day, 1)
	return out[::-1]


@frappe.whitelist(methods=["GET"])
def month_register(student_group, month=None):
	"""One class's month: a row per child, a column per day, and each child's totals."""
	info = check_class(student_group)
	start, end = month_bounds(month)
	branch = info.get(BRANCH_FIELD)
	closed = closed_between(branch, start, end)
	records = frappe.get_all(
		"Student Attendance",
		filters={"student_group": student_group, "date": ["between", [start, end]], "docstatus": 1},
		fields=["student", "student_name", "date", "status", LATE_FIELD, EARLY_FIELD],
	)
	marked = {getdate(r.date) for r in records}
	children = [
		{"student": s["student"], "name": s["student_name"], "roll": s["roll"]}
		for s in class_students(student_group)
	]
	known = {c["student"] for c in children}
	for r in records:  # a child who has since left the class still shows for the days they were in it
		if r.student not in known:
			known.add(r.student)
			children.append({"student": r.student, "name": r.student_name, "roll": None})
	cells = {}
	for r in records:
		cells.setdefault(r.student, {})[str(getdate(r.date))] = {
			"s": LETTER.get(r.status, "?"),
			"late": r.get(LATE_FIELD) or 0,
			"early": r.get(EARLY_FIELD) or 0,
		}
	rows = []
	for c in children:
		mine = cells.get(c["student"], {})
		present = sum(1 for m in mine.values() if m["s"] == "P")
		rows.append(
			c
			| {
				"cells": mine,
				"present": present,
				"absent": sum(1 for m in mine.values() if m["s"] == "A"),
				"leave": sum(1 for m in mine.values() if m["s"] == "L"),
				"late": sum(m["late"] for m in mine.values()),
				"early": sum(m["early"] for m in mine.values()),
				"percent": round(100 * present / len(mine)) if mine else None,
			}
		)
	days = []
	day = start
	while day <= end:
		days.append(
			{
				"date": str(day),
				"day": day.day,
				"weekday": formatdate(day, "EEE")[:2],
				"closed": closed.get(day),
				"marked": day in marked,
				"future": day > getdate(today()),
			}
		)
		day = add_days(day, 1)
	return {
		"student_group": student_group,
		"label": info.program,
		"branch": branch,
		"month": start.strftime("%Y-%m"),
		"month_label": formatdate(start, "MMMM yyyy"),
		"days": days,
		"rows": rows,
		"working_days": len(marked),
		"not_marked": [
			d["date"]
			for d in days
			if not d["marked"]
			and not d["closed"]
			and not d["future"]
			and getdate(d["date"]) <= getdate(today())
		],
		"months": year_months(info.academic_year),
	}


# --- the heads' month summary -----------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def month_summary(month=None, branch=None):
	"""Every class in the branches for a month: days the register was taken, attendance, lates."""
	check_head()
	start, end = month_bounds(month)
	year = academic_years_on(start)[0] or academic_years_on(end)[0]
	shown = pick_branches(branch)
	groups = class_rows(year, shown)
	names = [g.name for g in groups] or [""]
	stats = {}
	for r in frappe.db.sql(
		f"""select student_group, status, count(*) n, sum(ifnull({LATE_FIELD}, 0)) late,
			sum(ifnull({EARLY_FIELD}, 0)) early
		from `tabStudent Attendance`
		where docstatus = 1 and date between %(start)s and %(end)s and student_group in %(names)s
		group by student_group, status""",
		{"start": start, "end": end, "names": names},
		as_dict=True,
	):
		s = stats.setdefault(r.student_group, dict.fromkeys(STATUSES, 0) | {"late": 0, "early": 0})
		s[r.status] = r.n
		s["late"] += int(r.late or 0)
		s["early"] += int(r.early or 0)
	days = dict(
		frappe.db.sql(
			"""select student_group, count(distinct date) from `tabStudent Attendance`
			where docstatus = 1 and date between %(start)s and %(end)s and student_group in %(names)s
			group by student_group""",
			{"start": start, "end": end, "names": names},
		)
	)
	open_days = {}
	for b in shown:
		closed = closed_between(b, start, end)
		last = min(end, getdate(today()))
		open_days[b] = sum(
			1 for i in range(max(0, date_diff(last, start) + 1)) if add_days(start, i) not in closed
		)
	strength = class_strength(names)
	classes = []
	for g in groups:
		s = stats.get(g.name, dict.fromkeys(STATUSES, 0) | {"late": 0, "early": 0})
		total = sum(s[x] for x in STATUSES)
		classes.append(
			{
				"student_group": g.name,
				"label": g.program,
				"branch": g.branch,
				"teachers": g.teachers,
				"strength": strength.get(g.name, 0),
				"days": days.get(g.name, 0),
				"open_days": open_days.get(g.branch, 0),
				"present": s["Present"],
				"absent": s["Absent"],
				"leave": s["Leave"],
				"late": s["late"],
				"early": s["early"],
				"percent": round(100 * s["Present"] / total) if total else None,
			}
		)
	by_branch = []
	for b in shown:
		mine = [c for c in classes if c["branch"] == b]
		total = sum(c["present"] + c["absent"] + c["leave"] for c in mine)
		present = sum(c["present"] for c in mine)
		by_branch.append(
			{
				"branch": b,
				"classes": len(mine),
				"children": sum(c["strength"] for c in mine),
				"open_days": open_days.get(b, 0),
				"percent": round(100 * present / total) if total else None,
				"absent": sum(c["absent"] for c in mine),
				"late": sum(c["late"] for c in mine),
				"early": sum(c["early"] for c in mine),
				"short": sum(1 for c in mine if c["days"] < open_days.get(b, 0)),
			}
		)
	return {
		"month": start.strftime("%Y-%m"),
		"month_label": formatdate(start, "MMMM yyyy"),
		"branches": by_branch,
		"classes": classes,
		"months": year_months(year),
		"branch": branch if branch in branches() else "all",
		"all_branches": branches(),
	}


# --- for the progress report ------------------------------------------------------------------


def child_attendance(student, student_group, start, end) -> dict:
	"""Working days (the days the class's register was taken) and the days the child was present."""
	working = frappe.db.sql(
		"""select count(distinct date) from `tabStudent Attendance`
		where docstatus = 1 and student_group = %s and date between %s and %s""",
		(student_group, start, end),
	)[0][0]
	attended = frappe.db.count(
		"Student Attendance",
		{
			"student": student,
			"student_group": student_group,
			"status": "Present",
			"docstatus": 1,
			"date": ["between", [start, end]],
		},
	)
	return {"working_days": working, "attended": attended}
