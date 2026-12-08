# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori's staff attendance and leave, at /montessori-staff-attendance.

Attendance: the branch head (or centre head, central admin, director) marks the branch's staff
for the day: everyone starts present; tap absent, half day or on leave. Approved leave is filled
in by itself. The records are HRMS's own Attendance, so payroll can use them later; changing a
saved day cancels and amends the old record, so the history is kept. Closed days (holidays, and
calendar days ticked "Branches closed") take no attendance. Each branch has a month summary.

Leave: anyone on the staff with a login applies from their phone (dates, half day, reason). The
heads of their branch approve or decline it; a head's own leave goes to another head, the central
admin or the director. The person sees the answer on the same page.
"""

import calendar

import frappe
from frappe import _
from frappe.utils import (
	add_days,
	cint,
	date_diff,
	format_datetime,
	formatdate,
	get_fullname,
	getdate,
	now_datetime,
	today,
)

from greendot.attendance import academic_years_on
from greendot.montessori import branches
from greendot.montessori import can_open as can_open_dashboard
from greendot.montessori_attendance import closed_between
from greendot.montessori_staff import (
	STAFF_FLAG,
	can_edit,
	check_staff,
	edits_every_branch,
	every_branch,
	my_employee,
)

STATUSES = ("Present", "Absent", "Half Day", "On Leave")
LETTER = {"Present": "P", "Absent": "A", "Half Day": "H", "On Leave": "L"}
LEAVE = "Montessori Staff Leave"
CENTRAL = "central"  # the register for staff with no branch (the central office)
LEAVE_DAYS_BACK = 30  # leave can be asked for up to a month after the day
LEAVE_DAYS_AHEAD = 365
LONGEST_LEAVE = 120


# --- who -------------------------------------------------------------------------------------


def head_branches() -> list[str]:
	"""The registers this person marks: their branches (and the central office for the director
	and central admin)."""
	if not can_edit():
		return []
	if edits_every_branch():
		return [*every_branch(), CENTRAL]
	return branches()


def check_branch(branch) -> str | None:
	if branch not in head_branches():
		frappe.throw(_("You can't mark that branch's staff."), frappe.PermissionError)
	return None if branch == CENTRAL else branch


def branch_label(branch) -> str:
	return "Central office" if branch in (CENTRAL, None, "") else branch


def staff_on(branch, start, end=None) -> list:
	"""The branch's staff who worked there at some point between start and end."""
	end = end or start
	rows = frappe.get_all(
		"Employee",
		filters={
			STAFF_FLAG: 1,
			"branch": branch or ["is", "not set"],
			"date_of_joining": ["<=", end],
			"status": ["in", ["Active", "Left"]],
		},
		fields=["name", "employee_name", "designation", "relieving_date", "status", "company"],
		order_by="employee_name asc",
	)
	return [
		r
		for r in rows
		if r.status == "Active" or (r.relieving_date and getdate(r.relieving_date) >= getdate(start))
	]


def closed_days(branch, start, end) -> dict:
	return closed_between(branch or "", start, end)


# --- the day's register ----------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_page(branch=None, date=None):
	check_staff()
	me = my_employee()
	mine = head_branches()
	out = {
		"head": bool(mine),
		"me": me,
		"my_name": frappe.db.get_value("Employee", me, "employee_name") if me else None,
		"my_leave": person_leave(me) if me else [],
		"today": today(),
		"dashboard": can_open_dashboard(),
	}
	if mine:
		branch = branch if branch in mine else mine[0]
		day = getdate(date or today())
		out.update(
			{
				"branches": [{"value": b, "label": branch_label(b)} for b in mine],
				"branch": branch,
				"register": register(branch, day),
				"requests": leave_requests(mine),
				"months": recent_months(),
			}
		)
	return out


def recent_months() -> list[dict]:
	first = getdate(today()).replace(day=1)
	out = []
	for _i in range(12):
		out.append({"value": first.strftime("%Y-%m"), "label": formatdate(first, "MMMM yyyy")})
		first = add_days(first, -1).replace(day=1)
	return out


def register(branch, day) -> dict:
	real = None if branch == CENTRAL else branch
	staff = staff_on(real, day)
	names = [s.name for s in staff] or [""]
	saved = {
		r.employee: r
		for r in frappe.get_all(
			"Attendance",
			filters={"employee": ["in", names], "attendance_date": day, "docstatus": 1},
			fields=["employee", "status", "modified", "modified_by"],
		)
	}
	leave = approved_leave(names, day, day)
	last = max(saved.values(), key=lambda r: r.modified, default=None)
	return {
		"branch": branch,
		"label": branch_label(branch),
		"date": str(day),
		"date_label": formatdate(day, "EEEE, d MMMM"),
		"future": day > getdate(today()),
		"closed": closed_days(real, day, day).get(day),
		"staff": [
			{
				"employee": s.name,
				"name": s.employee_name,
				"designation": s.designation,
				"status": saved[s.name].status if s.name in saved else None,
				"leave": leave_label(leave.get((s.name, day))),
				"half_leave": bool(leave.get((s.name, day)) and leave[(s.name, day)].half_day),
			}
			for s in staff
		],
		"saved_at": format_datetime(last.modified, "d MMM, h:mm a") if last else None,
		"saved_by": get_fullname(last.modified_by) if last else None,
	}


def approved_leave(employees, start, end) -> dict:
	"""{(employee, date): leave} for approved leave in the dates."""
	out = {}
	for r in frappe.get_all(
		LEAVE,
		filters={
			"employee": ["in", list(employees) or [""]],
			"status": "Approved",
			"from_date": ["<=", end],
			"to_date": [">=", start],
		},
		fields=["employee", "from_date", "to_date", "half_day", "reason"],
	):
		day, last = max(getdate(r.from_date), getdate(start)), min(getdate(r.to_date), getdate(end))
		while day <= last:
			out[(r.employee, day)] = r
			day = add_days(day, 1)
	return out


def leave_label(r) -> str | None:
	if not r:
		return None
	return ("Half day leave" if r.half_day else "On leave") + (f": {r.reason}" if r.reason else "")


@frappe.whitelist(methods=["GET"])
def get_register(branch: str, date: str):
	check_staff()
	check_branch(branch)
	return register(branch, getdate(date))


@frappe.whitelist(methods=["POST"])
def save_register(branch: str, date: str, marks):
	"""marks: {employee: Present | Absent | Half Day | On Leave}."""
	real = check_branch(branch)
	day = getdate(date)
	marks = frappe.parse_json(marks) if isinstance(marks, str) else marks or {}
	if day > getdate(today()):
		frappe.throw(_("Attendance can't be marked for a future date."))
	if not academic_years_on(day)[0]:
		frappe.throw(_("{0} isn't in a school year.").format(formatdate(day, "d MMM yyyy")))
	why = closed_days(real, day, day).get(day)
	if why:
		frappe.throw(_("{0} is closed ({1}). No attendance is taken.").format(branch_label(branch), why))
	staff = {s.name: s for s in staff_on(real, day)}
	for employee, status in marks.items():
		if employee not in staff:
			name = frappe.db.get_value("Employee", employee, "employee_name") or employee
			frappe.throw(_("{0} isn't on this branch's staff that day.").format(name))
		if status not in STATUSES:
			frappe.throw(_("Choose present, absent, half day or on leave."))
	for employee, status in marks.items():
		set_status(staff[employee], day, status)
	return register(branch, day)


def set_status(employee, day, status):
	"""The day's Attendance for this person: made, or (if changed) cancelled and amended."""
	old = frappe.db.get_value(
		"Attendance",
		{"employee": employee.name, "attendance_date": day, "docstatus": 1},
		["name", "status"],
		as_dict=True,
	)
	if old and old.status == status:
		return
	amended_from = None
	if old:
		previous = frappe.get_doc("Attendance", old.name)
		previous.flags.ignore_permissions = True
		previous.cancel()
		amended_from = old.name
	doc = frappe.get_doc(
		{
			"doctype": "Attendance",
			"employee": employee.name,
			"employee_name": employee.employee_name,
			"attendance_date": day,
			"status": status,
			"company": employee.company,
			"amended_from": amended_from,
		}
	)
	if status == "Half Day":
		doc.half_day_status = "Present"  # they were in for the other half
	doc.flags.ignore_permissions = True
	doc.insert()
	doc.submit()
	frappe.clear_messages()  # HRMS notes "no leave record" for On Leave; the leave is ours


# --- the month -------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def month_summary(branch: str, month: str):
	real = check_branch(branch)
	start = getdate(f"{month}-01")
	end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
	last = min(end, getdate(today()))
	staff = staff_on(real, start, end)
	names = [s.name for s in staff] or [""]
	marks = frappe.get_all(
		"Attendance",
		filters={"employee": ["in", names], "attendance_date": ["between", [start, end]], "docstatus": 1},
		fields=["employee", "attendance_date", "status"],
	)
	by = {(m.employee, getdate(m.attendance_date)): m.status for m in marks}
	marked_days = sorted({getdate(m.attendance_date) for m in marks})
	closed = closed_days(real, start, end)
	open_days = [
		add_days(start, i)
		for i in range(date_diff(last, start) + 1)
		if getdate(add_days(start, i)).weekday() != 6 and getdate(add_days(start, i)) not in closed
	]
	days = [getdate(add_days(start, i)) for i in range(date_diff(end, start) + 1)]
	rows = []
	for s in staff:
		counts = dict.fromkeys(STATUSES, 0)
		for d in days:
			if (s.name, d) in by:
				counts[by[(s.name, d)]] += 1
		present = counts["Present"] + counts["Half Day"] / 2
		marked = sum(counts.values())
		rows.append(
			{
				"employee": s.name,
				"name": s.employee_name,
				"designation": s.designation,
				"cells": [LETTER.get(by.get((s.name, d)), "") for d in days],
				"counts": counts,
				"percent": round(100 * present / marked) if marked else None,
			}
		)
	return {
		"branch": branch,
		"label": branch_label(branch),
		"month": month,
		"month_label": formatdate(start, "MMMM yyyy"),
		"days": [
			{"day": d.day, "weekday": formatdate(d, "EEEEE"), "closed": d in closed or d.weekday() == 6}
			for d in days
		],
		"rows": rows,
		"marked_days": len(marked_days),
		"open_days": len(open_days),
		"not_marked": [formatdate(d, "d MMM") for d in open_days if getdate(d) not in set(marked_days)],
	}


def person_month(e) -> dict:
	"""This month for one person: days present, absent, half days and on leave."""
	start = getdate(today()).replace(day=1)
	counts = dict.fromkeys(STATUSES, 0)
	for r in frappe.get_all(
		"Attendance",
		filters={"employee": e.name, "attendance_date": [">=", start], "docstatus": 1},
		fields=["status"],
	):
		counts[r.status] = counts.get(r.status, 0) + 1
	return {"label": formatdate(start, "MMMM"), "counts": counts, "marked": sum(counts.values())}


# --- leave -----------------------------------------------------------------------------------


def leave_days(branch, start, end, half_day) -> float:
	"""Working days in the leave: not Sundays, holidays or closed days."""
	closed = closed_days(branch, start, end)
	n = sum(
		1
		for i in range(date_diff(end, start) + 1)
		if getdate(add_days(start, i)).weekday() != 6 and getdate(add_days(start, i)) not in closed
	)
	return 0.5 if half_day and n else float(n)


def leave_row(r, approver=False) -> dict:
	span = (
		formatdate(r.from_date, "EEE d MMM")
		if r.from_date == r.to_date
		else f"{formatdate(r.from_date, 'd MMM')} – {formatdate(r.to_date, 'd MMM')}"  # noqa: RUF001
	)
	out = {
		"name": r.name,
		"when": span,
		"days": r.days,
		"half_day": bool(r.half_day),
		"reason": r.reason,
		"status": r.status,
		"asked": formatdate(r.creation, "d MMM"),
		"decided": f"{r.status} by {get_fullname(r.decided_by)}, {formatdate(r.decided_on, 'd MMM')}"
		if r.decided_by
		else None,
		"note": r.note,
		"can_cancel": r.status == "Pending"
		or (r.status == "Approved" and getdate(r.from_date) > getdate(today())),
	}
	if approver:
		out.update({"employee": r.employee, "who": r.employee_name, "branch": branch_label(r.branch)})
	return out


LEAVE_FIELDS = [
	"name",
	"employee",
	"employee_name",
	"branch",
	"from_date",
	"to_date",
	"half_day",
	"days",
	"reason",
	"status",
	"decided_by",
	"decided_on",
	"note",
	"creation",
]


def person_leave(employee) -> list[dict]:
	if not employee:
		return []
	rows = frappe.get_all(
		LEAVE, filters={"employee": employee}, fields=LEAVE_FIELDS, order_by="from_date desc", limit=20
	)
	return [leave_row(r) for r in rows]


@frappe.whitelist(methods=["POST"])
def apply_leave(from_date: str, to_date: str | None = None, half_day=0, reason: str | None = None):
	check_staff()
	me = my_employee()
	if not me:
		frappe.throw(_("Your login isn't linked to a staff record yet. Ask your branch head."))
	e = frappe.db.get_value("Employee", me, ["name", "employee_name", "branch", "status"], as_dict=True)
	if e.status != "Active":
		frappe.throw(_("Your staff record isn't active."))
	start, end = getdate(from_date), getdate(to_date or from_date)
	half_day = cint(half_day)
	reason = " ".join((reason or "").split())[:300]
	if end < start:
		frappe.throw(_("The last day can't be before the first."))
	if date_diff(today(), start) > LEAVE_DAYS_BACK:
		frappe.throw(_("Leave can be asked for up to {0} days after the day.").format(LEAVE_DAYS_BACK))
	if date_diff(end, today()) > LEAVE_DAYS_AHEAD or date_diff(end, start) > LONGEST_LEAVE:
		frappe.throw(_("Please check the dates."))
	if half_day and start != end:
		frappe.throw(_("A half day is for one day only."))
	if not reason:
		frappe.throw(_("Write the reason."))
	clash = frappe.get_all(
		LEAVE,
		filters={
			"employee": me,
			"status": ["in", ["Pending", "Approved"]],
			"from_date": ["<=", end],
			"to_date": [">=", start],
		},
		limit=1,
	)
	if clash:
		frappe.throw(_("You have already asked for leave on some of these days."))
	days = leave_days(e.branch, start, end, half_day)
	if not days:
		frappe.throw(_("These days are holidays or Sundays already."))
	frappe.get_doc(
		{
			"doctype": LEAVE,
			"employee": me,
			"employee_name": e.employee_name,
			"branch": e.branch,
			"from_date": start,
			"to_date": end,
			"half_day": half_day,
			"days": days,
			"reason": reason,
			"status": "Pending",
		}
	).insert(ignore_permissions=True)
	return {"my_leave": person_leave(me)}


@frappe.whitelist(methods=["POST"])
def cancel_leave(name: str):
	check_staff()
	r = frappe.db.get_value(LEAVE, name, LEAVE_FIELDS, as_dict=True)
	if not r or r.employee != my_employee():
		frappe.throw(_("That isn't your leave."), frappe.PermissionError)
	if not leave_row(r)["can_cancel"]:
		frappe.throw(_("Leave that has started can't be taken back here. Ask your branch head."))
	frappe.db.set_value(LEAVE, name, "status", "Cancelled")
	return {"my_leave": person_leave(r.employee)}


def may_decide(r) -> bool:
	if not can_edit() or r.employee == my_employee():
		return False
	return edits_every_branch() or (bool(r.branch) and r.branch in branches())


def leave_requests(mine) -> dict:
	"""Leave waiting for this person's answer, and the last month's answers."""
	real = [b for b in mine if b != CENTRAL]
	rows = frappe.get_all(
		LEAVE,
		filters={"status": ["!=", "Cancelled"], "to_date": [">=", add_days(today(), -45)]},
		fields=LEAVE_FIELDS,
		order_by="from_date asc",
		limit=300,
	)
	rows = [r for r in rows if (r.branch in real) or (CENTRAL in mine and not r.branch)]
	waiting = [
		leave_row(r, approver=True) | {"can_decide": may_decide(r)} for r in rows if r.status == "Pending"
	]
	decided = [leave_row(r, approver=True) for r in rows if r.status != "Pending"]
	decided.sort(key=lambda x: x["name"], reverse=True)
	return {"waiting": waiting, "decided": decided[:30]}


@frappe.whitelist(methods=["POST"])
def decide_leave(name: str, approve=1, note: str | None = None):
	check_staff()
	r = frappe.db.get_value(LEAVE, name, LEAVE_FIELDS, as_dict=True)
	if not r:
		frappe.throw(_("No such leave request."), frappe.DoesNotExistError)
	if not may_decide(r):
		frappe.throw(_("You can't answer this leave request."), frappe.PermissionError)
	if r.status != "Pending":
		frappe.throw(_("This request was already answered ({0}).").format(r.status))
	frappe.db.set_value(
		LEAVE,
		name,
		{
			"status": "Approved" if cint(approve) else "Declined",
			"decided_by": frappe.session.user,
			"decided_on": now_datetime(),
			"note": " ".join((note or "").split())[:300] or None,
		},
	)
	return {"requests": leave_requests(head_branches())}
