# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Import students from Entab's class-wise student export, at /student-import.

Entab exports one class at a time as CSV, with the columns Adm No, Roll No, Student Name, Class,
Date Of Birth, SMSNo, Gender and Status. All the class files are uploaded together. Then:

- Each current (Active) student becomes a Student, enrolled for this academic year in their class
  (a Program Enrollment) and listed in the class's Student Group with a roll number.
- Students who left (TC, Dropout) become a disabled Student with the reason, so their records stay.
- Each parent mobile number (SMSNo) becomes one Guardian, shared by brothers and sisters. Entab's
  export has no parent names, so the Guardian is called "Parent of <children>" until the office
  adds the real names. Parents get a login when the office gives them one (the password box on
  /staff-logins), so no unsent passwords pile up.

Roll numbers: Entab's are kept when every current student in the class has a different one above
0. Otherwise (the Montessori classes, mostly) the class is numbered alphabetically from 1.

Uploading shows a preview and changes nothing. The import then runs in the background, class by
class, and is safe to run again: a student whose admission number is already here is not added twice.
"""

import re
import time
from collections import defaultdict
from datetime import date

import frappe
from frappe import _
from frappe.utils import getdate, today
from frappe.utils.background_jobs import is_job_enqueued

from greendot.attendance import current_year, natural_key, school_order, short_label
from greendot.csv_upload import read_csv_files
from greendot.logins import LOGIN_DOMAIN, guardians_with_mobile, parse_mobile
from greendot.school_structure import find_class

ADMISSION_FIELD = "admission_number"  # custom field on Student, made in install.py
JOB_ID = "greendot-student-import"
PROGRESS_KEY = "greendot:student-import"
GENDERS = {"male": "Male", "female": "Female", "m": "Male", "f": "Female"}
# Entab writes 30-12-1899 when no date of birth was entered; anything that old is treated as missing.
EARLIEST_BIRTH_YEAR = 1990

COLUMNS = {
	"admission_no": ["Adm No", "Admission No", "Admission Number"],
	"roll": ["Roll No", "Roll Number"],
	"name": ["Student Name", "Name"],
	"class": ["Class", "Class Section"],
	"dob": ["Date Of Birth", "DOB", "Birth Date"],
	"mobile": ["SMSNo", "SMS No", "Mobile", "Mobile No"],
	"gender": ["Gender"],
	"status": ["Status"],
}


# --- endpoints (System Managers only) -----------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def preview(files):
	"""What importing would do, without changing anything. `files` is a list of {name, text}."""
	frappe.only_for("System Manager")
	return summarise(plan(read_rows(files)))


@frappe.whitelist(methods=["POST"])
def start(files):
	"""Check the files again and start the import in the background; follow it with progress()."""
	frappe.only_for("System Manager")
	result = plan(read_rows(files))
	if result["errors"]:
		frappe.throw(_("Fix the rows marked as problems first, then upload again."))
	if is_job_enqueued(JOB_ID):
		frappe.throw(_("An import is already running. Wait for it to finish."))

	set_progress(state="queued", done=0, total=len(result["rows"]), current="", failures=[])
	frappe.enqueue(
		"greendot.student_import.run_import",
		queue="long",
		timeout=4 * 3600,
		job_id=JOB_ID,
		deduplicate=True,
		enqueue_after_commit=True,
		rows=result["rows"],
		academic_year=result["academic_year"],
	)
	return progress()


@frappe.whitelist()
def progress():
	"""The running or last import: state (queued, running, done, failed), done of total, failures."""
	frappe.only_for("System Manager")
	state = frappe.cache.get_value(PROGRESS_KEY) or {"state": "none"}
	# The job is only queued once start()'s request has committed, so give "queued" a minute.
	waited = time.time() - state.get("at", 0)
	if (state.get("state") == "running" or (state.get("state") == "queued" and waited > 60)) and not is_job_enqueued(JOB_ID):
		state["state"] = "stopped"  # the worker died or was restarted mid-way; starting again resumes
	return state


# --- reading and checking the files -------------------------------------------------------------


def read_rows(files):
	return read_csv_files(
		files, COLUMNS, required=("admission_no", "name", "class", "status"), what="student export"
	)


def plan(rows):
	"""Check every row and work out what to create, without changing anything.

	Returns errors that stop the import, notes that don't (missing birthdays or parent numbers),
	and `rows`: one dict per student with everything the import needs.
	"""
	year = current_year()
	errors, notes = [], defaultdict(list)
	if not year:
		errors.append({"file": "", "row": "", "name": "", "reason": _("No academic year covers today.")})

	seen, students = {}, []
	for r in rows:
		where = {"file": r["file"], "row": r["row"], "name": " ".join(r["name"].split())}
		admission_no = r["admission_no"]
		if not admission_no:
			errors.append(where | {"reason": "No admission number"})
			continue
		if admission_no in seen:
			errors.append(where | {"reason": f"Admission number {admission_no} is also used by {seen[admission_no]}"})
			continue
		seen[admission_no] = where["name"] or admission_no
		if not where["name"]:
			errors.append(where | {"reason": "No student name"})
			continue

		active = r["status"].lower() == "active"
		group = find_class(r["class"], year) if year and active else None
		if active and not group:
			errors.append(where | {"reason": f"No class called '{r['class']}' this year"})
			continue

		dob = parse_birth_date(r["dob"])
		mobile = parse_mobile(r["mobile"])
		student = where | {
			"admission_no": admission_no,
			"entab_class": r["class"],
			"entab_roll": int(r["roll"]) if r["roll"].isdigit() else 0,
			"active": active,
			"status": r["status"] or "Left",
			"group": group,
			"dob": dob,
			"gender": GENDERS.get(r["gender"].lower()),
			"mobile": mobile,
		}
		students.append(student)
		if active and not dob:
			notes["no_birthday"].append(student)
		if active and not mobile:
			notes["no_mobile"].append(student)

	add_class_details(students)
	add_roll_numbers(students)
	add_guardian_names(students)
	existing = set(
		frappe.get_all(
			"Student",
			filters={ADMISSION_FIELD: ["in", [s["admission_no"] for s in students] or [""]]},
			pluck=ADMISSION_FIELD,
		)
	) if frappe.db.has_column("Student", ADMISSION_FIELD) else set()
	for s in students:
		s["existing"] = s["admission_no"] in existing

	return {"academic_year": year, "rows": students, "errors": errors, "notes": dict(notes)}


def parse_birth_date(text) -> str | None:
	"""'24-01-2024' (or 24/01/2024) -> '2024-01-24'. None when missing, Entab's 30-12-1899, or impossible."""
	m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", (text or "").strip())
	if not m:
		return None
	try:
		born = date(int(m[3]), int(m[2]), int(m[1]))
	except ValueError:
		return None
	return born.isoformat() if EARLIEST_BIRTH_YEAR <= born.year and born <= getdate(today()) else None


def add_class_details(students):
	groups = {s["group"] for s in students if s["group"]}
	details = {
		g.name: g
		for g in frappe.get_all(
			"Student Group", filters={"name": ["in", list(groups) or [""]]}, fields=["name", "program", "batch"]
		)
	}
	for s in students:
		g = details.get(s["group"])
		s["program"], s["batch"] = (g.program, g.batch) if g else (None, None)


def add_roll_numbers(students):
	"""Entab's roll numbers if the whole class has distinct ones above 0; else alphabetical from 1."""
	by_group = defaultdict(list)
	for s in students:
		if s["active"]:
			by_group[s["group"]].append(s)
	for members in by_group.values():
		rolls = [s["entab_roll"] for s in members]
		if all(rolls) and len(set(rolls)) == len(rolls):
			for s in members:
				s["roll"] = s["entab_roll"]
		else:
			for number, s in enumerate(sorted(members, key=lambda s: s["name"].upper()), start=1):
				s["roll"] = number


def add_guardian_names(students):
	"""One parent per mobile number among current students: "Parent of A" or "Parent of A, B"."""
	by_mobile = defaultdict(list)
	for s in students:
		if s["active"] and s["mobile"]:
			by_mobile[s["mobile"]].append(s)
	for children in by_mobile.values():
		name = "Parent of " + ", ".join(c["name"] for c in children)
		for c in children:
			c["guardian_name"] = name[:140]
			c["siblings"] = len(children) - 1


def summarise(result):
	"""The preview: counts by class, what will be left out of classes, and anything to fix."""
	rows = result["rows"]
	current = [r for r in rows if r["active"]]
	classes = defaultdict(lambda: {"students": 0, "already": 0})
	for r in current:
		c = classes[r["group"]]
		c["program"] = r["program"]
		c["students"] += 1
		c["already"] += r["existing"]
	order = sorted(classes, key=lambda g: (school_order(classes[g]["program"]), natural_key(g)))
	brief = lambda r: {k: r[k] for k in ("file", "row", "name", "admission_no", "entab_class")}  # noqa: E731
	return {
		"academic_year": result["academic_year"],
		"errors": result["errors"],
		"current": len(current),
		"left": len(rows) - len(current),
		"already": sum(r["existing"] for r in rows),
		"families": len({r["mobile"] for r in current if r.get("siblings")}),
		"with_siblings": sum(1 for r in current if r.get("siblings")),
		"classes": [{"label": short_label(g), **classes[g]} for g in order],
		"no_birthday": [brief(r) for r in result["notes"].get("no_birthday", [])],
		"no_mobile": [brief(r) for r in result["notes"].get("no_mobile", [])],
	}


# --- the import itself (background job) ----------------------------------------------------------


def run_import(rows, academic_year):
	"""Create everything class by class, committing after each so progress survives a restart."""
	from greendot.install import setup_site

	setup_site()  # the admission number field, and no student logins
	ensure_student_customer_group()

	failures, done, created = [], 0, 0
	set_progress(state="running", done=0, total=len(rows), current="", failures=[])
	try:
		year_start = frappe.db.get_value("Academic Year", academic_year, "year_start_date")
		existing = dict(
			frappe.get_all(
				"Student",
				filters={ADMISSION_FIELD: ["in", [r["admission_no"] for r in rows]]},
				fields=[ADMISSION_FIELD, "name"],
				as_list=True,
			)
		)
		guardians = {}  # mobile -> Guardian

		by_group = defaultdict(list)
		for r in rows:
			by_group[r["group"] if r["active"] else None].append(r)
		program_of = {r["group"]: r["program"] for r in rows if r["group"]}
		order = sorted((g for g in by_group if g), key=lambda g: (school_order(program_of[g]), natural_key(g)))

		for group in [*order, None]:
			members = []
			label = short_label(group) if group else _("Students who have left")
			for r in by_group[group]:
				set_progress(state="running", done=done, total=len(rows), current=label, failures=failures,
					created=created)
				frappe.db.savepoint("student")
				try:
					student = existing.get(r["admission_no"])
					if not student:
						guardian = r["active"] and r["mobile"] and get_guardian(r, guardians)
						student = create_student(r, guardian)
						existing[r["admission_no"]] = student
						created += 1
					if r["active"]:
						enroll(student, r, academic_year, year_start)
						members.append((student, r))
				except Exception as e:
					frappe.db.rollback(save_point="student")
					failures.append({"name": r["name"], "admission_no": r["admission_no"], "class": label,
						"reason": strip_message(e)})
				done += 1
			if group and members:
				add_to_group(group, members)
			frappe.db.commit()

		set_progress(state="done", done=done, total=len(rows), current="", failures=failures, created=created)
	except Exception as e:
		frappe.db.rollback()
		set_progress(state="failed", done=done, total=len(rows), current="", failures=failures,
			created=created, error=strip_message(e))
		raise


def get_guardian(r, cache):
	"""The Guardian for this mobile number: made once, shared by brothers and sisters."""
	mobile = r["mobile"]
	if mobile not in cache:
		cache[mobile] = next(iter(guardians_with_mobile(mobile)), None) or frappe.get_doc(
			{"doctype": "Guardian", "guardian_name": r["guardian_name"], "mobile_number": mobile}
		).insert(ignore_permissions=True).name
	return cache[mobile]


def create_student(r, guardian=None) -> str:
	doc = frappe.get_doc(
		{
			"doctype": "Student",
			"first_name": r["name"],
			ADMISSION_FIELD: r["admission_no"],
			# Frappe needs a unique email; like phone logins, a stand-in that can never receive mail.
			"student_email_id": f"{slug(r['admission_no'])}@students.{LOGIN_DOMAIN}",
			"enabled": 1 if r["active"] else 0,
			"date_of_birth": r["dob"],
			"joining_date": joined_on(r),
			"gender": r["gender"],
			"guardians": [{"guardian": guardian, "guardian_name": r["guardian_name"]}] if guardian else [],
		}
	)
	if not r["active"]:
		doc.reason_for_leaving = f"{r['status']} in Entab (last class {r['entab_class']})"
	doc.flags.ignore_permissions = True
	doc.insert()
	return doc.name


def enroll(student, r, academic_year, year_start):
	"""Enrol in this year's class, unless already enrolled in that programme this year."""
	if frappe.db.exists(
		"Program Enrollment",
		{"student": student, "program": r["program"], "academic_year": academic_year, "docstatus": 1},
	):
		return
	doc = frappe.get_doc(
		{
			"doctype": "Program Enrollment",
			"student": student,
			"program": r["program"],
			"academic_year": academic_year,
			"student_batch_name": r["batch"],
			"enrollment_date": year_start or today(),
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	doc.submit()
	# Enrolling sets the joining date to this year's start; put back the year they really joined.
	if joined_on(r):
		frappe.db.set_value("Student", student, "joining_date", joined_on(r))


def add_to_group(group, members):
	"""List the students in their class with their roll numbers (the next free one on a clash)."""
	doc = frappe.get_doc("Student Group", group)
	present = {d.student for d in doc.students}
	used = {d.group_roll_number for d in doc.students}
	for student, r in sorted(members, key=lambda m: m[1]["roll"]):
		if student in present:
			continue
		roll = r["roll"]
		if roll in used:
			roll = max(used) + 1
		used.add(roll)
		doc.append("students", {"student": student, "student_name": r["name"], "group_roll_number": roll, "active": 1})
	doc.flags.ignore_permissions = True
	doc.save()


def ensure_student_customer_group():
	"""Each Student gets an ERPNext Customer (for fees) in the "Student" customer group."""
	if not frappe.db.exists("Customer Group", "Student"):
		root = frappe.db.get_value("Customer Group", {"is_group": 1}, "name", order_by="lft asc")
		frappe.get_doc(
			{"doctype": "Customer Group", "customer_group_name": "Student", "parent_customer_group": root}
		).insert(ignore_permissions=True)


def set_progress(**state):
	frappe.cache.set_value(PROGRESS_KEY, state | {"at": time.time()}, expires_in_sec=7 * 24 * 3600)


def joined_on(r) -> str | None:
	"""1 April of the year in the admission number ("035/GDISM/2024-25" -> 2024-04-01), if after birth."""
	m = re.search(r"(20\d{2})-\d{2}$", r["admission_no"])
	joined = f"{m[1]}-04-01" if m else None
	return joined if joined and (not r["dob"] or r["dob"] < joined) else None


def slug(text) -> str:
	return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def strip_message(e) -> str:
	return re.sub(r"<[^>]+>", "", str(e)).strip()[:300] or e.__class__.__name__
