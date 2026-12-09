# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori's circulars: sent from /montessori-circulars, read and acknowledged by
parents on /parent and by staff on /montessori-circulars.

A circular goes to parents, staff or both, of every branch or one branch; for parents it can be
narrowed to chosen classes. It can carry a photo or a PDF, and can ask to be acknowledged, by a
date if the sender wants.

Who sends:
- The director and the central admin (and System Managers): any branch, or every branch.
- Branch heads and centre heads: their branch.
- Teachers: the parents of the classes they teach.

Read status is kept per child (either parent reading counts) and per member of staff. A circular
is marked read when it is shown to the parent on /parent (or to staff on their page), and
acknowledged when they tap "I acknowledge". The sender and the heads see, class by class, who has
read and acknowledged it, with a WhatsApp reminder typed out for the parents who haven't.
"""

import json

import frappe
from frappe import _
from frappe.utils import (
	add_days,
	cint,
	cstr,
	format_datetime,
	formatdate,
	get_fullname,
	get_url,
	getdate,
	today,
)

from greendot.attendance import academic_years_on, current_year, short_label
from greendot.homework import plain
from greendot.montessori import (
	ALL_BRANCHES,
	BRANCH,
	BRANCH_FIELD,
	BRANCH_FLAG,
	BRANCH_ROLES,
	ROLES,
	TEACHER,
	branch_classes,
	branches,
	people,
)
from greendot.montessori import can_open as can_open_dashboard
from greendot.montessori_attendance import HEAD_ROLES, TEACHER_FIELDS, class_rows
from greendot.uploads import attach, is_image, read_upload

CIRCULAR = "Montessori Circular"
CLASS = "Montessori Circular Class"
READ = "Montessori Circular Read"
DEFAULT_DAYS = 30
MAX_DAYS = 180
RECENT_DAYS = 120  # how far back the staff page lists circulars
STAFF_ROLES = {"System Manager", *ROLES}
SEND_ROLES = HEAD_ROLES | {TEACHER}
FIELDS = [
	"name",
	"title",
	"message",
	"attachment",
	"posted_on",
	"show_until",
	"for_parents",
	"for_staff",
	"needs_ack",
	"ack_by",
	"branch",
	"owner",
]


# --- who -------------------------------------------------------------------------------------


def roles(user=None) -> set:
	return set(frappe.get_roles(user))


def is_staff(user=None) -> bool:
	return bool(STAFF_ROLES & roles(user))


def is_head(user=None) -> bool:
	return bool(HEAD_ROLES & roles(user))


def sees_every_branch(user=None) -> bool:
	return bool(ALL_BRANCHES & roles(user))


def check_staff():
	if not is_staff():
		frappe.throw(_("This page is for Green Dot Montessori's staff."), frappe.PermissionError)


def every_active_branch() -> list[str]:
	return frappe.get_all(
		BRANCH, filters={BRANCH_FLAG: 1, "gd_active": 1}, pluck="name", order_by="branch asc"
	)


def year_on(day) -> str | None:
	return academic_years_on(getdate(day))[0] or current_year()


def my_classes(year, user=None) -> list:
	"""The classes this person sends to and sees: a head's branches' classes, a teacher's own."""
	user = user or frappe.session.user
	if not SEND_ROLES & roles(user):
		return []
	rows = class_rows(year, branches(user))
	if is_head(user):
		return rows
	return [r for r in rows if user in {r.get(f) for f in TEACHER_FIELDS}]


# --- whom a circular reaches -----------------------------------------------------------------


def with_classes(rows) -> list:
	"""Circular rows, each with .classes: the class names it was narrowed to (empty for all)."""
	out = {}
	for r in frappe.get_all(
		CLASS,
		filters={"parenttype": CIRCULAR, "parent": ["in", [r.name for r in rows] or [""]]},
		fields=["parent", "student_group"],
		order_by="idx asc",
	):
		out.setdefault(r.parent, []).append(r.student_group)
	for r in rows:
		r["classes"] = out.get(r.name, [])
	return rows


def reaches_class(c, group, branch) -> bool:
	"""Does parents' circular c reach a child in this class (of this branch)?"""
	if not c.for_parents:
		return False
	if c.classes:
		return group in c.classes
	return not c.branch or c.branch == branch


def reached_groups(c, cache) -> list[str]:
	"""The classes whose parents circular c reaches, in its school year."""
	if not c.for_parents:
		return []
	if c.classes:
		return list(c.classes)
	year = year_on(c.posted_on)
	key = (year, c.branch)
	if key not in cache:
		cache[key] = [g.name for g in branch_classes(year, [c.branch] if c.branch else every_active_branch())]
	return cache[key]


def reached_staff(c, everyone) -> list[dict]:
	"""The staff circular c reaches: everyone for every branch; that branch's staff for one."""
	if not c.for_staff:
		return []
	return [
		p
		for p in everyone
		if p["user"] != c.owner
		and (not c.branch or (p["role"] in BRANCH_ROLES and c.branch in p["branches"]))
	]


def class_children(groups) -> dict:
	"""{class: [{student, student_name}]}: the children in each class now."""
	out = {g: [] for g in groups}
	for r in frappe.get_all(
		"Student Group Student",
		filters={"parenttype": "Student Group", "parent": ["in", list(groups) or [""]], "active": 1},
		fields=["parent", "student", "student_name"],
		order_by="student_name asc",
	):
		out[r.parent].append(r)
	return out


def reads(names) -> dict:
	"""{circular: {"children": {student: row}, "staff": {user: row}}}"""
	out = {n: {"children": {}, "staff": {}} for n in names}
	for r in frappe.get_all(
		READ,
		filters={"circular": ["in", list(names) or [""]]},
		fields=["circular", "student", "reader", "read_at", "acknowledged_at", "acknowledged_by"],
		order_by="creation asc",
	):
		if r.student:
			out[r.circular]["children"].setdefault(r.student, r)
		else:
			out[r.circular]["staff"].setdefault(r.reader, r)
	return out


# --- the staff page ----------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_page():
	check_staff()
	user = frappe.session.user
	year = current_year()
	classes = my_classes(year) if year else []
	head, every = is_head(), sees_every_branch()
	return {
		"name": get_fullname(user),
		"can_send": bool(SEND_ROLES & roles()),
		"head": head,
		"every": every,
		"branches": branches() if head else [],
		"classes": [{"student_group": g.name, "label": g.program, "branch": g.branch} for g in classes],
		"today": today(),
		"show_until_default": add_days(today(), DEFAULT_DAYS),
		"latest": add_days(today(), MAX_DAYS),
		"sent": sent_list(classes),
		"for_me": staff_circulars(user),
		"dashboard": can_open_dashboard(),
		"whatsapp": whatsapp_on(),
	}


def whatsapp_on() -> bool:
	"""Reminders can go from the school's WhatsApp number (greendot.whatsapp)."""
	from greendot.whatsapp import NOTICE, is_on

	return is_on(NOTICE)


@frappe.whitelist(methods=["POST"])
def remind_all(name: str):
	"""Remind, from the school's WhatsApp number, every parent who hasn't read or acknowledged it."""
	from greendot.whatsapp_auto import remind_circular

	return remind_circular(name)


def recent(filters=None) -> list:
	return with_classes(
		frappe.get_all(
			CIRCULAR,
			filters={"posted_on": [">=", add_days(today(), -RECENT_DAYS)], **(filters or {})},
			fields=FIELDS,
			order_by="posted_on desc, creation desc",
			limit=100,
		)
	)


def scope(c, mine, cache, user=None) -> list[str] | None:
	"""The classes of circular c this person follows (None if they can't see it at all)."""
	user = user or frappe.session.user
	groups = reached_groups(c, cache)
	if sees_every_branch(user) or c.owner == user:
		return groups
	shown = [g for g in groups if g in mine]
	if shown:
		return shown
	if is_head(user) and c.for_staff and (not c.branch or c.branch in branches(user)):
		return []
	return None


def sent_list(classes) -> list[dict]:
	mine = {g.name for g in classes}
	cache, everyone = {}, None
	rows, out = recent(), []
	status = reads([r.name for r in rows])
	for c in rows:
		groups = scope(c, mine, cache)
		if groups is None:
			continue
		children = [s.student for kids in class_children(groups).values() for s in kids]
		done = status[c.name]["children"]
		summary = summary_of(c)
		summary["parents"] = (
			{
				"total": len(children),
				"read": sum(1 for s in children if s in done),
				"acked": sum(1 for s in children if s in done and done[s].acknowledged_at),
			}
			if c.for_parents
			else None
		)
		if c.for_staff and (is_head() or c.owner == frappe.session.user):
			everyone = everyone if everyone is not None else people()
			staff = [p["user"] for p in reached_staff(c, everyone)]
			seen = status[c.name]["staff"]
			summary["staff"] = {
				"total": len(staff),
				"read": sum(1 for u in staff if u in seen),
				"acked": sum(1 for u in staff if u in seen and seen[u].acknowledged_at),
			}
		out.append(summary)
	return out


def summary_of(c) -> dict:
	now = getdate(today())
	return {
		"name": c.name,
		"title": plain(c.title),
		"message": plain(c.message),
		"posted_on": formatdate(c.posted_on, "EEE d MMM"),
		"show_until": formatdate(c.show_until, "d MMM"),
		"showing": getdate(c.show_until) >= now,
		"for": audience(c),
		"needs_ack": bool(c.needs_ack),
		"ack_by": formatdate(c.ack_by, "EEE d MMM") if c.ack_by else None,
		"attachment": attachment_url(c),
		"is_image": is_image(c.attachment),
		"by": get_fullname(c.owner),
		"can_delete": can_delete(c),
	}


def audience(c) -> str:
	who = " and ".join(w for w, on in (("Parents", c.for_parents), ("Staff", c.for_staff)) if on)
	if c.for_parents and c.classes:
		where = ", ".join(short_label(g) for g in c.classes)
		if c.for_staff:
			where += f" (staff: {c.branch or 'all branches'})"
	else:
		where = c.branch or "All branches"
	return f"{who} · {where}"


def attachment_url(c) -> str | None:
	if not c.attachment:
		return None
	return f"/api/method/greendot.montessori_circulars.attachment?name={c.name}"


def can_delete(c) -> bool:
	return c.owner == frappe.session.user or sees_every_branch()


def staff_circulars(user) -> list[dict]:
	"""Circulars for staff that reach this person and are still showing."""
	rows = recent({"for_staff": 1, "show_until": [">=", today()]})
	if not rows:
		return []
	everyone = people()
	rows = [c for c in rows if user in {p["user"] for p in reached_staff(c, everyone)}]
	status = reads([c.name for c in rows])
	out = []
	for c in rows:
		mine = status[c.name]["staff"].get(user)
		out.append(
			{
				**summary_of(c),
				"can_delete": False,
				"read": bool(mine),
				"acknowledged": ack_label(mine),
			}
		)
	return out


def ack_label(row) -> str | None:
	if not row or not row.acknowledged_at:
		return None
	return f"Acknowledged {format_datetime(row.acknowledged_at, 'd MMM, h:mm a')}"


# --- one circular: who has read it -----------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_circular(name: str):
	from greendot.parent_home import parent_contacts
	from greendot.parent_messages import whatsapp_url

	check_staff()
	c = load(name)
	year = current_year()
	mine = {g.name for g in my_classes(year)} if year else set()
	groups = scope(c, mine, {})
	if groups is None:
		frappe.throw(_("You can't see this circular."), frappe.PermissionError)
	status = reads([c.name])[c.name]
	kids = class_children(groups)
	contacts = parent_contacts([s.student for g in kids.values() for s in g])
	link = get_url("/parent")
	classes = []
	for group in groups:
		children = []
		for s in kids[group]:
			r = status["children"].get(s.student)
			done = bool(r and (r.acknowledged_at or not c.needs_ack))
			first = (s.student_name or "").split()[0] if s.student_name else ""
			text = reminder_text(first, c, link)
			children.append(
				{
					"student": s.student,
					"name": s.student_name,
					"read": seen_label(r),
					"acknowledged": ack_label(r),
					"remind": []
					if done
					else [
						{
							"mobile": p["mobile"],
							"who": p["name"] or "Parent",
							"url": whatsapp_url(p["mobile"], text),
						}
						for p in contacts.get(s.student, [])
					],
				}
			)
		classes.append({"student_group": group, "label": short_label(group), "children": children})
	staff = []
	if c.for_staff and (is_head() or c.owner == frappe.session.user):
		for p in reached_staff(c, people()):
			r = status["staff"].get(p["user"])
			staff.append(
				{
					"name": p["name"] or p["user"],
					"role": p["role"],
					"read": seen_label(r),
					"acknowledged": ack_label(r),
				}
			)
	return {**summary_of(c), "classes": classes, "staff": staff}


def seen_label(row) -> str | None:
	return f"Read {format_datetime(row.read_at, 'd MMM, h:mm a')}" if row and row.read_at else None


def reminder_text(first_name, c, link) -> str:
	ask = "read and acknowledge" if c.needs_ack else "read"
	by = f" by {formatdate(c.ack_by, 'd MMM')}" if c.needs_ack and c.ack_by else ""
	child = f" about {first_name}'s class" if c.classes and first_name else ""
	return (
		f'Dear Parent, Green Dot Montessori has sent a circular{child}: "{plain(c.title)}". '
		f"Please {ask} it{by} on your Green Dot page: {link}"
	)


def load(name):
	c = frappe.db.get_value(CIRCULAR, name, FIELDS, as_dict=True)
	if not c:
		frappe.throw(_("That circular was removed."), frappe.DoesNotExistError)
	return with_classes([c])[0]


# --- sending ---------------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def post(
	title: str,
	message: str,
	for_parents=1,
	for_staff=0,
	branch: str | None = None,
	classes=None,
	needs_ack=0,
	ack_by: str | None = None,
	show_until: str | None = None,
):
	check_staff()
	if not SEND_ROLES & roles():
		frappe.throw(_("Only the heads and teachers send circulars."), frappe.PermissionError)
	title, message = cstr(title).strip(), cstr(message).strip()
	for_parents, for_staff, needs_ack = cint(for_parents), cint(for_staff), cint(needs_ack)
	classes = list(dict.fromkeys(json.loads(classes) if isinstance(classes, str) else classes or []))
	branch = branch or None
	if not title:
		frappe.throw(_("Write a title."))
	if len(title) > 140:
		frappe.throw(_("Please keep the title short."))
	if not message:
		frappe.throw(_("Write the circular."))
	if len(message) > 5000:
		frappe.throw(_("The circular is too long. Please keep it under 5,000 characters."))
	if not for_parents and not for_staff:
		frappe.throw(_("Choose who it is for: parents, staff or both."))

	year = current_year()
	allowed = {g.name: g for g in my_classes(year)} if year else {}
	if not is_head():
		# a teacher: the parents of their own classes
		if for_staff:
			frappe.throw(_("Circulars to staff are sent by the heads."), frappe.PermissionError)
		if not classes:
			frappe.throw(_("Choose your classes."))
	for group in classes:
		if group not in allowed:
			frappe.throw(_("{0} isn't one of your classes this year.").format(short_label(group)))
	if classes and not for_parents:
		frappe.throw(_("Classes are for parents' circulars. Tick parents, or send it to the whole branch."))
	picked_branches = {allowed[g].branch for g in classes}
	if branch:
		if branch not in branches():
			frappe.throw(_("You can't send to the {0} branch.").format(branch), frappe.PermissionError)
		if picked_branches - {branch}:
			frappe.throw(_("Choose classes from the {0} branch only.").format(branch))
	elif len(picked_branches) == 1:
		branch = picked_branches.pop()
	elif not sees_every_branch() and not classes:
		mine = branches()
		if len(mine) != 1:
			frappe.throw(_("Choose the branch."))
		branch = mine[0]

	until = getdate(show_until) if show_until else getdate(add_days(today(), DEFAULT_DAYS))
	if not (getdate(today()) <= until <= getdate(add_days(today(), MAX_DAYS))):
		frappe.throw(_("'Show until' must be between today and {0} days from now.").format(MAX_DAYS))
	ack_date = getdate(ack_by) if needs_ack and ack_by else None
	if ack_date and not (getdate(today()) <= ack_date <= until):
		frappe.throw(_("'Acknowledge by' must be between today and the 'show until' date."))

	upload = read_upload()
	doc = frappe.get_doc(
		{
			"doctype": CIRCULAR,
			"title": title,
			"message": message,
			"posted_on": today(),
			"show_until": until,
			"for_parents": for_parents,
			"for_staff": for_staff,
			"needs_ack": needs_ack,
			"ack_by": ack_date,
			"branch": branch,
			"classes": [{"student_group": g} for g in classes],
		}
	).insert(ignore_permissions=True)  # checked above
	if upload:
		attach(upload, CIRCULAR, doc.name)
	return {"name": doc.name}


@frappe.whitelist(methods=["POST"])
def delete(name: str):
	check_staff()
	c = load(name)
	if not can_delete(c):
		frappe.throw(_("Only the sender or the director can remove a circular."), frappe.PermissionError)
	frappe.db.delete(READ, {"circular": name})
	frappe.delete_doc(CIRCULAR, name, ignore_permissions=True)  # its attachment goes with it
	return {"deleted": 1}


# --- reading and acknowledging ---------------------------------------------------------------


def family_classes(user) -> dict:
	"""{student: (class, branch)}: this parent's children in a Montessori class now."""
	from greendot.parent_home import current_classes
	from greendot.parent_portal import children_of

	children = children_of(user)
	groups = current_classes(list(children)) if children else {}
	branch_of = dict(
		frappe.get_all(
			"Student Group",
			filters={"name": ["in", [g["group"] for g in groups.values()] or [""]]},
			fields=["name", BRANCH_FIELD],
			as_list=True,
		)
	)
	return {s: (g["group"], branch_of[g["group"]]) for s, g in groups.items() if branch_of.get(g["group"])}


def showing_for_parents() -> list:
	now = today()
	return with_classes(
		frappe.get_all(
			CIRCULAR,
			filters={"for_parents": 1, "posted_on": ["<=", now], "show_until": [">=", now]},
			fields=FIELDS,
			order_by="posted_on desc, creation desc",
			limit=50,
		)
	)


def circulars_for_child(student, group) -> list[dict]:
	"""What a Montessori child's parent sees on /parent: circulars showing today for the child's
	branch or class, each with whether it was read and acknowledged (by either parent)."""
	branch = group and frappe.db.get_value("Student Group", group, BRANCH_FIELD)
	if not branch:
		return []
	rows = [c for c in showing_for_parents() if reaches_class(c, group, branch)][:10]
	done = {
		r.circular: r
		for r in frappe.get_all(
			READ,
			filters={"circular": ["in", [c.name for c in rows] or [""]], "student": student},
			fields=["circular", "read_at", "acknowledged_at", "acknowledged_by"],
		)
	}
	return [
		{
			"name": c.name,
			"title": plain(c.title),
			"message": plain(c.message),
			"posted_on": formatdate(c.posted_on, "d MMM"),
			"attachment": attachment_url(c),
			"is_image": is_image(c.attachment),
			"needs_ack": bool(c.needs_ack),
			"ack_by": formatdate(c.ack_by, "EEE d MMM") if c.ack_by else None,
			"late": bool(c.ack_by and getdate(c.ack_by) < getdate(today())),
			"read": c.name in done,
			"acknowledged": parent_ack_label(done.get(c.name)),
		}
		for c in rows
	]


def parent_ack_label(row) -> str | None:
	if not row or not row.acknowledged_at:
		return None
	by = get_fullname(row.acknowledged_by) if row.acknowledged_by else ""
	when = format_datetime(row.acknowledged_at, "d MMM")
	return f"Acknowledged on {when}" + (
		f" by {by}" if by and row.acknowledged_by != frappe.session.user else ""
	)


def targets(c, user, family, everyone) -> list[str | None]:
	"""The read rows this person keeps for circular c: their children it reaches (parents), or None
	for themself (staff)."""
	out = [s for s, (group, branch) in family.items() if reaches_class(c, group, branch)]
	if c.for_staff and is_staff(user) and user in {p["user"] for p in reached_staff(c, everyone)}:
		out.append(None)
	return out


def mark(names, acknowledge=False) -> int:
	"""Mark these circulars read (and acknowledged) for this person; returns how many of them reach
	them."""
	user = frappe.session.user
	if user == "Guest":
		frappe.throw(_("Please log in."), frappe.PermissionError)
	family = family_classes(user)
	everyone = people() if is_staff(user) else []
	now = frappe.utils.now_datetime()
	reached = 0
	for name in names:
		c = frappe.db.exists(CIRCULAR, name) and load(name)
		if not c or getdate(c.posted_on) > getdate(today()):
			continue
		mine = targets(c, user, family, everyone)
		reached += bool(mine)
		if acknowledge and mine and not c.needs_ack:
			frappe.throw(_("This circular doesn't ask to be acknowledged."))
		for student in mine:
			key = {"circular": name, "student": student}
			if not student:
				key = {"circular": name, "student": ["is", "not set"], "reader": user}
			row = frappe.db.get_value(READ, key, ["name", "acknowledged_at"], as_dict=True)
			if not row:
				row = frappe.get_doc(
					{"doctype": READ, "circular": name, "student": student, "reader": user, "read_at": now}
				).insert(ignore_permissions=True)
			if acknowledge and not row.acknowledged_at:
				frappe.db.set_value(READ, row.name, {"acknowledged_at": now, "acknowledged_by": user})
	return reached


@frappe.whitelist(methods=["POST"])
def mark_read(names):
	"""The circulars shown to this person on their page: mark them read."""
	names = json.loads(names) if isinstance(names, str) else names or []
	return {"reached": mark(list(dict.fromkeys(names))[:50])}


@frappe.whitelist(methods=["POST"])
def acknowledge(name: str):
	if not mark([name], acknowledge=True):
		frappe.throw(_("This circular isn't for you."), frappe.PermissionError)
	return {"acknowledged": f"Acknowledged on {formatdate(today(), 'd MMM')}"}


# --- the attachment --------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def attachment(name: str):
	"""The circular's photo or PDF, for those it reaches and the staff who follow it."""
	from greendot.montessori_reports import send

	c = load(name)
	user = frappe.session.user
	allowed = bool(targets(c, user, family_classes(user), people() if is_staff(user) else []))
	if not allowed and is_staff(user):
		year = current_year()
		allowed = scope(c, {g.name for g in my_classes(year)} if year else set(), {}) is not None
	if not allowed:
		frappe.throw(_("You can't open this attachment."), frappe.PermissionError)
	file = c.attachment and frappe.db.get_value(
		"File", {"file_url": c.attachment, "attached_to_doctype": CIRCULAR, "attached_to_name": name}
	)
	if not file:
		frappe.throw(_("No attachment."), frappe.DoesNotExistError)
	send(frappe.get_doc("File", file))
