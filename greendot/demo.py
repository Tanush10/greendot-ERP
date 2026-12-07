# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Phase 1 prototype data: one class (Grade 5-A) walked through admission, fees and attendance.

Run on a fresh dev site:
	bench --site greendot.localhost execute greendot.demo.setup_demo

On a site without a terminal (Frappe Cloud), log in as a System Manager, open the browser console
on any /desk page and run:
	frappe.call("greendot.demo.load_demo")

Everything here is dummy data (example.com emails, fake phone numbers). It refuses to run on a site
that already has students, so it cannot mix into real records. Never run it on production.
"""

import random
from unittest.mock import patch

import frappe
from frappe.utils import add_days, flt, getdate, today

from greendot.attendance import CLASS_TEACHER_FIELD, TEACHER_ROLE
from greendot.install import setup_site
from greendot.logins import make_guardian_login, make_phone_user
from greendot.school_structure import create_school_structure, group_name, program_name

COMPANY = "Green Dot International School"
ABBR = "GDIS"
ACADEMIC_YEAR = "2026-27"
YEAR_START, YEAR_END = "2026-04-01", "2027-03-31"
TERMS = [("Term 1", "2026-04-01", "2026-09-30"), ("Term 2", "2026-10-01", "2027-03-31")]
# The demo class sits inside Green Dot's real structure (see school_structure.py).
PROGRAM = program_name(5)
BATCH = "A"
GROUP = group_name(5, BATCH, ACADEMIC_YEAR)
COURSES = ["English", "Hindi", "Mathematics", "Science", "Social Studies", "Computer Science"]
# Per-term fee components for Grade 5 (dummy amounts in INR).
FEES = [("Tuition Fee", 36000), ("Annual Charges", 8000), ("Computer Lab Fee", 3000)]
# Demo logins use the same fake number range as the guardians (+91 90000 NNNNN).
TEACHER = ("Meena Krishnan", "9000099001")
CLASS_SIZE = 20
ENROLLED = 18  # the other applicants stay in the admission pipeline

FIRST_NAMES = [
	("Aarav", "Male"),
	("Vihaan", "Male"),
	("Arjun", "Male"),
	("Reyansh", "Male"),
	("Sai", "Male"),
	("Ishaan", "Male"),
	("Kabir", "Male"),
	("Advik", "Male"),
	("Rudra", "Male"),
	("Dhruv", "Male"),
	("Aadhya", "Female"),
	("Ananya", "Female"),
	("Diya", "Female"),
	("Saanvi", "Female"),
	("Myra", "Female"),
	("Kiara", "Female"),
	("Navya", "Female"),
	("Ira", "Female"),
	("Meera", "Female"),
	("Tara", "Female"),
]
LAST_NAMES = ["Reddy", "Rao", "Sharma", "Iyer", "Naidu", "Kumar", "Patel", "Menon", "Gupta", "Varma"]
FATHER_NAMES = [
	"Suresh",
	"Ramesh",
	"Vikram",
	"Anil",
	"Prakash",
	"Rajesh",
	"Kiran",
	"Mahesh",
	"Srinivas",
	"Ravi",
]
MOTHER_NAMES = ["Lakshmi", "Priya", "Kavya", "Sunita", "Anjali", "Deepa", "Swathi", "Padma", "Radha", "Neha"]


@frappe.whitelist(methods=["POST"])
def load_demo():
	"""Queue the demo from the browser, for sites with no terminal. System Managers only."""
	frappe.only_for("System Manager")
	check_site_is_empty()
	frappe.enqueue(
		"greendot.demo.setup_demo",
		queue="long",
		timeout=1800,
		job_id="greendot-demo",
		deduplicate=True,
		notify_user=frappe.session.user,
	)
	return "Loading demo data in the background. You'll get a message when it is done (about a minute)."


def check_site_is_empty():
	if frappe.db.count("Student"):
		frappe.throw(
			"This site already has students (the demo is loaded, or this is real data). "
			"The demo only runs on a site with no students."
		)


def setup_demo(notify_user=None):
	try:
		check_site_is_empty()
	except frappe.ValidationError as e:
		print(e)
		return

	random.seed(42)
	setup_site()
	ensure_company()
	make_holiday_list()
	configure_education_settings()
	make_academic_calendar()
	make_program()
	applicants = make_applicants()
	students = [admit(a) for a in applicants[:ENROLLED]]
	make_student_group(students)
	fee_structure = make_fee_structure()
	invoices = make_term_fee_schedule(fee_structure)
	paid = collect_payments(invoices)
	days = mark_attendance(students)
	logins = make_demo_logins(applicants[0])
	frappe.db.commit()

	summary = (
		f"Loaded demo for {GROUP} ({COMPANY}):\n"
		f"  {len(applicants)} applicants, {len(students)} admitted and enrolled\n"
		f"  {len(invoices)} Term 1 fee invoices, {paid} with payments recorded\n"
		f"  attendance for {days} school days\n"
		"Phone logins (mobile number + temporary password):\n"
		+ "\n".join(f"  {who}: {mobile} / {password}" for who, mobile, password in logins)
	)
	print(summary)
	if notify_user:
		frappe.publish_realtime(
			"msgprint",
			{"title": "Demo data loaded", "message": summary.replace("\n", "<br>")},
			user=notify_user,
		)


# --- company and settings ---------------------------------------------------------------------


def ensure_company():
	"""Use the site's company if the setup wizard was already done in the browser; else run it."""
	global COMPANY, ABBR

	if frappe.is_setup_complete():
		company = frappe.defaults.get_global_default("company") or frappe.db.get_value("Company", {})
		if not company:
			frappe.throw("Setup is complete but no company exists.")
		COMPANY, ABBR = company, frappe.db.get_value("Company", company, "abbr")
		return

	from frappe.desk.page.setup_wizard.setup_wizard import setup_complete

	result = setup_complete(
		{
			"language": "English",
			"country": "India",
			"timezone": "Asia/Kolkata",
			"currency": "INR",
			"company_name": COMPANY,
			"company_abbr": ABBR,
			"chart_of_accounts": "Standard",
			"fy_start_date": YEAR_START,
			"fy_end_date": YEAR_END,
		}
	)
	if (result or {}).get("status") != "ok":
		frappe.throw(f"Setup wizard failed: {result}")
	frappe.db.commit()


def make_holiday_list():
	"""Weekends plus national holidays. The real list (festivals, breaks) comes from the school in Phase 0."""
	name = f"Green Dot {ACADEMIC_YEAR}"
	if not frappe.db.exists("Holiday List", name):
		holidays = [
			("2026-08-15", "Independence Day"),
			("2026-10-02", "Gandhi Jayanti"),
			("2027-01-26", "Republic Day"),
		]
		day, end = getdate(YEAR_START), getdate(YEAR_END)
		while day <= end:
			if day.weekday() >= 5 and day not in {getdate(d) for d, _ in holidays}:
				holidays.append((day, day.strftime("%A")))
			day = add_days(day, 1)
		frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": name,
				"from_date": YEAR_START,
				"to_date": YEAR_END,
				"holidays": [
					{"holiday_date": d, "description": desc, "weekly_off": desc in ("Saturday", "Sunday")}
					for d, desc in holidays
				],
			}
		).insert()
	frappe.db.set_value("Company", COMPANY, "default_holiday_list", name)
	return name


def configure_education_settings():
	settings = frappe.get_single("Education Settings")
	# Students are children: no portal logins for them; parents get access via Guardian later.
	settings.user_creation_skip = 1
	settings.auto_submit_sales_invoice = 1
	settings.school_college_name_abbreviation = ABBR
	settings.save()


# --- academics --------------------------------------------------------------------------------


def make_academic_calendar():
	get_or_insert(
		"Academic Year",
		ACADEMIC_YEAR,
		year_start_date=YEAR_START,
		year_end_date=YEAR_END,
		academic_year_name=ACADEMIC_YEAR,
	)
	for term, start, end in TERMS:
		get_or_insert(
			"Academic Term",
			f"{ACADEMIC_YEAR} ({term})",
			academic_year=ACADEMIC_YEAR,
			term_name=term,
			term_start_date=start,
			term_end_date=end,
		)
	settings = frappe.get_single("Education Settings")
	settings.current_academic_year = ACADEMIC_YEAR
	settings.current_academic_term = current_term()
	settings.save()


def current_term():
	d = getdate(today())
	for term, start, end in TERMS:
		if getdate(start) <= d <= getdate(end):
			return f"{ACADEMIC_YEAR} ({term})"
	return f"{ACADEMIC_YEAR} ({TERMS[0][0]})"


def make_program():
	"""All grades and sections, plus dummy subjects for the demo grade (real subjects come later)."""
	create_school_structure(ACADEMIC_YEAR)
	for course in COURSES:
		get_or_insert("Course", course, course_name=course)
	program = frappe.get_doc("Program", PROGRAM)
	if not program.courses:
		for c in COURSES:
			program.append("courses", {"course": c, "course_name": c, "required": 1})
		program.save()


# --- admission --------------------------------------------------------------------------------


def make_applicants():
	applicants = []
	for i, (first, gender) in enumerate(FIRST_NAMES[:CLASS_SIZE]):
		family = i % len(LAST_NAMES)
		last = LAST_NAMES[family]
		father = make_guardian(f"{FATHER_NAMES[family]} {last}", "Male", i * 2)
		mother = make_guardian(f"{MOTHER_NAMES[family]} {last}", "Female", i * 2 + 1)
		applicant = frappe.get_doc(
			{
				"doctype": "Student Applicant",
				"first_name": first,
				"last_name": last,
				"gender": gender,
				"date_of_birth": f"2016-{(i % 12) + 1:02d}-{(i % 27) + 1:02d}",
				"program": PROGRAM,
				"academic_year": ACADEMIC_YEAR,
				"academic_term": f"{ACADEMIC_YEAR} ({TERMS[0][0]})",
				"application_date": "2026-03-01",
				"student_email_id": f"{first.lower()}.{last.lower()}{i}@example.com",
				"nationality": "Indian",
				"city": "Bengaluru",
				"state": "Karnataka",
				"country": "India",
				"guardians": [
					{"guardian": father.name, "guardian_name": father.guardian_name, "relation": "Father"},
					{"guardian": mother.name, "guardian_name": mother.guardian_name, "relation": "Mother"},
				],
			}
		).insert()
		applicants.append(applicant)
	return applicants


def make_guardian(name, gender, n):
	return frappe.get_doc(
		{
			"doctype": "Guardian",
			"guardian_name": name,
			"gender": gender,
			"email_address": f"guardian{n}@example.com",
			"mobile_number": f"+91 90000 {n:05d}",
		}
	).insert()


def admit(applicant):
	"""Approve an applicant and enrol them the way the office would from the Applicant form."""
	from education.education.api import enroll_student

	applicant.reload()
	applicant.application_status = "Approved"
	applicant.save()

	enrollment = enroll_student(applicant.name)
	enrollment.enrollment_date = "2026-04-01"
	enrollment.student_batch_name = BATCH
	enrollment.submit()
	return enrollment.student


def make_student_group(students):
	group = frappe.get_doc("Student Group", GROUP)  # created by create_school_structure
	for i, student in enumerate(students):
		group.append("students", {"student": student, "group_roll_number": i + 1})
	group.save()


# --- fees -------------------------------------------------------------------------------------


def make_fee_structure():
	# Look accounts up rather than build their names: a numbered chart of accounts prefixes them.
	company = frappe.get_cached_doc("Company", COMPANY)
	direct_income = frappe.db.get_value(
		"Account", {"company": COMPANY, "account_name": "Direct Income", "is_group": 1}
	)
	income_account = frappe.db.get_value("Account", {"company": COMPANY, "account_name": "Fee Income"}) or (
		frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": "Fee Income",
				"parent_account": direct_income,
				"company": COMPANY,
				"account_type": "Income Account",
			}
		)
		.insert()
		.name
	)
	for category, _amount in FEES:
		get_or_insert(
			"Fee Category",
			category,
			category_name=category,
			item_defaults=[{"company": COMPANY, "income_account": income_account}],
		)

	structure = frappe.get_doc(
		{
			"doctype": "Fee Structure",
			"program": PROGRAM,
			"academic_year": ACADEMIC_YEAR,
			"academic_term": f"{ACADEMIC_YEAR} ({TERMS[0][0]})",
			"company": COMPANY,
			"receivable_account": company.default_receivable_account,
			"cost_center": company.cost_center,
			"components": [{"fees_category": c, "amount": a} for c, a in FEES],
		}
	).insert()
	structure.submit()
	return structure


def make_term_fee_schedule(structure):
	from education.education.doctype.fee_schedule import fee_schedule as fee_schedule_module
	from education.education.doctype.fee_structure.fee_structure import make_term_wise_fee_schedule

	# Same mapping the office gets from "Create Fee Schedule" on the Fee Structure.
	schedule = make_term_wise_fee_schedule(structure.name)
	schedule.naming_series = "EDU-FSH-.YYYY.-"
	schedule.posting_date = "2026-04-01"
	schedule.due_date = "2026-04-15"
	schedule.append("student_groups", {"student_group": GROUP})
	schedule.insert()
	schedule.submit()  # status: Invoice Pending

	# "Create Sales Invoice" button. Over 10 students it normally runs as a background job; run that
	# job inline here so the demo is complete in one command, even without a worker running.
	def run_now(method, **kwargs):
		kwargs = {k: v for k, v in kwargs.items() if k not in ("queue", "timeout", "event")}
		return method(**kwargs)

	with patch.object(fee_schedule_module, "enqueue", run_now):
		schedule.create_fees()

	schedule.reload()
	if schedule.status != "Invoice Created":
		frappe.throw(f"Fee schedule {schedule.name} failed: {schedule.status} {schedule.error_log or ''}")
	return frappe.get_all(
		"Sales Invoice", filters={"fee_schedule": schedule.name, "docstatus": 1}, pluck="name"
	)


def collect_payments(invoices):
	"""Most families pay in full, a few pay part, a few have not paid yet."""
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	paid = 0
	for i, invoice in enumerate(invoices):
		share = 1.0 if i % 6 not in (4, 5) else (0.5 if i % 6 == 4 else 0)
		if not share:
			continue
		pe = get_payment_entry("Sales Invoice", invoice)
		pe.posting_date = add_days("2026-04-01", i % 14)
		pe.mode_of_payment = "Cash"
		amount = flt(pe.paid_amount * share)
		pe.paid_amount = pe.received_amount = amount
		pe.references[0].allocated_amount = amount
		pe.reference_no = f"DEMO-{i + 1:03d}"
		pe.reference_date = pe.posting_date
		pe.insert()
		pe.submit()
		paid += 1
	return paid


# --- attendance -------------------------------------------------------------------------------


def mark_attendance(students, school_days=10):
	"""Mark the `school_days` working days before today, about 92% present.

	Today is left unmarked so the class teacher can tick it live in the demo.
	"""
	holiday_list = frappe.db.get_value("Company", COMPANY, "default_holiday_list")
	holidays = set(frappe.get_all("Holiday", filters={"parent": holiday_list}, pluck="holiday_date"))
	day, marked = getdate(add_days(today(), -1)), 0
	while marked < school_days:
		if day not in holidays:
			for student in students:
				roll = random.random()
				status = "Present" if roll < 0.92 else ("Absent" if roll < 0.98 else "Leave")
				frappe.get_doc(
					{
						"doctype": "Student Attendance",
						"student": student,
						"student_group": GROUP,
						"date": day,
						"status": status,
					}
				).submit()
			marked += 1
		day = add_days(day, -1)
	return marked


# --- logins -----------------------------------------------------------------------------------


def make_demo_logins(applicant):
	"""A class teacher and one parent, both logging in with their phone number (see logins.py).

	The teacher is Grade 5-A's class teacher, so they can mark its attendance at /attendance.
	"""
	name, mobile = TEACHER
	teacher, teacher_password = make_phone_user(name, mobile, [TEACHER_ROLE])
	frappe.db.set_value("Student Group", GROUP, CLASS_TEACHER_FIELD, teacher.name)
	father = applicant.guardians[0].guardian
	parent, parent_password = make_guardian_login(father)
	return [
		(f"Class teacher {teacher.full_name}", teacher.mobile_no, teacher_password),
		(f"Parent {parent.full_name}", parent.mobile_no, parent_password),
	]


# --- helpers ----------------------------------------------------------------------------------


def get_or_insert(doctype, name, **fields):
	if frappe.db.exists(doctype, name):
		return frappe.get_doc(doctype, name)
	return frappe.get_doc({"doctype": doctype, **fields}).insert()
