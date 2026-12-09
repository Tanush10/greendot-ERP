# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori's calendar, at /montessori-calendar.

A month at a time: Montessori events (for every branch or one), events for both schools, and the
holidays from the school's holiday list. An event can be ticked "Branches closed": no attendance
is taken on those days and they don't count as working days (montessori_attendance.closed_between).

Everyone at Green Dot Montessori sees the calendar of their own branches. The director, central
admin, branch heads and centre heads add, change and remove events; branch and centre heads only
for their own branch. Events for both schools are added by the director (the International
School's office adds theirs on /overview).
"""

import frappe
from frappe import _
from frappe.utils import add_months, cint, get_first_day, get_last_day, getdate, today

from greendot.attendance import holidays_between, montessori_company
from greendot.montessori import (
	ALL_BRANCHES,
	BRANCH_HEAD,
	CENTRAL_ADMIN,
	CENTRE_HEAD,
	DIRECTOR,
	ROLES,
	branches,
	pick_branches,
)
from greendot.montessori import can_open as can_open_dashboard
from greendot.school_calendar import DOCTYPE, LONGEST_DAYS

MONTESSORI = "Green Dot Montessori"
BOTH = "Both schools"
EDIT_ROLES = {"System Manager", DIRECTOR, CENTRAL_ADMIN, BRANCH_HEAD, CENTRE_HEAD}
BOTH_ROLES = {"System Manager", DIRECTOR}  # may add events for both schools


def roles() -> set:
	return set(frappe.get_roles())


def check_view():
	if not (set(ROLES) | {"System Manager"}) & roles():
		frappe.throw(_("This page is for Green Dot Montessori's staff."), frappe.PermissionError)


def every_branch() -> bool:
	"""May add or change events for every branch (not just one)."""
	return bool(ALL_BRANCHES & EDIT_ROLES & roles())


def can_change(event) -> bool:
	"""May this person change or remove this event?"""
	mine = roles()
	if not EDIT_ROLES & mine:
		return False
	if event.get("school") == BOTH:
		return bool(BOTH_ROLES & mine)
	if event.get("school") != MONTESSORI:
		return False
	if not event.get("branch"):
		return every_branch()
	return event.get("branch") in branches()


@frappe.whitelist(methods=["GET"])
def get_month(month=None, branch=None):
	"""The month's events and holidays (month: "2026-12"), for one branch or all of this person's."""
	check_view()
	try:
		first = get_first_day(getdate((month or today()[:7]) + "-01"))
	except Exception:
		frappe.throw(_("Not a month: {0}").format(month))
	last = get_last_day(first)
	shown = pick_branches(branch)
	events = frappe.get_all(
		DOCTYPE,
		filters={"starts_on": ["<=", last], "school": ["in", [MONTESSORI, BOTH]]},
		or_filters={"ends_on": [">=", first], "starts_on": [">=", first]},
		fields=[
			"name",
			"title",
			"starts_on",
			"ends_on",
			"notes",
			"for_parents",
			"school",
			"branch",
			"closed",
		],
		order_by="starts_on asc, creation asc",
	)
	mine = roles()
	return {
		"month": str(first)[:7],
		"today": today(),
		"branches": branches(),
		"branch": branch if branch in branches() else "all",
		"can_add": bool(EDIT_ROLES & mine),
		"every_branch": every_branch(),
		"both_schools": bool(BOTH_ROLES & mine),
		"dashboard": can_open_dashboard(),
		"events": [
			{
				"name": e.name,
				"title": e.title,
				"starts_on": str(e.starts_on),
				"ends_on": str(e.ends_on or e.starts_on),
				"notes": e.notes or "",
				"for_parents": e.for_parents,
				"both": e.school == BOTH,
				"branch": e.branch or "",
				"closed": e.closed if e.school == MONTESSORI else 0,
				"can_change": can_change(e),
			}
			for e in events
			if not e.branch or e.branch in shown
		],
		"holidays": [
			{"date": str(day), "title": h["description"]}
			for day, h in sorted(holidays_between(first, last, montessori_company()).items())
			if not h["weekly_off"]
		],
		"previous": str(add_months(first, -1))[:7],
		"next": str(add_months(first, 1))[:7],
	}


@frappe.whitelist(methods=["POST"])
def save_event(
	title,
	starts_on,
	ends_on=None,
	notes=None,
	for_parents=1,
	branch=None,
	closed=0,
	both=0,
	name=None,
	month_branch=None,
):
	"""Add an event, or change one (name given). Returns its month."""
	if not EDIT_ROLES & roles():
		frappe.throw(
			_("Only the director and the branch heads can change the calendar."), frappe.PermissionError
		)
	title = " ".join((title or "").split())[:140]
	if not title:
		frappe.throw(_("Give the event a name."))
	start = getdate(starts_on)
	end = getdate(ends_on) if ends_on else start
	if end < start:
		frappe.throw(_("The event can't end before it starts."))
	if (end - start).days >= LONGEST_DAYS:
		frappe.throw(_("An event can be at most {0} days long.").format(LONGEST_DAYS))
	both = cint(both)
	branch = (branch or "").strip() or None
	values = {
		"title": title,
		"starts_on": start,
		"ends_on": end if end != start else None,
		"notes": (notes or "").strip()[:1000] or None,
		"for_parents": 1 if str(for_parents).lower() in ("1", "true", "on") else 0,
		"school": BOTH if both else MONTESSORI,
		"branch": None if both else branch,
		"closed": 0 if both else cint(closed),
	}
	if branch and not both and branch not in branches():
		frappe.throw(_("You can't add events for the {0} branch.").format(branch), frappe.PermissionError)
	if not can_change(values):
		frappe.throw(
			_("Events for both schools are added by the director.")
			if both
			else _("Choose your branch: only the director and central admin add events for every branch."),
			frappe.PermissionError,
		)
	if name:
		if not frappe.db.exists(DOCTYPE, name):
			frappe.throw(_("That event was removed."))
		doc = frappe.get_doc(DOCTYPE, name)
		if not can_change(doc):
			frappe.throw(_("You can't change this event."), frappe.PermissionError)
		doc.update(values)
		doc.save(ignore_permissions=True)
	else:
		frappe.get_doc({"doctype": DOCTYPE, **values}).insert(ignore_permissions=True)
	return get_month(str(start)[:7], month_branch)


@frappe.whitelist(methods=["POST"])
def delete_event(name, month=None, month_branch=None):
	if frappe.db.exists(DOCTYPE, name):
		doc = frappe.get_doc(DOCTYPE, name)
		if not can_change(doc):
			frappe.throw(_("You can't remove this event."), frappe.PermissionError)
		frappe.delete_doc(DOCTYPE, name, ignore_permissions=True)
	return get_month(month, month_branch)
