# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori's staff appraisals, at /montessori-appraisals.

One appraisal per member of staff per school year, in four stages:

1. Self-review: the member of staff rates themselves in each area and writes what went well,
   what they'd like to get better at and the support they'd like. Staff without a login skip it.
2. Head's review: their head rates each area 1 to 5 (with a comment), and writes strengths,
   things to work on and goals for next year. The year's attendance, leave and training are shown
   beside it.
3. Shared: the head shares it. The year in numbers is kept as it was on that day.
4. Acknowledged: the member of staff reads it, adds a comment if they wish, and signs it.

The areas depend on the job: teaching staff, heads, and support staff each have their own.
They are copied into each appraisal, so changing them later doesn't change past years.

Who reviews whom: branch and centre heads review their branch's staff; the director and the
central admin review everyone, the central office and the heads included. Nobody reviews
themselves. A member of staff sees their own appraisal's ratings only once it is shared.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, formatdate, get_fullname, getdate, now_datetime, today

from greendot.attendance import current_year
from greendot.montessori import branches
from greendot.montessori import can_open as can_open_dashboard
from greendot.montessori_staff import (
	CLASS_FIELD,
	LOGIN_FIELD,
	STAFF_FLAG,
	TRAINING,
	TRAINING_FIELD,
	can_edit,
	check_staff,
	edits_every_branch,
	every_branch,
	my_employee,
	service_text,
)

APPRAISAL = "Montessori Appraisal"
SELF, REVIEW, SHARED, SIGNED = "Self-review", "Head's review", "Shared", "Acknowledged"
STAGES = (SELF, REVIEW, SHARED, SIGNED)
NOT_STARTED = "Not started"
SCALE = {1: "Needs support", 2: "Developing", 3: "Good", 4: "Very good", 5: "Outstanding"}
TEXT_LIMIT = 2000

TEACHING, HEADS, SUPPORT = "Teaching", "Heads", "Support"
TEACHING_JOBS = {"Teacher", "Directress", "Assistant Teacher", "Coordinator"}
HEAD_JOBS = {"Branch Head", "Centre Head"}
AREAS = {
	TEACHING: (
		(
			"Prepared environment",
			"The classroom is orderly and inviting; materials are complete and cared for.",
		),
		("Presenting lessons", "Clear, unhurried presentations, matched to each child's readiness."),
		("Observation and records", "Regular observation notes; progress reports on time and well written."),
		("Guiding the children", "Calm, respectful guidance; grace and courtesy; independence encouraged."),
		("Care and safety", "Hygiene, safety and each child's well-being."),
		("Working with parents", "Warm, clear communication; meetings and messages handled well."),
		("Teamwork", "Works well with the co-teacher and the branch team."),
		("Reliability", "Punctual, regular attendance, follows the school's routines."),
		("Learning and growth", "Takes part in training and is open to feedback."),
	),
	HEADS: (
		("Leading the branch team", "Plans the work, sets the tone, solves problems early."),
		("Supporting teachers", "Observes classes, gives useful feedback, helps new staff settle."),
		("Children's progress", "Classrooms are well run; progress reports are complete and on time."),
		("Parents", "Parents feel welcome and informed; concerns are handled well."),
		("Admissions and enquiries", "Enquiries followed up; visits arranged; the branch is well presented."),
		("Safety and premises", "Safety, hygiene and the building looked after."),
		("Records and follow-up", "Attendance, fees follow-up and records kept up to date."),
		("Reliability", "Punctual, regular attendance, follows through on what's agreed."),
		("Learning and growth", "Takes part in training and is open to feedback."),
	),
	SUPPORT: (
		("Care for the children", "Kind, patient and watchful with the children."),
		("Hygiene and cleanliness", "Keeps rooms, washrooms and materials clean and safe."),
		("Doing the job well", "Does their duties fully and carefully."),
		("Teamwork", "Helps the teachers and the team willingly."),
		("Reliability", "Punctual and regular attendance."),
		("Courtesy", "Polite and helpful with parents and visitors."),
	),
}


def kind_of(designation) -> str:
	if designation in HEAD_JOBS:
		return HEADS
	if designation in TEACHING_JOBS:
		return TEACHING
	return SUPPORT


def overall_label(value) -> str | None:
	if not value:
		return None
	return SCALE[min(5, max(1, int(flt(value) + 0.5)))]


# --- who ---------------------------------------------------------------------------------------


def review_branches() -> list[str]:
	"""The branches whose staff this person reviews."""
	if not can_edit():
		return []
	return every_branch() if edits_every_branch() else branches()


def may_review(employee_branch, employee=None) -> bool:
	if not can_edit() or (employee and employee == my_employee()):
		return False
	if edits_every_branch():
		return True
	return bool(employee_branch) and employee_branch in branches()


def get_appraisal_doc(name):
	"""The appraisal, with what this person may do with it."""
	check_staff()
	if not frappe.db.exists(APPRAISAL, name):
		frappe.throw(_("No such appraisal."), frappe.DoesNotExistError)
	doc = frappe.get_doc(APPRAISAL, name)
	reviewer = may_review(doc.branch, doc.employee)
	subject = doc.employee == my_employee()
	if not (reviewer or subject):
		frappe.throw(_("You can't see this appraisal."), frappe.PermissionError)
	return doc, reviewer, subject


def years() -> list[str]:
	now = current_year()
	used = frappe.get_all(APPRAISAL, pluck="year", distinct=True)
	return sorted({y for y in [now, *used] if y}, reverse=True)


def year_bounds(year):
	start, end = frappe.db.get_value("Academic Year", year, ["year_start_date", "year_end_date"]) or (
		None,
		None,
	)
	if not start:
		frappe.throw(_("The school year {0} isn't set up.").format(year))
	return getdate(start), getdate(end)


# --- the list ----------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_page(year=None, branch=None):
	check_staff()
	year = year or current_year()
	if not year:
		frappe.throw(_("No school year is set up for today."))
	me = my_employee()
	mine = review_branches()
	shown = mine if not branch or branch == "all" else [b for b in mine if b == branch]
	if branch and branch != "all" and not shown:
		frappe.throw(_("You can't see the {0} branch.").format(branch), frappe.PermissionError)
	central = edits_every_branch() and (not branch or branch == "all")
	rows = staff_rows(year, shown, central, me) if mine else []
	counts = {s: 0 for s in (NOT_STARTED, *STAGES)}
	for r in rows:
		counts[r["stage"]] += 1
	return {
		"year": year,
		"years": years(),
		"reviewer": bool(mine),
		"branches": mine,
		"branch": branch if branch in mine else "all",
		"staff": rows,
		"counts": counts,
		"averages": area_averages(year, [r["appraisal"] for r in rows if r["stage"] in (SHARED, SIGNED)]),
		"mine": my_appraisals(me),
		"me": me,
		"scale": SCALE,
		"dashboard": can_open_dashboard(),
	}


def staff_rows(year, shown, central, me) -> list[dict]:
	staff = frappe.get_all(
		"Employee",
		filters={STAFF_FLAG: 1, "status": "Active"},
		fields=["name", "employee_name", "designation", "branch", CLASS_FIELD, LOGIN_FIELD],
		order_by="employee_name asc",
	)
	staff = [s for s in staff if s.name != me and (s.branch in shown or (central and not s.branch))]
	done = {
		a.employee: a
		for a in frappe.get_all(
			APPRAISAL,
			filters={"year": year, "employee": ["in", [s.name for s in staff] or [""]]},
			fields=["name", "employee", "status", "overall", "overall_label"],
		)
	}
	out = []
	for s in staff:
		a = done.get(s.name)
		out.append(
			{
				"employee": s.name,
				"name": s.employee_name,
				"job": " · ".join(x for x in (s.designation, s.get(CLASS_FIELD)) if x),
				"branch": s.branch or "Central office",
				"login": bool(s.get(LOGIN_FIELD)),
				"appraisal": a.name if a else None,
				"stage": a.status if a else NOT_STARTED,
				"overall": flt(a.overall, 1) if a and a.overall else None,
				"overall_label": a.overall_label if a else None,
			}
		)
	order = {s: i for i, s in enumerate((REVIEW, SELF, NOT_STARTED, SHARED, SIGNED))}
	return sorted(out, key=lambda r: (order[r["stage"]], r["branch"], r["name"]))


def area_averages(year, names) -> list[dict]:
	"""Average rating per area over the shared appraisals shown, weakest first."""
	if not names:
		return []
	rows = frappe.db.sql(
		"""select area, avg(rating), count(*) from `tabMontessori Appraisal Rating`
		where parent in %(n)s and parenttype = %(t)s and rating > 0 group by area""",
		{"n": tuple(names), "t": APPRAISAL},
	)
	return sorted(
		({"area": a, "average": round(flt(v), 1), "people": cint(n)} for a, v, n in rows),
		key=lambda r: r["average"],
	)


def my_appraisals(me) -> list[dict]:
	if not me:
		return []
	return [
		{
			"name": a.name,
			"year": a.year,
			"stage": a.status,
			"overall_label": a.overall_label if a.status in (SHARED, SIGNED) else None,
		}
		for a in frappe.get_all(
			APPRAISAL,
			filters={"employee": me},
			fields=["name", "year", "status", "overall_label"],
			order_by="year desc",
		)
	]


# --- starting -----------------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def start(year, employees=None, branch=None):
	"""Start appraisals for these staff (or everyone shown who hasn't one) for the year."""
	check_staff()
	if not review_branches():
		frappe.throw(_("Only the heads can start appraisals."), frappe.PermissionError)
	year_bounds(year)
	if employees:
		wanted = frappe.parse_json(employees) if isinstance(employees, str) else employees
	else:
		page = get_page(year, branch)
		wanted = [r["employee"] for r in page["staff"] if r["stage"] == NOT_STARTED]
	made = 0
	for employee in wanted:
		e = frappe.db.get_value(
			"Employee",
			{"name": employee, STAFF_FLAG: 1, "status": "Active"},
			["name", "employee_name", "designation", "branch", CLASS_FIELD, LOGIN_FIELD],
			as_dict=True,
		)
		if not e or not may_review(e.branch, e.name):
			frappe.throw(_("You can't start an appraisal for that member of staff."), frappe.PermissionError)
		if frappe.db.exists(APPRAISAL, {"employee": e.name, "year": year}):
			continue
		kind = kind_of(e.designation)
		doc = frappe.get_doc(
			{
				"doctype": APPRAISAL,
				"employee": e.name,
				"employee_name": e.employee_name,
				"designation": e.designation,
				"classroom": e.get(CLASS_FIELD),
				"branch": e.branch,
				"year": year,
				"kind": kind,
				"status": SELF if e.get(LOGIN_FIELD) else REVIEW,
				"ratings": [{"area": a, "hint": h} for a, h in AREAS[kind]],
			}
		)
		doc.insert(ignore_permissions=True)
		made += 1
	return {"made": made, "page": get_page(year, branch)}


@frappe.whitelist(methods=["POST"])
def remove(name):
	"""Take back an appraisal that hasn't been shared yet."""
	doc, reviewer, _subject = get_appraisal_doc(name)
	if not reviewer or doc.status in (SHARED, SIGNED):
		frappe.throw(_("Only an appraisal that hasn't been shared can be removed."), frappe.PermissionError)
	frappe.delete_doc(APPRAISAL, name, ignore_permissions=True)
	return {"removed": 1}


# --- one appraisal -----------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_appraisal(name):
	doc, reviewer, subject = get_appraisal_doc(name)
	return payload(doc, reviewer, subject)


def payload(doc, reviewer, subject) -> dict:
	shown_review = reviewer or doc.status in (SHARED, SIGNED)
	all_rated = all(cint(r.rating) for r in doc.ratings)
	e = frappe.db.get_value(
		"Employee", doc.employee, ["date_of_joining", "relieving_date", "status", LOGIN_FIELD], as_dict=True
	)
	return {
		"name": doc.name,
		"employee": doc.employee,
		"employee_name": doc.employee_name,
		"first_name": (doc.employee_name or "").split(" ")[0],
		"job": " · ".join(x for x in (doc.designation, doc.classroom) if x),
		"branch": doc.branch or "Central office",
		"year": doc.year,
		"kind": doc.kind,
		"stage": doc.status,
		"has_login": bool(e and e.get(LOGIN_FIELD)),
		"self": {
			"went_well": doc.self_went_well or "",
			"improve": doc.self_improve or "",
			"support": doc.self_support or "",
			"sent": formatdate(doc.self_sent_on, "d MMM yyyy") if doc.self_sent_on else None,
		}
		if (subject or doc.self_sent_on or doc.status != SELF)
		else None,
		"ratings": [
			{
				"idx": r.idx,
				"area": r.area,
				"hint": r.hint,
				"self_rating": (cint(r.self_rating) or None) if (subject or doc.self_sent_on) else None,
				"rating": (cint(r.rating) or None) if shown_review else None,
				"comment": (r.comment or "") if shown_review else "",
			}
			for r in doc.ratings
		],
		"review": {
			"strengths": doc.strengths or "",
			"to_work_on": doc.to_work_on or "",
			"goals": doc.goals or "",
			"overall": flt(doc.overall, 1) if doc.overall else None,
			"overall_label": doc.overall_label,
			"reviewer": doc.reviewer_name,
			"shared": formatdate(doc.shared_on, "d MMM yyyy") if doc.shared_on else None,
		}
		if shown_review
		else None,
		"reply": {
			"comment": doc.staff_comment or "",
			"signed": formatdate(doc.acknowledged_on, "d MMM yyyy") if doc.acknowledged_on else None,
		},
		"facts": json.loads(doc.facts)
		if doc.facts
		else (year_facts(doc.employee, doc.year, e) if reviewer else None),
		"service": service_text(e.date_of_joining, e.relieving_date if e.status == "Left" else None)
		if e
		else None,
		"scale": SCALE,
		"can_self": subject and doc.status == SELF,
		"can_review": reviewer and doc.status in (SELF, REVIEW),
		"can_share": reviewer and doc.status in (SELF, REVIEW),
		"all_rated": all_rated,
		"can_take_back": reviewer and doc.status == SHARED,
		"can_sign": subject and doc.status == SHARED,
		"can_remove": reviewer and doc.status in (SELF, REVIEW),
		"can_print": shown_review,
		"reviewer": reviewer,
		"subject": subject,
	}


def year_facts(employee, year, e=None) -> dict:
	"""The year so far in numbers: attendance, leave and training."""
	start, end = year_bounds(year)
	end = min(end, getdate(today()))
	counts = {"Present": 0, "Absent": 0, "Half Day": 0, "On Leave": 0}
	for status, n in frappe.db.sql(
		"""select status, count(*) from tabAttendance where employee = %s and docstatus = 1
		and attendance_date between %s and %s group by status""",
		(employee, start, end),
	):
		counts[status] = cint(n)
	marked = sum(counts.values())
	present = counts["Present"] + 0.5 * counts["Half Day"]
	leave = frappe.db.sql(
		"""select sum(days) from `tabMontessori Staff Leave` where employee = %s and status = 'Approved'
		and from_date <= %s and to_date >= %s""",
		(employee, end, start),
	)[0][0]
	training = frappe.get_all(
		TRAINING,
		filters={
			"parent": employee,
			"parenttype": "Employee",
			"parentfield": TRAINING_FIELD,
			"on": ["between", [start, end]],
		},
		fields=["title", "hours"],
		order_by="on asc",
	)
	return {
		"period": f"{formatdate(start, 'd MMM yyyy')} to {formatdate(end, 'd MMM yyyy')}",
		"attendance": counts,
		"marked": marked,
		"attendance_pct": round(100 * present / marked) if marked else None,
		"leave_days": flt(leave),
		"training": [t.title for t in training],
		"training_hours": sum(flt(t.hours) for t in training),
	}


def text(value) -> str:
	return str(value or "").strip()[:TEXT_LIMIT]


def rating(value, label):
	if value in (None, "", 0, "0"):
		return 0
	v = cint(value)
	if v not in SCALE:
		frappe.throw(_("{0}: choose a rating from 1 to 5.").format(label))
	return v


@frappe.whitelist(methods=["POST"])
def save_self(name, values, send=0):
	"""The member of staff's own self-review; send=1 passes it to their head."""
	doc, _reviewer, subject = get_appraisal_doc(name)
	if not subject or doc.status != SELF:
		frappe.throw(_("This self-review can't be changed now."), frappe.PermissionError)
	values = frappe.parse_json(values) if isinstance(values, str) else values or {}
	doc.self_went_well = text(values.get("went_well"))
	doc.self_improve = text(values.get("improve"))
	doc.self_support = text(values.get("support"))
	given = {cint(k): v for k, v in (values.get("ratings") or {}).items()}
	for r in doc.ratings:
		r.self_rating = rating(given.get(r.idx), r.area)
	if cint(send):
		if not (doc.self_went_well or doc.self_improve or any(cint(r.self_rating) for r in doc.ratings)):
			frappe.throw(_("Rate yourself or write a few words before sending."))
		doc.status = REVIEW
		doc.self_sent_on = now_datetime()
	doc.save(ignore_permissions=True)
	return payload(doc, False, True)


@frappe.whitelist(methods=["POST"])
def save_review(name, values, share=0):
	"""The head's ratings and comments; share=1 shares it with the member of staff."""
	doc, reviewer, _subject = get_appraisal_doc(name)
	if not reviewer or doc.status not in (SELF, REVIEW):
		frappe.throw(_("This appraisal can't be changed now."), frappe.PermissionError)
	values = frappe.parse_json(values) if isinstance(values, str) else values or {}
	given = {cint(k): v or {} for k, v in (values.get("ratings") or {}).items()}
	for r in doc.ratings:
		g = given.get(r.idx, {})
		r.rating = rating(g.get("rating"), r.area)
		r.comment = text(g.get("comment"))[:500]
	doc.strengths = text(values.get("strengths"))
	doc.to_work_on = text(values.get("to_work_on"))
	doc.goals = text(values.get("goals"))
	rated = [cint(r.rating) for r in doc.ratings if cint(r.rating)]
	doc.overall = round(sum(rated) / len(rated), 1) if rated else 0
	doc.overall_label = overall_label(doc.overall)
	doc.reviewer = frappe.session.user
	doc.reviewer_name = get_fullname(frappe.session.user)
	if cint(share):
		missing = [r.area for r in doc.ratings if not cint(r.rating)]
		if missing:
			frappe.throw(_("Rate every area before sharing. Not rated yet: {0}.").format(", ".join(missing)))
		if not doc.strengths:
			frappe.throw(_("Write their strengths before sharing."))
		doc.facts = json.dumps(year_facts(doc.employee, doc.year))
		doc.status = SHARED
		doc.shared_on = now_datetime()
	elif doc.status == SELF and cint(values.get("skip_self")):
		doc.status = REVIEW
	doc.save(ignore_permissions=True)
	return payload(doc, True, False)


@frappe.whitelist(methods=["POST"])
def take_back(name):
	"""Un-share it to change something, before they've signed."""
	doc, reviewer, _subject = get_appraisal_doc(name)
	if not reviewer or doc.status != SHARED:
		frappe.throw(
			_("Only a shared appraisal that hasn't been signed can be taken back."), frappe.PermissionError
		)
	doc.status = REVIEW
	doc.shared_on = None
	doc.facts = None
	doc.save(ignore_permissions=True)
	return payload(doc, True, False)


@frappe.whitelist(methods=["POST"])
def sign(name, comment=None):
	"""The member of staff has read it: their comment and the date."""
	doc, _reviewer, subject = get_appraisal_doc(name)
	if not subject or doc.status != SHARED:
		frappe.throw(_("This appraisal can't be signed now."), frappe.PermissionError)
	doc.staff_comment = text(comment)
	doc.status = SIGNED
	doc.acknowledged_on = now_datetime()
	doc.save(ignore_permissions=True)
	return payload(doc, False, True)


# --- for the staff profile -----------------------------------------------------------------------


def for_profile(employee) -> list[dict]:
	"""This person's appraisals as the viewer may see them, for /montessori-staff."""
	branch = frappe.db.get_value("Employee", employee, "branch")
	reviewer = may_review(branch, employee)
	subject = employee == my_employee()
	if not (reviewer or subject):
		return []
	return [
		{
			"name": a.name,
			"year": a.year,
			"stage": a.status,
			"overall_label": a.overall_label if (reviewer or a.status in (SHARED, SIGNED)) else None,
		}
		for a in frappe.get_all(
			APPRAISAL,
			filters={"employee": employee},
			fields=["name", "year", "status", "overall_label"],
			order_by="year desc",
		)
	]
