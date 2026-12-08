# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Bring parents' names and mobiles over from Entab's Student List, at /parent-import.

Entab's Student List export (Excel) has a row per student with the father's and mother's names and
mobiles (Father, Father Mobile No, Mother, MMobile), the number Entab texts (Communication No.), the
address and the date of admission (DOA). The class lists used by the student import had only the
texted number, so each family got one stand-in parent called "Parent of …".

Each father and mother becomes a parent (Guardian) of their own, matched by mobile number:
- A stand-in whose number is the father's or the mother's becomes that parent: renamed, and any login
  keeps working. A stand-in whose number is neither (Entab texts someone else) stays, and is listed
  for the office to check.
- One parent per mobile number across the school, linked to all their children, so brothers and
  sisters share their parents even where Entab spelled a name differently (the commonest spelling
  wins). A parent without a mobile is added by name, once per family.
- Parents the office has already named (on /students) keep their names.
- No link is removed, and the parent who was first (the one messages go to) stays first.
The child also gets the date they joined (DOA), and a date of birth and an address where none is saved
here. Aadhaar numbers, religion, caste, category and nationality are not brought over.

Uploading shows a preview and changes nothing. The import runs in the background and can be run again
with a newer list: what is already here is left as it is.
"""

import re
import time
from collections import Counter, defaultdict

import frappe
from frappe import _
from frappe.utils import getdate, today
from frappe.utils.background_jobs import is_job_enqueued

from greendot.logins import parse_mobile
from greendot.parent_home import PLACEHOLDER_GUARDIAN, display_name
from greendot.sheet_upload import as_date, find_columns, header_row, read_sheet_file, text
from greendot.student_import import ADMISSION_FIELD, joined_on, strip_message
from greendot.students import ADDRESS_FIELDS, believable_birth_date, note_change

WHAT = "Student List"
JOB_ID = "greendot-parent-import"
PROGRESS_KEY = "greendot:parent-import"
EARLIEST_JOINING_YEAR = 2000  # Entab shows 1900 where no date of admission was typed in
COLUMNS = {
	"admission_no": ("admissionno", "admno"),
	"name": ("studentname",),
	"class": ("class",),
	"section": ("section",),
	"dob": ("dob", "dateofbirth"),
	"doa": ("doa", "dateofadmission"),
	"father": ("father", "fathername"),
	"father_mobile": ("fathermobileno", "fathermobile", "fathermobilenumber"),
	"mother": ("mother", "mothername"),
	"mother_mobile": ("mmobile", "mothermobileno", "mothermobile", "mothermobilenumber"),
	"sms": ("communicationno", "smsno"),
	"email": ("emailid", "email"),
	"address": ("address",),
	"residence": ("residenceaddress",),
	"tc_no": ("tcno",),
}
NEEDED = ("admission_no", "father", "mother")
PARENTS = (("Father", "father", "father_mobile"), ("Mother", "mother", "mother_mobile"))


def check_role():
	frappe.only_for("System Manager")


# --- endpoints (System Managers only) -----------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def preview(file):
	"""What bringing the list over would do, without changing anything."""
	check_role()
	return summarise(plan(read_rows(file)))


@frappe.whitelist(methods=["POST"])
def start(file):
	"""Check the list again and start the import in the background; follow it with progress()."""
	check_role()
	result = plan(read_rows(file))
	if not result["students"] and not result["certificates"]:
		frappe.throw(_("Everything in this list is already here."))
	if is_job_enqueued(JOB_ID):
		frappe.throw(_("The parents are already being brought over. Wait for it to finish."))
	set_progress(state="queued", done=0, total=len(result["students"]), failures=[])
	frappe.enqueue(
		"greendot.parent_import.run_import",
		queue="long",
		timeout=2 * 3600,
		job_id=JOB_ID,
		deduplicate=True,
		enqueue_after_commit=True,
		people=result["people"],
		students=result["students"],
		certificates=result["certificates"],
	)
	return progress()


@frappe.whitelist(methods=["GET"])
def progress():
	"""The running or last import: state (queued, running, done, failed, stopped), done of total."""
	check_role()
	state = frappe.cache.get_value(PROGRESS_KEY) or {"state": "none"}
	waited = time.time() - state.get("at", 0)
	if (
		state.get("state") == "running" or (state.get("state") == "queued" and waited > 60)
	) and not is_job_enqueued(JOB_ID):
		state["state"] = "stopped"  # the worker died or was restarted mid-way; starting again carries on
	return state


# --- reading the list ---------------------------------------------------------------------------


def read_rows(file) -> list[dict]:
	name, table = read_sheet_file(file, WHAT)
	header_at = header_row(table, name, WHAT)
	found = find_columns(table[header_at], COLUMNS)
	missing = [k for k in NEEDED if found[k] is None]
	if missing:
		frappe.throw(
			_("{0} has no column {1}. Upload Entab's {2}, exported to Excel.").format(
				name, _(" or ").join(f"'{k.replace('_', ' ').title()}'" for k in missing), WHAT
			)
		)
	rows = []
	for number, cells in enumerate(table[header_at + 1 :], start=header_at + 2):
		row = {k: cells[i] if i is not None and i < len(cells) else None for k, i in found.items()}
		row = {k: v if k in ("dob", "doa") else text(v) for k, v in row.items()}
		if row["admission_no"]:
			rows.append(row | {"row": number})
	return rows


# --- working out what to do ---------------------------------------------------------------------


def plan(rows):
	"""Match each row to a current student and each parent to one Guardian, changing nothing.

	Returns `people` (one per parent: an existing Guardian to rename or keep, or a new one), `students`
	(each with their father and mother and the details to fill in) and notes for the office.
	"""
	notes = defaultdict(list)
	here = load(rows)
	students_by_no, links, guardians, by_mobile = (
		here["students"],
		here["links"],
		here["guardians"],
		here["by_mobile"],
	)

	# Each row's student and parents' numbers.
	rows_here, seen, certificates = [], set(), []
	for r in rows:
		where = {
			"row": r["row"],
			"admission_no": r["admission_no"],
			"name": r["name"],
			"entab_class": " ".join(filter(None, (r["class"], r["section"]))),
		}
		s = students_by_no.get(r["admission_no"])
		if r["admission_no"] in seen:
			notes["duplicates"].append(where)
			continue
		seen.add(r["admission_no"])
		if not s:
			notes["not_found"].append(where)
			continue
		if not s.enabled:
			notes["left"].append(where)
			number = re.sub(r"\.0$", "", r["tc_no"])[:60]
			if number and not s.leaving_certificate_number:
				# the TC Entab issued: new certificates here carry on from Entab's last number
				certificates.append({"student": s.name, "number": number})
			continue
		mobiles = {}
		for role, _name_col, mobile_col in PARENTS:
			mobiles[role] = parse_mobile(r[mobile_col])
			if r[mobile_col] and not mobiles[role]:
				notes["bad_numbers"].append(where | {"whose": role, "number": r[mobile_col]})
		if mobiles["Father"] and mobiles["Father"] == mobiles["Mother"]:
			notes["same_number"].append(where | {"number": mobiles["Mother"]})
			mobiles["Mother"] = None  # one number is one parent: it stays the father's
		rows_here.append({"r": r, "s": s, "where": where, "mobiles": mobiles, "sms": parse_mobile(r["sms"])})

	# One parent per mobile number; without a number, one per family (the texted number) and name.
	people = {}
	for x in rows_here:
		x["parents"] = {}
		for role, name_col, _mobile_col in PARENTS:
			name, mobile = x["r"][name_col], x["mobiles"][role]
			if not fold(name) and not mobile:
				continue
			key = f"m:{mobile}" if mobile else f"n:{x['sms'] or x['s'].name}:{role}:{fold(name)}"
			p = people.setdefault(
				key,
				{
					"key": key,
					"mobile": mobile,
					"names": Counter(),
					"roles": Counter(),
					"students": [],
					"child": x["s"].student_name,
				},
			)
			if fold(name):
				p["names"][name] += 1
			p["roles"][role] += 1
			p["students"].append(x["s"].name)
			x["parents"][role] = key

	# Each parent's Guardian here, if any: by mobile number first, then by name among the children's
	# parents. A Guardian is one parent only, so two in the list never share one (Entab sometimes has
	# the father and mother under the same name, or the mother's number as the father's).
	claimed = set()
	for p in sorted(people.values(), key=lambda p: not p["mobile"]):
		spellings = sorted(p["names"], key=lambda n: (-p["names"][n], -len(n), n))
		p["name"] = spellings[0] if spellings else None
		p["other_spellings"] = spellings[1:]
		p["role"] = max(("Father", "Mother"), key=lambda role: p["roles"][role])  # a tie: Father
		p["guardian"] = by_mobile.get(p["mobile"]) if p["mobile"] else None
		p["add_mobile"] = False
		if not p["guardian"] and p["name"]:
			# Added before by name: without a number, or by the office before the number was known.
			p["guardian"] = next(
				(
					link.guardian
					for student in p["students"]
					for link in links[student]
					if link.guardian not in claimed
					and fold(guardians[link.guardian].guardian_name) == fold(p["name"])
					and not (p["mobile"] and parse_mobile(guardians[link.guardian].mobile_number))
				),
				None,
			)
			p["add_mobile"] = bool(p["guardian"] and p["mobile"])
		claimed.add(p["guardian"])
		g = guardians.get(p["guardian"])
		if not g:
			p["action"] = "new"
		elif is_placeholder(g.guardian_name) and p["name"]:
			p["action"] = "rename"
		else:
			p["action"] = "keep"  # named already: here, or by the office
		# a number with no name for it anywhere in Entab: named after the child, like the class lists' parents
		p["name"] = p["name"] or (g.guardian_name if g else PLACEHOLDER_GUARDIAN + display_name(p["child"]))
		p["has_login"] = bool(g and g.user)
		p["email"] = None

	# A family's email goes to the parent whose first name is in it, or else the father.
	for x in rows_here:
		email = x["r"]["email"].lower()
		if not re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[a-z]{2,}", email):
			continue
		local = re.sub(r"[^a-z]", "", email.split("@")[0])
		keys = [x["parents"][role] for role in ("Father", "Mother") if role in x["parents"]]
		owner = next(
			(
				k
				for k in keys
				if any(word in local for word in fold(people[k]["name"]).split() if len(word) >= 3)
			),
			keys[0] if keys else None,
		)
		g = guardians.get(people[owner]["guardian"]) if owner else None
		if owner and not (g and g.email_address):
			people[owner]["email"] = email

	# What changes for each child, and what the office should look at.
	renamed = {p["guardian"]: p for p in people.values() if p["action"] == "rename"}
	students = []
	for x in rows_here:
		s, r = x["s"], x["r"]
		linked = {link.guardian: link.relation for link in links[s.name]}
		theirs = {people[k]["guardian"] for k in x["parents"].values()}
		for g in linked:
			if g in theirs:
				continue
			if g in renamed:
				notes["other_parent"].append(x["where"] | {"parent": display_name(renamed[g]["name"])})
			elif is_placeholder(guardians[g].guardian_name):
				notes["sms_neither"].append(x["where"] | {"number": parse_mobile(guardians[g].mobile_number)})
			else:
				notes["other_parent"].append(
					x["where"] | {"parent": display_name(guardians[g].guardian_name)}
				)
		# Father or Mother as this child's row has it (a number can be a father's in one row and a
		# mother's in another; the parent's name is the one Entab has most often)
		relations = {
			k: role
			for role, k in x["parents"].items()
			if people[k]["guardian"] is None or linked.get(people[k]["guardian"]) != role
		}
		changes = student_changes(s, r)
		touched = [
			k
			for k in x["parents"].values()
			if people[k]["action"] != "keep" or people[k]["email"] or people[k]["add_mobile"]
		]
		if relations or changes or touched:
			students.append(
				{
					"student": s.name,
					"name": s.student_name,
					"parents": x["parents"],
					"relations": relations,
					"new_links": [k for k in x["parents"].values() if people[k]["guardian"] not in linked],
					"changes": changes,
				}
			)

	for p in people.values():
		if p["roles"]["Father"] and p["roles"]["Mother"]:
			notes["both_roles"].append(
				{
					"name": display_name(p["name"]),
					"others": [display_name(n) for n in p["other_spellings"]],
					"number": p["mobile"],
					"children": len(set(p["students"])),
				}
			)
		elif p["other_spellings"]:
			notes["spellings"].append(
				{
					"name": display_name(p["name"]),
					"others": [display_name(n) for n in p["other_spellings"]],
					"children": len(set(p["students"])),
				}
			)
		if p["mobile"] and joins_families(p, links):
			notes["joined"].append(p["key"])
	keep = ("key", "mobile", "name", "role", "guardian", "action", "email", "add_mobile")
	return {
		"people": [{k: p[k] for k in keep} for p in people.values()],
		"all_people": list(people.values()),
		"students": students,
		"certificates": certificates,
		"rows": len(rows_here),
		"notes": dict(notes),
	}


def load(rows) -> dict:
	"""The students in the list, their parents' links, and every Guardian by mobile number."""
	numbers = [r["admission_no"] for r in rows] or [""]
	students = {
		s.get(ADMISSION_FIELD): s
		for s in frappe.get_all(
			"Student",
			filters={ADMISSION_FIELD: ["in", numbers]},
			fields=[
				"name",
				"student_name",
				"enabled",
				"date_of_birth",
				"joining_date",
				"leaving_certificate_number",
				*ADDRESS_FIELDS,
				ADMISSION_FIELD,
			],
		)
	}
	links = defaultdict(list)  # student -> [{guardian, relation}], first parent first
	for link in frappe.get_all(
		"Student Guardian",
		filters={"parenttype": "Student", "parent": ["in", [s.name for s in students.values()] or [""]]},
		fields=["parent", "guardian", "relation"],
		order_by="idx asc",
	):
		links[link.parent].append(link)
	guardians = {
		g.name: g
		for g in frappe.get_all(
			"Guardian", fields=["name", "guardian_name", "mobile_number", "email_address", "user"]
		)
	}
	by_mobile = {}
	for g in sorted(guardians.values(), key=lambda g: g.name):  # the oldest, if a number was saved twice
		mobile = parse_mobile(g.mobile_number)
		if mobile:
			by_mobile.setdefault(mobile, g.name)
	return {"students": students, "links": links, "guardians": guardians, "by_mobile": by_mobile}


def joins_families(p, links) -> bool:
	"""Whether this parent's children have no parent in common here yet: the import joins families
	that were kept apart (the same mother's number under two fathers' numbers, say)."""
	children = set(p["students"])
	shared = set.intersection(*({link.guardian for link in links[s]} for s in children))
	return len(children) > 1 and not shared


def student_changes(s, r) -> dict:
	"""The date joined, and a date of birth and address where none is saved."""
	changes = {}
	dob = as_date(r["dob"])
	birth = (
		getdate(s.date_of_birth) if s.date_of_birth else (dob if dob and believable_birth_date(dob) else None)
	)
	if not s.date_of_birth and birth:
		changes["date_of_birth"] = str(birth)
	doa = as_date(r["doa"])
	estimate = joined_on({"admission_no": s.get(ADMISSION_FIELD) or "", "dob": None})
	if (
		doa
		and doa.year >= EARLIEST_JOINING_YEAR
		and doa <= getdate(today())
		and (not birth or doa > birth)
		and (not s.joining_date or str(s.joining_date) == estimate)  # not a date the office typed in
		and str(s.joining_date) != str(doa)
	):
		changes["joining_date"] = str(doa)
	if not any(s.get(f) for f in ADDRESS_FIELDS):
		changes.update(split_address(r["address"] or r["residence"]))
	return changes


def is_placeholder(name) -> bool:
	return (name or "").startswith(PLACEHOLDER_GUARDIAN)


def fold(name) -> str:
	"""A name for comparing: lower case, letters only ("B.RAMESH " -> "b ramesh")."""
	return " ".join(re.findall(r"[a-z]+", (name or "").lower()))


def split_address(address) -> dict:
	"""Entab's one-line address as the Student's address lines, city and PIN code."""
	address = text(address).strip(" ,.-")
	if len(address) < 6:
		return {}
	result = {}
	pins = re.findall(r"(?<!\d)(5\d{2})\s?(\d{3})(?!\d)", address)
	if pins:
		# Entab adds the PIN code field to the end, often after the same PIN typed in the address
		pin = result["pincode"] = "".join(pins[-1])
		address = re.sub(
			rf"[\s,.:-]*(pin\s*code|pincode|pin)?[\s,.:-]*(?<!\d){pin[:3]}\s?{pin[3:]}(?!\d)",
			",",
			address,
			flags=re.IGNORECASE,
		)
	address = re.sub(r"\s*,[\s,]*", ", ", address)
	address = re.sub(r"^[^\w#(]+|[^\w)]+$", "", address)
	if re.search(r"\b(bangalore|bengaluru|banglore|bangaluru|blr)\b", address, re.IGNORECASE):
		result["city"] = "Bengaluru"
	line_1, line_2 = address, ""
	if len(address) > 140:
		cut = address.rfind(",", 0, 140)
		cut = cut if cut > 40 else address.rfind(" ", 0, 140)
		line_1, line_2 = address[:cut].strip(" ,"), address[cut:].strip(" ,")[:140]
	if line_1:
		result["address_line_1"] = line_1
	if line_2:
		result["address_line_2"] = line_2
	return result


def summarise(result):
	"""The preview: the counts, and the lists the office should look at."""
	people, notes, students = result["all_people"], result["notes"], result["students"]

	def count(action, with_mobile=None):
		return sum(
			1
			for p in people
			if p["action"] == action and (with_mobile is None or bool(p["mobile"]) == with_mobile)
		)

	def filled(field):
		return sum(1 for s in students if field in s["changes"])

	return {
		"rows": result["rows"],
		"students": len(students),
		"fathers": sum(1 for p in people if p["role"] == "Father"),
		"mothers": sum(1 for p in people if p["role"] == "Mother"),
		"without_mobile": sum(1 for p in people if not p["mobile"]),
		"renamed": count("rename"),
		"logins_kept": sum(1 for p in people if p["action"] == "rename" and p["has_login"]),
		"new_with_mobile": count("new", True),
		"new_without_mobile": count("new", False),
		"kept": count("keep"),
		"new_links": sum(len(s["new_links"]) for s in students),
		"joined": len(notes.get("joined", [])),
		"joining_dates": filled("joining_date"),
		"birthdays": filled("date_of_birth"),
		"addresses": filled("address_line_1"),
		"emails": sum(1 for p in people if p["email"]),
		"left": len(notes.get("left", [])),
		"certificates": len(result["certificates"]),
		"not_found": notes.get("not_found", []),
		"duplicates": notes.get("duplicates", []),
		"sms_neither": notes.get("sms_neither", []),
		"other_parent": notes.get("other_parent", []),
		"spellings": sorted(notes.get("spellings", []), key=lambda s: s["name"]),
		"both_roles": sorted(notes.get("both_roles", []), key=lambda s: s["name"]),
		"same_number": notes.get("same_number", []),
		"bad_numbers": notes.get("bad_numbers", []),
	}


# --- the import (background job) ----------------------------------------------------------------


def run_import(people, students, certificates=()):
	"""Save the leavers' TC numbers, then link each child to their parents, making or renaming each
	parent when first needed."""
	people = {p["key"]: p for p in people}
	saved, failures, done = {}, [], 0  # saved: parent key -> Guardian, once committed
	set_progress(state="running", done=0, total=len(students), failures=[])
	try:
		for c in certificates:
			frappe.db.set_value("Student", c["student"], "leaving_certificate_number", c["number"])
			note_change(c["student"], _("TC number {0}, from Entab's student list.").format(c["number"]))
		frappe.db.commit()
		for s in students:
			frappe.db.savepoint("student")
			try:
				saved |= update_student(s, people, saved)
			except Exception as e:
				frappe.db.rollback(save_point="student")
				failures.append({"name": display_name(s["name"]), "reason": strip_message(e)})
			done += 1
			if done % 25 == 0:
				frappe.db.commit()
				set_progress(state="running", done=done, total=len(students), failures=failures)
		frappe.db.commit()
		set_progress(
			state="done", done=done, total=len(students), failures=failures, certificates=len(certificates)
		)
	except Exception as e:
		frappe.db.rollback()
		set_progress(
			state="failed", done=done, total=len(students), failures=failures, error=strip_message(e)
		)
		raise


def update_student(s, people, saved) -> dict:
	"""Link one child to their father and mother; returns the parents it saved."""
	student, made, said = s["student"], {}, []
	for role in ("Father", "Mother"):
		key = s["parents"].get(role)
		if not key:
			continue
		p = people[key]
		first_time = key not in saved
		guardian = made[key] = saved.get(key) or save_parent(p)
		link = frappe.db.get_value(
			"Student Guardian", {"parent": student, "parenttype": "Student", "guardian": guardian}, "name"
		)
		if not link:
			idx = frappe.db.count("Student Guardian", {"parent": student, "parenttype": "Student"}) + 1
			frappe.get_doc(
				{
					"doctype": "Student Guardian",
					"parent": student,
					"parenttype": "Student",
					"parentfield": "guardians",
					"idx": idx,
					"guardian": guardian,
					"guardian_name": p["name"],
					"relation": role,
				}
			).db_insert()
		elif key in s["relations"]:
			frappe.db.set_value("Student Guardian", link, "relation", role)
		if not link or key in s["relations"] or (first_time and p["action"] == "rename"):
			said.append(
				f"{role.lower()} {display_name(p['name'])}" + (f" ({p['mobile']})" if p["mobile"] else "")
			)
	if s["changes"]:
		frappe.db.set_value("Student", student, s["changes"])
	details = [
		label
		for field, label in (
			("joining_date", _("date joined")),
			("date_of_birth", _("date of birth")),
			("address_line_1", _("address")),
		)
		if field in s["changes"]
	]
	if said or details:
		note_change(
			student,
			_("From Entab's student list: {0}.").format(
				"; ".join(filter(None, (", ".join(said), ", ".join(details))))
			),
		)
	return made


def save_parent(p) -> str:
	"""The Guardian for one parent: renamed from the stand-in, kept as it is, or made."""
	if p["action"] == "new":
		return (
			frappe.get_doc(
				{
					"doctype": "Guardian",
					"guardian_name": p["name"],
					"mobile_number": p["mobile"],
					"email_address": p["email"],
				}
			)
			.insert(ignore_permissions=True)
			.name
		)
	guardian = p["guardian"]
	g = frappe.db.get_value("Guardian", guardian, ["guardian_name", "email_address", "user"], as_dict=True)
	if p["action"] == "rename" and is_placeholder(g.guardian_name):
		frappe.db.set_value("Guardian", guardian, "guardian_name", p["name"])
		frappe.db.set_value("Student Guardian", {"guardian": guardian}, "guardian_name", p["name"])
		if g.user and is_placeholder(frappe.db.get_value("User", g.user, "full_name")):
			# the login was made in the stand-in's name: it now greets the parent by theirs
			full_name = display_name(p["name"])
			first_name, _space, last_name = full_name.partition(" ")
			frappe.db.set_value(
				"User", g.user, {"first_name": first_name, "last_name": last_name, "full_name": full_name}
			)
	if p["add_mobile"]:
		frappe.db.set_value("Guardian", guardian, "mobile_number", p["mobile"])
	if p["email"] and not g.email_address:
		frappe.db.set_value("Guardian", guardian, "email_address", p["email"])
	return guardian


def set_progress(**state):
	frappe.cache.set_value(PROGRESS_KEY, state | {"at": time.time()}, expires_in_sec=7 * 24 * 3600)
