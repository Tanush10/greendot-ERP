# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The school's own calendars for a year, brought in once from greendot/calendars/<year>.json.

Each file holds what the school's printed calendars say (for 2026-27: the International School's
Grade 1-3 and Grade 4-10 calendars, and Green Dot Montessori's): the holidays (red days, with the
days of a break named after it) and the events. Saturdays and Sundays are the weekly offs.

Every migrate (install.after_migrate) brings in what hasn't been brought in yet, once:
- the International School's holidays become its holiday list "Green Dot <year>" (the company's
  default while the year lasts), replacing what that list held; Green Dot Montessori's become
  "Green Dot Montessori <year>" on its own company (montessori_company.py);
- the events become School Events: International
  ones for every class or for Grades 1-3, Grades 4-10 or the Montessori classes; Montessori ones for
  every branch or one per branch named. Montessori events wait until its branches exist (the
  Montessori import calls this again at its end).
Each part is brought in once (a flag per year and part), so events the office removes or changes
afterwards stay as the office left them. Events already on the calendar on the same day with the
same name aren't added twice.
"""

import difflib
import json
import os
import re

import frappe
from frappe.utils import add_days, getdate, today

from greendot.attendance import montessori_company

FOLDER = os.path.join(os.path.dirname(__file__), "calendars")
EVENT = "School Event"
INTERNATIONAL = "International School"
MONTESSORI = "Green Dot Montessori"
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def load_all():
	"""Bring in every year's calendars that are waiting. Safe to repeat."""
	if not os.path.isdir(FOLDER):
		return
	for name in sorted(os.listdir(FOLDER)):
		if name.endswith(".json"):
			with open(os.path.join(FOLDER, name), encoding="utf-8") as f:
				load(json.load(f))


def load(data):
	from greendot.montessori_company import school_company

	year = data["year"]
	for school, company, list_name in (
		("international", school_company(), f"Green Dot {year}"),
		("montessori", montessori_company(), f"Green Dot Montessori {year}"),
	):
		part = data.get(school)
		if not part or not company:
			continue  # the setup wizard (or Montessori's company) comes first; the next migrate will
		if not done(year, school, "holidays"):
			holiday_list(company, list_name, part, data.get("weekly_off") or ["Saturday", "Sunday"])
			mark(year, school, "holidays")
		if not done(year, school, "events"):
			if school == "montessori" and not montessori_branches():
				continue
			add_events(year, school, part["events"])
			mark(year, school, "events")
		frappe.db.commit()


def key(year, school, part) -> str:
	return f"greendot_calendar_{year}_{school}_{part}"


def done(year, school, part) -> bool:
	return bool(frappe.db.get_global(key(year, school, part)))


def mark(year, school, part):
	frappe.db.set_global(key(year, school, part), "1")


# --- holidays ------------------------------------------------------------------------------------


def holiday_list(company, name, part, weekly_off) -> str:
	"""The list `name` holding exactly the calendar's holidays and the weekly offs, from its first to
	its last day; the company's default holiday list while the year lasts."""
	start, end = getdate(part["from"]), getdate(part["to"])
	named = {getdate(h["date"]): h["name"] for h in part["holidays"]}
	offs = {WEEKDAYS.index(d) for d in weekly_off if d in WEEKDAYS}
	rows, day = [], start
	while day <= end:
		if day in named:
			rows.append({"holiday_date": day, "description": named[day], "weekly_off": 0})
		elif day.weekday() in offs:
			rows.append({"holiday_date": day, "description": WEEKDAYS[day.weekday()], "weekly_off": 1})
		day = add_days(day, 1)
	doc = (
		frappe.get_doc("Holiday List", name)
		if frappe.db.exists("Holiday List", name)
		else frappe.new_doc("Holiday List")
	)
	if doc.is_new():
		doc.holiday_list_name = name
	doc.from_date, doc.to_date = start, end
	doc.set("holidays", rows)
	doc.flags.ignore_permissions = True
	doc.save()
	if start <= getdate(today()) <= end or not frappe.db.get_value(
		"Company", company, "default_holiday_list"
	):
		frappe.db.set_value("Company", company, "default_holiday_list", doc.name)
		frappe.clear_cache(doctype="Company")
	return doc.name


# --- events --------------------------------------------------------------------------------------


def montessori_branches() -> list[str]:
	return frappe.get_all("Branch", filters={"gd_montessori": 1}, pluck="name")


def branch_key(text) -> str:
	text = (text or "").lower().replace("branch", "").replace("township", "")
	return re.sub(r"[^a-z]", "", text)


def match_branch(name, branches) -> str | None:
	"""The branch the calendar means: "Bellandur" is the branch Bellendur, "RK" is RK Township."""
	keys = {branch_key(b): b for b in branches}
	wanted = branch_key(name)
	if not wanted:
		return None
	if wanted in keys:
		return keys[wanted]
	close = difflib.get_close_matches(wanted, list(keys), n=1, cutoff=0.75)
	if close:
		return keys[close[0]]
	starts = [b for k, b in keys.items() if k.startswith(wanted) or wanted.startswith(k)]
	return starts[0] if len(starts) == 1 else None


def add_events(year, school, events) -> int:
	branches = montessori_branches() if school == "montessori" else []
	made = 0
	for e in events:
		base = {
			"title": e["title"][:140],
			"starts_on": getdate(e["date"]),
			"for_parents": e.get("for_parents", 1),
		}
		if school == "international":
			rows = [base | {"school": INTERNATIONAL, "grades": e.get("grades") or None}]
		else:
			found = [match_branch(b, branches) for b in e.get("branches") or []]
			missing = [b for b, f in zip(e.get("branches") or [], found, strict=False) if not f]
			rows = [base | {"school": MONTESSORI, "branch": f} for f in found if f]
			if missing or not e.get("branches"):
				title = base["title"] + (f" ({', '.join(missing)})" if missing else "")
				rows.append(base | {"school": MONTESSORI, "branch": None, "title": title[:140]})
		for row in rows:
			same = {
				"title": row["title"],
				"starts_on": row["starts_on"],
				"school": row["school"],
				"branch": row.get("branch") or ["is", "not set"],
			}
			if frappe.db.exists(EVENT, same):
				continue
			doc = frappe.get_doc({"doctype": EVENT, **row})
			doc.flags.ignore_permissions = True
			doc.insert()
			made += 1
	return made
