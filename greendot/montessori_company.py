# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori keeps its own books: a company of its own in ERPNext.

The school said (December 2026) that Montessori's fees and accounts are a separate company. Every
migrate (install.after_migrate) makes sure of it, so nobody has to set it up in Desk:
- the company "Green Dot Montessori" (abbreviation GDM) is made once the school's own company exists,
  with the same country, currency, chart of accounts and holiday list (the branches close on the
  school's holidays), and the fee counter's Cash, Cheque, UPI and Online get accounts in it;
- Montessori staff (Employees ticked gd_montessori) still in the school's company move to it, with
  their attendance;
- each of the branches' bank accounts (BANKS, from the school's list of December 2026) becomes a
  bank ledger, and each branch gets its bank as "Fees paid into", so the fee counter puts a branch's
  cheque, UPI and online fees into its own bank. A branch whose "Fees paid into" is already set (or
  changed in Desk) keeps it.

New Montessori staff, fee bills and receipts go to it from then on (montessori_staff.company()). Bills
already brought in from the workbook in the school's books move when the workbook is brought in again
(montessori_fee_import.py), except any paid at a counter since.
"""

import frappe

from greendot.montessori_staff import MONTESSORI_COMPANY, STAFF_FLAG

ABBREVIATIONS = ("GDM", "GDMS", "GDMONT")
BANK_FIELD = "gd_bank_account"  # Branch: the ledger its non-cash fees go into
# Green Dot Montessori's bank accounts, all in the name of Green Dot Educational Trust, and the
# branches that collect into each. The ledger is named with the account number's last four digits;
# the full number is kept off the code (it can go on the Bank Account record in Desk).
BANKS = (
	{
		"bank": "ICICI Bank",
		"ifsc": "ICIC0004378",
		"last4": "0242",
		"type": "Savings",
		"branches": ("Bidaraguppe", "Marsur"),
	},
	{
		"bank": "HDFC Bank",
		"ifsc": "HDFC0009207",
		"last4": "4303",
		"type": "Current",
		"branches": ("RK", "Chandapura", "Anekal"),
	},
	{
		"bank": "Union Bank of India",
		"ifsc": "UBIN0912280",
		"last4": "8529",
		"type": "Current",
		"branches": ("AECS",),
	},
	{
		"bank": "Punjab National Bank",
		"ifsc": "PUNB0215410",
		"last4": "0036",
		"type": "Savings",
		"branches": ("Bellendur",),
	},
)


def school_company() -> str | None:
	"""The International School's company: the default one, or the first that isn't Montessori's."""
	name = frappe.defaults.get_global_default("company")
	if name and name != MONTESSORI_COMPANY and frappe.db.exists("Company", name):
		return name
	others = frappe.get_all("Company", filters={"name": ["!=", MONTESSORI_COMPANY]}, pluck="name", limit=1)
	return others[0] if others else None


def setup():
	"""Make the company if it is missing, and move Montessori staff into it. Safe to repeat."""
	if ensure_company():
		move_staff()
		setup_banks()


def ensure_company() -> str | None:
	if frappe.db.exists("Company", MONTESSORI_COMPANY):
		return MONTESSORI_COMPANY
	school = school_company()
	if not school:
		return None  # the setup wizard hasn't made the school's company yet; the next migrate will
	like = frappe.get_cached_value(
		"Company",
		school,
		["country", "default_currency", "chart_of_accounts", "default_holiday_list"],
		as_dict=True,
	)
	taken = set(frappe.get_all("Company", pluck="abbr"))
	abbr = next((a for a in ABBREVIATIONS if a not in taken), None)
	if not abbr:
		return None
	doc = frappe.get_doc(
		{
			"doctype": "Company",
			"company_name": MONTESSORI_COMPANY,
			"abbr": abbr,
			"country": like.country or "India",
			"default_currency": like.default_currency or "INR",
			"create_chart_of_accounts_based_on": "Standard Template",
			"chart_of_accounts": like.chart_of_accounts or "Standard",
			"default_holiday_list": like.default_holiday_list,
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	add_to_fiscal_years(doc.name, school)

	from greendot.fee_counter import setup_payment_modes

	setup_payment_modes(doc.name)
	return doc.name


def add_to_fiscal_years(name, school):
	"""A fiscal year limited to named companies, the school's among them, covers Montessori's too."""
	for year in frappe.get_all("Fiscal Year Company", filters={"company": school}, pluck="parent"):
		if not frappe.db.exists("Fiscal Year Company", {"parent": year, "company": name}):
			doc = frappe.get_doc("Fiscal Year", year)
			doc.append("companies", {"company": name})
			doc.flags.ignore_permissions = True
			doc.save()


def move_staff():
	"""Montessori staff on the school's company move to Montessori's, with their attendance."""
	staff = frappe.get_all(
		"Employee",
		filters={STAFF_FLAG: 1, "company": ["!=", MONTESSORI_COMPANY]},
		fields=["name", "department"],
	)
	for e in staff:
		department = None
		if e.department:
			# Departments belong to a company: use the one of the same name in Montessori's, if any
			title = frappe.db.get_value("Department", e.department, "department_name")
			department = frappe.db.get_value(
				"Department", {"department_name": title, "company": MONTESSORI_COMPANY}, "name"
			)
		frappe.db.set_value(
			"Employee",
			e.name,
			{"company": MONTESSORI_COMPANY, "department": department, "payroll_cost_center": None},
			update_modified=False,
		)
		frappe.db.set_value(
			"Attendance",
			{"employee": e.name, "company": ["!=", MONTESSORI_COMPANY]},
			{"company": MONTESSORI_COMPANY, "department": department},
			update_modified=False,
		)


# --- the branches' bank accounts -----------------------------------------------------------------


def setup_banks():
	"""A bank ledger for each of BANKS, and each branch's "Fees paid into". Safe to repeat; also run by
	the Montessori import once it has made the branches."""
	if not frappe.db.exists("Company", MONTESSORI_COMPANY):
		return
	from greendot.calendar_load import match_branch

	branches = frappe.get_all("Branch", filters={"gd_montessori": 1}, fields=["name", BANK_FIELD])
	for bank in BANKS:
		ledger = bank_ledger(bank)
		bank_account(bank, ledger)
		for wanted in bank["branches"]:
			found = match_branch(wanted, [b.name for b in branches])
			current = next((b.get(BANK_FIELD) for b in branches if b.name == found), None)
			if found and not current:
				frappe.db.set_value("Branch", found, BANK_FIELD, ledger, update_modified=False)


def bank_ledger(bank) -> str:
	name = f"{bank['bank']} {bank['last4']}"
	found = frappe.db.get_value("Account", {"company": MONTESSORI_COMPANY, "account_name": name}, "name")
	if found:
		return found
	group = frappe.db.get_value(
		"Account",
		{"company": MONTESSORI_COMPANY, "account_type": "Bank", "is_group": 1},
		"name",
		order_by="lft asc",
	)
	doc = frappe.get_doc(
		{
			"doctype": "Account",
			"account_name": name,
			"company": MONTESSORI_COMPANY,
			"parent_account": group,
			"account_type": "Bank",
			"is_group": 0,
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	return doc.name


def bank_account(bank, ledger):
	"""ERPNext's Bank Account record for the ledger (bank, IFSC), for reconciling statements later."""
	if frappe.db.exists("Bank Account", {"account": ledger}):
		return
	if not frappe.db.exists("Bank", bank["bank"]):
		frappe.get_doc({"doctype": "Bank", "bank_name": bank["bank"]}).insert(ignore_permissions=True)
	doc = frappe.get_doc(
		{
			"doctype": "Bank Account",
			"account_name": f"Green Dot Educational Trust {bank['last4']}",
			"bank": bank["bank"],
			"account": ledger,
			"company": MONTESSORI_COMPANY,
			"is_company_account": 1,
			"branch_code": bank["ifsc"],
		}
	)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.insert()
