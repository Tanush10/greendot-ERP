# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""WhatsApp messages that go out without anyone tapping a button, and the "send to all" buttons.

Each is turned on in WhatsApp Settings and needs its approved template (see greendot.whatsapp):

- Absence: once a day at the set time (10:30 am unless changed), to the first parent of each child
  marked Absent (not On leave) in either school, unless the office already messaged them.
- Birthday: International School children, at the set time on school days; birthdays over a
  weekend or holiday get theirs on the next school day.
- Fee receipt: when fees are taken at the counter.
- Notice: when the International School posts a notice, or Green Dot Montessori a circular to
  parents; one message per parent's number, waiting for 8 am if it's late.
- Fee reminder: on the chosen day each month, for children whose fees are overdue, unless they were
  reminded in the past week.

Nothing is sent twice: a child already messaged for the day (by tap or automatically) is skipped.
Messages always go to the first parent on the child's record, the one the office messages.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, formatdate, get_time, get_url, getdate, now_datetime, today

from greendot.parent_home import current_classes, display_name, parent_contacts
from greendot.parent_messages import rupees
from greendot.whatsapp import (
	ABSENCE,
	BIRTHDAY,
	FAILED,
	FEE_REMINDER,
	INTERNATIONAL,
	MESSAGE,
	MONTESSORI,
	NOTICE,
	RECEIPT,
	SCHOOL_NAMES,
	SETTINGS,
	is_on,
	kick,
	note_twin,
	queue,
	school_name,
	settings,
)

REMIND_GAP_DAYS = 7  # a family reminded about fees in the past week isn't reminded again


# --- the clock ---------------------------------------------------------------------------------


def run():
	"""Every five minutes: start each automatic message once its time has come today."""
	s = settings()
	if not is_on(s=s):
		return
	now = now_datetime()
	day = getdate(today())
	if cint(s.auto_absence) and is_on(ABSENCE, s) and due(s.last_absence, s.absence_time, "10:30", now):
		frappe.db.set_single_value(SETTINGS, "last_absence", day)
		send_absences()
	if cint(s.auto_birthday) and is_on(BIRTHDAY, s) and due(s.last_birthday, s.birthday_time, "08:30", now):
		frappe.db.set_single_value(SETTINGS, "last_birthday", day)
		send_birthdays()
	reminder_day = cint(s.reminder_day)
	if (
		reminder_day
		and day.day == reminder_day
		and is_on(FEE_REMINDER, s)
		and due(s.last_reminder, s.reminder_time, "11:00", now)
	):
		frappe.db.set_single_value(SETTINGS, "last_reminder", day)
		send_fee_reminders()
	frappe.db.commit()


def due(last_run, at, default, now) -> bool:
	"""Not run today yet, and its time has come."""
	return (not last_run or getdate(last_run) < now.date()) and now.time() >= get_time(at or default)


def already(kind, students, since=None, day=None, reference=None) -> set:
	"""Children already sent this kind of message (by tap or automatically; failed ones don't count)."""
	if not students:
		return set()
	filters = {"kind": kind, "student": ["in", list(students)], "status": ["!=", FAILED]}
	if day:
		filters["day"] = day
	if since:
		filters["creation"] = [">=", since]
	if reference:
		filters["reference_name"] = reference
	return set(frappe.get_all(MESSAGE, filters=filters, pluck="student"))


def first_mobiles(students) -> dict:
	"""{student: the first parent's mobile}: the number the office messages."""
	return {s: c[0]["mobile"] for s, c in parent_contacts(list(students)).items() if c}


def branches_of(students) -> dict:
	return dict(
		frappe.get_all(
			"Student",
			filters={"name": ["in", list(students) or [""]], "gd_branch": ["is", "set"]},
			fields=["name", "gd_branch"],
			as_list=True,
		)
	)


def school_and_branch(student, branches) -> tuple[str, str | None]:
	branch = branches.get(student)
	return (MONTESSORI, branch) if branch else (INTERNATIONAL, None)


# --- absences ----------------------------------------------------------------------------------


def absence_params(name, class_label, day, school, branch) -> list[str]:
	return [school_name(school, branch), name, class_label or "the class", formatdate(day, "EEEE d MMMM")]


def send_absences(school=None) -> int:
	"""Today's absent children (either school, or just one) whose parents haven't been messaged."""
	day = today()
	rows = frappe.get_all(
		"Student Attendance",
		filters={"date": day, "status": "Absent", "docstatus": 1},
		fields=["student", "student_name", "student_group"],
	)
	students = [r.student for r in rows]
	branches = branches_of(students)
	if school:
		rows = [r for r in rows if school_and_branch(r.student, branches)[0] == school]
	done = already(ABSENCE, [r.student for r in rows], day=day)
	mobiles = first_mobiles([r.student for r in rows if r.student not in done])
	from greendot.attendance import short_label

	count = 0
	for r in rows:
		mobile = mobiles.get(r.student)
		if r.student in done or not mobile:
			continue
		which, branch = school_and_branch(r.student, branches)
		queue(
			ABSENCE,
			mobile,
			absence_params(
				display_name(r.student_name), short_label(r.student_group or ""), day, which, branch
			),
			student=r.student,
			day=day,
			school=which,
			branch=branch,
			start=False,
			automatic=True,
		)
		done.add(r.student)
		count += 1
	if count:
		kick()
	return count


@frappe.whitelist(methods=["POST"])
def message_all_absent():
	"""/overview: message every absent child's parent now (International School)."""
	from greendot.parent_messages import can_message_absences

	if not can_message_absences():
		frappe.throw(_("Only the school office can message parents."), frappe.PermissionError)
	if not is_on(ABSENCE):
		frappe.throw(_("WhatsApp sending isn't set up for absence messages."))
	return {"queued": send_absences(INTERNATIONAL)}


# --- birthdays ---------------------------------------------------------------------------------


def birthday_params(names) -> list[str]:
	joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
	return [joined, SCHOOL_NAMES[INTERNATIONAL]]


def send_birthdays() -> int:
	"""Today's wishes (and belated ones after a holiday), one per family, on school days only."""
	from greendot.attendance import holidays_between
	from greendot.birthdays import birthday_children, birthday_dates, family_wishes

	day = getdate(today())
	if day in holidays_between(day, day):
		return 0
	count = 0
	for wish in family_wishes(birthday_children(birthday_dates(day)), day):
		students = [c["student"] for c in wish["children"]]
		if not wish["parents"] or already(BIRTHDAY, students, day=wish["date"]):
			continue
		queue(
			BIRTHDAY,
			wish["parents"][0]["mobile"],
			birthday_params([c["name"].split(" ")[0] for c in wish["children"]]),
			student=students[0],
			day=wish["date"],
			school=INTERNATIONAL,
			daytime_only=True,
			start=False,
			automatic=True,
		)
		for twin in students[1:]:  # twins share one message
			note_twin(BIRTHDAY, twin, wish["date"], wish["parents"][0]["mobile"])
		count += 1
	if count:
		kick()
	return count


# --- fee receipts ----------------------------------------------------------------------------------


def payment_received(student, amount, receipt, received_on):
	"""Fee counter: tell the parent the payment was received. Never stops the payment itself."""
	try:
		s = settings()
		if not (cint(s.auto_receipt) and is_on(RECEIPT, s)):
			return
		mobile = first_mobiles([student]).get(student)
		if not mobile:
			return
		branch = frappe.db.get_value("Student", student, "gd_branch")
		school = MONTESSORI if branch else INTERNATIONAL
		queue(
			RECEIPT,
			mobile,
			[
				school_name(school, branch),
				rupees(amount),
				display_name(frappe.db.get_value("Student", student, "student_name")),
				formatdate(received_on, "d MMMM yyyy"),
				receipt,
			],
			student=student,
			day=received_on,
			school=school,
			branch=branch,
			amount=flt(amount),
			reference=("Payment Entry", receipt),
			automatic=True,
		)
	except Exception:
		frappe.log_error(title="WhatsApp fee receipt not queued")


# --- notices and circulars -----------------------------------------------------------------------


def notice_params(school_label, title, needs_ack=False) -> list[str]:
	return [school_label, title, "read and acknowledge" if needs_ack else "read", get_url("/parent")]


def notice_posted_hook(doc, method=None):
	notice_posted(doc.name)


def circular_posted_hook(doc, method=None):
	circular_posted(doc.name)


def notice_posted(name):
	"""School Notice after_insert: queue the parents' messages in the background."""
	s = settings()
	if cint(s.auto_notice) and is_on(NOTICE, s):
		frappe.enqueue(
			"greendot.whatsapp_auto.queue_notice", queue="long", name=name, enqueue_after_commit=True
		)


def queue_notice(name):
	from greendot.parent_home import current_year

	n = frappe.db.get_value("School Notice", name, ["title", "whole_school"], as_dict=True)
	if not n:
		return
	year = current_year()
	if n.whole_school:
		groups = frappe.get_all(
			"Student Group",
			filters={
				"group_based_on": "Batch",
				"academic_year": year,
				"disabled": 0,
				"gd_branch": ["is", "not set"],
			},
			pluck="name",
		)
	else:
		groups = frappe.get_all(
			"School Notice Class",
			filters={"parent": name, "parenttype": "School Notice"},
			pluck="student_group",
		)
	students = frappe.get_all(
		"Student Group Student",
		filters={"parenttype": "Student Group", "parent": ["in", groups or [""]], "active": 1},
		pluck="student",
	)
	queue_family_notices(
		students, notice_params(SCHOOL_NAMES[INTERNATIONAL], n.title), ("School Notice", name), {}
	)


def circular_posted(name):
	"""Montessori Circular after_insert (to parents): queue the parents' messages in the background."""
	s = settings()
	if (
		cint(s.auto_notice)
		and is_on(NOTICE, s)
		and frappe.db.get_value("Montessori Circular", name, "for_parents")
	):
		frappe.enqueue(
			"greendot.whatsapp_auto.queue_circular", queue="long", name=name, enqueue_after_commit=True
		)


def queue_circular(name, students=None) -> int:
	from greendot.montessori_circulars import class_children, load, reached_groups

	c = load(name)
	if students is None:
		students = [k.student for kids in class_children(reached_groups(c, {})).values() for k in kids]
	params = notice_params(school_name(MONTESSORI, c.branch), c.title, cint(c.needs_ack))
	return queue_family_notices(students, params, ("Montessori Circular", name), branches_of(students))


def queue_family_notices(students, params, reference, branches) -> int:
	"""One message per parent's number, however many of their children the notice reaches."""
	students = list(dict.fromkeys(students))
	done = already(NOTICE, students, day=today(), reference=reference[1])
	mobiles = first_mobiles([s for s in students if s not in done])
	sent_to = set()
	count = 0
	for student in students:
		mobile = mobiles.get(student)
		if student in done or not mobile or mobile in sent_to:
			continue
		which, branch = school_and_branch(student, branches)
		queue(
			NOTICE,
			mobile,
			params,
			student=student,
			school=which,
			branch=branch,
			reference=reference,
			daytime_only=True,
			start=False,
			automatic=True,
		)
		sent_to.add(mobile)
		count += 1
	if count:
		frappe.db.commit()
		kick()
	return count


@frappe.whitelist(methods=["POST"])
def remind_circular(name: str):
	"""/montessori-circulars: remind every parent who hasn't read (or acknowledged) a circular."""
	from greendot.montessori_circulars import (
		check_staff,
		class_children,
		current_year,
		load,
		my_classes,
		reads,
		scope,
	)

	check_staff()
	if not is_on(NOTICE):
		frappe.throw(_("WhatsApp sending isn't set up for notices."))
	c = load(name)
	year = current_year()
	mine = {g.name for g in my_classes(year)} if year else set()
	groups = scope(c, mine, {})
	if groups is None:
		frappe.throw(_("You can't see this circular."), frappe.PermissionError)
	status = reads([c.name])[c.name]["children"]
	todo = [
		k.student
		for kids in class_children(groups).values()
		for k in kids
		if not ((r := status.get(k.student)) and (r.acknowledged_at or (r.read_at and not cint(c.needs_ack))))
	]
	return {"queued": queue_circular(name, todo)}


# --- fee reminders -----------------------------------------------------------------------------------


def owing(students=None, school=None, branches=None) -> list:
	"""Current children who owe fees now: total, oldest due date, and the overdue part."""
	from greendot.parent_portal import INVOICE

	conditions = ["si.docstatus = 1", "si.outstanding_amount > 0", "st.enabled = 1"]
	values = {"today": today()}
	if students is not None:
		conditions.append("st.name in %(students)s")
		values["students"] = tuple(students) or ("",)
	if school == INTERNATIONAL:
		conditions.append("ifnull(st.gd_branch, '') = ''")
	elif school == MONTESSORI:
		conditions.append("ifnull(st.gd_branch, '') != ''")
	if branches is not None:
		conditions.append("st.gd_branch in %(branches)s")
		values["branches"] = tuple(branches) or ("",)
	return frappe.db.sql(
		f"""select st.name as student, st.student_name, st.gd_branch as branch,
			sum(si.outstanding_amount) as amount, min(si.due_date) as oldest,
			sum(case when si.due_date < %(today)s then si.outstanding_amount else 0 end) as overdue
		from `tab{INVOICE}` si join `tabStudent` st on st.name = si.student
		where {" and ".join(conditions)}
		group by st.name""",
		values,
		as_dict=True,
	)


def reminder_params(name, class_label, amount, oldest, school, branch) -> list[str]:
	who = f"{name} ({class_label})" if class_label else name
	return [school_name(school, branch), rupees(amount), who, formatdate(oldest, "d MMMM yyyy")]


def send_fee_reminders(school=None, branches=None, overdue_only=True) -> int:
	rows = [r for r in owing(school=school, branches=branches) if flt(r.overdue) > 0 or not overdue_only]
	recent = already(
		FEE_REMINDER, [r.student for r in rows], since=add_days(now_datetime(), -REMIND_GAP_DAYS)
	)
	rows = [r for r in rows if r.student not in recent]
	mobiles = first_mobiles([r.student for r in rows])
	classes = current_classes([r.student for r in rows])
	count = 0
	for r in rows:
		mobile = mobiles.get(r.student)
		if not mobile or not r.oldest:
			continue
		which = MONTESSORI if r.branch else INTERNATIONAL
		queue(
			FEE_REMINDER,
			mobile,
			reminder_params(
				display_name(r.student_name),
				(classes.get(r.student) or {}).get("label"),
				r.amount,
				r.oldest,
				which,
				r.branch,
			),
			student=r.student,
			school=which,
			branch=r.branch,
			amount=flt(r.amount),
			daytime_only=True,
			start=False,
			automatic=True,
		)
		count += 1
	if count:
		kick()
	return count


@frappe.whitelist(methods=["POST"])
def remind_all(school: str = INTERNATIONAL, branch: str | None = None):
	"""The dues lists' "Remind everyone overdue": International on /overview, Montessori on its fees page."""
	if not is_on(FEE_REMINDER):
		frappe.throw(_("WhatsApp sending isn't set up for fee reminders."))
	if school == MONTESSORI:
		from greendot.montessori_fees import fee_branches

		branches = fee_branches()
		if not branches:
			frappe.throw(_("Only the fee staff can send fee reminders."), frappe.PermissionError)
		if branch and branch != "all":
			if branch not in branches:
				frappe.throw(
					_("You can't send reminders for the {0} branch.").format(branch), frappe.PermissionError
				)
			branches = [branch]
		return {"queued": send_fee_reminders(MONTESSORI, branches)}
	from greendot.dashboard import can_see_fees

	if not can_see_fees():
		frappe.throw(_("Only accounts and the principal can send fee reminders."), frappe.PermissionError)
	return {"queued": send_fee_reminders(INTERNATIONAL)}
