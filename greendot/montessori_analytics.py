# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori's reports, at /montessori-analytics ("Reports" on the dashboard).

Eight reports, each for one branch or every branch side by side, for the school year or one of its
months, each downloadable as an Excel workbook (a sheet per table) and printable on A4:

- children: how many in each branch and class, boys and girls, joined and left in the period;
- admissions: enquiries by branch, month, source and class, where they stand, why families didn't join;
- attendance: attendance % by branch and class, days marked, late and early, children below 75%;
- fees: billed, paid and owed by branch and class, collections by month, mode and bank account;
- staff: staff by branch and role, children per teacher, staff attendance and leave;
- retention: children at the start of the year, joined, left (by reason and month), retention %;
- progress: the annual progress reports not started, in progress and finished, by class;
- summary: the key numbers of all of them, a row per branch, on one page.

The director and central admin see every branch, branch and centre heads their own, the
accountant only the fee report. Each report is a list of "tiles" (headline numbers) and "tables"
(columns with a kind: text, int, pct or money), which the page draws and the Excel download writes.
"""

import io
import re

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, flt, formatdate, getdate, today

from greendot.attendance import current_year
from greendot.montessori import (
	ACCOUNTANT,
	ALL_BRANCHES,
	BRANCH_FIELD,
	BRANCH_HEAD,
	CENTRAL_ADMIN,
	CENTRE_HEAD,
	DIRECTOR,
	PROGRAMS,
	branch_classes,
	branches,
)

FULL = {"System Manager", DIRECTOR, CENTRAL_ADMIN, BRANCH_HEAD, CENTRE_HEAD}
REPORTS = (
	("summary", "Management summary"),
	("children", "Children by branch"),
	("admissions", "Admissions"),
	("attendance", "Attendance"),
	("fees", "Fee collection"),
	("staff", "Staff strength"),
	("retention", "Retention"),
	("progress", "Progress report status"),
)
LOW_ATTENDANCE = 75  # %: children below this are listed
MIN_DAYS = 5  # marked days before a child's % counts
TEACHING = {"Teacher", "Directress", "Assistant Teacher"}
HEADS = {"Branch Head", "Centre Head"}


# --- who sees what ----------------------------------------------------------------------------


def allowed() -> list[str]:
	"""The reports this person may open."""
	roles = set(frappe.get_roles())
	if FULL & roles:
		return [key for key, _label in REPORTS]
	if ACCOUNTANT in roles or {"Accounts Manager", "Accounts User"} & roles:
		return ["fees"]
	return []


def can_open(user=None) -> bool:
	roles = set(frappe.get_roles(user))
	return bool((FULL | {ACCOUNTANT}) & roles)


def check(report):
	if report not in allowed():
		frappe.throw(_("You can't open that report."), frappe.PermissionError)


def pick(branch) -> list[str]:
	mine = branches()
	if branch and branch != "all":
		if branch not in mine:
			frappe.throw(_("You can't see the {0} branch.").format(branch), frappe.PermissionError)
		return [branch]
	return mine


def sees_central_office() -> bool:
	return bool(ALL_BRANCHES & set(frappe.get_roles()))


# --- the period -------------------------------------------------------------------------------


def year_bounds():
	from greendot.dashboard import year_start

	start = year_start(getdate(today()))
	return start, getdate(add_days(add_months(start, 12), -1))


def periods() -> list[dict]:
	"""The school year, then each of its months so far, newest first."""
	start, _end = year_bounds()
	out = [{"value": "year", "label": f"School year {start.year}-{str(start.year + 1)[2:]}"}]
	now = getdate(today()).replace(day=1)
	m = now
	while m >= start:
		out.append({"value": m.strftime("%Y-%m"), "label": formatdate(m, "MMMM yyyy")})
		m = getdate(add_months(m, -1))
	return out


def bounds(period):
	"""(start, end, label) of "year" or "2026-11"; the end is never after today."""
	ys, ye = year_bounds()
	if period and re.fullmatch(r"\d{4}-\d{2}", period):
		start = getdate(period + "-01")
		if not ys <= start <= ye:
			frappe.throw(_("Choose a month of this school year."))
		end = getdate(add_days(add_months(start, 1), -1))
		label = formatdate(start, "MMMM yyyy")
	else:
		start, end, label = ys, ye, f"School year {ys.year}-{str(ys.year + 1)[2:]}"
	return start, min(end, getdate(today())), label


# --- building blocks --------------------------------------------------------------------------


def col(label, kind="text"):
	return {"label": label, "kind": kind}


def table(title, columns, rows, total=None, note=None, key=None):
	return {"title": title, "columns": columns, "rows": rows, "total": total, "note": note, "key": key}


def tile(label, value, kind="int", sub=None):
	return {"label": label, "value": value, "kind": kind, "sub": sub}


def pct(part, whole):
	return round(100 * part / whole, 1) if whole else None


def sums(rows, start=1):
	"""A total row: the label, then each numeric column added up (None where it isn't a count)."""
	if not rows:
		return None
	out = ["All"]
	for i in range(start, len(rows[0])):
		values = [r[i] for r in rows]
		out.append(
			sum(v or 0 for v in values)
			if all(isinstance(v, (int, float)) or v is None for v in values)
			else ""
		)
	return out


def inr(n) -> str:
	"""₹8,53,900: Indian digit grouping."""
	whole = str(round(abs(flt(n))))
	head, tail = whole[:-3], whole[-3:]
	head = ",".join(re.findall(r"\d{1,2}(?=(?:\d{2})*$)", head)) if head else ""
	return ("-" if flt(n) < 0 else "") + "₹" + (head + "," if head else "") + tail


def tup(values):
	return tuple(values) or ("",)


def classes_now(shown):
	"""This year's classes in these branches: [{name, program, branch}]."""
	return branch_classes(current_year(), shown)


# --- children ---------------------------------------------------------------------------------


def report_children(shown, start, end):
	kids = frappe.get_all(
		"Student",
		filters={BRANCH_FIELD: ["in", tup(shown)]},
		fields=["name", "gender", "enabled", "joining_date", "date_of_leaving", BRANCH_FIELD + " as branch"],
	)
	groups = classes_now(shown)
	members = frappe.get_all(
		"Student Group Student",
		filters={"parent": ["in", tup([g.name for g in groups])], "active": 1},
		fields=["parent", "student"],
	)
	gender = {k.name: k.gender for k in kids if k.enabled}
	by_branch = []
	for b in shown:
		here = [k for k in kids if k.branch == b]
		now = [k for k in here if k.enabled]
		by_branch.append(
			[
				b,
				len(now),
				sum(1 for k in now if k.gender == "Male"),
				sum(1 for k in now if k.gender == "Female"),
				sum(1 for k in now if k.gender not in ("Male", "Female")),
				sum(1 for k in here if k.joining_date and start <= getdate(k.joining_date) <= end),
				sum(1 for k in here if k.date_of_leaving and start <= getdate(k.date_of_leaving) <= end),
			]
		)
	by_class = []
	for g in groups:
		in_class = [m.student for m in members if m.parent == g.name and m.student in gender]
		by_class.append(
			[
				g.branch,
				g.program,
				len(in_class),
				sum(1 for s in in_class if gender[s] == "Male"),
				sum(1 for s in in_class if gender[s] == "Female"),
			]
		)
	program_rows = []
	for p in PROGRAMS:
		n = sum(r[2] for r in by_class if r[1] == p)
		if n:
			program_rows.append(
				[p, n, sum(r[3] for r in by_class if r[1] == p), sum(r[4] for r in by_class if r[1] == p)]
			)
	total = sums(by_branch)
	return {
		"tiles": [
			tile("Children now", total[1] if total else 0),
			tile("Boys", total[2] if total else 0),
			tile("Girls", total[3] if total else 0),
			tile("Joined", total[5] if total else 0, sub="in the period"),
			tile("Left", total[6] if total else 0, sub="in the period"),
		],
		"tables": [
			table(
				"By branch",
				[
					col("Branch"),
					col("Children", "int"),
					col("Boys", "int"),
					col("Girls", "int"),
					col("Not given", "int"),
					col("Joined", "int"),
					col("Left", "int"),
				],
				by_branch,
				total if len(by_branch) > 1 else None,
				note="Children now; joined and left in the period.",
				key="branches",
			),
			table(
				"By class (M0 to M4)",
				[col("Class"), col("Children", "int"), col("Boys", "int"), col("Girls", "int")],
				program_rows,
				sums(program_rows) if len(program_rows) > 1 else None,
			),
			table(
				"Each class",
				[
					col("Branch"),
					col("Class"),
					col("Children", "int"),
					col("Boys", "int"),
					col("Girls", "int"),
				],
				by_class,
				["All", "", *sums(by_class, 2)[1:]] if len(by_class) > 1 else None,
			),
		],
	}


# --- admissions -------------------------------------------------------------------------------


def report_admissions(shown, start, end):
	from greendot.admissions import ADMITTED, NOT_JOINING, OPEN

	rows = frappe.db.sql(
		"""select name, branch, program, source, status, notes, date(creation) as day
		from `tabAdmission Enquiry` where branch in %(b)s and date(creation) between %(s)s and %(e)s""",
		{"b": tup(shown), "s": start, "e": end},
		as_dict=True,
	)

	def line(label, group):
		n = len(group)
		admitted = sum(1 for r in group if r.status == ADMITTED)
		return [
			label,
			n,
			sum(1 for r in group if r.status in OPEN and r.status != "Visited"),
			sum(1 for r in group if r.status == "Visited"),
			admitted,
			sum(1 for r in group if r.status == NOT_JOINING),
			pct(admitted, n),
		]

	cols = [
		col("Enquiries", "int"),
		col("To follow up", "int"),
		col("Visited", "int"),
		col("Admitted", "int"),
		col("Not joining", "int"),
		col("Conversion", "pct"),
	]
	by_branch = [line(b, [r for r in rows if r.branch == b]) for b in shown]
	months = []
	m = start.replace(day=1)
	while m <= end:
		key = m.strftime("%Y-%m")
		group = [r for r in rows if r.day.strftime("%Y-%m") == key]
		months.append(line(formatdate(m, "MMM yyyy"), group))
		m = getdate(add_months(m, 1))
	sources = sorted({r.source or "Not noted" for r in rows})
	by_source = sorted(
		(line(s, [r for r in rows if (r.source or "Not noted") == s]) for s in sources), key=lambda x: -x[1]
	)
	by_class = [
		line(p, [r for r in rows if r.program == p]) for p in PROGRAMS if any(r.program == p for r in rows)
	]
	reasons = []
	for r in rows:
		if r.status != NOT_JOINING:
			continue
		why = ""
		for text in (r.notes or "").splitlines():
			if "→ Not joining." in text:
				why = text.split("→ Not joining.", 1)[1].strip()
		reasons.append([r.branch, r.program or "", formatdate(r.day, "d MMM yyyy"), why or "Not noted"])
	total = line("All", rows)
	return {
		"tiles": [
			tile("Enquiries", total[1]),
			tile("Admitted", total[4]),
			tile("Conversion", total[6], "pct"),
			tile("To follow up", total[2] + total[3], sub="new, follow up or visited"),
			tile("Not joining", total[5]),
		],
		"tables": [
			table(
				"By branch",
				[col("Branch"), *cols],
				by_branch,
				total if len(by_branch) > 1 else None,
				note="Enquiries made in the period, and where each stands now.",
				key="branches",
			),
			table("By month", [col("Month"), *cols], months, total if len(months) > 1 else None),
			table("How they heard about us", [col("Source"), *cols], by_source),
			table("Class wanted", [col("Class"), *cols], by_class),
			table(
				"Why families didn't join",
				[col("Branch"), col("Class"), col("Asked on"), col("Reason")],
				reasons,
			),
		],
	}


# --- attendance -------------------------------------------------------------------------------


def report_attendance(shown, start, end):
	from greendot.montessori_attendance import EARLY_FIELD, LATE_FIELD

	groups = frappe.get_all(
		"Student Group",
		filters={BRANCH_FIELD: ["in", tup(shown)], "academic_year": ["in", tup(years_between(start, end))]},
		fields=["name", "program", BRANCH_FIELD + " as branch"],
	)
	info = {g.name: g for g in groups}
	marks = frappe.db.sql(
		f"""select student, student_name, student_group, date, status, `{LATE_FIELD}` as late,
			`{EARLY_FIELD}` as early
		from `tabStudent Attendance`
		where docstatus = 1 and student_group in %(g)s and date between %(s)s and %(e)s""",
		{"g": tup(info), "s": start, "e": end},
		as_dict=True,
	)

	def figures(group):
		present = sum(1 for m in group if m.status == "Present")
		return {
			"marks": len(group),
			"present": present,
			"absent": sum(1 for m in group if m.status == "Absent"),
			"leave": sum(1 for m in group if m.status == "Leave"),
			"pct": pct(present, len(group)),
			"late": sum(1 for m in group if m.late),
			"early": sum(1 for m in group if m.early),
			"days": len({(m.student_group, m.date) for m in group}),
		}

	by_branch = []
	for b in shown:
		f = figures([m for m in marks if info[m.student_group].branch == b])
		classes = sum(1 for g in groups if g.branch == b)
		by_branch.append(
			[b, classes, f["days"], f["present"], f["absent"], f["leave"], f["pct"], f["late"], f["early"]]
		)
	order = {p: i for i, p in enumerate(PROGRAMS)}
	by_class = []
	for g in sorted(groups, key=lambda g: (g.branch, order.get(g.program, 99), g.name)):
		f = figures([m for m in marks if m.student_group == g.name])
		if f["marks"]:
			by_class.append([g.branch, g.program, f["days"], f["pct"], f["absent"], f["late"], f["early"]])
	children = {}
	for m in marks:
		c = children.setdefault(
			m.student, {"name": m.student_name, "group": m.student_group, "n": 0, "present": 0}
		)
		c["n"] += 1
		c["present"] += m.status == "Present"
	low = sorted(
		(
			[
				c["name"],
				info[c["group"]].branch,
				info[c["group"]].program,
				c["n"],
				c["present"],
				pct(c["present"], c["n"]),
			]
			for c in children.values()
			if c["n"] >= MIN_DAYS and pct(c["present"], c["n"]) < LOW_ATTENDANCE
		),
		key=lambda r: r[5],
	)
	t = figures(marks)
	total_row = [
		"All",
		len(groups),
		t["days"],
		t["present"],
		t["absent"],
		t["leave"],
		t["pct"],
		t["late"],
		t["early"],
	]
	return {
		"tiles": [
			tile("Attendance", t["pct"], "pct"),
			tile("Class-days marked", t["days"]),
			tile(f"Below {LOW_ATTENDANCE}%", len(low), sub="children"),
			tile("Came late", t["late"]),
			tile("Picked up early", t["early"]),
		],
		"tables": [
			table(
				"By branch",
				[
					col("Branch"),
					col("Classes", "int"),
					col("Class-days marked", "int"),
					col("Present", "int"),
					col("Absent", "int"),
					col("Leave", "int"),
					col("Attendance", "pct"),
					col("Late", "int"),
					col("Early", "int"),
				],
				by_branch,
				total_row if len(by_branch) > 1 else None,
				note="Attendance % = present ÷ (present + absent + leave), on the days the register was marked.",
				key="branches",
			),
			table(
				"Each class",
				[
					col("Branch"),
					col("Class"),
					col("Days marked", "int"),
					col("Attendance", "pct"),
					col("Absences", "int"),
					col("Late", "int"),
					col("Early", "int"),
				],
				by_class,
			),
			table(
				f"Children below {LOW_ATTENDANCE}%",
				[
					col("Child"),
					col("Branch"),
					col("Class"),
					col("Days marked", "int"),
					col("Present", "int"),
					col("Attendance", "pct"),
				],
				low,
				note=f"Children with at least {MIN_DAYS} marked days.",
			),
		],
	}


def years_between(start, end) -> list[str]:
	return frappe.get_all(
		"Academic Year",
		filters={"year_start_date": ["<=", end], "year_end_date": [">=", start]},
		pluck="name",
	)


# --- fees -------------------------------------------------------------------------------------


def report_fees(shown, start, end):
	from greendot.montessori_fees import RECEIPTS, branch_rows, dues_summary, owing, paid_before_erp

	ys, ye = year_bounds()
	args = {"branches": tup(shown), "a": start, "b": end}
	collected = (
		dict(
			frappe.db.sql(
				f"""select st.`{BRANCH_FIELD}`, sum(ref.allocated_amount) from (
					select pe.name {RECEIPTS} and pe.posting_date between %(a)s and %(b)s) x
				join `tabPayment Entry Reference` ref on ref.parent = x.name and ref.reference_doctype = 'Sales Invoice'
				join `tabSales Invoice` si on si.name = ref.reference_name join `tabStudent` st on st.name = si.student
				group by 1""",
				args,
			)
		)
		if shown
		else {}
	)
	dues = owing(shown) if shown else []
	rows = branch_rows(shown, ys, ye, dues) if shown else []
	by_branch = [
		[
			r["branch"],
			r["children"],
			r["fees"],
			r["paid"],
			r["owed"],
			r["overdue"],
			flt(collected.get(r["branch"])),
		]
		for r in rows
	]
	by_month = (
		dict(
			frappe.db.sql(
				f"""select date_format(pe.posting_date, '%%Y-%%m'), sum(pe.paid_amount) {RECEIPTS}
			and pe.posting_date between %(a)s and %(b)s group by 1""",
				args,
			)
		)
		if shown
		else {}
	)
	months = []
	m = start.replace(day=1)
	while m <= end:
		months.append([formatdate(m, "MMM yyyy"), flt(by_month.get(m.strftime("%Y-%m")))])
		m = getdate(add_months(m, 1))
	modes = (
		frappe.db.sql(
			f"""select ifnull(pe.mode_of_payment, 'Other'), count(*), sum(pe.paid_amount)
		{RECEIPTS} and pe.posting_date between %(a)s and %(b)s group by 1 order by 3 desc""",
			args,
		)
		if shown
		else []
	)
	into = (
		frappe.db.sql(
			f"""select ifnull(a.account_name, x.paid_to), count(*), sum(x.paid_amount)
		from (select pe.paid_to, pe.paid_amount {RECEIPTS} and pe.posting_date between %(a)s and %(b)s) x
		left join `tabAccount` a on a.name = x.paid_to group by 1 order by 3 desc""",
			args,
		)
		if shown
		else []
	)
	summary = dues_summary(dues)
	classes = [
		[c["branch"], c["label"].split(" · ")[0], c["students"], flt(c["amount"]), flt(c["overdue"])]
		for c in summary["classes"]
	]
	before = paid_before_erp(shown, ys, ye) if shown else 0
	t = sums(by_branch)
	in_period = t[6] if t else 0
	return {
		"tiles": [
			tile("Billed this year", t[2] if t else 0, "money"),
			tile(
				"Paid this year",
				t[3] if t else 0,
				"money",
				sub=f"{inr(before)} of it before the ERP" if before else None,
			),
			tile("Collected", in_period, "money", sub="at the counter, in the period"),
			tile("Owed now", summary["total"], "money", sub=f"{summary['students']} children"),
			tile("Overdue", summary["overdue"], "money"),
		],
		"tables": [
			table(
				"By branch",
				[
					col("Branch"),
					col("Children billed", "int"),
					col("Billed this year", "money"),
					col("Paid", "money"),
					col("Owed now", "money"),
					col("Overdue", "money"),
					col("Collected in period", "money"),
				],
				by_branch,
				t if len(by_branch) > 1 else None,
				note="Billed, paid and owed are for the school year's bills; collected is receipts at the counter in the period.",
				key="branches",
			),
			table(
				"Collected by month",
				[col("Month"), col("Collected", "money")],
				months,
				sums(months) if len(months) > 1 else None,
			),
			table(
				"By mode",
				[col("Mode"), col("Receipts", "int"), col("Amount", "money")],
				[list(r) for r in modes],
			),
			table(
				"Paid into",
				[col("Account"), col("Receipts", "int"), col("Amount", "money")],
				[list(r) for r in into],
			),
			table(
				"Owed by class",
				[
					col("Branch"),
					col("Class"),
					col("Children owing", "int"),
					col("Owed", "money"),
					col("Overdue", "money"),
				],
				classes,
				["All", "", *sums(classes, 2)[1:]] if len(classes) > 1 else None,
			),
		],
	}


# --- staff ------------------------------------------------------------------------------------


def report_staff(shown, start, end):
	central = sees_central_office() and set(shown) == set(branches())
	staff = frappe.get_all(
		"Employee",
		filters={"gd_montessori": 1, "status": "Active"},
		fields=["name", "branch", "designation"],
	)
	staff = [s for s in staff if s.branch in shown or (central and not s.branch)]
	names = tup([s.name for s in staff])
	marks = frappe.db.sql(
		"""select employee, status from `tabAttendance`
		where docstatus = 1 and employee in %(e)s and attendance_date between %(s)s and %(t)s""",
		{"e": names, "s": start, "t": end},
		as_dict=True,
	)
	leave = frappe.db.sql(
		"""select employee, sum(days) from `tabMontessori Staff Leave`
		where status = 'Approved' and employee in %(e)s and from_date <= %(t)s and to_date >= %(s)s
		group by employee""",
		{"e": names, "s": start, "t": end},
	)
	leave = dict(leave)
	children = dict(
		frappe.db.sql(
			f"select `{BRANCH_FIELD}`, count(*) from tabStudent where enabled = 1 and `{BRANCH_FIELD}` in %(b)s group by 1",
			{"b": tup(shown)},
		)
	)

	def line(label, people, kids):
		ids = {p.name for p in people}
		mine = [m for m in marks if m.employee in ids]
		present = sum(1 if m.status == "Present" else 0.5 if m.status == "Half Day" else 0 for m in mine)
		teachers = sum(1 for p in people if p.designation in TEACHING)
		return [
			label,
			len(people),
			sum(1 for p in people if p.designation in HEADS),
			teachers,
			len(people) - teachers - sum(1 for p in people if p.designation in HEADS),
			kids,
			round(kids / teachers, 1) if teachers and kids else None,
			pct(present, len(mine)),
			sum(flt(leave.get(i)) for i in ids),
		]

	rows = [line(b, [s for s in staff if s.branch == b], cint(children.get(b))) for b in shown]
	if central:
		office = [s for s in staff if not s.branch]
		if office:
			rows.append(line("Central office", office, 0))
	total = line("All", staff, sum(cint(v) for v in children.values()))
	roles = {}
	for s in staff:
		key = s.designation or "Not given"
		roles[key] = roles.get(key, 0) + 1
	return {
		"tiles": [
			tile("Staff", total[1]),
			tile("Teachers", total[3], sub="teachers, directresses, assistants"),
			tile("Children per teacher", total[6], "dec"),
			tile("Staff attendance", total[7], "pct", sub="in the period"),
			tile("Leave taken", total[8], "dec", sub="days approved"),
		],
		"tables": [
			table(
				"By branch",
				[
					col("Branch"),
					col("Staff", "int"),
					col("Heads", "int"),
					col("Teachers", "int"),
					col("Others", "int"),
					col("Children", "int"),
					col("Children per teacher", "dec"),
					col("Attendance", "pct"),
					col("Leave days", "dec"),
				],
				rows,
				total if len(rows) > 1 else None,
				note="Active staff on the Staff page. Attendance is on the days it was marked.",
				key="branches",
			),
			table(
				"By role",
				[col("Role"), col("Staff", "int")],
				sorted(([k, v] for k, v in roles.items()), key=lambda r: -r[1]),
			),
		],
	}


# --- retention --------------------------------------------------------------------------------


def report_retention(shown, start, end):
	"""Of the children in the school at any time this school year, how many are still here."""
	ys, _ye = year_bounds()
	kids = frappe.get_all(
		"Student",
		filters={BRANCH_FIELD: ["in", tup(shown)]},
		fields=[
			"name",
			"enabled",
			"joining_date",
			"date_of_leaving",
			"reason_for_leaving",
			BRANCH_FIELD + " as branch",
		],
	)

	def d(v):
		return getdate(v) if v else None

	def this_year(k):
		joined, left = d(k.joining_date), d(k.date_of_leaving)
		return (joined is None or joined <= end) and (k.enabled or (left is not None and left >= ys))

	rows, kept = [], 0
	for b in shown:
		mine = [k for k in kids if k.branch == b and this_year(k)]
		left_year = [
			k for k in mine if not k.enabled and d(k.date_of_leaving) and d(k.date_of_leaving) <= end
		]
		kept += len(mine) - len(left_year)
		rows.append(
			[
				b,
				len(mine),
				sum(1 for k in mine if d(k.joining_date) and ys <= d(k.joining_date) <= end),
				sum(1 for k in mine if d(k.date_of_leaving) and start <= d(k.date_of_leaving) <= end),
				sum(1 for k in mine if k.enabled),
				pct(len(mine) - len(left_year), len(mine)),
			]
		)
	left = [k for k in kids if d(k.date_of_leaving) and start <= d(k.date_of_leaving) <= end]
	reasons = {}
	for k in left:
		why = (k.reason_for_leaving or "Not noted").split(":")[0].strip() or "Not noted"
		reasons[why] = reasons.get(why, 0) + 1
	months = []
	m = start.replace(day=1)
	while m <= end:
		key = m.strftime("%Y-%m")
		months.append(
			[formatdate(m, "MMM yyyy"), sum(1 for k in left if d(k.date_of_leaving).strftime("%Y-%m") == key)]
		)
		m = getdate(add_months(m, 1))
	t = sums(rows)
	total = [*t[:5], pct(kept, t[1])] if t else None
	moved = sum(v for k, v in reasons.items() if k.startswith("Moved to Green Dot International"))
	return {
		"tiles": [
			tile("Children this year", total[1] if total else 0, sub="at any time"),
			tile("Retention", total[5] if total else None, "pct", sub="of them still here"),
			tile("New this year", total[2] if total else 0),
			tile("Left", total[3] if total else 0, sub="in the period"),
			tile("To Green Dot International", moved, sub="of those who left"),
		],
		"tables": [
			table(
				"By branch",
				[
					col("Branch"),
					col("Children this year", "int"),
					col("New this year", "int"),
					col("Left in period", "int"),
					col("Children now", "int"),
					col("Retention", "pct"),
				],
				rows,
				total if len(rows) > 1 else None,
				note="Retention: of the children in the school at any time this school year, how many are still here.",
				key="branches",
			),
			table(
				"Why children left",
				[col("Reason"), col("Children", "int")],
				sorted(([k, v] for k, v in reasons.items()), key=lambda r: -r[1]),
			),
			table(
				"Left by month",
				[col("Month"), col("Children", "int")],
				months,
				sums(months) if len(months) > 1 else None,
			),
		],
	}


# --- progress reports -------------------------------------------------------------------------


def report_progress(shown, start, end):
	year = current_year()
	groups = classes_now(shown)
	members = frappe.get_all(
		"Student Group Student",
		filters={"parent": ["in", tup([g.name for g in groups])], "active": 1},
		fields=["parent", "student"],
	)
	reports = frappe.get_all(
		"Montessori Progress Report",
		filters={"academic_year": year, "student_group": ["in", tup([g.name for g in groups])]},
		fields=["student", "student_group", "finished", "marks"],
	)
	state = {
		(r.student_group, r.student): (
			"done" if r.finished else "going" if (r.marks or "{}") not in ("", "{}") else None
		)
		for r in reports
	}
	by_class = []
	for g in groups:
		kids = [m.student for m in members if m.parent == g.name]
		done = sum(1 for s in kids if state.get((g.name, s)) == "done")
		going = sum(1 for s in kids if state.get((g.name, s)) == "going")
		by_class.append(
			[g.branch, g.program, len(kids), len(kids) - done - going, going, done, pct(done, len(kids))]
		)
	by_branch = []
	for b in shown:
		mine = [r for r in by_class if r[0] == b]
		n = sum(r[2] for r in mine)
		done = sum(r[5] for r in mine)
		by_branch.append(
			[b, len(mine), n, sum(r[3] for r in mine), sum(r[4] for r in mine), done, pct(done, n)]
		)
	t = sums(by_branch)
	total = [*t[:6], pct(t[5], t[2])] if t else None
	return {
		"tiles": [
			tile("Finished", total[6] if total else None, "pct", sub=f"{year} reports"),
			tile("Finished", total[5] if total else 0, sub="children"),
			tile("In progress", total[4] if total else 0),
			tile("Not started", total[3] if total else 0),
		],
		"tables": [
			table(
				"By branch",
				[
					col("Branch"),
					col("Classes", "int"),
					col("Children", "int"),
					col("Not started", "int"),
					col("In progress", "int"),
					col("Finished", "int"),
					col("Done", "pct"),
				],
				by_branch,
				total if len(by_branch) > 1 else None,
				note="The annual progress report on the Progress reports page: finished when the teacher ticks it finished.",
				key="branches",
			),
			table(
				"Each class",
				[
					col("Branch"),
					col("Class"),
					col("Children", "int"),
					col("Not started", "int"),
					col("In progress", "int"),
					col("Finished", "int"),
					col("Done", "pct"),
				],
				by_class,
			),
		],
	}


# --- the management summary -------------------------------------------------------------------


def report_summary(shown, start, end):
	parts = {
		key: fn(shown, start, end)["tables"][0]
		for key, fn in (
			("children", report_children),
			("admissions", report_admissions),
			("attendance", report_attendance),
			("fees", report_fees),
			("staff", report_staff),
			("retention", report_retention),
			("progress", report_progress),
		)
	}
	picks = (  # (part, column) for each summary column after the branch
		("children", 1),
		("children", 5),
		("children", 6),
		("admissions", 1),
		("admissions", 4),
		("attendance", 6),
		("staff", 1),
		("staff", 6),
		("fees", 2),
		("fees", 3),
		("fees", 4),
		("retention", 5),
		("progress", 6),
	)

	def value(row, i):
		return row[i] if row and len(row) > i else None

	rows = []
	for b in shown:
		found = {k: next((r for r in t["rows"] if r[0] == b), None) for k, t in parts.items()}
		rows.append([b, *(value(found[k], i) for k, i in picks)])
	# each report's own "All" row, so the totals match the reports exactly
	total = ["All", *(value(parts[k]["total"], i) for k, i in picks)] if len(shown) > 1 else None
	head = total or (rows[0] if rows else [None] * 14)
	return {
		"tiles": [
			tile("Children", head[1]),
			tile("Admitted", head[5], sub=f"of {head[4] or 0} enquiries"),
			tile("Attendance", head[6], "pct"),
			tile("Fees owed", head[11], "money"),
			tile("Progress reports done", head[13], "pct"),
		],
		"tables": [
			table(
				"Every branch",
				[
					col("Branch"),
					col("Children", "int"),
					col("Joined", "int"),
					col("Left", "int"),
					col("Enquiries", "int"),
					col("Admitted", "int"),
					col("Attendance", "pct"),
					col("Staff", "int"),
					col("Children per teacher", "dec"),
					col("Billed (year)", "money"),
					col("Paid (year)", "money"),
					col("Owed now", "money"),
					col("Retention", "pct"),
					col("Reports done", "pct"),
				],
				rows,
				total,
				note="Joined, left, enquiries, admitted and attendance are for the period; fees for the school year's bills.",
				key="branches",
			)
		],
	}


BUILDERS = {
	"summary": report_summary,
	"children": report_children,
	"admissions": report_admissions,
	"attendance": report_attendance,
	"fees": report_fees,
	"staff": report_staff,
	"retention": report_retention,
	"progress": report_progress,
}


# --- the page ---------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_page():
	mine = allowed()
	if not mine:
		frappe.throw(
			_("Only Green Dot Montessori's office and branch heads can see reports."), frappe.PermissionError
		)
	from greendot.montessori import can_open as can_open_dashboard

	return {
		"reports": [{"key": k, "label": label} for k, label in REPORTS if k in mine],
		"branches": branches(),
		"periods": periods(),
		"dashboard": can_open_dashboard(),
	}


def build(report, branch, period) -> dict:
	check(report)
	shown = pick(branch)
	start, end, label = bounds(period)
	out = BUILDERS[report](shown, start, end)
	out.update(
		{
			"report": report,
			"title": dict(REPORTS)[report],
			"branch_label": shown[0]
			if len(shown) == 1 and branch not in (None, "", "all")
			else "All branches",
			"period_label": label,
			"made": formatdate(today(), "d MMM yyyy"),
		}
	)
	return out


@frappe.whitelist(methods=["GET"])
def get_report(report: str, branch: str = "all", period: str = "year"):
	return build(report, branch, period)


@frappe.whitelist(methods=["GET"])
def download(report: str, branch: str = "all", period: str = "year"):
	"""The report as an Excel workbook: a sheet per table, headline numbers on the first."""
	from openpyxl import Workbook
	from openpyxl.styles import Alignment, Font, PatternFill
	from openpyxl.utils import get_column_letter

	r = build(report, branch, period)
	wb = Workbook()
	formats = {"money": "#,##,##0", "pct": '0.0"%"', "dec": "0.0", "int": "0"}
	green = PatternFill("solid", fgColor="E6F2EB")
	first = True
	for t in r["tables"]:
		ws = wb.active if first else wb.create_sheet()
		first = False
		ws.title = re.sub(r"[\[\]:*?/\\]", "", t["title"])[:31]
		ws.append([f"Green Dot Montessori · {r['title']}"])
		ws["A1"].font = Font(bold=True, size=13, color="00663A")
		ws.append([f"{r['branch_label']} · {r['period_label']} · made {r['made']}"])
		ws.append([t["title"]])
		ws["A3"].font = Font(bold=True)
		ws.append([c["label"] for c in t["columns"]])
		header = ws.max_row
		for cell in ws[header]:
			cell.font = Font(bold=True)
			cell.fill = green
			cell.alignment = Alignment(wrap_text=True, vertical="bottom")
		for row in t["rows"] + ([t["total"]] if t["total"] else []):
			ws.append([None if v == "" else v for v in row])
			for i, c in enumerate(t["columns"]):
				if c["kind"] in formats:
					ws.cell(ws.max_row, i + 1).number_format = formats[c["kind"]]
		if t["total"]:
			for cell in ws[ws.max_row]:
				cell.font = Font(bold=True)
		if t.get("note"):
			ws.append([])
			ws.append([t["note"]])
			ws.cell(ws.max_row, 1).font = Font(italic=True, color="6B7C70")
		for i, c in enumerate(t["columns"]):
			width = max(
				[len(str(c["label"]))]
				+ [len(str(row[i])) for row in t["rows"] if i < len(row) and row[i] is not None]
				or [8]
			)
			ws.column_dimensions[get_column_letter(i + 1)].width = min(max(10, width + 2), 48)
		ws.freeze_panes = ws.cell(header + 1, 1)
	out = io.BytesIO()
	wb.save(out)
	name = f"Montessori {r['title']} - {r['branch_label']} - {r['period_label']}.xlsx"
	frappe.local.response.update({"type": "download", "filename": name, "filecontent": out.getvalue()})
