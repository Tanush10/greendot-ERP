# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The school calendar on /overview: events the office adds (sports day, exams, PTA meetings), shown a
month at a time with the holidays from the school's holiday list. Everyone who can see the overview
sees it; the school office adds, changes and removes events. Events marked for parents, and holidays,
are listed under "Coming up at school" on the parents' page (upcoming_for_parents)."""

import frappe
from frappe import _
from frappe.utils import add_days, add_months, formatdate, get_first_day, get_last_day, getdate, today

from greendot.attendance import OFFICE_ROLES, holidays_between
from greendot.dashboard import check_view

DOCTYPE = "School Event"
INTERNATIONAL = ("International School", "Both schools")  # this calendar's events; Montessori has its own
LONGEST_DAYS = 60  # an event longer than this is a mistake (a term isn't an event)
PARENTS_DAYS_AHEAD = 45  # how far ahead the parents' page looks
PARENTS_MOST = 8


def can_edit() -> bool:
	return bool(OFFICE_ROLES & set(frappe.get_roles()))


def check_edit():
	if not can_edit():
		frappe.throw(_("Only the school office can change the calendar."), frappe.PermissionError)


@frappe.whitelist(methods=["GET"])
def get_month(month: str | None = None):
	"""The month's events and holidays; month is "2026-12", this month if left out."""
	check_view()
	try:
		first = get_first_day(getdate((month or today()[:7]) + "-01"))
	except Exception:
		frappe.throw(_("Not a month: {0}").format(month))
	last = get_last_day(first)
	events = frappe.get_all(
		DOCTYPE,
		filters={"starts_on": ["<=", last], "school": ["in", INTERNATIONAL]},
		or_filters={"ends_on": [">=", first], "starts_on": [">=", first]},
		fields=["name", "title", "starts_on", "ends_on", "notes", "for_parents"],
		order_by="starts_on asc, creation asc",
	)
	return {
		"month": str(first)[:7],
		"today": today(),
		"can_edit": can_edit(),
		"events": [
			{
				"name": e.name,
				"title": e.title,
				"starts_on": str(e.starts_on),
				"ends_on": str(e.ends_on or e.starts_on),
				"notes": e.notes or "",
				"for_parents": e.for_parents,
			}
			for e in events
		],
		"holidays": [
			{"date": str(day), "title": h["description"]}
			for day, h in sorted(holidays_between(first, last).items())
			if not h["weekly_off"]
		],
		"previous": str(add_months(first, -1))[:7],
		"next": str(add_months(first, 1))[:7],
	}


@frappe.whitelist(methods=["POST"])
def save_event(
	title: str,
	starts_on: str,
	ends_on: str | None = None,
	notes: str | None = None,
	for_parents=1,
	name=None,
):
	"""Add an event, or change one (name given). Returns its month, to show it."""
	check_edit()
	title = " ".join((title or "").split())[:140]
	if not title:
		frappe.throw(_("Give the event a name."))
	start = getdate(starts_on)
	end = getdate(ends_on) if ends_on else start
	if end < start:
		frappe.throw(_("The event can't end before it starts."))
	if (end - start).days >= LONGEST_DAYS:
		frappe.throw(_("An event can be at most {0} days long.").format(LONGEST_DAYS))
	values = {
		"title": title,
		"starts_on": start,
		"ends_on": end if end != start else None,
		"notes": (notes or "").strip()[:1000] or None,
		"for_parents": 1 if str(for_parents).lower() in ("1", "true", "on") else 0,
	}
	if name:
		if not frappe.db.exists(DOCTYPE, name):
			frappe.throw(_("That event was removed."))
		doc = frappe.get_doc(DOCTYPE, name)
		doc.update(values)
		doc.save(ignore_permissions=True)
	else:
		doc = frappe.get_doc({"doctype": DOCTYPE, **values}).insert(ignore_permissions=True)
	return get_month(str(start)[:7])


@frappe.whitelist(methods=["POST"])
def delete_event(name: str, month: str | None = None):
	check_edit()
	if frappe.db.exists(DOCTYPE, name):
		frappe.delete_doc(DOCTYPE, name, ignore_permissions=True)
	return get_month(month)


def upcoming_for_parents() -> list[dict]:
	"""For the parents' page: events marked for parents and holidays, from today to a few weeks ahead."""
	day = getdate(today())
	until = add_days(day, PARENTS_DAYS_AHEAD)
	items = [
		{
			"start": getdate(e.starts_on),
			"end": getdate(e.ends_on or e.starts_on),
			"title": e.title,
			"notes": e.notes,
		}
		for e in frappe.get_all(
			DOCTYPE,
			filters={"for_parents": 1, "starts_on": ["<=", until], "school": ["in", INTERNATIONAL]},
			or_filters={"ends_on": [">=", day], "starts_on": [">=", day]},
			fields=["title", "starts_on", "ends_on", "notes"],
			order_by="starts_on asc, creation asc",
		)
	]
	items += [
		{"start": d, "end": d, "title": h["description"], "holiday": True}
		for d, h in holidays_between(day, until).items()
		if not h["weekly_off"]
	]
	items.sort(key=lambda x: x["start"])
	return [
		{
			"day": x["start"].day,
			"weekday": formatdate(x["start"], "EEE"),
			"title": x["title"],
			"when": when(x["start"], x["end"], day),
			"notes": x.get("notes") or "",
			"holiday": x.get("holiday", False),
		}
		for x in items[:PARENTS_MOST]
	]


def when(start, end, day) -> str:
	"""Today, Tomorrow, "Friday 18 Dec", or "18 Dec to 19 Dec" for more than a day."""
	if end > start:
		return f"{formatdate(start, 'd MMM')} to {formatdate(end, 'd MMM')}" + (
			" (on now)" if start <= day else ""
		)
	if start == day:
		return _("Today")
	if start == add_days(day, 1):
		return _("Tomorrow")
	return formatdate(start, "EEEE d MMM")
