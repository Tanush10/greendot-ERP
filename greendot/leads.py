# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The school's Lead Manager (the separate Supabase app the admissions team uses) and Admissions here.

The Lead Manager isn't changed: the ERP signs in to it as one of its staff (a counsellor login made
for the ERP) and uses its normal API, so the Lead Manager's own security rules apply.

- Every lead there except Lost (and except repeats of a family already here) comes into Admissions
  (/enquiries) as an enquiry, once: an enquiry remembers its lead, and corrections made here aren't
  overwritten. Its status follows the lead's (New → New, Contacted or Visit scheduled → Follow up,
  Visited, Applied or Admitted there → Visited, Lost → Not joining) until the office changes the
  status here; from then on the office's status stands.
- When the office admits a child here, the lead is marked Admitted in the Lead Manager, with a note
  of the class and admission number.

It runs every 10 minutes once Lead Manager Settings is filled in and switched on, and from the
Bring in now button on /enquiries.
"""

import re

import frappe
import requests
from frappe import _
from frappe.utils import formatdate, getdate, now_datetime, today, validate_email_address

from greendot.attendance import short_label
from greendot.logins import parse_mobile
from greendot.school_structure import PROGRAM_ORDER
from greendot.students import check_office

SETTINGS = "Lead Manager Settings"
ENQUIRY = "Admission Enquiry"
# Lead Manager status → (its label, the enquiry status here)
STATUS = {
	"new": ("New", "New"),
	"contacted": ("Contacted", "Follow up"),
	"visit_scheduled": ("Visit scheduled", "Follow up"),
	"visited": ("Visited", "Visited"),
	"applied": ("Applied", "Visited"),
	"admitted": ("Admitted", "Visited"),
	"lost": ("Lost", "Not joining"),
}
FOLLOWS = {label: ours for label, ours in STATUS.values()}  # label stored on the enquiry → status here
SOURCE = {
	"website": "Website",
	"facebook_ad": "Facebook / Instagram",
	"instagram_ad": "Facebook / Instagram",
	"facebook_dm": "Facebook / Instagram",
	"instagram_dm": "Facebook / Instagram",
	"phone": "Phone call",
	"walk_in": "Walk-in",
	"referral": "Referral",
}
SOURCE_LABEL = {
	"website": "the website",
	"facebook_ad": "a Facebook ad",
	"instagram_ad": "an Instagram ad",
	"facebook_dm": "a Facebook message",
	"instagram_dm": "an Instagram DM",
	"phone": "a phone call",
	"walk_in": "a walk-in",
	"referral": "a referral",
}
FIELDS = (
	"id,created_at,parent_name,student_name,grade,campus,academic_year,phone,email,location,"
	"source,source_detail,status,next_follow_up,lost_reason,duplicate_of"
)
PAGE = 500
TIMEOUT = 20
TOKEN_KEY = "greendot:lead-manager-token"
LOCK_KEY = "greendot:lead-manager-sync"


class LeadManagerError(Exception):
	pass


# --- endpoints ------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_status():
	"""For the Lead Manager line on /enquiries."""
	check_office()
	s = frappe.get_single(SETTINGS)
	return {
		"on": bool(s.enabled),
		"last_sync": str(s.last_sync) if s.last_sync else None,
		"last_label": when(s.last_sync) if s.last_sync else None,
		"last_result": s.last_result or "",
		"last_ok": bool(s.last_ok),
		"can_set_up": "System Manager" in frappe.get_roles(),
	}


@frappe.whitelist(methods=["POST"])
def sync_now():
	check_office()
	if not frappe.db.get_single_value(SETTINGS, "enabled"):
		frappe.throw(_("The Lead Manager isn't connected yet. Fill in Lead Manager Settings and tick it on."))
	return sync(raise_errors=True)


# --- the sync -------------------------------------------------------------------------------


def scheduled():
	if frappe.db.get_single_value(SETTINGS, "enabled"):
		sync()


def sync(raise_errors=False) -> dict:
	"""Bring in ready leads, then tell the Lead Manager about children admitted here."""
	if frappe.cache.get_value(LOCK_KEY):
		return {"busy": True, "message": _("Already checking the Lead Manager. Try again in a minute.")}
	frappe.cache.set_value(LOCK_KEY, 1, expires_in_sec=300)
	try:
		client = Client.from_settings()
		brought, skipped, moved = bring_in(client)
		reported = report_admitted(client)
		message = summary(brought, skipped, reported, moved)
		ok = True
	except LeadManagerError as e:
		frappe.db.rollback()
		message, ok, brought, skipped, reported = str(e), False, 0, [], 0
	finally:
		frappe.cache.delete_value(LOCK_KEY)
	frappe.db.set_single_value(
		SETTINGS, {"last_sync": now_datetime(), "last_result": message[:1000], "last_ok": int(ok)}
	)
	frappe.db.commit()
	if not ok and raise_errors:
		frappe.throw(message)
	return {"ok": ok, "message": message, "brought": brought, "skipped": skipped, "reported": reported}


def bring_in(client) -> tuple[int, list[str], int]:
	campuses = wanted_campuses()
	known = {
		r.lead_id: r
		for r in frappe.get_all(
			ENQUIRY,
			filters={"lead_id": ["is", "set"]},
			fields=["name", "lead_id", "status", "lead_status", "notes"],
		)
	}
	brought, skipped, moved = 0, [], 0
	for lead in client.all_leads():
		if lead["id"] in known:
			moved += follow(known[lead["id"]], lead)
			continue
		if lead.get("status") == "lost":
			continue
		if campuses and lead.get("campus") and lead["campus"].strip().lower() not in campuses:
			continue
		values, problem = enquiry_values(lead)
		if problem:
			skipped.append(f"{who(lead)}: {problem}")
			continue
		if lead.get("duplicate_of") and frappe.db.exists(
			ENQUIRY, {"mobile": values["mobile"], "child_name": values["child_name"]}
		):
			continue  # the same family asking again: the enquiry from their first lead is enough
		# an enquiry the office already typed in for the same child: link it rather than make another
		same = frappe.db.get_value(
			ENQUIRY,
			{
				"mobile": values["mobile"],
				"child_name": values["child_name"],
				"lead_id": ["is", "not set"],
				"branch": ["is", "not set"],
			},
			"name",
		)
		doc = frappe.get_doc(ENQUIRY, same) if same else frappe.new_doc(ENQUIRY)
		if same:
			doc.lead_id = lead["id"]
			doc.lead_status = values["lead_status"]
			doc.notes = add_line(doc.notes, lead_note(lead, linked=True))
		else:
			doc.update(values)
		doc.flags.ignore_permissions = True
		doc.save() if same else doc.insert()
		known[lead["id"]] = frappe._dict(name=doc.name, lead_id=lead["id"], status=doc.status)
		brought += 1
	frappe.db.commit()
	return brought, skipped, moved


def follow(enquiry, lead) -> int:
	"""Move an enquiry along with its lead, unless the office has set the status here itself."""
	label, ours = STATUS.get(lead.get("status"), (None, None))
	if not label or label == enquiry.lead_status:
		return 0
	if enquiry.status == "Admitted":
		return 0
	# untouched here: still the status its last Lead Manager status gave it ("New" for leads brought
	# in before statuses were followed)
	untouched = enquiry.status == FOLLOWS.get(enquiry.lead_status, "New")
	values = {"lead_status": label}
	if untouched and ours != enquiry.status:
		values["status"] = ours
		text = _("now {0} there").format(label)
		if lead.get("status") == "lost" and lead.get("lost_reason"):
			text += f" ({tidy(lead['lost_reason'], 120)})"
		values["notes"] = add_line(enquiry.notes, line(text + "."))
	frappe.db.set_value(ENQUIRY, enquiry.name, values)
	enquiry.update(values)
	return 1 if "status" in values else 0


def enquiry_values(lead) -> tuple[dict, str | None]:
	program, problem = program_for(lead.get("grade"))
	if problem:
		return {}, problem
	mobile = parse_mobile(lead.get("phone") or "")
	if not mobile:
		return {}, _("no 10-digit mobile number")
	parent = tidy(lead.get("parent_name"), 140) or _("Parent")
	child = tidy(lead.get("student_name"), 140)
	email = (lead.get("email") or "").strip()
	notes = lead_note(lead)
	if not child:
		notes = add_line(
			notes, line(_("The child's name wasn't given. Correct it (Edit details) before admitting."))
		)
	return {
		"child_name": child or _("Child of {0}").format(parent),
		"program": program,
		"joining_year": joining_year(lead.get("academic_year")),
		"parent_name": parent,
		"mobile": mobile,
		"email": email if email and validate_email_address(email) else None,
		"source": SOURCE.get(lead.get("source"), "Other"),
		"status": STATUS.get(lead.get("status"), (None, "New"))[1],
		"next_follow_up": (lead.get("next_follow_up") or "")[:10] or today(),
		"notes": notes,
		"lead_id": lead["id"],
		"lead_status": STATUS.get(lead.get("status"), (None, None))[0],
	}, None


def program_for(grade) -> tuple[str | None, str | None]:
	"""The Lead Manager's grade to a class here: Playschool to M-0, Montessori 1 to M-1, Grade 5 to Grade 5."""
	text = " ".join((grade or "").split()).lower()
	if not text:
		return None, _("no class given")
	if text == "playschool":
		return "M-0", None
	if m := re.fullmatch(r"montessori (\d)", text):
		program = f"M-{m[1]}"
	elif m := re.fullmatch(r"(?:grade|class|std) ?(\d{1,2})", text):
		program = f"Grade {int(m[1])}"
	else:
		return None, _("class “{0}” isn't one taught here").format(grade)
	if program not in PROGRAM_ORDER:
		return None, _("{0} isn't taught here").format(grade)
	return program, None


def joining_year(asked) -> str:
	"""The year they asked for if it's this one or the next; otherwise next year from October."""
	from greendot.admissions import admission_years

	years = admission_years()
	text = (asked or "").strip()
	if m := re.match(r"(\d{4})", text):
		for y in years:
			if y.startswith(m[1]):
				return y
	return years[1] if getdate(today()).month in (10, 11, 12, 1, 2, 3) else years[0]


def report_admitted(client) -> int:
	"""Mark the lead Admitted in the Lead Manager for each child admitted here."""
	rows = frappe.get_all(
		ENQUIRY,
		filters={"status": "Admitted", "lead_id": ["is", "set"], "lead_reported": 0},
		fields=["name", "lead_id", "admission_number", "student"],
	)
	done = 0
	for r in rows:
		class_label = admitted_class(r.student)
		text = _("Admitted in the school ERP: {0}, admission no. {1}.").format(
			class_label or _("class not set"), r.admission_number or "—"
		)
		client.mark_admitted(r.lead_id, text)
		frappe.db.set_value(ENQUIRY, r.name, "lead_reported", 1, update_modified=False)
		frappe.db.commit()
		done += 1
	return done


def after_admit(enquiry):
	"""Called once an enquiry is admitted: tell the Lead Manager straight away, in the background."""
	if frappe.db.get_value(ENQUIRY, enquiry, "lead_id") and frappe.db.get_single_value(SETTINGS, "enabled"):
		frappe.enqueue("greendot.leads.sync", queue="short", enqueue_after_commit=True)


# --- talking to the Lead Manager (Supabase) -------------------------------------------------


class Client:
	def __init__(self, url, key, email, password):
		self.url, self.key, self.email, self.password = url.rstrip("/"), key, email, password
		self.token = None
		self.user = None

	@classmethod
	def from_settings(cls):
		s = frappe.get_doc(SETTINGS)
		password = s.get_password("login_password", raise_exception=False) if s.login_password else None
		if not (s.supabase_url and s.anon_key and s.login_email and password):
			raise LeadManagerError(
				_("Lead Manager Settings needs the address, the anon key, the login email and its password.")
			)
		url = s.supabase_url.strip()
		if not url.startswith("https://") and not url.startswith("http://localhost"):
			raise LeadManagerError(_("The Lead Manager address should start with https://"))
		return cls(url, s.anon_key.strip(), s.login_email.strip(), password)

	def sign_in(self):
		cached = frappe.cache.get_value(TOKEN_KEY)
		if cached and cached.get("email") == self.email and cached.get("url") == self.url:
			self.token, self.user = cached["token"], cached["user"]
			return
		res = self.request(
			"POST",
			"/auth/v1/token",
			params={"grant_type": "password"},
			json={"email": self.email, "password": self.password},
			signed_in=False,
		)
		if res.status_code in (400, 401):
			raise LeadManagerError(
				_("The Lead Manager refused the login {0}. Check the email and password.").format(self.email)
			)
		body = self.body(res)
		self.token, self.user = body["access_token"], body["user"]["id"]
		life = max(int(body.get("expires_in") or 3600) - 300, 60)
		frappe.cache.set_value(
			TOKEN_KEY,
			{"token": self.token, "user": self.user, "email": self.email, "url": self.url},
			expires_in_sec=life,
		)
		staff = self.body(
			self.request("GET", "/rest/v1/staff", params={"select": "id,active", "id": f"eq.{self.user}"})
		)
		if not staff:
			frappe.cache.delete_value(TOKEN_KEY)
			raise LeadManagerError(
				_(
					"{0} can sign in but isn't on the Lead Manager's staff list (or isn't active), so it "
					"can't see any leads. Add it as a counsellor."
				).format(self.email)
			)

	def all_leads(self):
		self.sign_in()
		offset = 0
		while True:
			rows = self.body(
				self.request(
					"GET",
					"/rest/v1/leads",
					params={
						"select": FIELDS,
						"order": "created_at.asc,id.asc",
						"limit": PAGE,
						"offset": offset,
					},
				)
			)
			yield from rows
			if len(rows) < PAGE:
				return
			offset += PAGE

	def mark_admitted(self, lead_id, text):
		self.sign_in()
		self.body(
			self.request(
				"PATCH",
				"/rest/v1/leads",
				params={"id": f"eq.{lead_id}", "status": "neq.admitted"},
				json={"status": "admitted", "next_follow_up": None},
				headers={"Prefer": "return=minimal"},
			)
		)
		self.body(
			self.request(
				"POST",
				"/rest/v1/lead_activity",
				json={"lead_id": lead_id, "type": "note", "body": text},
				headers={"Prefer": "return=minimal"},
			)
		)

	def request(self, method, path, params=None, json=None, headers=None, signed_in=True):
		head = {"apikey": self.key, "Content-Type": "application/json"}
		head["Authorization"] = f"Bearer {self.token if signed_in else self.key}"
		head.update(headers or {})
		try:
			res = requests.request(
				method, self.url + path, params=params, json=json, headers=head, timeout=TIMEOUT
			)
		except requests.RequestException as e:
			raise LeadManagerError(
				_("Couldn't reach the Lead Manager at {0} ({1}).").format(self.url, type(e).__name__)
			) from e
		if res.status_code == 401 and signed_in:
			frappe.cache.delete_value(TOKEN_KEY)  # the login ran out; the next run signs in again
		return res

	@staticmethod
	def body(res):
		if res.status_code >= 400:
			try:
				detail = res.json().get("message") or res.json().get("msg") or res.text
			except ValueError:
				detail = res.text
			raise LeadManagerError(
				_("The Lead Manager answered {0}: {1}").format(res.status_code, str(detail)[:200])
			)
		if res.status_code == 204 or not res.content:
			return None
		return res.json()


# --- small helpers --------------------------------------------------------------------------


def wanted_campuses() -> set[str]:
	text = frappe.db.get_single_value(SETTINGS, "campuses") or ""
	return {" ".join(c.split()).lower() for c in text.splitlines() if c.strip()}


def lead_note(lead, linked=False) -> str:
	parts = [
		_("{0} there").format(STATUS.get(lead.get("status"), (lead.get("status") or "",))[0]),
		_("from {0}").format(SOURCE_LABEL.get(lead.get("source"), lead.get("source") or _("another source")))
		+ (f" ({tidy(lead.get('source_detail'), 80)})" if lead.get("source_detail") else ""),
	]
	if lead.get("created_at"):
		parts.append(_("first asked {0}").format(formatdate(getdate(lead["created_at"][:10]), "d MMM yyyy")))
	if lead.get("campus"):
		parts.append(_("campus {0}").format(tidy(lead["campus"], 60)))
	if lead.get("location"):
		parts.append(_("lives in {0}").format(tidy(lead["location"], 80)))
	text = "; ".join(parts) + "."
	return line((_("linked to this enquiry. ") if linked else "") + text)


def line(text) -> str:
	return f"{formatdate(today(), 'd MMM yyyy')} · Lead Manager: {text}"


def add_line(notes, text) -> str:
	return f"{notes.rstrip()}\n{text}" if notes else text


def tidy(value, size) -> str:
	return " ".join(str(value or "").split())[:size]


def who(lead) -> str:
	return tidy(lead.get("student_name"), 60) or tidy(lead.get("parent_name"), 60) or _("A lead")


def admitted_class(student) -> str | None:
	group = frappe.db.get_value(
		"Student Group Student", {"student": student, "active": 1}, "parent", order_by="creation desc"
	)
	return short_label(group) if group else None


def summary(brought, skipped, reported, moved=0) -> str:
	parts = [
		_("{0} new from the Lead Manager").format(brought)
		if brought
		else _("Nothing new from the Lead Manager"),
	]
	if moved:
		parts.append(_("{0} moved on to match it").format(moved))
	if reported:
		parts.append(_("{0} marked Admitted there").format(reported))
	text = "; ".join(parts) + "."
	if skipped:
		text += " " + _("Couldn't bring in: {0}.").format("; ".join(skipped[:20]))
		if len(skipped) > 20:
			text += " " + _("and {0} more.").format(len(skipped) - 20)
	return text


def when(stamp) -> str:
	moment = frappe.utils.get_datetime(stamp)
	minutes = int((now_datetime() - moment).total_seconds() // 60)
	if minutes < 1:
		return _("just now")
	if minutes < 60:
		return _("{0} min ago").format(minutes)
	if moment.date() == getdate(today()):
		return _("today at {0}").format(moment.strftime("%H:%M"))
	return formatdate(moment.date(), "d MMM") + " " + moment.strftime("%H:%M")
