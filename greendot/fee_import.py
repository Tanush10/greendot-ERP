# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Bring this year's fees over from Entab, at /fee-import.

Entab's "Student Wise Fee Details" report (Excel) has a row per student: the fee heads (Tuition Fee, Bus
Fee, Books and so on), then Due Amount (the heads added up), Con Amount (concession), Net Amount (due
less concession), Paid Amount and Balance Amount, and a TC / dropout date for children who have left.

Each current student gets one fee bill (Sales Invoice) for the year:
- a line per fee head, with the concession taken off the total;
- dated 1 April, or the day they joined if later, and due on the date the office gives (when the rest
  of the year's fees fall due);
- what they paid in Entab is a Journal Entry against the bill, from the "Fees collected in Entab"
  ledger, dated the day of the export. It is not a receipt: receipts are money taken here, so the
  fee counter's day's collection and the overview's monthly totals count only those. The accountant
  moves that ledger's balance to the bank and cash accounts with the opening balances.
So the fee counter, the overview's "who still owes" and the parent page start where Entab left off.

Children who have left (a TC or dropout date) are not billed: Entab still shows most of them owing the
whole year. Bill any who really owe from Desk.

Uploading shows a preview and changes nothing. The import runs in the background and can be run
again: students already brought over are skipped. "Remove" cancels the brought-over bills (to bring
over a fresher export nearer the switch-over), except any paid at the counter since.
"""

import base64
import csv
import io
import re
import time
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

import frappe
from frappe import _
from frappe.utils import flt, getdate, today
from frappe.utils.background_jobs import is_job_enqueued

from greendot.attendance import current_year
from greendot.parent_portal import INVOICE
from greendot.student_import import ADMISSION_FIELD, ensure_student_customer_group, strip_message

ENTAB_MARK = "Brought over from Entab"  # starts the remarks of the bills and payments made here
ENTAB_LEDGER = "Fees collected in Entab"
FEE_INCOME = "Fee Income"
IMPORT_ROLES = {"System Manager", "Accounts Manager"}
JOB_ID = "greendot-fee-import"
PROGRESS_KEY = "greendot:fee-import"
MAX_BYTES = 5 * 1024 * 1024
TOLERANCE = 1  # rupees: Entab's totals are whole rupees

# Entab's columns that are not fee heads, by their header with only letters and digits, lower case.
COLUMNS = {
	"admission_no": "admno",
	"name": "studentname",
	"class": "class",
	"left_on": "tcdropoutdate",
	"left_why": "tcdropoutremark",
	"due": "dueamount",
	"concession": "conamount",
	"net": "netamount",
	"paid": "paidamount",
	"balance": "balanceamount",
	"joined": "dateofjoin",
}
NOT_HEADS = {*COLUMNS.values(), "srno", "slno", "gender", "mothername", "fathername"}
# Every other column is a fee head, named as Entab writes it, tidied: "TRIP FEE" -> "Trip Fee",
# "Annual Day (1-4)" -> "Annual Day". These read better under another name:
HEAD_NAMES = {"pullover": "Pullover", "othermisc": "Other Charges"}


def check_role():
	if not IMPORT_ROLES & set(frappe.get_roles()):
		frappe.throw(_("Only the accounts manager can bring fees over."), frappe.PermissionError)


# --- endpoints ----------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_page():
	check_role()
	year = current_year()
	start, end = year_dates(year)
	return {
		"year": year,
		"today": today(),
		"year_start": str(start) if start else None,
		"year_end": str(end) if end else None,
		"brought_over": brought_over(year),
		"progress": progress(),
	}


@frappe.whitelist(methods=["POST"])
def preview(file):
	"""What bringing the file over would do, without changing anything."""
	check_role()
	return summarise(plan(read_sheet(file)))


@frappe.whitelist(methods=["POST"])
def start(file, paid_on, due_on):
	"""Check the file again and start the import in the background; follow it with progress()."""
	check_role()
	result = plan(read_sheet(file))
	if result["errors"]:
		frappe.throw(_("Fix the rows marked as problems first, then upload again."))
	if not result["bills"]:
		frappe.throw(_("There is nothing new to bring over."))
	start_date, end_date = year_dates(result["year"])
	paid_on, due_on = check_date(paid_on, _("the date of the export")), check_date(due_on, _("the due date"))
	if paid_on > getdate(today()):
		frappe.throw(_("The export can't be from a future date."))
	if not start_date <= paid_on <= end_date or not start_date <= due_on <= end_date:
		frappe.throw(_("Both dates must be in the {0} school year.").format(result["year"]))
	check_not_running()

	set_progress(kind="import", state="queued", done=0, total=len(result["bills"]), failures=[])
	frappe.enqueue(
		"greendot.fee_import.run_import",
		queue="long",
		timeout=4 * 3600,
		job_id=JOB_ID,
		deduplicate=True,
		enqueue_after_commit=True,
		bills=result["bills"],
		year=result["year"],
		paid_on=str(paid_on),
		due_on=str(due_on),
	)
	return progress()


@frappe.whitelist(methods=["POST"])
def remove():
	"""Take this year's brought-over bills away again, in the background (not any paid here since)."""
	check_role()
	year = current_year()
	bills = imported_bills(year)
	if not bills:
		frappe.throw(_("No fees from Entab to remove."))
	check_not_running()
	set_progress(kind="remove", state="queued", done=0, total=len(bills), failures=[])
	frappe.enqueue(
		"greendot.fee_import.run_remove",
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
		state["state"] = "stopped"  # the worker died or was restarted mid-way; starting again carries on
	return state


def check_not_running():
	if is_job_enqueued(JOB_ID):
		frappe.throw(_("The fees are already being brought over or removed. Wait for it to finish."))


def check_date(value, what) -> date:
	try:
		if value:
			return getdate(value)
	except Exception:
		pass
	frappe.throw(_("Enter {0}.").format(what))


# --- reading the report -----------------------------------------------------------------------


def read_sheet(file) -> list[dict]:
	"""Every student row of the report: our names for the known columns, and `heads` {head: amount}.

	`file` is {name, data}: the file's name and its content in base64, as the page sends it.
	"""
	file = frappe.parse_json(file) if isinstance(file, str) else file or {}
	name = Path(file.get("name") or "").name
	try:
		content = base64.b64decode(file.get("data") or "", validate=True)
	except ValueError:
		frappe.throw(_("Couldn't read that file. Please choose it again."))
	if not content:
		frappe.throw(_("Choose Entab's Student Wise Fee Details file."))
	if len(content) > MAX_BYTES:
		frappe.throw(_("That file is too big for a fee report."))
	table = read_table(name, content)

	header_at = next((i for i, row in enumerate(table[:20]) if "admno" in map(key, row)), None)
	if header_at is None:
		frappe.throw(_("{0} has no 'Adm No' column. Upload Entab's Student Wise Fee Details.").format(name))
	headers = [key(h) for h in table[header_at]]
	found = {ours: headers.index(theirs) if theirs in headers else None for ours, theirs in COLUMNS.items()}
	missing = [k for k in ("admission_no", "due", "concession", "net", "paid", "balance") if found[k] is None]
	if missing:
		frappe.throw(
			_("{0} needs the columns {1}, like Entab's Student Wise Fee Details.").format(
				name, ", ".join(f"'{COLUMNS[k]}'" for k in missing)
			)
		)
	heads = [(i, head_name(table[header_at][i])) for i, h in enumerate(headers) if h and h not in NOT_HEADS]

	rows = []
	for number, cells in enumerate(table[header_at + 1 :], start=header_at + 2):
		cell = lambda i: cells[i] if i is not None and i < len(cells) else None  # noqa: E731
		admission_no = text(cell(found["admission_no"]))
		student_name = " ".join(text(cell(found["name"])).split())
		if not admission_no and not student_name:
			continue  # a blank or totals row
		row = {
			"row": number,
			"admission_no": admission_no,
			"name": student_name,
			"entab_class": text(cell(found["class"])),
			"left_on": as_date(cell(found["left_on"])),
			"left": bool(text(cell(found["left_on"]))),
			"left_why": text(cell(found["left_why"])),
			"joined": as_date(cell(found["joined"])),
			"heads": {},
			"bad": [],
		}
		for k in ("due", "concession", "net", "paid", "balance"):
			row[k] = money(cell(found[k]), row, COLUMNS[k])
		for i, head in heads:
			amount = money(cell(i), row, head)
			if amount:
				row["heads"][head] = flt(row["heads"].get(head, 0) + amount, 2)
		rows.append(row)
	return rows


def read_table(name, content) -> list[list]:
	if name.lower().endswith(".csv"):
		return list(csv.reader(io.StringIO(content.decode("utf-8-sig", errors="replace"))))
	if not name.lower().endswith((".xlsx", ".xlsm")):
		frappe.throw(_("Upload the report as an Excel (.xlsx) or CSV file."))
	from openpyxl import load_workbook

	try:
		book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
		return [list(row) for row in book.worksheets[0].iter_rows(values_only=True)]
	except Exception:
		frappe.throw(_("Couldn't open {0} as an Excel file.").format(name))


def key(header) -> str:
	return re.sub(r"[^a-z0-9]", "", text(header).lower())


def text(value) -> str:
	return "" if value is None else str(value).strip()


def head_name(header) -> str:
	words = re.sub(r"\(.*?\)", " ", text(header)).split()
	return HEAD_NAMES.get(key(header), " ".join(w.capitalize() for w in words)) or "Other Charges"


def money(value, row, column) -> float:
	if value in (None, ""):
		return 0
	if isinstance(value, int | float):
		return flt(value, 2)
	cleaned = re.sub(r"[₹,\s]", "", str(value))
	if re.fullmatch(r"-?\d+(\.\d+)?", cleaned):
		return flt(cleaned, 2)
	row["bad"].append(f"'{value}' under {column} is not an amount")
	return 0


def as_date(value) -> date | None:
	if isinstance(value, datetime):
		return value.date()
	if isinstance(value, date):
		return value
	m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", text(value).split(" ")[0])
	try:
		return date(int(m[3]), int(m[2]), int(m[1])) if m else getdate(text(value)) if text(value) else None
	except Exception:
		return None


# --- checking it --------------------------------------------------------------------------------


def plan(rows):
	"""Check every row against the students here and work out the bills, changing nothing.

	Returns the bills to make, errors that stop the import, and notes that don't (children who have
	left, students already brought over, current students the report has no row for).
	"""
	year = current_year()
	errors, notes = [], defaultdict(list)
	if not year:
		errors.append({"row": "", "name": "", "reason": _("No academic year covers today.")})
	start, _end = year_dates(year)
	students = {
		s.get(ADMISSION_FIELD): s
		for s in frappe.get_all(
			"Student",
			filters={ADMISSION_FIELD: ["in", [r["admission_no"] for r in rows] or [""]]},
			fields=["name", "student_name", "enabled", "customer", ADMISSION_FIELD],
		)
	}
	already = set(frappe.get_all(INVOICE, filters=imported_filters(year), pluck="student")) if year else set()

	seen, bills = {}, []
	for r in rows:
		where = {
			"row": r["row"],
			"name": r["name"],
			"admission_no": r["admission_no"],
			"entab_class": r["entab_class"],
		}
		if not r["admission_no"]:
			errors.append(where | {"reason": "No admission number"})
			continue
		if r["admission_no"] in seen:
			errors.append(
				where
				| {"reason": f"Admission number {r['admission_no']} is also on row {seen[r['admission_no']]}"}
			)
			continue
		seen[r["admission_no"]] = r["row"]
		if r["left"]:
			notes["left"].append(
				where
				| {
					"left_on": str(r["left_on"]) if r["left_on"] else None,
					"why": r["left_why"],
					"paid": r["paid"],
					"owed": r["balance"],
				}
			)
			continue
		if r["bad"]:
			errors.append(where | {"reason": "; ".join(r["bad"])})
			continue
		problem = sums_problem(r)
		if problem:
			errors.append(where | {"reason": problem})
			continue

		student = students.get(r["admission_no"])
		if not student:
			errors.append(
				where | {"reason": "Not a student here yet: bring them over on Student import first"}
			)
			continue
		if not student.enabled:
			notes["left_here"].append(where | {"owed": r["balance"]})
			continue
		if student.name in already:
			notes["already"].append(where)
			continue
		if r["net"] <= 0:
			notes["nothing"].append(where)
			continue
		posting = max(r["joined"] or start, start) if start else None
		bills.append(
			where
			| {
				"student": student.name,
				"posting_date": str(posting) if posting else None,
				"heads": r["heads"],
				**{k: r[k] for k in ("due", "concession", "net", "paid", "balance")},
			}
		)

	if year:
		in_file = {r["admission_no"] for r in rows}
		billed = already | {b["student"] for b in bills}
		for s in frappe.get_all(
			"Student",
			filters={"enabled": 1},
			fields=["name", "student_name", ADMISSION_FIELD],
			order_by=ADMISSION_FIELD,
		):
			if s.get(ADMISSION_FIELD) not in in_file and s.name not in billed:
				notes["not_in_file"].append(
					{"student": s.name, "name": s.student_name, "admission_no": s.get(ADMISSION_FIELD)}
				)
	return {"year": year, "bills": bills, "errors": errors, "notes": dict(notes)}


def sums_problem(r) -> str | None:
	"""Entab's columns must add up, or the bill here wouldn't match what Entab says is owed."""
	if any(r[k] < 0 for k in ("due", "concession", "paid", "balance")) or any(
		a < 0 for a in r["heads"].values()
	):
		return "A negative amount"
	if abs(sum(r["heads"].values()) - r["due"]) > TOLERANCE:
		return f"The fee heads add up to {sum(r['heads'].values()):,.0f}, not the Due Amount {r['due']:,.0f}"
	if abs(r["due"] - r["concession"] - r["net"]) > TOLERANCE:
		return "Due Amount less Con Amount is not the Net Amount"
	if abs(r["net"] - r["paid"] - r["balance"]) > TOLERANCE:
		return "Net Amount less Paid Amount is not the Balance Amount"
	return None


def summarise(result):
	"""The preview: totals, by class and by fee head, and the lists to look at."""
	from greendot.dashboard import class_order
	from greendot.parent_home import current_classes

	bills = result["bills"]
	classes = current_classes([b["student"] for b in bills])
	by_class = defaultdict(list)
	for b in bills:
		by_class[classes.get(b["student"], {}).get("group") or ""].append(b)
	order = class_order([g for g in by_class if g])
	heads = defaultdict(lambda: {"students": 0, "amount": 0})
	for b in bills:
		for head, amount in b["heads"].items():
			heads[head]["students"] += 1
			heads[head]["amount"] += amount
	notes = result["notes"]
	left = notes.get("left", [])
	return {
		"year": result["year"],
		"errors": result["errors"],
		"students": len(bills),
		"totals": totals(bills),
		"classes": [
			{
				"label": classes.get(members[0]["student"], {}).get("label") or "No class this year",
				"students": len(members),
				**totals(members),
			}
			for _group, members in sorted(by_class.items(), key=lambda kv: order.get(kv[0], 999))
		],
		"heads": [{"head": h, **v} for h, v in sorted(heads.items(), key=lambda kv: -kv[1]["amount"])],
		"left": sorted(left, key=lambda r: r["left_on"] or ""),
		"left_owed": sum(r["owed"] for r in left),
		"left_here": notes.get("left_here", []),
		"already": len(notes.get("already", [])),
		"nothing": notes.get("nothing", []),
		"not_in_file": notes.get("not_in_file", []),
	}


def totals(items) -> dict:
	return {k: sum(flt(i[k]) for i in items) for k in ("due", "concession", "net", "paid", "balance")}


# --- the bills ----------------------------------------------------------------------------------


def run_import(bills, year, paid_on, due_on):
	"""Make each student's bill (and what they paid in Entab), committing after each one."""
	failures, done = [], 0
	set_progress(kind="import", state="running", done=0, total=len(bills), failures=[])
	try:
		accounts = setup_accounts({h for b in bills for h in b["heads"]})
		already = set(frappe.get_all(INVOICE, filters=imported_filters(year), pluck="student"))
		for b in bills:
			if b["student"] not in already:
				frappe.db.savepoint("bill")
				try:
					make_bill(b, year, getdate(paid_on), getdate(due_on), accounts)
					already.add(b["student"])
				except Exception as e:
					frappe.db.rollback(save_point="bill")
					failures.append(
						{k: b[k] for k in ("name", "admission_no", "entab_class")}
						| {"reason": strip_message(e)}
					)
			done += 1
			frappe.db.commit()
			set_progress(kind="import", state="running", done=done, total=len(bills), failures=failures)
		set_progress(kind="import", state="done", done=done, total=len(bills), failures=failures)
	except Exception as e:
		frappe.db.rollback()
		set_progress(
			kind="import",
			state="failed",
			done=done,
			total=len(bills),
			failures=failures,
			error=strip_message(e),
		)
		raise


def setup_accounts(heads) -> dict:
	"""The company's accounts for the bills, and a Fee Category (with its Item) for each fee head."""
	company = frappe.defaults.get_global_default("company") or frappe.db.get_value("Company", {}, "name")
	if not company:
		frappe.throw(_("Set up the school's company in Desk first."))
	info = frappe.get_cached_value(
		"Company", company, ["default_receivable_account", "cost_center", "abbr"], as_dict=True
	)
	income = ledger(
		company, FEE_INCOME, root_type="Income", group_name="Direct Income", account_type="Income Account"
	)
	entab = ledger(
		company, ENTAB_LEDGER, root_type="Asset", group_name="Temporary Accounts", account_type="Temporary"
	)
	items = {}
	for head in heads:
		if not frappe.db.exists("Fee Category", head):
			doc = frappe.get_doc(
				{
					"doctype": "Fee Category",
					"category_name": head,
					"item_defaults": [{"company": company, "income_account": income}],
				}
			)
			doc.flags.ignore_permissions = True
			doc.insert()
		items[head] = frappe.db.get_value("Fee Category", head, "item") or head
	ensure_student_customer_group()
	frappe.db.commit()
	return {
		"company": company,
		"receivable": info.default_receivable_account,
		"cost_center": info.cost_center,
		"income": income,
		"entab": entab,
		"items": items,
	}


def ledger(company, name, root_type, group_name, account_type) -> str:
	"""The company's ledger called `name`, made under `group_name` (or the first group of its kind)."""
	found = frappe.db.get_value("Account", {"company": company, "account_name": name, "is_group": 0}, "name")
	if found:
		return found
	parent = frappe.db.get_value(
		"Account", {"company": company, "account_name": group_name, "is_group": 1}, "name"
	) or frappe.db.get_value(
		"Account", {"company": company, "root_type": root_type, "is_group": 1}, "name", order_by="lft desc"
	)
	doc = frappe.get_doc(
		{
			"doctype": "Account",
			"account_name": name,
			"parent_account": parent,
			"company": company,
			"account_type": account_type,
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	return doc.name


def make_bill(b, year, paid_on, due_on, accounts):
	student = frappe.get_doc("Student", b["student"])
	if not student.customer:
		student.set_missing_customer_details()
	customer = frappe.db.get_value("Student", student.name, "customer")
	posting = getdate(b["posting_date"])

	si = frappe.new_doc(INVOICE)
	si.update(
		{
			"company": accounts["company"],
			"customer": customer,
			"student": student.name,
			"posting_date": posting,
			"set_posting_time": 1,
			"due_date": max(due_on, posting),
			"debit_to": accounts["receivable"],
			"ignore_pricing_rule": 1,
			"disable_rounded_total": 1,
			"remarks": f"{ENTAB_MARK}: {year} fees for {b['name']} ({b['admission_no']}, {b['entab_class']}). "
			f"Entab: due {b['due']:,.0f}, concession {b['concession']:,.0f}, paid {b['paid']:,.0f}, "
			f"balance {b['balance']:,.0f}.",
		}
	)
	for head, amount in b["heads"].items():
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
	if b["concession"]:
		si.apply_discount_on = "Net Total"
		si.discount_amount = b["concession"]
	si.set("taxes", [])
	si.taxes_and_charges = None
	si.flags.ignore_permissions = True
	si.insert()
	if abs(flt(si.grand_total) - b["net"]) > TOLERANCE:
		frappe.throw(f"The bill came to {si.grand_total:,.0f}, not Entab's {b['net']:,.0f}")
	si.submit()

	if b["paid"]:
		je = frappe.new_doc("Journal Entry")
		je.update(
			{
				"voucher_type": "Journal Entry",
				"company": accounts["company"],
				"posting_date": max(paid_on, posting),
				"user_remark": f"{ENTAB_MARK}: paid in Entab by {paid_on:%d-%m-%Y}, {year} fees for "
				f"{b['name']} ({b['admission_no']}).",
			}
		)
		je.append(
			"accounts",
			{
				"account": si.debit_to,
				"party_type": "Customer",
				"party": customer,
				"credit_in_account_currency": b["paid"],
				"reference_type": INVOICE,
				"reference_name": si.name,
				"cost_center": accounts["cost_center"],
			},
		)
		je.append(
			"accounts",
			{
				"account": accounts["entab"],
				"debit_in_account_currency": b["paid"],
				"cost_center": accounts["cost_center"],
			},
		)
		je.flags.ignore_permissions = True
		je.insert()
		je.submit()


# --- what has been brought over, and taking it away again ------------------------------------


def year_dates(year) -> tuple[date | None, date | None]:
	if not year:
		return None, None
	start, end = frappe.db.get_value("Academic Year", year, ["year_start_date", "year_end_date"]) or (
		None,
		None,
	)
	return (getdate(start) if start else None), (getdate(end) if end else None)


def imported_filters(year) -> dict:
	start, end = year_dates(year)
	return {
		"docstatus": 1,
		"remarks": ["like", ENTAB_MARK + ":%"],
		"posting_date": ["between", [start, end]],
		"student": ["is", "set"],
	}


def imported_bills(year) -> list[str]:
	return frappe.get_all(INVOICE, filters=imported_filters(year), pluck="name") if year else []


def paid_here(bills) -> set:
	"""The bills with a receipt from the fee counter (not just the Entab payment)."""
	return set(
		frappe.get_all(
			"Payment Entry Reference",
			filters={"reference_doctype": INVOICE, "reference_name": ["in", bills or [""]], "docstatus": 1},
			pluck="reference_name",
		)
	)


def brought_over(year) -> dict | None:
	bills = imported_bills(year)
	if not bills:
		return None
	total, owed = frappe.db.sql(
		f"select sum(grand_total), sum(outstanding_amount) from `tab{INVOICE}` where name in %(bills)s",
		{"bills": tuple(bills)},
	)[0]
	return {
		"students": len(bills),
		"total": flt(total),
		"owed": flt(owed),
		"paid_in_entab": paid_in_entab(*year_dates(year)),
		"paid_here": len(paid_here(bills)),
	}


def entab_journals(bills) -> list:
	"""The Journal Entries that record what was paid in Entab against these bills."""
	return frappe.get_all(
		"Journal Entry Account",
		filters={
			"parenttype": "Journal Entry",
			"reference_type": INVOICE,
			"reference_name": ["in", bills or [""]],
			"docstatus": 1,
		},
		fields=["parent", "reference_name", "credit_in_account_currency as amount"],
	)


def paid_in_entab(start, end) -> float:
	"""What was paid in Entab, as brought over, for bills between these dates."""
	return flt(
		frappe.db.sql(
			f"""select sum(jea.credit_in_account_currency - jea.debit_in_account_currency)
			from `tabJournal Entry Account` jea join `tabJournal Entry` je on je.name = jea.parent
			where je.docstatus = 1 and je.user_remark like %(mark)s and je.posting_date between %(start)s and %(end)s
				and jea.reference_type = '{INVOICE}'""",
			{"mark": ENTAB_MARK + ":%", "start": start, "end": end},
		)[0][0]
	)


def run_remove(year):
	"""Cancel the brought-over bills and their Entab payments, one student at a time."""
	bills = imported_bills(year)
	keep = paid_here(bills)
	failures, done, kept = [], 0, 0
	set_progress(kind="remove", state="running", done=0, total=len(bills), failures=[])
	try:
		journals = defaultdict(set)
		for j in entab_journals(bills):
			journals[j.reference_name].add(j.parent)
		for bill in bills:
			if bill in keep:
				kept += 1
			else:
				frappe.db.savepoint("bill")
				try:
					for name in journals[bill]:
						remark = frappe.db.get_value("Journal Entry", name, "user_remark") or ""
						if remark.startswith(ENTAB_MARK):
							cancel("Journal Entry", name)
					cancel(INVOICE, bill)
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


def cancel(doctype, name):
	"""Cancelled, not deleted: ERPNext keeps cancelled accounting entries, and so does Desk."""
	doc = frappe.get_doc(doctype, name)
	doc.flags.ignore_permissions = True
	doc.cancel()


def set_progress(**state):
	frappe.cache.set_value(PROGRESS_KEY, state | {"at": time.time()}, expires_in_sec=7 * 24 * 3600)
