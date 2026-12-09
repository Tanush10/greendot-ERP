# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori keeps its own books: a company of its own in ERPNext.

The school said (December 2026) that Montessori's fees and accounts are a separate company. Every
migrate (install.after_migrate) makes sure of it, so nobody has to set it up in Desk:
- the company "Green Dot Montessori" (abbreviation GDM) is made once the school's own company exists,
  with the same country, currency, chart of accounts and holiday list (the branches close on the
  school's holidays), and the fee counter's Cash, Cheque, UPI and Online get accounts in it;
- Montessori staff (Employees ticked gd_montessori) still in the school's company move to it, with
  their attendance.

New Montessori staff, fee bills and receipts go to it from then on (montessori_staff.company()). Bills
already brought in from the workbook in the school's books move when the workbook is brought in again
(montessori_fee_import.py), except any paid at a counter since.
"""

import frappe

from greendot.montessori_staff import MONTESSORI_COMPANY, STAFF_FLAG

ABBREVIATIONS = ("GDM", "GDMS", "GDMONT")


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
