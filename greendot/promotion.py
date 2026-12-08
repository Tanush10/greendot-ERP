# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Moving up at the end of the school year, at /promotion (System Managers).

The page sets up next school year (the Academic Year, 1 April to 31 March, and its 34 classes) and
puts every current child into next year's class: by default the next class up in the same section
(Grade 5-A to Grade 6-A), shared out across the sections where that section doesn't exist next year
(Grade 1-E to Grade 2), Montessori one class on (M-4 Flower to Grade 1), and Grade 10 leaving. The
office can change where a whole class goes, or one child (to keep them back, say).

It only adds next year's classes and enrolments; this year is left as it is, so the page can run
any time before the new year starts, and again to correct it. Running it again keeps children where
they were put unless their choice changed. Roll numbers next year go by name until the year starts.

Once the new year has started, the page lists the children who weren't given a class for it (Grade
10 who passed out, and anyone else left out) and marks them as left on the last day of the old year.
"""

import time
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, add_months, add_years, formatdate, getdate, today
from frappe.utils.background_jobs import is_job_enqueued

from greendot.attendance import academic_years_on, short_label
from greendot.parent_home import display_name
from greendot.school_structure import PROGRAM_ORDER, create_school_structure, school_classes
from greendot.student_import import strip_message
from greendot.students import note_change

JOB_ID = "greendot-promotion"
PROGRESS_KEY = "greendot:promotion"
LEAVE = "leave"
SHARE = "share:"  # "share:Grade 2": shared out across that class's sections
WITH_CLASS = ""  # a child's choice: wherever their class goes


def check_role():
	frappe.only_for("System Manager")


# --- endpoints ----------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_page():
	check_role()
	years = the_years()
	if not years:
		return {"no_year": True}
	old, new = years["old"], years["new"]
	placed = placements(new["name"])
	classes = []
	for program, _abbr, section, group in school_classes(old["name"]):
		children = class_children(group)
		if not children:
			continue
		classes.append(
			{
				"group": group,
				"label": short_label(group),
				"program": program,
				"choice": default_choice(program, section, new["name"]),
				"children": [
					{
						"student": c.student,
						"name": display_name(c.student_name),
						"roll": c.group_roll_number,
						"placed": short_label(placed[c.student]) if c.student in placed else None,
					}
					for c in children
				],
			}
		)
	started = getdate(today()) >= getdate(new["start"])
	return {
		"old": old,
		"new": new,
		"started": started,
		"classes": classes,
		"targets": targets(new["name"]),
		"placed": len(placed),
		"sizes": [
			{"label": short_label(g), "count": n}
			for g in [g for *_x, g in school_classes(new["name"])]
			if (n := sum(1 for target in placed.values() if target == g))
		],
		"not_placed": not_placed(old["name"], new["name"]) if started else [],
		"progress": progress(),
	}


@frappe.whitelist(methods=["POST"])
def start(choices, children=None):
	"""Move them up in the background. choices: {class group: choice}; children: {student: choice}."""
	check_role()
	years = the_years()
	if not years:
		frappe.throw(_("Set up this school year first."))
	choices = frappe.parse_json(choices) if isinstance(choices, str) else choices or {}
	children = frappe.parse_json(children) if isinstance(children, str) else children or {}
	allowed = {t["value"] for t in targets(years["new"]["name"])}
	for choice in [*choices.values(), *children.values()]:
		if choice and choice not in allowed:
			frappe.throw(_("Not a class next year: {0}").format(choice))
	if is_job_enqueued(JOB_ID):
		frappe.throw(_("Children are already being moved up. Wait for it to finish."))
	set_progress(state="queued", done=0, total=0, failures=[])
	frappe.enqueue(
		"greendot.promotion.run",
		queue="long",
		timeout=2 * 3600,
		job_id=JOB_ID,
		deduplicate=True,
		enqueue_after_commit=True,
		old_year=years["old"]["name"],
		new_year=years["new"]["name"],
		choices=choices,
		children=children,
	)
	return progress()


@frappe.whitelist(methods=["GET"])
def progress():
	check_role()
	state = frappe.cache.get_value(PROGRESS_KEY) or {"state": "none"}
	waited = time.time() - state.get("at", 0)
	if (
		state.get("state") == "running" or (state.get("state") == "queued" and waited > 60)
	) and not is_job_enqueued(JOB_ID):
		state["state"] = "stopped"  # the worker died or was restarted; starting again carries on
	return state


@frappe.whitelist(methods=["POST"])
def mark_left():
	"""Once the new year has started: everyone from last year without a class this year has left."""
	check_role()
	years = the_years()
	if not years or getdate(today()) < getdate(years["new"]["start"]):
		frappe.throw(_("Children can be marked as left once the new school year has started."))
	old_end = getdate(years["old"]["end"])
	left = not_placed(years["old"]["name"], years["new"]["name"])
	for c in left:
		reason = (
			_("Finished Grade 10")
			if c["program"] == "Grade 10"
			else _("Didn't continue to {0}").format(years["new"]["name"])
		)
		frappe.db.set_value(
			"Student",
			c["student"],
			{"enabled": 0, "date_of_leaving": old_end, "reason_for_leaving": f"Other: {reason}"},
		)
		note_change(
			c["student"],
			_("Marked as left school on {0}: {1}.").format(formatdate(old_end, "d MMM yyyy"), reason),
		)
	return {"marked": len(left)}


# --- the years ----------------------------------------------------------------------------------


def the_years() -> dict | None:
	"""The year children move up from and the year they move into.

	Usually this school year and the next. In a new year's first months it is still last year into
	this one while nobody is in this year's classes yet, or last year's children without a class
	this year haven't been marked as left."""
	years = academic_years_on(today())
	if not years:
		return None
	old = year_info(years[0])
	before = previous_year(old)
	if before and class_count(before["name"]):
		early = getdate(today()) < add_months(getdate(old["start"]), 6)
		if not class_count(old["name"]) or (early and not_placed(before["name"], old["name"])):
			old = before
	new = year_info(next_name(old["name"])) or {
		"name": next_name(old["name"]),
		"start": str(add_days(old["end"], 1)),
		"end": str(add_years(getdate(old["end"]), 1)),
		"exists": False,
	}
	return {"old": old, "new": new}


def year_info(name) -> dict | None:
	row = frappe.db.get_value("Academic Year", name, ["year_start_date", "year_end_date"])
	if not row:
		return None
	return {"name": name, "start": str(row[0]), "end": str(row[1]), "exists": True}


def previous_year(year) -> dict | None:
	name = frappe.db.get_value("Academic Year", {"year_end_date": add_days(year["start"], -1)}, "name")
	return year_info(name) if name else None


def next_name(name) -> str:
	"""2026-27 -> 2027-28."""
	first = int(name[:4]) + 1
	return f"{first}-{str(first + 1)[-2:]}"


def class_count(year) -> int:
	return frappe.db.count(
		"Student Group Student",
		{"parent": ["in", [g for *_x, g in school_classes(year)]], "active": 1},
	)


# --- where children go --------------------------------------------------------------------------


def next_program(program) -> str | None:
	"""M-0 -> M-1 ... M-4 -> Grade 1 ... Grade 9 -> Grade 10; Grade 10 -> None (they leave)."""
	order = PROGRAM_ORDER
	i = order.index(program) if program in order else -1
	return order[i + 1] if 0 <= i < len(order) - 1 else None


def default_choice(program, section, new_year) -> str:
	up = next_program(program)
	if not up:
		return LEAVE
	same = [g for p, _a, s, g in school_classes(new_year) if p == up and s == section]
	if same:
		return same[0]
	sections = [g for p, _a, _s, g in school_classes(new_year) if p == up]
	return sections[0] if len(sections) == 1 else SHARE + up


def targets(new_year) -> list[dict]:
	"""Every choice for next year: each class, sharing out across a class's sections, or leaving."""
	out = []
	for program in PROGRAM_ORDER:
		groups = [g for p, _a, _s, g in school_classes(new_year) if p == program]
		if len(groups) > 1:
			sections = "".join(s for p, _a, s, _g in school_classes(new_year) if p == program)
			out.append({"value": SHARE + program, "label": f"{program}, shared out across {sections}"})
		out += [{"value": g, "label": short_label(g)} for g in groups]
	out.append({"value": LEAVE, "label": "Leaves the school"})
	return out


def class_children(group):
	return frappe.get_all(
		"Student Group Student",
		filters={"parent": group, "active": 1},
		fields=["student", "student_name", "group_roll_number"],
		order_by="group_roll_number asc, student_name asc",
	)


def placements(new_year) -> dict:
	"""{student: next year's class}, for children already put in one."""
	groups = [g for *_x, g in school_classes(new_year)]
	return dict(
		frappe.get_all(
			"Student Group Student",
			filters={"parent": ["in", groups], "active": 1},
			fields=["student", "parent"],
			as_list=True,
		)
	)


def not_placed(old_year, new_year) -> list[dict]:
	"""Children in a class last year, still on the school's list, with no class this year."""
	placed = placements(new_year)
	gone = set(frappe.get_all("Student", filters={"enabled": 0}, pluck="name"))
	out = []
	for program, _a, _s, group in school_classes(old_year):
		for c in class_children(group):
			if c.student in placed or c.student in gone:
				continue
			out.append(
				{
					"student": c.student,
					"name": display_name(c.student_name),
					"class": short_label(group),
					"program": program,
				}
			)
	return out


# --- moving them up (background job) ------------------------------------------------------------


def run(old_year, new_year, choices, children):
	failures, done = [], 0
	set_progress(state="running", done=0, total=0, failures=[], current=_("Setting up {0}").format(new_year))
	try:
		make_year(old_year, new_year)
		plan = place_everyone(old_year, new_year, choices, children)
		placed = placements(new_year)
		set_progress(state="running", done=0, total=len(plan), failures=[])
		moves = defaultdict(list)  # next year's class -> children joining it
		for student, (name, target, old_group) in plan.items():
			done += 1
			now = placed.get(student)
			if target == now:
				continue
			frappe.db.savepoint("child")
			try:
				leave_class(student, now, new_year)
				if now:
					moves.setdefault(now, [])  # the class they left gets its roll numbers redone too
				if target:
					enrol(student, target, new_year)
					moves[target].append((student, name))
				note_change(
					student,
					_("Moving up: {0} for {1}.").format(short_label(target), new_year)
					if target
					else _("Won't be in a class in {0} (leaves after {1}).").format(
						new_year, short_label(old_group)
					),
				)
			except Exception as e:
				frappe.db.rollback(save_point="child")
				failures.append({"name": name, "reason": strip_message(e)})
			if done % 25 == 0:
				set_progress(state="running", done=done, total=len(plan), failures=failures)
				frappe.db.commit()
		set_progress(
			state="running", done=done, total=len(plan), failures=failures, current=_("Roll numbers")
		)
		started = getdate(today()) >= getdate(
			frappe.db.get_value("Academic Year", new_year, "year_start_date")
		)
		for group, joining in moves.items():
			add_to_class(group, joining, renumber=not started)
		frappe.db.commit()
		set_progress(
			state="done",
			done=done,
			total=len(plan),
			failures=failures,
			placed=len(placements(new_year)),
			leaving=sum(1 for _n, target, _g in plan.values() if not target),
		)
	except Exception as e:
		frappe.db.rollback()
		set_progress(state="failed", done=done, total=0, failures=failures, error=strip_message(e))
		raise


def make_year(old_year, new_year):
	if not frappe.db.exists("Academic Year", new_year):
		end = getdate(frappe.db.get_value("Academic Year", old_year, "year_end_date"))
		frappe.get_doc(
			{
				"doctype": "Academic Year",
				"academic_year_name": new_year,
				"year_start_date": add_days(end, 1),
				"year_end_date": add_years(end, 1),
			}
		).insert(ignore_permissions=True)
	create_school_structure(new_year, ignore_permissions=True)
	frappe.db.commit()


def place_everyone(old_year, new_year, choices, children) -> dict:
	"""{student: (name, next year's class or None to leave, this year's class)}."""
	placed = placements(new_year)
	plan, sharing = {}, defaultdict(list)
	for program, _a, section, group in school_classes(old_year):
		for c in class_children(group):
			if not frappe.db.get_value("Student", c.student, "enabled"):
				continue
			choice = children.get(c.student) or choices.get(group)
			if not choice and c.student in placed:  # nothing changed for them this time: they stay put
				plan[c.student] = (c.student_name, placed[c.student], group)
				continue
			choice = choice or default_choice(program, section, new_year)
			if choice == LEAVE:
				plan[c.student] = (c.student_name, None, group)
			elif choice.startswith(SHARE):
				sharing[choice.removeprefix(SHARE)].append((c.student, c.student_name, group))
			else:
				plan[c.student] = (c.student_name, choice, group)
	moving = set(plan) | {k[0] for kids in sharing.values() for k in kids}
	for program, kids in sharing.items():
		sections = [g for p, _a, _s, g in school_classes(new_year) if p == program]
		# how full each section is already: children put there who aren't moving now, and this run's
		size = {
			g: sum(1 for s, target in placed.items() if target == g and s not in moving) for g in sections
		}
		for _name, target, _g in plan.values():
			if target in size:
				size[target] += 1
		waiting = []
		for student, name, group in kids:
			if placed.get(student) in size:  # shared out before: stays where they were put
				plan[student] = (name, placed[student], group)
				size[placed[student]] += 1
			else:
				waiting.append((student, name, group))
		# girls and boys by name, each to the smallest section, so sections come out even and mixed
		genders = dict(
			frappe.get_all(
				"Student",
				filters={"name": ["in", [k[0] for k in waiting] or [""]]},
				fields=["name", "gender"],
				as_list=True,
			)
		)
		for student, name, group in sorted(waiting, key=lambda k: (genders.get(k[0]) or "", k[1].lower())):
			target = min(sections, key=lambda g: (size[g], sections.index(g)))
			size[target] += 1
			plan[student] = (name, target, group)
	return plan


def leave_class(student, group, new_year):
	"""Take the child out of next year's class they were put in, and cancel that enrolment."""
	if not group:
		return
	frappe.db.delete("Student Group Student", {"parent": group, "student": student})
	for name in frappe.get_all(
		"Program Enrollment",
		filters={"student": student, "academic_year": new_year, "docstatus": 1},
		pluck="name",
	):
		doc = frappe.get_doc("Program Enrollment", name)
		doc.flags.ignore_permissions = True
		doc.cancel()


def enrol(student, group, new_year):
	program, batch = frappe.db.get_value("Student Group", group, ["program", "batch"])
	joined = frappe.db.get_value("Student", student, "joining_date")
	doc = frappe.get_doc(
		{
			"doctype": "Program Enrollment",
			"student": student,
			"program": program,
			"academic_year": new_year,
			"student_batch_name": batch,
			"enrollment_date": frappe.db.get_value("Academic Year", new_year, "year_start_date"),
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	doc.submit()
	# Education sets the joining date from the earliest enrolment; keep the real one (from Entab).
	frappe.db.set_value("Student", student, "joining_date", joined)


def add_to_class(group, joining, renumber):
	"""Add the children to next year's class; before the year starts, roll numbers go by name."""
	doc = frappe.get_doc("Student Group", group)
	present = {d.student for d in doc.students}
	used = [d.group_roll_number or 0 for d in doc.students]
	for student, name in joining:
		if student not in present:
			doc.append(
				"students",
				{
					"student": student,
					"student_name": name,
					"group_roll_number": max(used, default=0) + 1,
					"active": 1,
				},
			)
			used.append(max(used, default=0) + 1)
	if renumber:
		rows = sorted(doc.students, key=lambda d: (not d.active, display_name(d.student_name).lower()))
		for i, d in enumerate(rows, 1):
			d.idx = i
			d.group_roll_number = i
		doc.students = rows
	doc.flags.ignore_permissions = True
	doc.save()


def set_progress(**state):
	frappe.cache.set_value(PROGRESS_KEY, state | {"at": time.time()}, expires_in_sec=7 * 24 * 3600)
