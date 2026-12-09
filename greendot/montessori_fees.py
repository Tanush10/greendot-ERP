# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori's fees, at /montessori-fees: the same as the fees on the International School's
overview, for the Montessori branches.

- Fees collected: today, this month and this school year (receipts at the Montessori fee counter,
  /fee-counter?school=montessori), plus what the master workbook says was paid before the ERP
  (montessori_fee_import.py); each month as a chart; this month by how they paid.
- Branches: each branch's fees for the year, paid, still owed and overdue.
- Who still owes: class by class, each child with a WhatsApp reminder to a parent, a call link and
  "Take fees"; the whole list downloads for Excel.

The Director, Central Admin, Accountant and the accounts office see every branch; a Branch Head or
Centre Head sees their own branches. Taking fees is for the accountant, director and central admin
(fee_counter.counter_roles).
"""

import frappe
from frappe import _
from frappe.utils import add_days, add_months, flt, formatdate, getdate, today

from greendot.fee_counter import MONTESSORI, PAYMENT, can_take
from greendot.montessori import ALL_BRANCHES, BRANCH, BRANCH_FIELD, BRANCH_FLAG, DASHBOARD_ROLES, REG_FIELD
from greendot.montessori import branches as my_branches
from greendot.parent_home import current_classes, display_name
from greendot.parent_portal import INVOICE

SCHOOL = "Green Dot Montessori"
ACCOUNTS = {"Accounts Manager", "Accounts User"}
VIEW_ROLES = DASHBOARD_ROLES | ACCOUNTS
NO_CLASS = "No class this year"


def fee_branches(user=None) -> list[str]:
	"""The branches whose fees this person looks after (every branch, closed ones too, for the office)."""
	user = user or frappe.session.user
	roles = set(frappe.get_roles(user))
	if not VIEW_ROLES & roles:
		return []
	if (ALL_BRANCHES | ACCOUNTS) & roles:
		return frappe.get_all(BRANCH, filters={BRANCH_FLAG: 1}, pluck="name", order_by="branch asc")
	return my_branches(user)


def can_view(user=None) -> bool:
	return bool(fee_branches(user))


def pick(branch=None) -> list[str]:
	mine = fee_branches()
	if not mine:
		frappe.throw(_("Only Green Dot Montessori's office can see its fees."), frappe.PermissionError)
	if branch and branch != "all":
		if branch not in mine:
			frappe.throw(_("You can't see the {0} branch's fees.").format(branch), frappe.PermissionError)
		return [branch]
	return mine


# Receipts at the Montessori counter for children of these branches
RECEIPTS = f"""
	from `tab{PAYMENT}` pe
	where pe.docstatus = 1 and pe.payment_type = 'Receive' and exists (
		select 1 from `tab{PAYMENT} Reference` ref join `tab{INVOICE}` si on si.name = ref.reference_name
			join `tabStudent` st on st.name = si.student
		where ref.parent = pe.name and ref.reference_doctype = '{INVOICE}' and st.`{BRANCH_FIELD}` in %(branches)s)
"""


@frappe.whitelist(methods=["GET"])
def get_page(branch: str | None = None):
	from greendot.dashboard import year_start

	shown = pick(branch)
	mine = fee_branches()
	day = getdate(today())
	start = year_start(day)
	end = add_days(add_months(start, 12), -1)
	month_start = day.replace(day=1)
	args = {"branches": tuple(shown), "start": start, "end": end, "day": day, "month": month_start}

	def collected(a, b):
		return flt(
			frappe.db.sql(
				f"select sum(pe.paid_amount) {RECEIPTS} and pe.posting_date between %(a)s and %(b)s",
				args | {"a": a, "b": b},
			)[0][0]
		)

	by_month = dict(
		frappe.db.sql(
			f"""select date_format(pe.posting_date, '%%Y-%%m'), sum(pe.paid_amount) {RECEIPTS}
			and pe.posting_date between %(start)s and %(end)s group by 1""",
			args,
		)
	)
	months = []
	for i in range(12):
		m = getdate(add_months(start, i))
		months.append(
			{
				"label": formatdate(m, "MMM"),
				"name": formatdate(m, "MMMM yyyy"),
				"amount": flt(by_month.get(m.strftime("%Y-%m"))),
				"future": m > month_start,
				"current": m == month_start,
			}
		)
	modes = frappe.db.sql(
		f"""select ifnull(pe.mode_of_payment, 'Other') as mode, sum(pe.paid_amount) as amount, count(*) as count
		{RECEIPTS} and pe.posting_date between %(month)s and %(day)s group by 1 order by 2 desc""",
		args,
		as_dict=True,
	)
	into = frappe.db.sql(
		f"""select ifnull(a.account_name, pe.paid_to) as account, sum(pe.paid_amount) as amount, count(*) as count
		from (select pe.paid_to, pe.paid_amount {RECEIPTS} and pe.posting_date between %(month)s and %(day)s) pe
		left join `tabAccount` a on a.name = pe.paid_to group by 1 order by 2 desc""",
		args,
		as_dict=True,
	)
	receipts_today = frappe.db.sql(f"select count(*) {RECEIPTS} and pe.posting_date = %(day)s", args)[0][0]
	dues = owing(shown)
	return {
		"today": str(day),
		"branches": mine,
		"branch": branch if branch in mine else "all",
		"year_name": f"{start.year}-{str(start.year + 1)[-2:]}",
		"month_name": formatdate(day, "MMMM"),
		"day": collected(day, day),
		"receipts_day": receipts_today,
		"month": collected(month_start, day),
		"year": collected(start, day),
		"before_erp": paid_before_erp(shown, start, end),
		"months": months,
		"modes": [{"mode": m.mode, "amount": flt(m.amount), "count": m.count} for m in modes],
		"into": [{"account": r.account, "amount": flt(r.amount), "count": r.count} for r in into],
		"branch_rows": branch_rows(shown, start, end, dues),
		"dues": dues_summary(dues),
		"can_take": can_take(MONTESSORI),
		"whatsapp": whatsapp_flags(),
	}


def paid_before_erp(shown, start, end) -> float:
	"""What the master workbook says was paid this school year, before the ERP (not receipts here)."""
	from greendot.montessori_fee_import import MARK

	return flt(
		frappe.db.sql(
			f"""select sum(jea.credit_in_account_currency - jea.debit_in_account_currency)
			from `tabJournal Entry Account` jea join `tabJournal Entry` je on je.name = jea.parent
				join `tab{INVOICE}` si on si.name = jea.reference_name join `tabStudent` st on st.name = si.student
			where je.docstatus = 1 and je.user_remark like %(mark)s and jea.reference_type = '{INVOICE}'
				and si.posting_date between %(start)s and %(end)s and st.`{BRANCH_FIELD}` in %(branches)s""",
			{"mark": MARK + ":%", "start": start, "end": end, "branches": tuple(shown)},
		)[0][0]
	)


def owing(shown) -> list:
	"""Every child in these branches who owes something now: the total, overdue part and oldest due date."""
	return frappe.db.sql(
		f"""select si.student, st.`{BRANCH_FIELD}` as branch, sum(si.outstanding_amount) as amount,
			min(si.due_date) as oldest,
			sum(case when si.due_date < %(today)s then si.outstanding_amount else 0 end) as overdue
		from `tab{INVOICE}` si join `tabStudent` st on st.name = si.student
		where si.docstatus = 1 and si.outstanding_amount > 0 and st.`{BRANCH_FIELD}` in %(branches)s
		group by si.student, st.`{BRANCH_FIELD}`""",
		{"today": today(), "branches": tuple(shown)},
		as_dict=True,
	)


def branch_rows(shown, start, end, dues) -> list[dict]:
	billed = {
		r.branch: r
		for r in frappe.db.sql(
			f"""select st.`{BRANCH_FIELD}` as branch, count(distinct si.student) as children,
				sum(si.grand_total) as fees, sum(si.grand_total - si.outstanding_amount) as paid
			from `tab{INVOICE}` si join `tabStudent` st on st.name = si.student
			where si.docstatus = 1 and si.posting_date between %(start)s and %(end)s
				and st.`{BRANCH_FIELD}` in %(branches)s
			group by st.`{BRANCH_FIELD}`""",
			{"start": start, "end": end, "branches": tuple(shown)},
			as_dict=True,
		)
	}
	rows = []
	for b in shown:
		mine = [d for d in dues if d.branch == b]
		got = billed.get(b) or {}
		rows.append(
			{
				"branch": b,
				"children": got.get("children") or 0,
				"fees": flt(got.get("fees")),
				"paid": flt(got.get("paid")),
				"owed": sum(flt(d.amount) for d in mine),
				"overdue": sum(flt(d.overdue) for d in mine),
				"owing": len(mine),
			}
		)
	return rows


def dues_summary(rows) -> dict:
	classes = current_classes([r.student for r in rows])
	by_class = {}
	for r in rows:
		group = classes.get(r.student, {}).get("group") or f"{NO_CLASS} · {r.branch}"
		c = by_class.setdefault(group, {"amount": 0, "overdue": 0, "students": 0, "branch": r.branch})
		c["amount"] += flt(r.amount)
		c["overdue"] += flt(r.overdue)
		c["students"] += 1
	return {
		"total": sum(flt(r.amount) for r in rows),
		"overdue": sum(flt(r.overdue) for r in rows),
		"students": len(rows),
		"classes": [
			{"student_group": g, "label": class_label(g), **c}
			for g, c in sorted(by_class.items(), key=lambda kv: (kv[1]["branch"], kv[0]))
		],
	}


def class_label(group) -> str:
	"""The class without its year: "M1 · AECS (2026-27)" -> "M1 · AECS"."""
	from greendot.attendance import short_label

	return short_label(group)


@frappe.whitelist(methods=["GET"])
def get_dues(branch: str | None = None, student_group: str | None = None):
	"""Who owes what: in one class, or every child in the branches shown, for the download."""
	from greendot.dashboard import parent_mobiles
	from greendot.parent_messages import FEE_REMINDER, last_messages, reminder

	shown = pick(branch)
	rows = owing(shown)
	classes = current_classes([r.student for r in rows])
	if student_group:
		rows = [
			r
			for r in rows
			if (classes.get(r.student, {}).get("group") or f"{NO_CLASS} · {r.branch}") == student_group
		]
	students = [r.student for r in rows]
	info = {
		s.name: s
		for s in frappe.get_all(
			"Student",
			filters={"name": ["in", students or [""]]},
			fields=["name", "student_name", "enabled", REG_FIELD + " as reg"],
		)
	}
	parent_names = {}
	for g in frappe.get_all(
		"Student Guardian",
		filters={"parenttype": "Student", "parent": ["in", students or [""]]},
		fields=["parent", "guardian_name"],
		order_by="idx asc",
	):
		if g.guardian_name and not g.guardian_name.startswith("Parent of "):
			parent_names.setdefault(g.parent, display_name(g.guardian_name))
	mobiles = parent_mobiles(students)
	reminded = last_messages(FEE_REMINDER, students)
	now = getdate(today())
	result = []
	for r in rows:
		s = info.get(r.student) or {}
		klass = classes.get(r.student, {})
		name = display_name(s.get("student_name"))
		label = klass.get("label") or ("Left school" if not s.get("enabled") else NO_CLASS)
		result.append(
			{
				"student": r.student,
				"name": name,
				"reg": s.get("reg"),
				"branch": r.branch,
				"class_label": label,
				"roll": klass.get("roll"),
				"amount": flt(r.amount),
				"overdue": flt(r.overdue) > 0,
				"oldest": formatdate(r.oldest, "d MMM yyyy") if r.oldest else None,
				"days": (now - getdate(r.oldest)).days if r.oldest and getdate(r.oldest) < now else 0,
				"parent": parent_names.get(r.student),
				"mobiles": mobiles.get(r.student, []),
				"reminder": reminder(
					name,
					klass.get("label"),
					(mobiles.get(r.student) or [None])[0],
					r.amount,
					r.oldest,
					r.overdue,
					SCHOOL,
				),
				"reminded": reminded.get(r.student),
			}
		)
	result.sort(key=lambda x: (x["branch"], x["class_label"], x["roll"] or 999, x["name"].lower()))
	return result


def whatsapp_flags() -> dict:
	"""Which message buttons send from the school's number instead of opening WhatsApp."""
	from greendot.whatsapp import flags

	return flags()
