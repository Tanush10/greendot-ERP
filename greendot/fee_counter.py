# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The fee counter, /fee-counter: the accounts office takes a payment and prints a receipt.

Find a student by name, admission number or a parent's mobile; see what is due; record what was
paid, by cash, cheque (number and date), UPI or online; print the receipt (/fee-receipt). A part
payment goes to the oldest bill first. Each payment is an ordinary ERPNext Payment Entry against
the student's fee bills (Sales Invoices), so the accounts stay right and Desk shows it all; the
Payment Entry's number is the receipt number. A bounced cheque is cancelled in Desk.

The page also lists the day's collection, with totals by mode, for the evening cash count.
Parents can open the receipts for their own children's payments from /parent.

Green Dot Montessori uses the same counter at /fee-counter?school=montessori: each school's counter
finds only its own children and counts only its own receipts in the day's collection. The Montessori
Accountant, Director and Central Admin can take Montessori fees as well as the accounts office.
"""

import json
import re

import frappe
from frappe import _
from frappe.utils import (
	add_days,
	cstr,
	flt,
	format_time,
	formatdate,
	get_datetime,
	get_fullname,
	getdate,
	money_in_words,
	today,
)

from greendot.logins import guardians_with_mobile, parse_mobile
from greendot.montessori import REG_FIELD
from greendot.parent_home import bill_lines, bill_title, current_classes, display_name, inr
from greendot.parent_portal import INVOICE, children_of
from greendot.student_import import ADMISSION_FIELD

PAYMENT = "Payment Entry"
COUNTER_ROLES = {"Accounts User", "Accounts Manager", "System Manager"}
MONTESSORI = "montessori"  # the ?school= of Green Dot Montessori's counter
CHEQUE_BANK_FIELD = "cheque_bank"  # custom field on Payment Entry, made in install.py
BANK_LEDGER = "School Bank Account"  # made only if the school has no bank ledger yet; rename it freely

# The ways a family pays, as the counter offers them. "ref" is what the office writes down.
MODES = {
	"Cash": {"label": "Cash"},
	"Cheque": {"label": "Cheque", "ref": "Cheque number"},
	"UPI": {"label": "UPI", "ref": "UPI reference (UTR)"},
	"Online": {"label": "Online", "ref": "Transaction ID", "hint": "Net banking, NEFT or card"},
}
BACKDATE_DAYS = 60  # how far back a payment may be dated (one missed at the counter last month)
CHEQUE_DAYS = 90  # cheques are valid for three months, either side of today


def counter_roles(school) -> set:
	if school == MONTESSORI:
		from greendot.montessori import ACCOUNTANT, CENTRAL_ADMIN, DIRECTOR

		return COUNTER_ROLES | {ACCOUNTANT, CENTRAL_ADMIN, DIRECTOR}
	return COUNTER_ROLES


def which_school(school) -> str:
	return MONTESSORI if school == MONTESSORI else ""


def can_take(school, user=None) -> bool:
	return bool(counter_roles(school) & set(frappe.get_roles(user)))


def check_counter(school=""):
	if not can_take(school):
		frappe.throw(_("Only the accounts office can take fees."), frappe.PermissionError)


def school_of(student) -> str:
	"""MONTESSORI for a Green Dot Montessori child (they have a branch), else "" (the International School)."""
	return MONTESSORI if frappe.db.get_value("Student", student, "gd_branch") else ""


def check_school(student, school):
	if not frappe.db.exists("Student", student):
		frappe.throw(_("No such student."))
	if school_of(student) != school:
		frappe.throw(
			_("That child is at Green Dot Montessori: use its fee counter.")
			if not school
			else _("That child is at the International School: use its fee counter.")
		)


@frappe.whitelist(methods=["GET"])
def get_page(school: str | None = None):
	school = which_school(school)
	check_counter(school)
	return {
		"name": get_fullname(frappe.session.user),
		"school": school,
		"today": today(),
		"earliest": add_days(today(), -BACKDATE_DAYS),
		"modes": [{"mode": m, **info} for m, info in MODES.items()],
		"collection": collection(today(), school),
	}


# --- finding a student ------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def search(query: str, school: str | None = None):
	"""Students matching a name ("aarav red"), an admission number or a parent's mobile."""
	school = which_school(school)
	check_counter(school)
	return student_rows(find_students(query, school))[:20]


def find_students(query, school="") -> list[str]:
	"""Students matching a name ("aarav red"), an admission number, a student ID or a parent's mobile."""
	query = " ".join(cstr(query).split())[:60]
	if len(query) < 2:
		return []
	found = set()
	mobile = parse_mobile(query)
	if mobile:
		guardians = guardians_with_mobile(mobile)
		found.update(
			frappe.get_all(
				"Student Guardian",
				filters={"parenttype": "Student", "guardian": ["in", guardians or [""]]},
				pluck="parent",
			)
		)
	if frappe.db.exists("Student", query):
		found.add(query)
	number = REG_FIELD if school == MONTESSORI else ADMISSION_FIELD
	found.update(frappe.get_all("Student", filters={number: ["like", f"%{query}%"]}, pluck="name", limit=20))
	words = [w for w in re.split(r"[\s.]+", query) if w]
	found.update(
		frappe.get_all(
			"Student", filters=[["student_name", "like", f"%{w}%"] for w in words], pluck="name", limit=30
		)
	)
	# each school's counter finds its own children: Green Dot Montessori's have a branch
	montessori = set(
		frappe.get_all(
			"Student", filters={"name": ["in", list(found) or [""]], "gd_branch": ["is", "set"]}, pluck="name"
		)
	)
	return [s for s in found if (s in montessori) == (school == MONTESSORI)]


def student_rows(students) -> list[dict]:
	if not students:
		return []
	rows = frappe.get_all(
		"Student",
		filters={"name": ["in", students]},
		fields=["name", "student_name", "enabled", ADMISSION_FIELD, REG_FIELD],
	)
	classes = current_classes([r.name for r in rows])
	dues = dues_by_student([r.name for r in rows])
	result = [
		{
			"name": r.name,
			"full_name": display_name(r.student_name),
			"admission_number": r.get(ADMISSION_FIELD) or r.get(REG_FIELD),
			"class_label": classes.get(r.name, {}).get("label") or ("Left school" if not r.enabled else ""),
			"enabled": r.enabled,
			"due": dues.get(r.name, 0),
			"due_label": inr(dues[r.name]) if dues.get(r.name) else None,
		}
		for r in rows
	]
	result.sort(key=lambda r: (not r["enabled"], r["full_name"].lower()))
	return result


def dues_by_student(students) -> dict:
	return dict(
		frappe.db.sql(
			f"""select student, sum(outstanding_amount) from `tab{INVOICE}`
			where docstatus = 1 and outstanding_amount > 0 and student in %(students)s group by student""",
			{"students": tuple(students) or ("",)},
		)
	)


@frappe.whitelist(methods=["GET"])
def get_student(student: str, school: str | None = None):
	"""One student at the counter: who they are, their parents, what is due and past receipts."""
	school = which_school(school)
	check_counter(school)
	check_school(student, school)
	doc = frappe.get_doc("Student", student)
	klass = current_classes([student]).get(student, {})
	guardians = [g.guardian for g in doc.get("guardians", [])]
	parents = []
	for g in frappe.get_all(
		"Guardian",
		filters={"name": ["in", guardians or [""]]},
		fields=["name", "guardian_name", "mobile_number"],
	):
		relation = next((r.relation for r in doc.guardians if r.guardian == g.name), None)
		parents.append(
			{
				"name": display_name(g.guardian_name),
				"relation": relation,
				"mobile": parse_mobile(g.mobile_number),
			}
		)
	siblings = frappe.get_all(
		"Student Guardian",
		filters={"parenttype": "Student", "guardian": ["in", guardians or [""]], "parent": ["!=", student]},
		pluck="parent",
		distinct=True,
	)
	siblings = [s for s in siblings if school_of(s) == school]  # a brother at the other school pays there
	bills = unpaid_bills(student)
	return {
		"name": student,
		"full_name": display_name(doc.student_name),
		"admission_number": doc.get(ADMISSION_FIELD) or doc.get(REG_FIELD),
		"class_label": klass.get("label") or ("Left school" if not doc.enabled else "No class this year"),
		"roll": klass.get("roll"),
		"enabled": doc.enabled,
		"parents": parents,
		"siblings": [s for s in student_rows(siblings) if s["enabled"] or s["due"]],
		"bills": bills,
		"total_due": sum(b["outstanding"] for b in bills),
		"receipts": student_receipts(student),
	}


def unpaid_bills(student) -> list[dict]:
	"""What is still owed, oldest first: the order a part payment is used in."""
	invoices = frappe.get_all(
		INVOICE,
		filters={"student": student, "docstatus": 1, "outstanding_amount": [">", 0]},
		fields=["name", "due_date", "posting_date", "grand_total", "outstanding_amount", "fee_schedule"],
		order_by="due_date asc, posting_date asc, name asc",
	)
	terms = fee_terms(invoices)
	now = getdate(today())
	return [
		{
			"invoice": inv.name,
			"title": bill_title(terms.get(inv.fee_schedule)),
			"due_date": formatdate(inv.due_date, "d MMM yyyy") if inv.due_date else None,
			"overdue": bool(inv.due_date and getdate(inv.due_date) < now),
			"total": inr(inv.grand_total),
			"outstanding": flt(inv.outstanding_amount),
			"outstanding_label": inr(inv.outstanding_amount),
			"part_paid": flt(inv.outstanding_amount) < flt(inv.grand_total),
		}
		for inv in invoices
	]


def fee_terms(invoices) -> dict:
	schedules = [i.fee_schedule for i in invoices if i.get("fee_schedule")]
	return dict(
		frappe.get_all(
			"Fee Schedule",
			filters={"name": ["in", schedules or [""]]},
			fields=["name", "academic_term"],
			as_list=True,
		)
	)


def student_receipts(student) -> list[dict]:
	rows = frappe.db.sql(
		f"""
		select pe.name, pe.posting_date, pe.mode_of_payment, pe.paid_amount, pe.docstatus
		from `tab{PAYMENT}` pe
		where pe.docstatus in (1, 2) and pe.payment_type = 'Receive' and exists (
			select 1 from `tab{PAYMENT} Reference` ref join `tab{INVOICE}` si on si.name = ref.reference_name
			where ref.parent = pe.name and ref.reference_doctype = %(doctype)s and si.student = %(student)s)
		order by pe.posting_date desc, pe.creation desc
		limit 20
		""",
		{"doctype": INVOICE, "student": student},
		as_dict=True,
	)
	return [
		{
			"receipt": r.name,
			"date": formatdate(r.posting_date, "d MMM yyyy"),
			"mode": r.mode_of_payment,
			"amount": inr(r.paid_amount),
			"cancelled": r.docstatus == 2,
			"url": receipt_url(r.name),
		}
		for r in rows
	]


def receipt_url(name) -> str:
	return "/fee-receipt?name=" + name


# --- taking a payment -------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def take_payment(
	student: str,
	amount,
	mode: str,
	invoices=None,
	reference_no: str | None = None,
	reference_date: str | None = None,
	bank_name: str | None = None,
	received_on: str | None = None,
	note: str | None = None,
	school: str | None = None,
):
	"""Record a payment against the chosen bills, oldest first, and return the receipt."""
	school = which_school(school)
	check_counter(school)
	check_school(student, school)
	if mode not in MODES:
		frappe.throw(_("Choose how they paid."))
	amount = flt(cstr(amount).replace(",", "").replace("₹", "").strip() or 0, 2)
	if amount <= 0:
		frappe.throw(_("Enter the amount paid."))

	received_on = getdate(received_on or today())
	if received_on > getdate(today()):
		frappe.throw(_("The payment date can't be in the future."))
	if received_on < getdate(add_days(today(), -BACKDATE_DAYS)):
		frappe.throw(_("The payment date is too far back. Ask the accountant to enter it in Desk."))

	reference_no, bank_name, note = (" ".join(cstr(v).split()) for v in (reference_no, bank_name, note))
	if mode == "Cheque":
		if not re.fullmatch(r"\d{6}", reference_no):
			frappe.throw(_("A cheque number has 6 digits."))
		if not reference_date:
			frappe.throw(_("Enter the date written on the cheque."))
		reference_date = getdate(reference_date)
		if abs((reference_date - getdate(today())).days) > CHEQUE_DAYS:
			frappe.throw(_("That cheque date is more than three months from today."))
	elif mode in ("UPI", "Online"):
		if not re.fullmatch(r"[A-Za-z0-9/-]{6,40}", reference_no):
			frappe.throw(_("Enter the {0} from the payment.").format(MODES[mode]["ref"]))
		reference_date = received_on
	else:
		reference_no, reference_date = "", None
	if len(bank_name) > 80 or len(note) > 300:
		frappe.throw(_("Please keep the bank name and note short."))

	# The bills: this student's, still owed, oldest first.
	chosen = json.loads(invoices) if isinstance(invoices, str) else invoices or []
	bills = [b for b in unpaid_bills(student) if not chosen or b["invoice"] in chosen]
	if not bills:
		frappe.throw(_("Nothing is due on the bills chosen."))
	owed = sum(b["outstanding"] for b in bills)
	if amount > flt(owed, 2):
		frappe.throw(_("That is more than the {0} due on the bills chosen.").format(inr(owed)))
	allocations, left = [], amount
	for bill in bills:
		share = min(left, bill["outstanding"])
		if share > 0:
			allocations.append((bill["invoice"], flt(share, 2)))
		left = flt(left - share, 2)

	user = frappe.session.user
	# ERPNext checks Desk rights on payments and bills while making and saving one, which the
	# Montessori Accountant, Director and Central Admin haven't. The counter's own checks above are
	# enough, so their receipt is saved as Administrator and then put in their name.
	as_admin = school == MONTESSORI and not frappe.has_permission(PAYMENT, "create")
	if as_admin:
		from greendot.montessori_children import as_administrator

		with as_administrator():
			pe = save_payment(allocations, received_on, mode, amount, reference_no, reference_date, bank_name)
			pe.remarks = payment_remarks(student, mode, reference_no, reference_date, bank_name, note)
			pe.insert()
			pe.submit()
		frappe.db.set_value(PAYMENT, pe.name, {"owner": user, "modified_by": user}, update_modified=False)
	else:
		pe = save_payment(allocations, received_on, mode, amount, reference_no, reference_date, bank_name)
		pe.remarks = payment_remarks(student, mode, reference_no, reference_date, bank_name, note)
		pe.insert()
		pe.submit()
	from greendot.whatsapp_auto import payment_received

	payment_received(student, amount, pe.name, received_on)
	return {
		"receipt": pe.name,
		"amount": inr(amount),
		"mode": mode,
		"url": receipt_url(pe.name),
	}


def save_payment(allocations, received_on, mode, amount, reference_no, reference_date, bank_name):
	"""The Payment Entry for these (bill, share) pairs, ready to insert."""
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
	from erpnext.accounts.doctype.sales_invoice.sales_invoice import get_bank_cash_account

	pe = get_payment_entry(INVOICE, allocations[0][0])
	setup_payment_modes(pe.company)  # Green Dot Montessori may have its own company
	pe.posting_date = received_on
	pe.mode_of_payment = mode
	pe.paid_to = get_bank_cash_account(mode, pe.company)["account"]
	if mode != "Cash":  # a Montessori branch's cheque, UPI and online fees go into its own bank
		branch = frappe.db.get_value(
			"Student", frappe.db.get_value(INVOICE, allocations[0][0], "student"), "gd_branch"
		)
		own = branch and frappe.db.get_value("Branch", branch, "gd_bank_account")
		if own and frappe.db.get_value("Account", own, "company") == pe.company:
			pe.paid_to = own
	pe.paid_to_account_currency = frappe.get_cached_value("Account", pe.paid_to, "account_currency")
	pe.paid_amount = pe.received_amount = amount
	pe.set("references", [])
	for invoice, share in allocations:
		pe.append(
			"references",
			{"reference_doctype": INVOICE, "reference_name": invoice, "allocated_amount": share},
		)
	pe.reference_no = reference_no
	pe.reference_date = reference_date
	pe.set(CHEQUE_BANK_FIELD, bank_name if mode == "Cheque" else None)
	pe.custom_remarks = 1
	return pe


def payment_remarks(student, mode, reference_no, reference_date, bank_name, note) -> str:
	name, admission, reg = frappe.db.get_value(
		"Student", student, ["student_name", ADMISSION_FIELD, REG_FIELD]
	)
	admission = admission or reg
	parts = [f"Fees for {display_name(name)}" + (f" ({admission})" if admission else "") + "."]
	how = paid_by(mode, reference_no, reference_date, bank_name)
	if how:
		parts.append(how + ".")
	if note:
		parts.append(note)
	return " ".join(parts)


def paid_by(mode, reference_no, reference_date, bank_name=None) -> str:
	if mode == "Cheque":
		text = f"Cheque no. {reference_no}"
		if reference_date:
			text += f" dated {formatdate(reference_date, 'd MMM yyyy')}"
		return text + (f", {bank_name}" if bank_name else "")
	if mode in ("UPI", "Online") and reference_no:
		return f"{mode}, ref. {reference_no}"
	return mode or ""


# --- the day's collection ---------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_collection(day: str | None = None, school: str | None = None):
	school = which_school(school)
	check_counter(school)
	return collection(day or today(), school)


def collection(day, school="") -> dict:
	"""Every receipt on a day at this school's counter, newest first, with totals by mode for the cash
	count."""
	day = getdate(day)
	rows = frappe.db.sql(
		f"""
		select pe.name, pe.paid_amount, pe.mode_of_payment, pe.owner, pe.creation,
			(select si.student from `tab{PAYMENT} Reference` ref join `tab{INVOICE}` si on si.name = ref.reference_name
			 where ref.parent = pe.name and ref.reference_doctype = %(doctype)s limit 1) as student
		from `tab{PAYMENT}` pe
		where pe.docstatus = 1 and pe.payment_type = 'Receive' and pe.posting_date = %(day)s
		order by pe.creation desc
		""",
		{"doctype": INVOICE, "day": day},
		as_dict=True,
	)
	montessori = set(
		frappe.get_all(
			"Student",
			filters={
				"name": ["in", [r.student for r in rows if r.student] or [""]],
				"gd_branch": ["is", "set"],
			},
			pluck="name",
		)
	)
	rows = [r for r in rows if (r.student in montessori) == (school == MONTESSORI)]
	names = dict(
		frappe.get_all(
			"Student",
			filters={"name": ["in", [r.student for r in rows if r.student] or [""]]},
			fields=["name", "student_name"],
			as_list=True,
		)
	)
	classes = current_classes([r.student for r in rows if r.student])
	by_mode = {}
	for r in rows:
		by_mode[r.mode_of_payment or "Other"] = by_mode.get(r.mode_of_payment or "Other", 0) + flt(
			r.paid_amount
		)
	order = list(MODES)
	return {
		"day": str(day),
		"label": "Today" if day == getdate(today()) else formatdate(day, "EEE d MMM yyyy"),
		"count": len(rows),
		"total": inr(sum(flt(r.paid_amount) for r in rows)),
		"by_mode": [
			{"mode": m, "amount": inr(a)}
			for m, a in sorted(by_mode.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 99)
		],
		"receipts": [
			{
				"receipt": r.name,
				"student": display_name(names.get(r.student, "")) or "—",
				"class_label": classes.get(r.student, {}).get("label", ""),
				"amount": inr(r.paid_amount),
				"mode": r.mode_of_payment,
				"time": format_time(get_datetime(r.creation).time(), "h:mm a"),
				"by": get_fullname(r.owner),
				"url": receipt_url(r.name),
			}
			for r in rows
		],
	}


# --- the receipt ------------------------------------------------------------------------------


def fee_receipt(name, user) -> dict:
	"""What /fee-receipt prints. Staff who can read payments see any receipt; a parent sees the
	receipts for their own children."""
	if not name or not frappe.db.exists(PAYMENT, name):
		raise frappe.DoesNotExistError
	pe = frappe.get_doc(PAYMENT, name)
	if pe.docstatus == 0 or pe.payment_type != "Receive":
		raise frappe.DoesNotExistError
	invoices = [r.reference_name for r in pe.references if r.reference_doctype == INVOICE]
	bills = frappe.get_all(
		INVOICE,
		filters={"name": ["in", invoices or [""]]},
		fields=["name", "student", "fee_schedule", "grand_total", "outstanding_amount", "discount_amount"],
	)
	students = {b.student for b in bills if b.student}
	student = sorted(students)[0] if students else None
	info = (
		frappe.db.get_value(
			"Student", student, ["student_name", ADMISSION_FIELD, REG_FIELD, "gd_branch"], as_dict=True
		)
		if student
		else {}
	)
	branch = info.get("gd_branch") if info else None
	staff = frappe.has_permission(PAYMENT, "read", doc=pe, user=user) or (
		bool(branch) and montessori_fee_staff(branch, user)
	)
	if not staff and not students & set(children_of(user)):
		raise frappe.PermissionError
	terms = fee_terms(bills)
	by_invoice = {b.name: b for b in bills}
	lines = bill_lines(bills)
	rows = []
	for ref in pe.references:
		bill = by_invoice.get(ref.reference_name)
		if not bill:
			continue
		term = terms.get(bill.fee_schedule)
		rows.append(
			{
				"title": bill_title(term),
				"year": re.sub(r"\s*\(.*\)$", "", term) if term else "",
				"invoice": bill.name,
				"amount": inr(ref.allocated_amount),
				"bill_total": inr(bill.grand_total),
				"lines": lines.get(bill.name, []),
			}
		)
	words = money_in_words(pe.paid_amount, "INR") or ""
	words = re.sub(r"^INR\s+", "Rupees ", words)
	words = re.sub(r"\s*only\.?$", "", words, flags=re.IGNORECASE)
	still_due = dues_by_student([student]).get(student, 0) if student else 0
	parents = frappe.get_all(
		"Student Guardian",
		filters={"parenttype": "Student", "parent": student or ""},
		pluck="guardian_name",
		order_by="idx asc",
	)
	return {
		"receipt": pe.name,
		"cancelled": pe.docstatus == 2,
		"school": "Green Dot Montessori" if branch else pe.company,
		"montessori": bool(branch),
		"branch": branch,
		"counter_url": "/fee-counter?school=montessori" if branch else "/fee-counter",
		"date": formatdate(pe.posting_date, "d MMMM yyyy"),
		"student": display_name(info.get("student_name")) if info else pe.party_name,
		"admission_number": (info.get(ADMISSION_FIELD) or info.get(REG_FIELD)) if info else None,
		"class_label": current_classes([student]).get(student, {}).get("label") if student else None,
		"parent": next((display_name(p) for p in parents if p and not p.startswith("Parent of ")), None),
		"rows": rows,
		"total": inr(pe.paid_amount),
		"words": words,
		"paid_by": paid_by(pe.mode_of_payment, pe.reference_no, pe.reference_date, pe.get(CHEQUE_BANK_FIELD)),
		"cheque": pe.mode_of_payment == "Cheque",
		"received_by": get_fullname(pe.owner),
		"still_due": inr(still_due) if still_due > 0 else None,
		"as_on": formatdate(today(), "d MMM yyyy"),
		"staff": bool(staff),
	}


def montessori_fee_staff(branch, user) -> bool:
	"""Whether this person looks after the fees of this Montessori branch."""
	from greendot.montessori_fees import fee_branches

	return branch in fee_branches(user)


# --- setup (install.py) -----------------------------------------------------------------------


def setup_payment_modes(company=None):
	"""Cash, Cheque, UPI and Online, each with its account, so the counter can post to them.

	Cash goes to the company's cash account. Cheque, UPI and Online go to the school's bank ledger;
	if the chart of accounts has none yet, one called "School Bank Account" is made, which the
	accountant can rename to the real bank. Modes that already have an account keep it. `company` is
	the school's (the default) unless given: Green Dot Montessori's, if it has its own."""
	company = company or frappe.defaults.get_global_default("company")
	if not company or not frappe.db.exists("Company", company):
		return  # before the setup wizard
	accounts = {"Cash": frappe.get_cached_value("Company", company, "default_cash_account")}
	bank = bank_ledger(company)
	for mode in ("Cheque", "UPI", "Online"):
		accounts[mode] = bank
	for mode, account in accounts.items():
		kind = "Cash" if mode == "Cash" else "Bank"
		if not frappe.db.exists("Mode of Payment", mode):
			frappe.get_doc(
				{"doctype": "Mode of Payment", "mode_of_payment": mode, "type": kind, "enabled": 1}
			).insert(ignore_permissions=True)
		if account and not frappe.db.exists("Mode of Payment Account", {"parent": mode, "company": company}):
			doc = frappe.get_doc("Mode of Payment", mode)
			doc.append("accounts", {"company": company, "default_account": account})
			doc.save(ignore_permissions=True)


def bank_ledger(company) -> str | None:
	account = frappe.db.get_value("Company", company, "default_bank_account")
	if account:
		return account
	account = frappe.db.get_value(
		"Account", {"company": company, "account_type": "Bank", "is_group": 0, "disabled": 0}, "name"
	)
	if not account:
		parent = frappe.db.get_value(
			"Account", {"company": company, "account_type": "Bank", "is_group": 1}, "name"
		)
		if not parent:
			return None
		account = (
			frappe.get_doc(
				{
					"doctype": "Account",
					"account_name": BANK_LEDGER,
					"parent_account": parent,
					"company": company,
					"account_type": "Bank",
				}
			)
			.insert(ignore_permissions=True)
			.name
		)
	frappe.db.set_value("Company", company, "default_bank_account", account)
	return account
