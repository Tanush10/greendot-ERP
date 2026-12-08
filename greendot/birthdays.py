# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Children's birthdays, with a ready-made WhatsApp wish for their parents.

The overview (/overview) lists the day's birthdays. The office taps "Send wish": WhatsApp opens (the
app on a phone, WhatsApp Web on a computer) with the wish typed out to the parent's number, ready to
send, and the tap is logged as a Birthday Wish so the rest of the office can see it's done. Nothing
goes out by itself; sending automatically needs the WhatsApp Business API.

Class teachers see their class's birthdays on the attendance register, without parents' numbers.

Birthdays on a Sunday or holiday come up again on the next school day, as belated wishes. Twins
(same birthday, same parents) get one message naming both. Birth dates that can't be real (missing,
or a child under 1 or over 21) are left out, and the office is shown who they are, to correct them.
"""

from calendar import isleap
from datetime import date
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import add_days, format_datetime, formatdate, get_fullname, getdate, now_datetime, today

from greendot.attendance import OFFICE_ROLES, as_list, holidays_between, natural_key
from greendot.dashboard import check_view, class_order, pick_day
from greendot.parent_home import current_classes, display_name, parent_contacts

WISH = "Birthday Wish"
SCHOOL_NAME = "Green Dot International School"
AGES = range(1, 22)  # a pupil's age on their birthday; any other birth date is a placeholder
LOOK_BACK_DAYS = 7  # the longest run of holidays a belated wish waits out


@frappe.whitelist(methods=["GET"])
def get_birthdays(day: str | None = None):
	"""The overview's birthday card: the day's wishes, and (for the office) who has no birthday."""
	check_view()
	day = pick_day(day)
	can_send = day == getdate(today())
	office = bool(OFFICE_ROLES & set(frappe.get_roles()))
	return {
		"can_send": can_send,
		"wishes": family_wishes(birthday_children(birthday_dates(day)), day),
		"missing": missing_birth_dates() if office else None,
	}


@frappe.whitelist(methods=["POST"])
def log_wish(students, mobile: str, birthday: str):
	"""Record that a wish was opened in WhatsApp for these children (twins share one) to this number."""
	check_view()
	birthday = getdate(birthday)
	if birthday not in birthday_dates(today()):
		frappe.throw(_("That birthday has passed. Reload the page."))
	students = as_list(students)
	children = {c["student"] for c in birthday_children([birthday], students)}
	if not students or children != set(students):
		frappe.throw(_("No birthday on {0} for these children.").format(formatdate(birthday, "d MMMM")))
	numbers = {c["mobile"] for contacts in parent_contacts(students).values() for c in contacts}
	if mobile not in numbers:
		frappe.throw(_("That isn't a parent's number for this child."))
	for student in students:
		frappe.get_doc({"doctype": WISH, "student": student, "birthday": birthday, "mobile": mobile}).insert(
			ignore_permissions=True
		)
	return {"sent_by": sender_name(frappe.session.user), "sent_at": sent_label(now_datetime())}


# --- whose birthday ---------------------------------------------------------------------------


def birthday_dates(day) -> list[date]:
	"""Whose birthdays come up on `day`: that day's, then those since the last school day, latest first."""
	day = getdate(day)
	holidays = holidays_between(add_days(day, -LOOK_BACK_DAYS), add_days(day, -1))
	dates = [day]
	while len(dates) <= LOOK_BACK_DAYS and getdate(add_days(dates[-1], -1)) in holidays:
		dates.append(getdate(add_days(dates[-1], -1)))
	return dates


def month_days(day) -> list[str]:
	"""The birthdays falling on `day` as "MM-DD"; 29 February's are kept on the 28th in other years."""
	keys = [day.strftime("%m-%d")]
	if (day.month, day.day) == (2, 28) and not isleap(day.year):
		keys.append("02-29")
	return keys


def birthday_children(dates, students=None) -> list[dict]:
	"""Current pupils whose birthday falls on one of `dates` (optionally only these students)."""
	on = {key: d for d in dates for key in month_days(d)}
	if not on or (students is not None and not students):
		return []
	condition = "and name in %(students)s" if students is not None else ""
	rows = frappe.db.sql(
		f"""select name, student_name, date_of_birth from `tabStudent`
		where enabled = 1 and date_format(date_of_birth, '%%m-%%d') in %(days)s {condition}""",
		{"days": tuple(on), "students": tuple(students or ())},
		as_dict=True,
	)
	classes = current_classes([r.name for r in rows])
	children = []
	for r in rows:
		day = on[r.date_of_birth.strftime("%m-%d")]
		age = day.year - r.date_of_birth.year
		klass = classes.get(r.name)
		if klass and age in AGES:
			children.append(
				{
					"student": r.name,
					"name": display_name(r.student_name),
					"class_label": klass["label"],
					"group": klass["group"],
					"age": age,
					"date": day,
				}
			)
	return children


def missing_birth_dates() -> list[dict]:
	"""Current pupils with no birth date, or one that can't be real, for the office to correct."""
	this_year = getdate(today()).year
	rows = frappe.get_all("Student", filters={"enabled": 1}, fields=["name", "student_name", "date_of_birth"])
	unsure = [r for r in rows if not r.date_of_birth or this_year - getdate(r.date_of_birth).year not in AGES]
	classes = current_classes([r.name for r in unsure])
	order = class_order({c["group"] for c in classes.values()})
	result = [
		{
			"student": r.name,
			"name": display_name(r.student_name),
			"class_label": classes[r.name]["label"],
			"group": classes[r.name]["group"],
			"recorded": formatdate(r.date_of_birth, "d MMM yyyy") if r.date_of_birth else None,
		}
		for r in unsure
		if r.name in classes
	]
	result.sort(key=lambda x: (order.get(x["group"], 999), natural_key(x["name"])))
	return result


# --- the wishes -------------------------------------------------------------------------------


def family_wishes(children, day) -> list[dict]:
	"""One wish per family and birthday: twins with the same parents share a message."""
	contacts = parent_contacts([c["student"] for c in children])
	families = {}
	for c in children:
		parents = contacts.get(c["student"], [])
		key = (c["date"], tuple(sorted(p["mobile"] for p in parents)) or c["student"])
		families.setdefault(key, {"date": c["date"], "children": [], "parents": parents})["children"].append(
			c
		)

	sent = sent_wishes([c["student"] for c in children], {c["date"] for c in children})
	order = class_order({c["group"] for c in children})
	wishes = []
	for family in families.values():
		kids = sorted(family["children"], key=lambda c: (order.get(c["group"], 999), natural_key(c["name"])))
		belated = family["date"] < day
		text = wish_text([c["name"] for c in kids], belated)
		parents = []
		for p in family["parents"]:
			logged = [sent[k] for c in kids if (k := (c["student"], family["date"], p["mobile"])) in sent]
			latest = max(logged, key=lambda w: w["at"]) if logged else {}
			parents.append(
				{
					**p,
					"url": f"https://wa.me/91{p['mobile']}?text={quote(text)}",
					"sent_by": latest.get("by"),
					"sent_at": latest.get("label"),
				}
			)
		wish = {
			"date": str(family["date"]),
			"when": formatdate(family["date"], "EEEE, d MMM") if belated else None,
			"belated": belated,
			"children": [{k: c[k] for k in ("student", "name", "class_label", "age")} for c in kids],
			"parents": parents,
			"text": text,
		}
		# today's first, then the belated ones, latest first; in school order within a day
		wishes.append(
			((-family["date"].toordinal(), order.get(kids[0]["group"], 999), kids[0]["name"]), wish)
		)
	return [wish for _key, wish in sorted(wishes, key=lambda w: w[0])]


def wish_text(names, belated=False) -> str:
	names = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
	opening = "Happy belated birthday" if belated else "Happy birthday"
	return (
		f"{opening}, {names}! 🎂 Wishing you a wonderful year ahead, full of learning and fun. "
		f"With love from everyone at {SCHOOL_NAME}."
	)


def sent_wishes(students, dates) -> dict:
	"""{(student, birthday, mobile): {by, at, label}}: the latest logged wish of each."""
	if not students or not dates:
		return {}
	rows = frappe.get_all(
		WISH,
		filters={"student": ["in", students], "birthday": ["in", list(dates)]},
		fields=["student", "birthday", "mobile", "owner", "creation"],
		order_by="creation asc",
	)
	names = {}
	result = {}
	for r in rows:
		if r.owner not in names:
			names[r.owner] = sender_name(r.owner)
		result[(r.student, getdate(r.birthday), r.mobile)] = {
			"by": names[r.owner],
			"at": r.creation,
			"label": sent_label(r.creation),
		}
	return result


def sent_label(when) -> str:
	"""9:14 am today; 7 Dec, 9:14 am before."""
	same_day = getdate(when) == getdate(today())
	return format_datetime(when, "h:mm a" if same_day else "d MMM, h:mm a")


def sender_name(user) -> str:
	return display_name(get_fullname(user)).split(" ")[0] or user


# --- the class teacher's register -------------------------------------------------------------


def class_birthdays(student_group, day) -> list[dict]:
	"""Birthdays in one class that come up on `day` (no parents' numbers: this is for teachers)."""
	students = frappe.get_all(
		"Student Group Student",
		filters={"parent": student_group, "parenttype": "Student Group", "active": 1},
		pluck="student",
	)
	day = getdate(day)
	children = birthday_children(birthday_dates(day), students)
	children.sort(key=lambda c: (-c["date"].toordinal(), natural_key(c["name"])))
	return [
		{
			"student": c["student"],
			"name": c["name"],
			"age": c["age"],
			"when": None if c["date"] == day else formatdate(c["date"], "EEEE"),
		}
		for c in children
	]
