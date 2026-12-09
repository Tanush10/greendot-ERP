# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Bring Green Dot Montessori's fees for this year in from the master workbook, at /montessori-fee-import.

This is the same "Student Master Data" workbook the children came from (montessori_import.py). Under
each child's row come rows for their fee instalments ("1st Instalment", "2nd installment" ...).
Across those rows the sheet has:
- "Total Tution Fees": the year's tuition, on the child's row (some branches write it on the first
  instalment row instead, and some write each instalment's share on its own row);
- "Total Tranportaion Fees": the year's bus fee, written the same ways;
- payments, each with Amount, Payment mode, Date and Receipt No., under Tuition, Books, Uniform,
  Transport, Application fee and Annual Day. A payment can be on the child's row or any of theirs.
The sheet doesn't say what books, uniform, application and Annual Day cost, only what was paid, so
those are billed at what was paid.

Each child gets one fee bill (Sales Invoice) for the year, dated the first day of the school year
and due on the date the office gives (when the rest of the year's fees fall due), with a line per fee.
Each payment (one receipt number on one day) is a Journal Entry against the bill from the "Montessori
fees collected before the ERP" ledger, keeping its date, mode and receipt number for the parent page.
It is not a receipt here, so the fee counter's day's collection doesn't count it. The accountant
moves that ledger's balance to the bank and cash accounts with the opening balances.

The bills go to Green Dot Montessori's own company (montessori_company.py; the school's only until
that is made). Bills brought in earlier into the school's books move when the workbook is brought in
again: the old bill and its payments are cancelled and the child is billed afresh in Montessori's,
except a bill paid at a counter since, which stays where it is.

Uploading shows a preview and changes nothing. A child whose rows can't be read (an amount that isn't
a number) is left out and listed: correct the workbook and upload it again. Running it again skips
children already billed. "Remove" cancels the bills brought in, except any paid at a counter since.
"""

import re
import time
from collections import defaultdict
from datetime import date, datetime, timedelta

import frappe
from frappe import _
from frappe.utils import flt, getdate, today
from frappe.utils.background_jobs import is_job_enqueued

from greendot.attendance import current_year
from greendot.fee_import import FEE_INCOME, cancel, ledger, paid_here, year_dates
from greendot.montessori import ACCOUNTANT, BRANCH_FIELD
from greendot.montessori_import import (
	find_columns,
	is_instalment,
	parse_class,
	parse_date_text,
	parse_reg,
	read_workbook,
	text,
)
from greendot.montessori_staff import company
from greendot.parent_import import fold
from greendot.parent_portal import INVOICE
from greendot.student_import import ensure_student_customer_group, strip_message

MARK = "Brought over from the Montessori workbook"  # starts the remarks of the bills and payments
LEDGER = "Montessori fees collected before the ERP"
IMPORT_ROLES = {"System Manager", "Accounts Manager", ACCOUNTANT}
JOB_ID = "greendot-montessori-fee-import"
PROGRESS_KEY = "greendot:montessori-fee-import"
TOLERANCE = 1  # rupees

# The fees, in bill order, and how to recognise each one's payment columns by the heading above them
# (letters only, lower case). The sheets spell them "Tution", "Unifrom" and so on.
HEADS = (
	("Tuition Fee", lambda top: "tution" in top or "tuition" in top),
	("Transport Fee", lambda top: top == "transportfees"),
	("Books", lambda top: top.startswith("book")),
	("Uniform", lambda top: top.startswith(("unifrom", "uniform"))),
	("Application Fee", lambda top: top.startswith("application")),
	("Annual Day", lambda top: top.startswith("annualday")),
)
BILLED_AT_PAID = {"Books", "Uniform", "Application Fee", "Annual Day"}  # the sheet gives no price
MOST = 300000  # rupees: no single fee or payment is more; a bigger number is a reference in the wrong column
NOTHING = {"", "nil", "nill", "na", "n a", "none", "no", "-", "--", "x"}


def check_role():
	if not IMPORT_ROLES & set(frappe.get_roles()):
		frappe.throw(_("Only the accounts office can bring Montessori fees in."), frappe.PermissionError)


# --- endpoints ----------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_page():
	check_role()
	year = current_year()
	start, end = year_dates(year)
	return {
		"year": year,
		"company": company(),
		"year_start": str(start) if start else None,
		"year_end": str(end) if end else None,
		"brought_in": brought_in(year),
		"progress": progress(),
	}


@frappe.whitelist(methods=["POST"])
def preview(file):
	"""What bringing the fees in would do, without changing anything. `file` is the workbook in base64."""
	check_role()
	return summarise(plan(read_workbook(file)))


@frappe.whitelist(methods=["POST"])
def start(file, due_on):
	"""Check the workbook again and bill everyone who can be billed, in the background."""
	check_role()
	result = plan(read_workbook(file))
	if result["errors"]:
		frappe.throw(_("Fix the problems listed first, then upload again."))
	if not result["bills"]:
		frappe.throw(_("There is nothing new to bring in."))
	start_date, end_date = year_dates(result["year"])
	try:
		due = getdate(due_on) if due_on else None
	except Exception:
		due = None
	if not due:
		frappe.throw(_("Enter the date the rest of the fees are due."))
	if not start_date <= due <= end_date:
		frappe.throw(_("The due date must be in the {0} school year.").format(result["year"]))
	check_not_running()
	set_progress(kind="import", state="queued", done=0, total=len(result["bills"]), failures=[])
	frappe.enqueue(
		"greendot.montessori_fee_import.run_import",
		queue="long",
		timeout=4 * 3600,
		job_id=JOB_ID,
		deduplicate=True,
		enqueue_after_commit=True,
		bills=result["bills"],
		year=result["year"],
		due_on=str(due),
	)
	return progress()


@frappe.whitelist(methods=["POST"])
def remove():
	"""Cancel this year's bills brought in from the workbook, in the background (not any paid here)."""
	check_role()
	year = current_year()
	bills = imported_bills(year)
	if not bills:
		frappe.throw(_("No Montessori fees from the workbook to remove."))
	check_not_running()
	set_progress(kind="remove", state="queued", done=0, total=len(bills), failures=[])
	frappe.enqueue(
		"greendot.montessori_fee_import.run_remove",
		queue="long",
		timeout=4 * 3600,
		job_id=JOB_ID,
		deduplicate=True,
		enqueue_after_commit=True,
		year=year,
	)
	return progress()


@frappe.whitelist(methods=["GET"])
def progress():
	"""The running or last job: kind (import, remove), state (queued, running, done, failed, stopped)."""
	check_role()
	state = frappe.cache.get_value(PROGRESS_KEY) or {"state": "none"}
	waited = time.time() - state.get("at", 0)
	if (
		state.get("state") == "running" or (state.get("state") == "queued" and waited > 60)
	) and not is_job_enqueued(JOB_ID):
		state["state"] = "stopped"  # the worker stopped mid-way; starting again carries on
	return state


def check_not_running():
	if is_job_enqueued(JOB_ID):
		frappe.throw(_("The fees are already being brought in or removed. Wait for it to finish."))


# --- reading the workbook -----------------------------------------------------------------------


def fee_columns(rows) -> dict:
	"""{"tuition_total", "transport_total", "balance": column, "heads": {head: {amount, mode, date,
	receipt}}}, from the two header rows (the same ones find_columns reads)."""
	for i, (_number, values) in enumerate(rows[:6]):
		if any(text(v).lower() == "student name" for v in values):
			top_row, sub_row = values, rows[i + 1][1] if i + 1 < len(rows) else []
			break
	else:
		return {}
	out, heads, top = {}, defaultdict(dict), ""
	for c in range(max(len(top_row), len(sub_row))):
		above = key(top_row[c] if c < len(top_row) else "")
		top = above or top  # a heading over several columns is written in the first only
		sub = key(sub_row[c] if c < len(sub_row) else "")
		if sub in ("totaltutionfees", "totaltuitionfees"):
			out.setdefault("tuition_total", c)
		elif sub.startswith("totaltran"):
			out.setdefault("transport_total", c)
		elif above == "balancefees":
			out.setdefault("balance", c)
		head = next((h for h, matches in HEADS if matches(top)), None)
		if not head:
			continue
		part = (
			"amount"
			if sub.startswith("amount")
			else "mode"
			if "mode" in sub
			else "date"
			if sub == "date"
			else "receipt"
			if sub.startswith("rec")
			else None
		)
		if part:
			heads[head].setdefault(part, c)
	out["heads"] = {h: cols for h, cols in heads.items() if "amount" in cols}
	return out


def key(value) -> str:
	return re.sub(r"[^a-z]", "", text(value).lower())


def plan(sheets):
	"""Work out each child's bill and payments, without changing anything."""
	year = current_year()
	start, _end = year_dates(year)
	errors, notes, problems, bills = [], defaultdict(list), [], []
	if not year:
		errors.append({"branch": "", "reason": _("No academic year covers today.")})
		return {"year": year, "bills": [], "errors": errors, "problems": [], "notes": {}, "branches": {}}
	billed = set(frappe.get_all(INVOICE, filters=imported_filters(year, company()), pluck="student"))
	elsewhere = billed_elsewhere(year)
	branches = {}
	for sheet in sheets:
		branch = " ".join(sheet["sheet"].split())[:60]
		columns, first = find_columns(sheet["rows"])
		fees = fee_columns(sheet["rows"]) if columns else {}
		if not columns or "name" not in columns:
			if sheet["rows"]:
				errors.append({"branch": branch, "reason": _("No 'Student Name' heading on this sheet")})
			continue
		if not fees.get("heads"):
			errors.append({"branch": branch, "reason": _("No fee payment columns on this sheet")})
			continue
		b = branches.setdefault(
			branch,
			{"branch": branch, "children": 0, "bills": 0, "already": 0, "moving": 0, "left_out": 0}
			| {k: 0.0 for k in ("charged", "paid", "owed")},
		)
		here = children_here(branch)
		seen = {}
		for block in read_blocks(sheet["rows"], columns, first):
			where = {"branch": branch, "row": block["row"], "name": block["name"]}
			student = here.get((fold(block["name"]), block["reg"])) if block["program"] else None
			if not student:
				notes["not_here"].append(where)
				continue
			if student in seen:
				notes["repeated"].append(where | {"value": f"row {seen[student]}"})
				continue
			seen[student] = block["row"]
			b["children"] += 1
			old = elsewhere.get(student)
			if student in billed or (old and old["paid_here"]):
				b["already"] += 1
				continue
			bill, trouble = work_out(block, fees, start, notes, where)
			if trouble:
				b["left_out"] += 1
				problems += [where | {"reason": t} for t in trouble]
				continue
			if not bill["lines"]:
				notes["no_fees"].append(where)
				continue
			bill |= where | {"student": student, "reg": block["reg"], "program": block["program"]}
			if old:
				bill["move"] = old["name"]
				b["moving"] += 1
			bills.append(bill)
			b["bills"] += 1
			b["charged"] += bill["total"]
			b["paid"] += bill["paid"]
			b["owed"] += bill["total"] - bill["paid"]
	return {
		"year": year,
		"bills": bills,
		"errors": errors,
		"problems": problems,
		"notes": dict(notes),
		"branches": branches,
	}


def billed_elsewhere(year) -> dict:
	"""{Student: {name, paid_here}} for bills from the workbook in another company's books."""
	bills = frappe.get_all(
		INVOICE,
		filters=imported_filters(year) | {"company": ["!=", company()]},
		fields=["name", "student"],
	)
	counter = paid_here([b.name for b in bills])
	return {b.student: {"name": b.name, "paid_here": b.name in counter} for b in bills}


def children_here(branch) -> dict:
	"""{(name folded, registration number): Student} for the branch, as montessori_import made them."""
	from greendot.montessori import REG_FIELD

	return {
		(fold(s.student_name), s.reg or ""): s.name
		for s in frappe.get_all(
			"Student", filters={BRANCH_FIELD: branch}, fields=["name", "student_name", REG_FIELD + " as reg"]
		)
	}


def read_blocks(rows, columns, first) -> list[dict]:
	"""Each child's row with the rows under it, up to the next child: {row, name, reg, program, rows}.
	The rows are (row number, values, label), the label being "1st Instalment" and so on."""

	def cell(values, field):
		c = columns.get(field)
		return values[c] if c is not None and c < len(values) else None

	blocks, current = [], None
	for number, values in rows:
		if number < first:
			continue
		name = " ".join(text(cell(values, "name")).split())
		if name and not is_instalment(name):
			current = {
				"row": number,
				"name": name,
				"reg": parse_reg(cell(values, "reg")),
				"program": parse_class(text(cell(values, "class"))),
				"rows": [(number, values, "")],
			}
			blocks.append(current)
		elif current:
			current["rows"].append((number, values, name.lower()))
	return blocks


def work_out(block, fees, year_start, notes, where) -> tuple[dict, list[str]]:
	"""({"lines": {fee: amount}, "payments": [...], "total", "paid"}, problems) for one child."""
	trouble = []

	def get(values, c):
		return values[c] if c is not None and c < len(values) else None

	rows = [r for r in block["rows"] if r[2] not in ("total", "balance")]
	paid = defaultdict(float)
	receipts = {}  # (date, mode, receipt) -> payment
	undated = False
	for number, values, _label in rows:
		for head, cols in fees["heads"].items():
			raw = get(values, cols["amount"])
			amount = money(raw)
			if amount is None or amount > MOST:
				trouble.append(_("Row {0}: the {1} amount says “{2}”").format(number, head, text(raw)[:30]))
				continue
			if amount <= 0:
				continue
			on = paid_on(get(values, cols.get("date")), year_start)
			undated = undated or not on
			mode = payment_mode(get(values, cols.get("mode")))
			receipt = text(get(values, cols.get("receipt")))[:20]
			p = receipts.setdefault(
				(on, mode, receipt), {"on": on, "mode": mode, "receipt": receipt, "heads": defaultdict(float)}
			)
			p["heads"][head] += amount
			paid[head] += amount
	stated = {}
	for head, field in (("Tuition Fee", "tuition_total"), ("Transport Fee", "transport_total")):
		value, problem = year_total(rows, fees.get(field))
		if problem:
			trouble.append(_("Row {0}: the {1} total says “{2}”").format(problem[0], head, problem[1]))
		stated[head] = value
	if trouble:
		return {}, trouble

	lines = {}
	for head, _matches in HEADS:
		amount = max(stated.get(head, 0), paid.get(head, 0))
		if head not in BILLED_AT_PAID and paid.get(head, 0) > stated.get(head, 0) + TOLERANCE:
			notes["overpaid"].append(
				where | {"value": f"{head}: paid {paid[head]:,.0f}, fee {stated.get(head, 0):,.0f}"}
			)
		if amount > 0:
			lines[head] = flt(amount, 2)
	if undated:
		notes["undated"].append(where)
	total, paid_total = sum(lines.values()), sum(paid.values())
	balance = money(get(block["rows"][0][1], fees.get("balance")))
	if balance is not None and balance and abs(balance - (total - paid_total)) > TOLERANCE:
		notes["balance_differs"].append(
			where | {"value": f"sheet {balance:,.0f}, worked out {total - paid_total:,.0f}"}
		)
	payments = [
		{
			"on": str(p["on"]) if p["on"] else None,
			"mode": p["mode"],
			"receipt": p["receipt"],
			"heads": {h: flt(a, 2) for h, a in p["heads"].items()},
		}
		for p in sorted(receipts.values(), key=lambda p: (p["on"] or date.min, p["receipt"]))
	]
	return {"lines": lines, "payments": payments, "total": flt(total, 2), "paid": flt(paid_total, 2)}, []


def year_total(rows, column) -> tuple[float, tuple | None]:
	"""A year's fee: written on the child's row; or on the first instalment row (with or without
	each instalment's share under it); or only as each instalment's share."""
	if column is None:
		return 0, None
	values = []
	for number, cells, label in rows:
		raw = cells[column] if column < len(cells) else None
		amount = 0.0 if "km" in text(raw).lower() else money(raw)  # the bus distance, a column early
		if amount is None or amount > MOST:
			return 0, (number, text(raw)[:30])
		values.append((label, amount))
	child = values[0][1] if values else 0
	if child > 0:
		return child, None
	shares = [a for label, a in values[1:] if a > 0]
	if not shares:
		return 0, None
	if len(shares) == 1 or abs(sum(shares[1:]) - shares[0]) <= TOLERANCE:
		return shares[0], None
	return sum(shares), None


def money(value) -> float | None:
	"""A rupee amount ("10000+12900" adds up), 0 for an empty or "Nil" cell, None for anything else
	(a word or a date in the wrong column)."""
	if isinstance(value, bool):
		return None
	if isinstance(value, int | float):
		return float(value)
	written = text(value).lower()
	if written in NOTHING:
		return 0.0
	written = re.sub(r"^(rs\.?|inr|₹)\s*|/-$|,|\s", "", written).rstrip("+")
	if re.fullmatch(r"\d+(\.\d+)?(\+\d+(\.\d+)?)*", written):  # "10000+12900": paid in two parts
		return sum(float(part) for part in written.split("+"))
	return None


def paid_on(value, year_start) -> date | None:
	"""The day a payment was made, or None if it isn't written or can't be right (before the
	admissions season or in the future)."""
	on = None
	if isinstance(value, datetime):
		on = value.date()
	elif isinstance(value, date):
		on = value
	elif isinstance(value, int | float) and 20000 < value < 80000:  # an Excel date number
		on = date(1899, 12, 30) + timedelta(days=int(value))
	elif value is not None:
		on = parse_date_text(text(value))
	earliest = date(year_start.year - 1, 1, 1) if year_start else date.min
	return on if on and earliest <= on <= getdate(today()) else None


def payment_mode(value) -> str:
	written = text(value).lower()
	if not written:
		return ""
	cash = "cash" in written
	online = any(w in written for w in ("online", "upi", "utr", "rrn", "neft", "imps", "gpay", "phonepe"))
	if cash and online:
		return "Cash and online"
	if cash:
		return "Cash"
	if any(w in written for w in ("cheque", "chq", "check", "dd")):
		return "Cheque"
	if "upi" in written:
		return "UPI"
	return "Online"


# --- the preview ---------------------------------------------------------------------------------


def summarise(result):
	branches = list(result["branches"].values())
	heads = defaultdict(lambda: {"charged": 0.0, "paid": 0.0})
	for b in result["bills"]:
		for head, amount in b["lines"].items():
			heads[head]["charged"] += amount
		for p in b["payments"]:
			for head, amount in p["heads"].items():
				heads[head]["paid"] += amount
	brief = lambda rows: [{k: r.get(k) for k in ("branch", "row", "name", "value")} for r in rows]  # noqa: E731
	notes = result["notes"]
	return {
		"year": result["year"],
		"company": company(),
		"errors": result["errors"],
		"problems": result["problems"],
		"bills": len(result["bills"]),
		"moving": sum(1 for b in result["bills"] if b.get("move")),
		"payments": sum(len(b["payments"]) for b in result["bills"]),
		"branches": branches,
		"heads": [{"head": h} | heads[h] for h, _m in HEADS if h in heads],
		"totals": {k: sum(b[k] for b in branches) for k in ("charged", "paid", "owed")},
		"notes": {
			k: brief(notes.get(k, []))
			for k in ("not_here", "repeated", "no_fees", "overpaid", "balance_differs", "undated")
		},
	}


# --- the bills (background job) -----------------------------------------------------------------


def run_import(bills, year, due_on):
	"""Make each child's bill and payments, committing after each child."""
	failures, done, made = [], 0, 0
	set_progress(kind="import", state="running", done=0, total=len(bills), failures=[])
	try:
		accounts = setup_accounts()
		start, _end = year_dates(year)
		already = set(
			frappe.get_all(INVOICE, filters=imported_filters(year, accounts["company"]), pluck="student")
		)
		for b in bills:
			if b["student"] not in already:
				frappe.db.savepoint("bill")
				try:
					if b.get("move"):
						move_out(b["move"])
					make_bill(b, year, start, getdate(due_on), accounts)
					already.add(b["student"])
					made += 1
				except Exception as e:
					frappe.db.rollback(save_point="bill")
					failures.append(
						{k: b[k] for k in ("branch", "row", "name")} | {"reason": strip_message(e)}
					)
			done += 1
			frappe.db.commit()
			set_progress(
				kind="import", state="running", done=done, total=len(bills), failures=failures, made=made
			)
		set_progress(kind="import", state="done", done=done, total=len(bills), failures=failures, made=made)
	except Exception as e:
		frappe.db.rollback()
		set_progress(
			kind="import",
			state="failed",
			done=done,
			total=len(bills),
			failures=failures,
			made=made,
			error=strip_message(e),
		)
		raise


def setup_accounts() -> dict:
	"""The company's accounts for the bills, and a Fee Category (with its Item) for each fee."""
	name = company()
	info = frappe.get_cached_value(
		"Company", name, ["default_receivable_account", "cost_center"], as_dict=True
	)
	income = ledger(
		name, FEE_INCOME, root_type="Income", group_name="Direct Income", account_type="Income Account"
	)
	collected = ledger(
		name, LEDGER, root_type="Asset", group_name="Temporary Accounts", account_type="Temporary"
	)
	items = {}
	for head, _matches in HEADS:
		if not frappe.db.exists("Fee Category", head):
			doc = frappe.get_doc(
				{
					"doctype": "Fee Category",
					"category_name": head,
					"item_defaults": [{"company": name, "income_account": income}],
				}
			)
			doc.flags.ignore_permissions = True
			doc.insert()
		items[head] = frappe.db.get_value("Fee Category", head, "item") or head
	modes = set(frappe.get_all("Mode of Payment", pluck="name"))
	ensure_student_customer_group()
	frappe.db.commit()
	return {
		"company": name,
		"receivable": info.default_receivable_account,
		"cost_center": info.cost_center,
		"income": income,
		"collected": collected,
		"items": items,
		"modes": modes,
	}


def make_bill(b, year, start, due_on, accounts):
	student = frappe.get_doc("Student", b["student"])
	if not student.customer:
		student.set_missing_customer_details()
	customer = frappe.db.get_value("Student", student.name, "customer")

	si = frappe.new_doc(INVOICE)
	si.update(
		{
			"company": accounts["company"],
			"customer": customer,
			"student": student.name,
			"posting_date": start,
			"set_posting_time": 1,
			"due_date": max(due_on, start),
			"debit_to": accounts["receivable"],
			"ignore_pricing_rule": 1,
			"disable_rounded_total": 1,
			"remarks": f"{MARK}: {year} fees for {b['name']} ({b['branch']}, {b['program']}"
			+ (f", Reg. No. {b['reg']}" if b["reg"] else "")
			+ f", row {b['row']}). Fees {b['total']:,.0f}, paid {b['paid']:,.0f}.",
		}
	)
	for head, amount in b["lines"].items():
		si.append(
			"items",
			{
				"item_code": accounts["items"][head],
				"item_name": head,
				"qty": 1,
				"price_list_rate": amount,
				"rate": amount,
				"income_account": accounts["income"],
				"cost_center": accounts["cost_center"],
			},
		)
	si.set("taxes", [])
	si.taxes_and_charges = None
	si.flags.ignore_permissions = True
	si.insert()
	if abs(flt(si.grand_total) - b["total"]) > TOLERANCE:
		frappe.throw(f"The bill came to {si.grand_total:,.0f}, not the workbook's {b['total']:,.0f}")
	si.submit()

	for p in b["payments"]:
		on = getdate(p["on"]) if p["on"] else None
		amount = flt(sum(p["heads"].values()), 2)
		what = ", ".join(f"{h} {a:,.0f}" for h, a in p["heads"].items())
		je = frappe.new_doc("Journal Entry")
		je.update(
			{
				"voucher_type": "Journal Entry",
				"company": accounts["company"],
				"posting_date": max(on or start, start),
				# ERPNext wants both or neither; the parent page shows the date, the remark the receipt
				"cheque_no": (p["receipt"] or "-") if on else None,
				"cheque_date": on,
				"mode_of_payment": p["mode"] if p["mode"] in accounts["modes"] else None,
				"user_remark": f"{MARK}: paid "
				+ (f"{on:%d-%m-%Y}" if on else "on a day not written")
				+ (f" by {p['mode']}" if p["mode"] else "")
				+ (f", receipt {p['receipt']}" if p["receipt"] else "")
				+ f": {what}. {year} fees for {b['name']}.",
			}
		)
		je.append(
			"accounts",
			{
				"account": si.debit_to,
				"party_type": "Customer",
				"party": customer,
				"credit_in_account_currency": amount,
				"reference_type": INVOICE,
				"reference_name": si.name,
				"cost_center": accounts["cost_center"],
			},
		)
		je.append(
			"accounts",
			{
				"account": accounts["collected"],
				"debit_in_account_currency": amount,
				"cost_center": accounts["cost_center"],
			},
		)
		je.flags.ignore_permissions = True
		je.insert()
		je.submit()


# --- what has been brought in, and taking it away again -----------------------------------------


def imported_filters(year, in_company=None) -> dict:
	"""This year's bills from the workbook (in one company's books, if given)."""
	start, end = year_dates(year)
	return {
		"docstatus": 1,
		"remarks": ["like", MARK + ":%"],
		"posting_date": ["between", [start, end]],
		"student": ["is", "set"],
	} | ({"company": in_company} if in_company else {})


def move_out(bill):
	"""Cancel a bill from the workbook in the school's books, so the child is billed in Montessori's."""
	if paid_here([bill]):
		frappe.throw(
			_("Paid at a counter since, so it stays in {0}'s books.").format(
				frappe.db.get_value(INVOICE, bill, "company")
			)
		)
	cancel_bill(bill, journals_of([bill])[bill])


def journals_of(bills) -> dict:
	"""{bill: the Journal Entries paying it}."""
	journals = defaultdict(set)
	for j in frappe.get_all(
		"Journal Entry Account",
		filters={
			"parenttype": "Journal Entry",
			"reference_type": INVOICE,
			"reference_name": ["in", bills or [""]],
			"docstatus": 1,
		},
		fields=["parent", "reference_name"],
	):
		journals[j.reference_name].add(j.parent)
	return journals


def cancel_bill(bill, journals):
	"""Cancel the workbook's payments of a bill, then the bill."""
	for name in journals:
		remark = frappe.db.get_value("Journal Entry", name, "user_remark") or ""
		if remark.startswith(MARK):
			cancel("Journal Entry", name)
	cancel(INVOICE, bill)


def imported_bills(year) -> list[str]:
	return frappe.get_all(INVOICE, filters=imported_filters(year), pluck="name") if year else []


def brought_in(year) -> dict | None:
	"""This year's bills from the workbook, branch by branch: children, fees, paid and still owed."""
	if not year or not imported_bills(year):
		return None
	start, end = year_dates(year)
	rows = frappe.db.sql(
		f"""select ifnull(s.`{BRANCH_FIELD}`, '') as branch, count(*) as children,
			sum(si.grand_total) as charged, sum(si.outstanding_amount) as owed
		from `tab{INVOICE}` si join `tabStudent` s on s.name = si.student
		where si.docstatus = 1 and si.remarks like %(mark)s and si.posting_date between %(start)s and %(end)s
		group by s.`{BRANCH_FIELD}` order by s.`{BRANCH_FIELD}`""",
		{"mark": MARK + ":%", "start": start, "end": end},
		as_dict=True,
	)
	branches = [
		{
			"branch": r.branch,
			"children": r.children,
			"charged": flt(r.charged),
			"owed": flt(r.owed),
			"paid": flt(r.charged) - flt(r.owed),
		}
		for r in rows
	]
	bills = imported_bills(year)
	elsewhere = billed_elsewhere(year)
	return {
		"elsewhere": len(elsewhere),
		"elsewhere_paid_here": sum(1 for b in elsewhere.values() if b["paid_here"]),
		"branches": branches,
		"totals": {k: sum(b[k] for b in branches) for k in ("children", "charged", "paid", "owed")},
		"paid_here": len(paid_here(bills)),
	}


def run_remove(year):
	"""Cancel the bills brought in and their payments, one child at a time (not any paid here since)."""
	bills = imported_bills(year)
	keep = paid_here(bills)
	failures, done, kept = [], 0, 0
	set_progress(kind="remove", state="running", done=0, total=len(bills), failures=[])
	try:
		journals = journals_of(bills)
		for bill in bills:
			if bill in keep:
				kept += 1
			else:
				frappe.db.savepoint("bill")
				try:
					cancel_bill(bill, journals[bill])
				except Exception as e:
					frappe.db.rollback(save_point="bill")
					failures.append({"name": bill, "reason": strip_message(e)})
			done += 1
			frappe.db.commit()
			set_progress(
				kind="remove", state="running", done=done, total=len(bills), failures=failures, kept=kept
			)
		set_progress(kind="remove", state="done", done=done, total=len(bills), failures=failures, kept=kept)
	except Exception as e:
		frappe.db.rollback()
		set_progress(
			kind="remove",
			state="failed",
			done=done,
			total=len(bills),
			failures=failures,
			kept=kept,
			error=strip_message(e),
		)
		raise


def set_progress(**state):
	frappe.cache.set_value(PROGRESS_KEY, state | {"at": time.time()}, expires_in_sec=7 * 24 * 3600)
