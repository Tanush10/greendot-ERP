# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Bring Green Dot Montessori's children in from the school's master workbook, at /montessori-import.

The workbook ("Student Master Data 2026-27.xlsx") has one sheet per branch. Each sheet has two
header rows (Contact Details over Father and Mother, and so on). Each child has one row, followed
by rows for their fee instalments, whose Student Name cell says "1st", "2nd" or "3rd". Columns are
found by their headings, not their position, because the sheets don't all have the same order.

For each sheet, the import:
- makes the branch (a Branch ticked "Green Dot Montessori branch") and this year's classes in it
  (M0 to M4, the ones the sheet uses), named "M1 · AECS (2026-27)";
- makes a Student for each child, with the branch, the school's registration number, date of
  birth, gender and address, enrolled in their class with a roll number (alphabetical);
- makes a Guardian for the father and one for the mother, by mobile number, so brothers and
  sisters share them. A parent already here (a child at the International School too) is reused,
  so one parent login later shows both children.

Fees are brought in separately, from the same workbook, at /montessori-fee-import
(montessori_fee_import.py).

Uploading shows a preview and changes nothing. The import then runs in the background, branch by
branch, and is safe to run again: a child already in that branch (same name and registration
number) is not added twice.
"""

import base64
import io
import re
import time
from collections import defaultdict
from datetime import date, datetime, timedelta

import frappe
from frappe import _
from frappe.utils import add_years, getdate, today
from frappe.utils.background_jobs import is_job_enqueued

from greendot.attendance import current_year
from greendot.logins import LOGIN_DOMAIN, guardians_with_mobile, parse_mobile
from greendot.montessori import (
	BRANCH,
	BRANCH_FIELD,
	BRANCH_FLAG,
	PROGRAMS,
	REG_FIELD,
	ensure_year,
	group_name,
	make_classes,
)
from greendot.parent_import import fold, split_address
from greendot.student_import import ensure_student_customer_group, strip_message

JOB_ID = "greendot-montessori-import"
PROGRESS_KEY = "greendot:montessori-import"
GENDERS = {"male": "Male", "female": "Female", "m": "Male", "f": "Female", "boy": "Male", "girl": "Female"}
MONTHS = {
	m: i
	for i, m in enumerate(
		("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1
	)
}
NOT_A_NAME = {"", "-", "--", "na", "n a", "nil", "none", "null", "not available", "x"}
YOUNGEST, OLDEST = 1, 9  # a Montessori child's age in years, for spotting impossible dates of birth
EMPTY_ROWS_TO_STOP = 200


# --- endpoints (System Managers only) -----------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def preview(file):
	"""What importing would do, without changing anything. `file` is the workbook in base64."""
	frappe.only_for("System Manager")
	return summarise(plan(read_workbook(file)))


@frappe.whitelist(methods=["POST"])
def start(file):
	frappe.only_for("System Manager")
	result = plan(read_workbook(file))
	if result["errors"]:
		frappe.throw(_("Fix the problems listed first, then upload again."))
	if is_job_enqueued(JOB_ID):
		frappe.throw(_("An import is already running. Wait for it to finish."))
	todo = [c for c in result["children"] if not c["existing"]]
	set_progress(state="queued", done=0, total=len(result["children"]), current="", failures=[])
	frappe.enqueue(
		"greendot.montessori_import.run_import",
		queue="long",
		timeout=4 * 3600,
		job_id=JOB_ID,
		deduplicate=True,
		enqueue_after_commit=True,
		children=result["children"],
		academic_year=result["academic_year"],
	)
	return progress() | {"new": len(todo)}


@frappe.whitelist()
def progress():
	frappe.only_for("System Manager")
	state = frappe.cache.get_value(PROGRESS_KEY) or {"state": "none"}
	waited = time.time() - state.get("at", 0)
	if (
		state.get("state") == "running" or (state.get("state") == "queued" and waited > 60)
	) and not is_job_enqueued(JOB_ID):
		state["state"] = "stopped"  # the worker stopped mid-way; starting again carries on
	return state


# --- reading the workbook -----------------------------------------------------------------------


def read_workbook(file) -> list[dict]:
	"""Every sheet as {"sheet", "columns", "rows"}; rows are lists of cell values with their row number."""
	from openpyxl import load_workbook

	if not file:
		frappe.throw(_("Choose the workbook first."))
	try:
		data = base64.b64decode(file.split(",", 1)[-1])
		book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
	except Exception:
		frappe.throw(_("That file can't be read. Upload the Excel workbook (.xlsx) as the school sent it."))
	sheets = []
	for ws in book.worksheets:
		rows, empty = [], 0
		for number, values in enumerate(ws.iter_rows(values_only=True), start=1):
			if any(v not in (None, "") for v in values):
				rows.append((number, list(values)))
				empty = 0
			else:
				empty += 1
				if empty > EMPTY_ROWS_TO_STOP:
					break
		sheets.append({"sheet": ws.title.strip(), "rows": rows})
	book.close()
	return sheets


def find_columns(rows) -> tuple[dict, int]:
	"""The column of each field, from the two header rows; and the row number where children start."""
	for i, (_number, values) in enumerate(rows[:6]):
		if any(text(v).lower() == "student name" for v in values):
			top_row, sub_row = values, rows[i + 1][1] if i + 1 < len(rows) else []
			break
	else:
		return {}, 0
	columns, top = {}, ""
	for c in range(max(len(top_row), len(sub_row))):
		above = text(top_row[c] if c < len(top_row) else "").lower()
		top = above or top  # a heading over two columns is written in the first only
		sub = text(sub_row[c] if c < len(sub_row) else "").lower()
		for field in field_for(top, sub, above):
			columns.setdefault(field, c)
	return columns, rows[i + 1][0] + 1 if i + 1 < len(rows) else 0


def field_for(top, sub, above):
	if above.startswith("reg"):
		yield "reg"
	if above == "class":
		yield "class"
	if above == "student name":
		yield "name"
	if above.replace(" ", "") in ("d-o-b", "dob", "dateofbirth"):
		yield "dob"
	if above in ("male/female", "gender", "sex"):
		yield "gender"
	if above.startswith("transportation required"):
		yield "transport"
	if sub == "address":
		yield "address"
	for parent in ("father", "mother"):
		if sub != parent:
			continue
		if "name" in top:
			yield parent + "_name"
		elif "contact" in top:
			yield parent + "_mobile"
		elif "mail" in top:
			yield parent + "_email"


def plan(sheets):
	"""Check every row and work out what to make, without changing anything."""
	year = current_year()
	errors, notes = [], defaultdict(list)
	if not year:
		errors.append({"branch": "", "row": "", "reason": _("No academic year covers today.")})
	children = []
	for sheet in sheets:
		branch = " ".join(sheet["sheet"].split())[:60]
		columns, first = find_columns(sheet["rows"])
		if not columns:
			if sheet["rows"]:
				errors.append(
					{"branch": branch, "row": "", "reason": _("No 'Student Name' heading on this sheet")}
				)
			continue
		missing = [f for f in ("name", "class") if f not in columns]
		if missing:
			errors.append(
				{"branch": branch, "row": "", "reason": _("No column for {0}").format(", ".join(missing))}
			)
			continue
		children += read_children(branch, sheet["rows"], columns, first, notes)

	mark_repeats(children, notes)
	mark_existing(children)
	return {"academic_year": year, "children": children, "errors": errors, "notes": dict(notes)}


def read_children(branch, rows, columns, first, notes) -> list[dict]:
	def cell(values, field):
		c = columns.get(field)
		return values[c] if c is not None and c < len(values) else None

	out = []
	for number, values in rows:
		if number < first:
			continue
		name = " ".join(text(cell(values, "name")).split())
		raw_class = text(cell(values, "class"))
		if not name or is_instalment(name):
			continue
		where = {"branch": branch, "row": number, "name": name}
		program = parse_class(raw_class)
		if not program:
			notes["no_class"].append(where | {"value": raw_class})
			continue
		dob, dob_text = parse_dob(cell(values, "dob"))
		father = parse_mobiles(cell(values, "father_mobile"))
		mother = parse_mobiles(cell(values, "mother_mobile"))
		child = where | {
			"reg": parse_reg(cell(values, "reg")),
			"program": program,
			"dob": dob,
			"gender": GENDERS.get(text(cell(values, "gender")).lower().strip(".")),
			"father": person(cell(values, "father_name"), father, cell(values, "father_email")),
			"mother": person(cell(values, "mother_name"), mother, cell(values, "mother_email")),
			"address": " ".join(text(cell(values, "address")).split())[:300],
		}
		out.append(child)
		if not child["gender"]:
			notes["no_gender"].append(where)
		if not dob:
			notes["no_dob" if not dob_text else "bad_dob"].append(where | {"value": dob_text})
		if not child["father"]["mobile"] and not child["mother"]["mobile"]:
			notes["no_mobile"].append(where)
	return out


def mark_repeats(children, notes):
	"""The same child twice in a sheet is brought in once; two children sharing a number are both kept."""
	seen = {}
	for c in children:
		key = (c["branch"], fold(c["name"]), c["reg"])
		c["skip"] = key in seen
		if c["skip"]:
			notes["repeated"].append(
				{k: c[k] for k in ("branch", "row", "name")} | {"value": f"row {seen[key]}"}
			)
		else:
			seen[key] = c["row"]
	by_reg = defaultdict(list)
	for c in children:
		if c["reg"] and not c["skip"]:
			by_reg[(c["branch"], c["reg"])].append(c)
	for (branch, reg), same in by_reg.items():
		if len(same) > 1:
			for c in same:
				notes["shared_reg"].append(
					{"branch": branch, "row": c["row"], "name": c["name"], "value": reg}
				)


def mark_existing(children):
	"""Children already here: same branch, same name (letters only) and same registration number."""
	branches = {c["branch"] for c in children}
	here = set()
	if branches and frappe.db.has_column("Student", REG_FIELD):
		for s in frappe.get_all(
			"Student",
			filters={BRANCH_FIELD: ["in", list(branches)]},
			fields=["student_name", BRANCH_FIELD + " as branch", REG_FIELD + " as reg"],
		):
			here.add((s.branch, fold(s.student_name), s.reg or ""))
	for c in children:
		c["existing"] = (c["branch"], fold(c["name"]), c["reg"]) in here


# --- tidying values ------------------------------------------------------------------------------


def text(value) -> str:
	if value is None:
		return ""
	if isinstance(value, float) and value.is_integer():
		value = int(value)
	return str(value).strip()


def is_instalment(name) -> bool:
	return bool(re.match(r"^\d+\s*(st|nd|rd|th)\b", name, re.IGNORECASE)) or name.lower() in (
		"total",
		"balance",
	)


def parse_class(value) -> str | None:
	m = re.fullmatch(r"m\s*-?\s*([0-9])", value.strip().lower())
	program = f"M{m[1]}" if m else None
	return program if program in PROGRAMS else None


def parse_reg(value) -> str:
	return re.sub(r"\s+", "", text(value))[:40]


def parse_dob(value) -> tuple[str | None, str]:
	"""(date of birth, what was written). The date is None when it is missing or can't be a child's."""
	born = None
	if isinstance(value, datetime):
		born = value.date()
	elif isinstance(value, date):
		born = value
	elif isinstance(value, int | float) and 20000 < value < 60000:  # an Excel date number
		born = date(1899, 12, 30) + timedelta(days=int(value))
	else:
		born = parse_date_text(text(value))
	written = text(value)
	if isinstance(value, datetime | date):
		written = born.strftime("%d-%m-%Y")
	if not born:
		return None, written
	young, old = getdate(add_years(today(), -YOUNGEST)), getdate(add_years(today(), -OLDEST))
	return (born.isoformat() if old <= born <= young else None), written


def parse_date_text(value) -> date | None:
	m = re.fullmatch(r"(\d{1,2})\s*[-/.]\s*([a-z0]{3,9}|\d{1,2})\s*[-/.]\s*(\d{2}|\d{4})", value.lower())
	if not m:
		return None
	day, month, year = int(m[1]), m[2].replace("0", "o") if re.search("[a-z]", m[2]) else m[2], int(m[3])
	month = int(month) if month.isdigit() else MONTHS.get(month[:3])
	year = year + 2000 if year < 100 else year
	try:
		return date(year, month, day) if month else None
	except ValueError:
		return None


def parse_mobiles(value) -> list[str]:
	"""Every 10-digit mobile in the cell: "98450 12345 / 9845012346" -> both."""
	found = []
	for part in re.split(r"[/,;&]|\bor\b", text(value)):
		mobile = parse_mobile(part)
		if mobile and mobile not in found:
			found.append(mobile)
	return found


def person(name, mobiles, email) -> dict:
	name = " ".join(text(name).split())[:140]
	if fold(name) in NOT_A_NAME:
		name = ""
	email = text(email).lower().replace(" ", "")
	email = email if re.fullmatch(r"[^@\s/,;]+@[^@\s/,;]+\.[a-z]{2,}", email) else ""
	return {
		"name": name,
		"mobile": mobiles[0] if mobiles else None,
		"other": mobiles[1] if len(mobiles) > 1 else None,
		"email": email,
	}


# --- the preview ---------------------------------------------------------------------------------


def summarise(result):
	children = [c for c in result["children"] if not c["skip"]]
	branches = {}
	for c in children:
		b = branches.setdefault(
			c["branch"], {"branch": c["branch"], "children": 0, "already": 0, "classes": {}}
		)
		b["children"] += 1
		b["already"] += c["existing"]
		b["classes"][c["program"]] = b["classes"].get(c["program"], 0) + 1
	exists = set(frappe.get_all(BRANCH, filters={"name": ["in", list(branches) or [""]]}, pluck="name"))
	for b in branches.values():
		b["classes"] = [{"program": p, "children": b["classes"][p]} for p in PROGRAMS if p in b["classes"]]
		b["new_branch"] = b["branch"] not in exists
	parents = set()
	for c in children:
		for p in (c["father"], c["mother"]):
			if p["mobile"]:
				parents.add(p["mobile"])
	notes = result["notes"]
	brief = lambda rows: [{k: r.get(k) for k in ("branch", "row", "name", "value")} for r in rows]  # noqa: E731
	return {
		"academic_year": result["academic_year"],
		"errors": result["errors"],
		"children": len(children),
		"already": sum(c["existing"] for c in children),
		"parents": len(parents),
		"branches": list(branches.values()),
		"notes": {
			key: brief(notes.get(key, []))
			for key in ("no_class", "repeated", "shared_reg", "no_gender", "bad_dob", "no_dob", "no_mobile")
		},
	}


# --- the import (background job) -----------------------------------------------------------------


def run_import(children, academic_year):
	"""Branch by branch, committing after each so progress survives a restart."""
	from greendot.install import setup_site

	setup_site()
	ensure_student_customer_group()
	ensure_year(academic_year)
	year_start = frappe.db.get_value("Academic Year", academic_year, "year_start_date")
	children = [c for c in children if not c["skip"]]
	failures, done, created = [], 0, 0
	set_progress(state="running", done=0, total=len(children), current="", failures=[])
	try:
		guardians = {}  # mobile -> Guardian
		by_branch = defaultdict(list)
		for c in children:
			by_branch[c["branch"]].append(c)
		for branch, members in by_branch.items():
			set_progress(
				state="running",
				done=done,
				total=len(children),
				current=branch,
				failures=failures,
				created=created,
			)
			make_branch(branch)
			make_classes(branch, academic_year, {c["program"] for c in members})
			frappe.db.commit()
			existing = existing_children(branch)
			placed = defaultdict(list)
			for c in members:
				frappe.db.savepoint("child")
				try:
					key = (fold(c["name"]), c["reg"])
					student = existing.get(key)
					if not student:
						student = create_student(c, guardians)
						existing[key] = student
						created += 1
					enroll(student, c, academic_year, year_start)
					placed[group_name(c["program"], branch, academic_year)].append((student, c))
				except Exception as e:
					frappe.db.rollback(save_point="child")
					failures.append(
						{"branch": branch, "row": c["row"], "name": c["name"], "reason": strip_message(e)}
					)
				done += 1
			for group, students in placed.items():
				add_to_group(group, students)
			frappe.db.commit()
		from greendot.calendar_load import load_all

		load_all()  # the Montessori calendar's branch events, now that the branches exist
		from greendot.montessori_company import setup_banks

		setup_banks()  # and each branch's bank
		set_progress(
			state="done", done=done, total=len(children), current="", failures=failures, created=created
		)
	except Exception as e:
		frappe.db.rollback()
		set_progress(
			state="failed",
			done=done,
			total=len(children),
			current="",
			failures=failures,
			created=created,
			error=strip_message(e),
		)
		raise


def make_branch(branch):
	if frappe.db.exists(BRANCH, branch):
		frappe.db.set_value(BRANCH, branch, BRANCH_FLAG, 1)
		return
	doc = frappe.new_doc(BRANCH)
	doc.branch = branch
	doc.update({BRANCH_FLAG: 1, "gd_active": 1})
	doc.insert(ignore_permissions=True)


def existing_children(branch) -> dict:
	return {
		(fold(s.student_name), s.reg or ""): s.name
		for s in frappe.get_all(
			"Student", filters={BRANCH_FIELD: branch}, fields=["name", "student_name", REG_FIELD + " as reg"]
		)
	}


def create_student(c, guardians) -> str:
	links = []
	for relation, key in (("Father", "father"), ("Mother", "mother")):
		p = c[key]
		if p["mobile"]:
			links.append({"guardian": get_guardian(p, relation, c, guardians), "relation": relation})
	for link in links:
		link["guardian_name"] = frappe.db.get_value("Guardian", link["guardian"], "guardian_name")
	doc = frappe.get_doc(
		{
			"doctype": "Student",
			"first_name": c["name"],
			BRANCH_FIELD: c["branch"],
			REG_FIELD: c["reg"] or None,
			# Frappe needs a unique email; a stand-in that can never receive mail
			"student_email_id": f"{frappe.generate_hash(length=10)}@montessori.{LOGIN_DOMAIN}",
			"date_of_birth": c["dob"],
			"gender": c["gender"],
			"guardians": links,
			**split_address(c["address"]),
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	return doc.name


def get_guardian(p, relation, child, cache) -> str:
	"""The parent with this mobile: one already here, or new. Shared by brothers and sisters."""
	mobile = p["mobile"]
	if mobile not in cache:
		found = next(iter(guardians_with_mobile(mobile)), None)
		if found:
			if p["email"] and not frappe.db.get_value("Guardian", found, "email_address"):
				frappe.db.set_value("Guardian", found, "email_address", p["email"])
		else:
			found = (
				frappe.get_doc(
					{
						"doctype": "Guardian",
						"guardian_name": p["name"] or f"{relation} of {child['name']}"[:140],
						"mobile_number": mobile,
						"alternate_number": p["other"],
						"email_address": p["email"] or None,
					}
				)
				.insert(ignore_permissions=True)
				.name
			)
		cache[mobile] = found
	return cache[mobile]


def enroll(student, c, academic_year, year_start):
	if frappe.db.exists(
		"Program Enrollment",
		{"student": student, "program": c["program"], "academic_year": academic_year, "docstatus": 1},
	):
		return
	doc = frappe.get_doc(
		{
			"doctype": "Program Enrollment",
			"student": student,
			"program": c["program"],
			"academic_year": academic_year,
			"student_batch_name": c["branch"],
			"enrollment_date": year_start or today(),
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	doc.submit()


def add_to_group(group, members):
	"""List the children in their class, numbered alphabetically after anyone already in it."""
	doc = frappe.get_doc("Student Group", group)
	present = {d.student for d in doc.students}
	roll = max([d.group_roll_number or 0 for d in doc.students] or [0])
	for student, c in sorted(members, key=lambda m: m[1]["name"].upper()):
		if student in present:
			continue
		present.add(student)
		roll += 1
		doc.append(
			"students",
			{"student": student, "student_name": c["name"], "group_roll_number": roll, "active": 1},
		)
	doc.flags.ignore_permissions = True
	doc.save()


def set_progress(**state):
	frappe.cache.set_value(PROGRESS_KEY, state | {"at": time.time()}, expires_in_sec=7 * 24 * 3600)
