# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The parents' page, /parent: one screen per child, made for a phone.

A parent logs in with their mobile number and lands here (hooks.py). For each of their children
it shows the school's notices, the class's homework, today's attendance, the month as a calendar,
and the fees: what is due, what was paid and when, and each bill's breakdown. Brothers and
sisters are a tap apart.

Everything is read for the logged-in parent's own children only: the student asked for in the
link is checked against the parent's children, and anything else falls back to their first child.
"""

import calendar
import re
from datetime import date, timedelta
from urllib.parse import urlencode

import frappe
from education.education.api import get_fees_print_format, get_guardians_for_user
from frappe.utils import flt, formatdate, getdate, now_datetime, today

from greendot.attendance import TEACHER_ROLE, current_year, holidays_between, short_label, student_company
from greendot.fee_import import ENTAB_MARK
from greendot.homework import homework_for_class
from greendot.logins import parse_mobile
from greendot.notices import notices_for_class
from greendot.parent_portal import INVOICE
from greendot.student_import import ADMISSION_FIELD

PLACEHOLDER_GUARDIAN = "Parent of "  # the import's stand-in name until the parent details arrive


def parent_home(user, student=None, month=None) -> dict:
	guardians = get_guardians_for_user(user)
	children = current_children(guardians)
	page = {
		"greeting": greeting(),
		"parent_name": parent_name(guardians),
		"teacher": TEACHER_ROLE in frappe.get_roles(user),
		"children": children,
		"child": None,
	}
	if not children:
		return page

	child = next((c for c in children if c["name"] == student), children[0])
	page["child"] = child
	if child["montessori"]:
		from greendot.montessori_circulars import circulars_for_child  # it imports this module

		page["notices"] = []
		page["circulars"] = circulars_for_child(child["name"], child["student_group"])
	else:
		page["notices"] = notices_for_class(child["student_group"])
	page["homework"] = homework_for_class(child["student_group"]) if child["student_group"] else []
	page["today"] = today_status(child["name"])
	page["attendance"] = month_attendance(child["name"], month)
	page["fees"] = child_fees(child["name"])
	if not child["montessori"]:
		from greendot.report_cards import for_parent

		page["results"] = for_parent(child["name"])
	return page


# --- who ---------------------------------------------------------------------------------------


def current_children(guardians) -> list[dict]:
	"""The parent's children who are at school now (not those who have left), eldest first."""
	if not guardians:
		return []
	names = frappe.get_all(
		"Student Guardian",
		filters={"parenttype": "Student", "guardian": ["in", guardians]},
		pluck="parent",
		distinct=True,
	)
	if not names:
		return []
	students = frappe.get_all(
		"Student",
		filters={"name": ["in", names], "enabled": 1},
		fields=["name", "student_name", "image", "date_of_birth", ADMISSION_FIELD],
		order_by="date_of_birth asc, student_name asc",
	)
	classes = current_classes([s.name for s in students])
	children = []
	for s in students:
		name = display_name(s.student_name)
		group = classes.get(s.name) or {}
		children.append(
			{
				"name": s.name,
				"full_name": name,
				"first_name": name.split()[0] if name else name,
				"initials": "".join(part[0] for part in name.split()[:2]).upper(),
				"photo": s.image if (s.image or "").startswith("/files/") else None,
				"admission_number": s.get(ADMISSION_FIELD),
				"student_group": group.get("group"),
				"class_label": group.get("label"),
				"roll": group.get("roll"),
				"montessori": bool(group.get("branch")),
			}
		)
	return children


def current_classes(students) -> dict:
	"""Each student's class this year ("Grade 5-A") and roll number."""
	year = current_year()
	if not students or not year:
		return {}
	groups = frappe.get_all(
		"Student Group",
		filters={"group_based_on": "Batch", "academic_year": year, "disabled": 0},
		pluck="name",
	)
	rows = frappe.get_all(
		"Student Group Student",
		filters={
			"parenttype": "Student Group",
			"parent": ["in", groups or [""]],
			"student": ["in", students],
			"active": 1,
		},
		fields=["student", "parent", "group_roll_number"],
	)
	branch = dict(
		frappe.get_all(
			"Student Group",
			filters={"name": ["in", list({r.parent for r in rows}) or [""]]},
			fields=["name", "gd_branch"],
			as_list=True,
		)
	)
	return {
		r.student: {
			"group": r.parent,
			"label": short_label(r.parent),
			"roll": r.group_roll_number or None,
			"branch": branch.get(r.parent),  # set for a Green Dot Montessori class
		}
		for r in rows
	}


def parent_name(guardians) -> str | None:
	if not guardians:
		return None
	name = frappe.db.get_value("Guardian", guardians[0], "guardian_name") or ""
	return None if name.startswith(PLACEHOLDER_GUARDIAN) else display_name(name)


def parent_contacts(students) -> dict:
	"""{student: [{mobile, name}, ...]}: their parents' mobiles, in the order the parents were added.

	name is None for the stand-in "Parent of …" made at import, until the real names come in.
	"""
	links = frappe.get_all(
		"Student Guardian",
		filters={"parenttype": "Student", "parent": ["in", list(students) or [""]]},
		fields=["parent", "guardian"],
		order_by="idx asc",
	)
	guardians = {
		g.name: g
		for g in frappe.get_all(
			"Guardian",
			filters={"name": ["in", [link.guardian for link in links] or [""]]},
			fields=["name", "guardian_name", "mobile_number"],
		)
	}
	result = {}
	for link in links:
		guardian = guardians.get(link.guardian)
		mobile = guardian and parse_mobile(guardian.mobile_number)
		known = result.setdefault(link.parent, [])
		if mobile and all(c["mobile"] != mobile for c in known):
			name = guardian.guardian_name or ""
			known.append(
				{
					"mobile": mobile,
					"name": None if name.startswith(PLACEHOLDER_GUARDIAN) else display_name(name),
				}
			)
	return result


def display_name(name) -> str:
	"""Entab keeps names in capitals; "AARAV KUMAR" reads better as "Aarav Kumar"."""
	name = " ".join((name or "").split())
	return name.title() if name.isupper() else name


def greeting() -> str:
	hour = now_datetime().hour
	return "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"


# --- attendance --------------------------------------------------------------------------------


def today_status(student) -> dict:
	day = getdate(today())
	status = frappe.db.get_value(
		"Student Attendance", {"student": student, "date": day, "docstatus": 1}, "status"
	)
	label = formatdate(day, "EEEE, d MMMM")
	if status:
		return {"label": label, "status": status, "kind": status.lower()}
	holiday = holidays_between(day, day, student_company(student)).get(day)
	if holiday:
		return {"label": label, "status": holiday["description"], "kind": "off"}
	return {"label": label, "status": "Not marked yet", "kind": "unmarked"}


def month_attendance(student, month=None) -> dict:
	this_month = getdate(today()).replace(day=1)
	first = parse_month(month) or this_month
	earliest = school_year_start() or this_month.replace(year=this_month.year - 1)
	first = min(max(first, earliest), this_month)
	last = first.replace(day=calendar.monthrange(first.year, first.month)[1])

	marked = dict(
		frappe.get_all(
			"Student Attendance",
			filters={"student": student, "date": ["between", [first, last]], "docstatus": 1},
			fields=["date", "status"],
			as_list=True,
		)
	)
	marked = {getdate(d): status for d, status in marked.items()}
	holidays = holidays_between(first, last, student_company(student))
	now = getdate(today())

	weeks = []
	for week in calendar.Calendar(firstweekday=calendar.MONDAY).monthdatescalendar(first.year, first.month):
		cells = []
		for day in week:
			if day.month != first.month:
				cells.append(None)
				continue
			if day in marked:
				kind, title = marked[day].lower(), marked[day]
			elif day in holidays:
				kind, title = "off", holidays[day]["description"]
			elif day > now:
				kind, title = "future", ""
			else:
				kind, title = "unmarked", "Not marked"
			cells.append({"day": day.day, "kind": kind, "title": title, "today": day == now})
		weeks.append(cells)

	counts = {status: list(marked.values()).count(status) for status in ("Present", "Absent", "Leave")}
	days = sum(counts.values())
	previous = (first - timedelta(days=1)).replace(day=1)
	return {
		"label": formatdate(first, "MMMM yyyy"),
		"month_name": formatdate(first, "MMMM"),
		"weeks": weeks,
		"counts": counts,
		"days": days,
		"percent": round(100 * counts["Present"] / days) if days else None,
		"holidays": [
			{"date": formatdate(d, "d MMM"), "description": h["description"]}
			for d, h in sorted(holidays.items())
			if not h["weekly_off"]
		],
		"previous": previous.strftime("%Y-%m") if previous >= earliest else None,
		"next": (last + timedelta(days=1)).strftime("%Y-%m") if first < this_month else None,
		"is_this_month": first == this_month,
	}


def parse_month(month) -> date | None:
	if not month or not re.fullmatch(r"\d{4}-\d{2}", month):
		return None
	year, number = map(int, month.split("-"))
	return date(year, number, 1) if 1 <= number <= 12 else None


def school_year_start() -> date | None:
	year = current_year()
	start = year and frappe.db.get_value("Academic Year", year, "year_start_date")
	return getdate(start).replace(day=1) if start else None


# --- fees --------------------------------------------------------------------------------------


def child_fees(student) -> dict:
	invoices = frappe.get_all(
		INVOICE,
		filters={"student": student, "docstatus": 1, "is_return": 0, "status": ["!=", "Credit Note Issued"]},
		fields=[
			"name",
			"posting_date",
			"due_date",
			"grand_total",
			"outstanding_amount",
			"fee_schedule",
			"discount_amount",
		],
		order_by="due_date desc, posting_date desc",
	)
	names = [i.name for i in invoices] or [""]
	items = bill_lines(invoices)
	payments = invoice_payments(names)
	terms = dict(
		frappe.get_all(
			"Fee Schedule",
			filters={"name": ["in", [i.fee_schedule for i in invoices if i.fee_schedule] or [""]]},
			fields=["name", "academic_term"],
			as_list=True,
		)
	)

	now = getdate(today())
	print_format = get_fees_print_format() or "Standard"
	bills, total_due, overdue_dates, upcoming_dates = [], 0, [], []
	for inv in invoices:
		due, total = flt(inv.outstanding_amount), flt(inv.grand_total)
		due_date = getdate(inv.due_date) if inv.due_date else None
		state = "paid" if due <= 0 else "overdue" if due_date and due_date < now else "due"
		if state != "paid":
			total_due += due
			if due_date:
				(overdue_dates if state == "overdue" else upcoming_dates).append(due_date)
		bills.append(
			{
				"title": bill_title(terms.get(inv.fee_schedule)),
				"state": state,
				"state_label": {"paid": "Paid", "overdue": "Overdue", "due": "Due"}[state],
				"total": inr(total),
				"due": inr(due),
				"part_paid": 0 < due < total,
				"due_date": formatdate(due_date, "d MMM yyyy") if due_date else None,
				"lines": items.get(inv.name, []),
				"payments": payments.get(inv.name, []),
				"invoice_url": "/printview?"
				+ urlencode({"doctype": INVOICE, "name": inv.name, "format": print_format}),
			}
		)

	return {
		"bills": bills,
		"total_due": inr(total_due) if total_due > 0 else None,
		"overdue_since": formatdate(min(overdue_dates), "d MMM yyyy") if overdue_dates else None,
		"next_due": formatdate(min(upcoming_dates), "d MMM yyyy") if upcoming_dates else None,
	}


def bill_lines(invoices) -> dict:
	"""{invoice: [{name, amount}]}: each fee head, then any concession taken off the total."""
	lines = {}
	for row in frappe.get_all(
		f"{INVOICE} Item",
		filters={"parenttype": INVOICE, "parent": ["in", [i.name for i in invoices] or [""]]},
		fields=["parent", "item_name", "amount"],
		order_by="idx asc",
	):
		lines.setdefault(row.parent, []).append({"name": row.item_name, "amount": inr(row.amount)})
	for inv in invoices:
		if flt(inv.get("discount_amount")) > 0:
			lines.setdefault(inv.name, []).append(
				{"name": "Concession", "amount": "\u2212 " + inr(inv.discount_amount)}
			)
	return lines


def invoice_payments(invoices) -> dict:
	"""{invoice: [payment]}: receipts from the fee counter, and what was paid in Entab before the move
	(fee_import.py; no receipt here), what the Montessori workbook says was paid
	(montessori_fee_import.py), or adjusted by the accounts office, oldest first."""
	rows = frappe.db.sql(
		"""
		select ref.reference_name, pe.name, pe.posting_date, pe.mode_of_payment, ref.allocated_amount,
			pe.creation, 0 as journal, null as paid_on
		from `tabPayment Entry Reference` ref
		join `tabPayment Entry` pe on pe.name = ref.parent
		where pe.docstatus = 1 and ref.reference_doctype = %(doctype)s and ref.reference_name in %(invoices)s
		union all
		select jea.reference_name, je.name, je.posting_date, je.user_remark,
			jea.credit_in_account_currency - jea.debit_in_account_currency, je.creation, 1, je.cheque_date
		from `tabJournal Entry Account` jea
		join `tabJournal Entry` je on je.name = jea.parent
		where je.docstatus = 1 and jea.reference_type = %(doctype)s and jea.reference_name in %(invoices)s
		order by posting_date asc, creation asc
		""",
		{"doctype": INVOICE, "invoices": tuple(invoices)},
		as_dict=True,
	)
	from greendot.montessori_fee_import import MARK as MONTESSORI_MARK  # it imports this module

	payments = {}
	for r in rows:
		if r.journal and (r.mode_of_payment or "").startswith(MONTESSORI_MARK):
			paid_on = r.paid_on or r.posting_date
			mode = re.search(r" by ([^,:]+)", r.mode_of_payment or "")
			receipt = re.search(r", receipt ([^:]+):", r.mode_of_payment or "")
			payment = {
				"date": formatdate(paid_on, "d MMM yyyy"),
				"amount": inr(r.allocated_amount),
				"label": "Paid " + formatdate(paid_on, "d MMM yyyy") if r.paid_on else "Paid",
				"mode": ", ".join(
					x
					for x in (
						mode[1] if mode else None,
						f"receipt {receipt[1]}" if receipt else None,
					)
					if x
				),
				"receipt_url": None,
			}
		elif r.journal:
			entab = (r.mode_of_payment or "").startswith(ENTAB_MARK)
			payment = {
				"date": formatdate(r.posting_date, "d MMM yyyy"),
				"amount": inr(r.allocated_amount),
				"label": "Paid in Entab" if entab else "Adjusted by the office",
				"mode": f"Before {formatdate(r.posting_date, 'd MMM yyyy')}"
				if entab
				else formatdate(r.posting_date, "d MMM yyyy"),
				"receipt_url": None,
			}
		else:
			payment = {
				"date": formatdate(r.posting_date, "d MMM yyyy"),
				"amount": inr(r.allocated_amount),
				"label": "Paid " + formatdate(r.posting_date, "d MMM yyyy"),
				"mode": r.mode_of_payment,
				"receipt_url": "/fee-receipt?name=" + r.name,
			}
		payments.setdefault(r.reference_name, []).append(payment)
	return payments


def bill_title(academic_term) -> str:
	"""Fee Schedule terms read like "2026-27 (Term 1)"; parents see "Term 1 fees"."""
	if not academic_term:
		return "School fees"
	inner = re.search(r"\(([^)]+)\)", academic_term)
	return f"{(inner.group(1) if inner else academic_term).strip()} fees"


def inr(amount) -> str:
	"""Rupees the Indian way: 147000 -> "₹1,47,000"; paise only when there are some."""
	amount = flt(amount, 2)
	paise_total = round(abs(amount) * 100)
	rupees, paise = divmod(paise_total, 100)
	digits = str(rupees)
	if len(digits) > 3:
		head, tail = digits[:-3], digits[-3:]
		digits = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head) + "," + tail
	return ("-" if amount < 0 else "") + "₹" + digits + (f".{paise:02d}" if paise else "")
