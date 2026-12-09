# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Messages to parents sent from the school's own WhatsApp numbers, through Meta's WhatsApp Business API.

Turned on in WhatsApp Settings (Desk), with the school's numbers and Meta's access token. Until
then, every message button opens WhatsApp with the message typed out, as before.

How a message goes out:

1. `queue()` writes it into the Parent Message log as "Queued", with the approved template's name
   and the values that fill it in. Meta lets a business start a chat only with a template it has
   approved; TEMPLATES holds the wording to submit for each kind of message.
2. A background job (`send_queued`, also run every minute) posts it to Meta from the right school
   number: a Montessori branch's own number, else a number for that school, else the first one.
3. Meta answers with a message ID: "Sent". Its webhook later reports "Delivered", "Read" or
   "Failed" (`webhook`). Busy or down: tried again after 2, 10 and 30 minutes, then "Failed".

Parents' replies come in through the same webhook and show on /whatsapp, where the office can
answer in writing within 24 hours of the parent's last message (Meta's rule for free text).

Automatic messages (absences, birthdays, receipts, notices, monthly fee reminders) are in
greendot.whatsapp_auto.
"""

import hashlib
import hmac
import json
import re
import secrets
from datetime import datetime, time, timedelta

import frappe
import requests
from frappe import _
from frappe.utils import add_days, cint, cstr, get_datetime, get_fullname, getdate, now_datetime, today

SETTINGS = "WhatsApp Settings"
MESSAGE = "Parent Message"
GRAPH = "https://graph.facebook.com"
DEFAULT_VERSION = "v26.0"

INTERNATIONAL, MONTESSORI = "International", "Montessori"
SCHOOL_NAMES = {INTERNATIONAL: "Green Dot International School", MONTESSORI: "Green Dot Montessori"}

ABSENCE, FEE_REMINDER, BIRTHDAY, RECEIPT, NOTICE = (
	"Absence",
	"Fee reminder",
	"Birthday",
	"Fee receipt",
	"Notice",
)
WROTE, REPLY, TEST = "Parent wrote", "Office reply", "Test"
HEALTH = "Health alert"  # to the people in Health Check Settings (greendot.health)

OPENED, QUEUED, SENT, DELIVERED, READ, FAILED, RECEIVED = (
	"Opened in WhatsApp",
	"Queued",
	"Sent",
	"Delivered",
	"Read",
	"Failed",
	"Received",
)
PROGRESS = {QUEUED: 0, SENT: 1, DELIVERED: 2, READ: 3}

# The wording to submit in WhatsApp Manager for each message, {{1}}, {{2}}… filled in, in order.
# Meta doesn't allow a template to start or end with a value, so each opens and closes with words.
TEMPLATES = {
	ABSENCE: {
		"name": "gd_absence",
		"category": "Utility",
		"body": "Dear Parent, this is {{1}}. {{2}} of {{3}} is marked absent today, {{4}}. "
		"If you weren't expecting this, please let the school know. Thank you.",
		"sample": ["Green Dot International School", "Asha Rao", "Grade 5-A", "Wednesday 9 December"],
	},
	FEE_REMINDER: {
		"name": "gd_fee_reminder",
		"category": "Utility",
		"body": "Dear Parent, a gentle reminder from {{1}}: fees of {{2}} for {{3}} are pending. "
		"Due date: {{4}}. Please pay at the school office at the earliest. If you have already paid, "
		"please ignore this message. Thank you.",
		"sample": ["Green Dot International School", "₹25,000", "Asha Rao (Grade 5-A)", "1 October 2026"],
	},
	RECEIPT: {
		"name": "gd_fee_receipt",
		"category": "Utility",
		"body": "Dear Parent, {{1}} has received {{2}} in fees for {{3}} on {{4}}. "
		"Your receipt number is {{5}}. Thank you.",
		"sample": [
			"Green Dot International School",
			"₹25,000",
			"Asha Rao",
			"9 December 2026",
			"ACC-PAY-2026-00123",
		],
	},
	NOTICE: {
		"name": "gd_notice",
		"category": "Utility",
		"body": 'Dear Parent, {{1}} has a new notice for you: "{{2}}". '
		"Please {{3}} it on your Green Dot page: {{4}} Thank you.",
		"sample": [
			"Green Dot International School",
			"Annual Day on 20 December",
			"read",
			"https://erp.example.com/parent",
		],
	},
	BIRTHDAY: {
		"name": "gd_birthday",
		"category": "Marketing (Meta treats greetings as marketing, which costs more)",
		"body": "Happy birthday, {{1}}! 🎂 Everyone at {{2}} wishes you a wonderful year ahead, "
		"full of learning and fun.",
		"sample": ["Asha", "Green Dot International School"],
	},
}
TEMPLATES[HEALTH] = {
	"name": "gd_health_alert",
	"category": "Utility",
	"body": "Green Dot ERP check: {{1}}. Please open {{2}} for the details. Thank you.",
	"sample": ["1 problem: Scheduled jobs", "https://erp.example.com/health"],
}
TEST_TEMPLATE = ("hello_world", "en_US")  # Meta's sample template, in every new WhatsApp account

SEND_FROM, SEND_UNTIL = time(8, 0), time(20, 0)  # messages nobody tapped wait for 8 am to 8 pm
REPLY_WINDOW = timedelta(hours=24)
RETRY_MINUTES = (2, 10, 30)  # after the 1st, 2nd and 3rd failed try; then it is "Failed"
BATCH = 50
RUN_FOR = timedelta(minutes=8)  # one job's share; the next run carries on

# Meta's error codes worth trying again: throttling, temporary faults, Meta's own problems.
TRANSIENT = {1, 2, 4, 17, 341, 80007, 130429, 131000, 131016, 131048, 131056, 133004}
FRIENDLY = {
	10: "The access token is missing a permission (whatsapp_business_messaging).",
	190: "Meta refused the access token: it has expired or is wrong. Put a new one in WhatsApp Settings.",
	200: "The access token is missing a permission (whatsapp_business_messaging).",
	368: "Meta has blocked the WhatsApp account for now, for a policy reason. Check WhatsApp Manager.",
	131026: "This number can't get WhatsApp messages: it isn't on WhatsApp, or hasn't accepted WhatsApp's latest terms.",
	131030: "This number isn't on the account's test list. Until the WhatsApp account is live, Meta only sends to numbers added there.",
	131031: "The WhatsApp account is locked or restricted. Check WhatsApp Manager.",
	131042: "There is a payment problem on the WhatsApp account. Add a payment method in Meta Business settings.",
	131047: "More than 24 hours have passed since the parent last wrote, so only a template message can go now.",
	131049: "Meta held this message back so the parent doesn't get too many business messages. Try again in a day or two.",
	131050: "The parent has stopped business messages from this number.",
	132000: "The template's number of values doesn't match the wording approved in WhatsApp Manager.",
	132001: "That template doesn't exist in this language, or isn't approved yet. Check WhatsApp Manager.",
	132005: "The message is too long once the values are filled in.",
	132007: "Meta's content rules blocked the filled-in template.",
	132012: "A value isn't in the form the template expects.",
	132015: "Meta has paused the template for poor quality. Check WhatsApp Manager.",
	132016: "Meta has disabled the template. Check WhatsApp Manager.",
	133010: "The school number isn't registered on the WhatsApp Business API yet.",
}


# --- settings ---------------------------------------------------------------------------------


def settings():
	return frappe.get_cached_doc(SETTINGS)


def access_token(s=None) -> str | None:
	s = s or settings()
	return s.get_password("access_token", raise_exception=False) if s.access_token else None


def template_for(kind, s=None) -> tuple[str, str] | None:
	"""(template name, language) set for this kind of message, or None."""
	if kind == TEST:
		return TEST_TEMPLATE
	for row in (s or settings()).templates:
		if row.kind == kind and row.template_name:
			return row.template_name.strip(), (row.language or "en").strip()
	return None


def is_on(kind=None, s=None) -> bool:
	"""Sending through the API is turned on and set up (for this kind of message, if given)."""
	s = s or settings()
	if not (cint(s.enabled) and s.access_token and s.numbers):
		return False
	return kind is None or bool(template_for(kind, s))


def flags() -> dict:
	"""For the pages: which buttons send through the API instead of opening WhatsApp."""
	s = settings()
	return {k: is_on(k, s) for k in (ABSENCE, FEE_REMINDER, BIRTHDAY, NOTICE)}


def sender(school, branch=None, s=None):
	"""The school number a message goes from: the branch's own, else its school's, else the first."""
	rows = [r for r in (s or settings()).numbers if r.phone_number_id]
	return (
		next((r for r in rows if branch and r.branch == branch), None)
		or next((r for r in rows if not r.branch and r.school in (school, "Both")), None)
		or next((r for r in rows if r.school in (school, "Both")), None)
		or (rows[0] if rows else None)
	)


def school_of(student) -> tuple[str, str | None]:
	"""(school, branch) of a child: a Montessori child has a branch."""
	branch = frappe.db.get_value("Student", student, "gd_branch") if student else None
	return (MONTESSORI, branch) if branch else (INTERNATIONAL, None)


def school_name(school, branch=None) -> str:
	"""'Green Dot International School', or 'Green Dot Montessori, AECS'."""
	name = SCHOOL_NAMES.get(school, SCHOOL_NAMES[INTERNATIONAL])
	return f"{name}, {branch}" if school == MONTESSORI and branch else name


def on_settings_save(doc, method=None):
	"""WhatsApp Settings validate hook: a verify token for Meta's webhook, and tidy numbers."""
	if not doc.verify_token:
		doc.verify_token = secrets.token_urlsafe(24)
	if doc.api_version and not re.fullmatch(r"v\d+\.\d+", doc.api_version.strip()):
		frappe.throw(_("The Graph API version looks like v26.0."))
	day = cint(doc.reminder_day)
	if day and not 1 <= day <= 28:
		frappe.throw(_("Fee reminders: choose a day from 1 to 28, or 0 for off."))
	for row in doc.numbers:
		row.phone_number_id = re.sub(r"\D", "", row.phone_number_id or "")
		if not row.phone_number_id:
			frappe.throw(
				_("Row {0}: the phone number ID is the long number from WhatsApp Manager.").format(row.idx)
			)
	for row in doc.templates:
		row.template_name = (row.template_name or "").strip()
		if not re.fullmatch(r"[a-z0-9_]+", row.template_name):
			frappe.throw(
				_("Template {0}: names in WhatsApp Manager use small letters, numbers and _ only.").format(
					row.template_name
				)
			)


# --- queueing -----------------------------------------------------------------------------------


def render(kind, params) -> str:
	body = TEMPLATES[kind]["body"] if kind in TEMPLATES else ""
	for i, value in enumerate(params, 1):
		body = body.replace("{{%d}}" % i, value)
	return body


def clean(value) -> str:
	"""Meta refuses template values with new lines, tabs or more than four spaces in a row."""
	return re.sub(r"\s+", " ", cstr(value)).strip()[:900] or "-"


def next_window(now=None) -> datetime:
	"""Now, if it's between 8 am and 8 pm; else 8 am on the next morning."""
	now = now or now_datetime()
	if SEND_FROM <= now.time() < SEND_UNTIL:
		return now
	day = now.date() if now.time() < SEND_FROM else getdate(add_days(now.date(), 1))
	return datetime.combine(day, SEND_FROM)


def queue(
	kind,
	mobile,
	params,
	*,
	student=None,
	day=None,
	school=None,
	branch=None,
	amount=None,
	reference=None,
	daytime_only=False,
	text=None,
	phone_number_id=None,
	start=True,
	automatic=False,
) -> str:
	"""Log a message as Queued and start sending. Returns the Parent Message's name."""
	if school is None:
		school, branch = school_of(student)
	template = None if kind == REPLY else template_for(kind)
	if kind != REPLY and not template:
		frappe.throw(_("No approved template is set for {0} messages in WhatsApp Settings.").format(kind))
	params = [clean(p) for p in params]
	doc = frappe.get_doc(
		{
			"doctype": MESSAGE,
			"kind": kind,
			"student": student,
			"day": day or today(),
			"mobile": mobile,
			"amount": amount,
			"status": QUEUED,
			"text": text if kind == REPLY else render(kind, params) or None,
			"template": template and template[0],
			"params": json.dumps({"values": params, "language": template[1]}) if template else None,
			"school": school,
			"branch": branch,
			"phone_number_id": phone_number_id,
			"reference_doctype": reference and reference[0],
			"reference_name": reference and reference[1],
			"next_try": next_window() if daytime_only else now_datetime(),
			"attempts": 0,
			"automatic": 1 if automatic else 0,
		}
	).insert(ignore_permissions=True)
	if start:
		kick()
	return doc.name


def note_twin(kind, student, day, mobile, school=INTERNATIONAL):
	"""Twins share one message; the log notes it against the second child too."""
	frappe.get_doc(
		{
			"doctype": MESSAGE,
			"kind": kind,
			"student": student,
			"day": day,
			"mobile": mobile,
			"status": SENT,
			"text": "Sent with their twin's message.",
			"school": school,
		}
	).insert(ignore_permissions=True)


def kick():
	"""Start the sending job once this request's changes are saved (one job at a time)."""
	frappe.enqueue(
		"greendot.whatsapp.send_queued",
		queue="short",
		job_id="greendot-whatsapp-send",
		deduplicate=True,
		enqueue_after_commit=True,
	)


def sent_by(user=None) -> dict:
	"""The same shape the "opened in WhatsApp" log returns, for the pages' "✓ Sent by" marks."""
	from greendot.parent_messages import sender_name, sent_label

	return {"sent_by": sender_name(user or frappe.session.user), "sent_at": sent_label(now_datetime())}


# --- sending ----------------------------------------------------------------------------------


def send_queued():
	"""Send every queued message that is due, oldest first. Run by the queue and every minute."""
	s = settings()
	if not is_on(s=s):
		return
	token = access_token(s)
	stop_at = now_datetime() + RUN_FOR
	while now_datetime() < stop_at:
		names = frappe.get_all(
			MESSAGE,
			filters={"status": QUEUED, "next_try": ["<=", now_datetime()]},
			pluck="name",
			order_by="next_try asc, creation asc",
			limit=BATCH,
		)
		if not names:
			break
		for name in names:
			deliver(name, s, token)
			frappe.db.commit()


def deliver(name, s=None, token=None):
	"""Post one queued message to Meta and record what happened."""
	s = s or settings()
	token = token or access_token(s)
	m = frappe.db.get_value(MESSAGE, name, "*", as_dict=True)
	if not m or m.status != QUEUED:
		return
	number_id = m.phone_number_id
	if not number_id:
		number = sender(m.school or INTERNATIONAL, m.branch, s)
		number_id = number and number.phone_number_id
	if not number_id:
		return fail(name, m, None, "No school number is set in WhatsApp Settings.")
	try:
		payload = build_payload(m)
	except ValueError as e:
		return fail(name, m, None, str(e))

	attempts = cint(m.attempts) + 1
	try:
		response = requests.post(
			f"{graph_base()}/{(s.api_version or DEFAULT_VERSION).strip()}/{number_id}/messages",
			json=payload,
			headers={"Authorization": f"Bearer {token}"},
			timeout=20,
		)
		body = response.json() if response.content else {}
	except (requests.RequestException, ValueError) as e:
		return retry_or_fail(name, m, attempts, number_id, None, f"Couldn't reach Meta: {type(e).__name__}")

	if response.ok and body.get("messages"):
		now = now_datetime()
		frappe.db.set_value(
			MESSAGE,
			name,
			{
				"status": SENT,
				"wa_id": body["messages"][0].get("id"),
				"phone_number_id": number_id,
				"attempts": attempts,
				"sent_at": now,
				"status_at": now,
				"error": None,
			},
			update_modified=False,
		)
		if s.last_error:  # sending works again: the old account-wide problem is over
			frappe.db.set_single_value(SETTINGS, {"last_error": None, "last_error_at": None})
			s.last_error = None
		return
	error = body.get("error") or {}
	code = cint(error.get("code"))
	detail = (
		(error.get("error_data") or {}).get("details")
		or error.get("message")
		or f"HTTP {response.status_code}"
	)
	if response.status_code >= 500 or response.status_code == 429 or code in TRANSIENT:
		return retry_or_fail(name, m, attempts, number_id, code, detail)
	return fail(name, m, code, detail, attempts=attempts, number_id=number_id)


def build_payload(m) -> dict:
	to = "91" + m.mobile if re.fullmatch(r"[6-9]\d{9}", m.mobile or "") else re.sub(r"\D", "", m.mobile or "")
	if not to:
		raise ValueError("No mobile number.")
	payload = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to}
	if m.kind == REPLY:
		payload.update({"type": "text", "text": {"preview_url": False, "body": m.text or ""}})
		return payload
	stored = json.loads(m.params or "{}")
	if not m.template:
		raise ValueError("No template on this message.")
	template = {"name": m.template, "language": {"code": stored.get("language") or "en"}}
	values = stored.get("values") or []
	if values:
		template["components"] = [
			{"type": "body", "parameters": [{"type": "text", "text": v} for v in values]}
		]
	payload.update({"type": "template", "template": template})
	return payload


def graph_base() -> str:
	"""Meta's Graph API; a stand-in address can be set in site_config for testing."""
	return (frappe.conf.get("whatsapp_graph_url") or GRAPH).rstrip("/")


def retry_or_fail(name, m, attempts, number_id, code, detail):
	if attempts > len(RETRY_MINUTES):
		return fail(name, m, code, detail, attempts=attempts, number_id=number_id)
	frappe.db.set_value(
		MESSAGE,
		name,
		{
			"attempts": attempts,
			"next_try": now_datetime() + timedelta(minutes=RETRY_MINUTES[attempts - 1]),
			"error": f"Trying again: {explain(code, detail)}",
		},
		update_modified=False,
	)


def fail(name, m, code, detail, attempts=None, number_id=None):
	reason = explain(code, detail)
	frappe.db.set_value(
		MESSAGE,
		name,
		{
			"status": FAILED,
			"error": reason,
			"attempts": attempts if attempts is not None else cint(m.attempts),
			"phone_number_id": number_id or m.phone_number_id,
			"status_at": now_datetime(),
		},
		update_modified=False,
	)
	if code in (10, 190, 200, 368, 131031, 131042, 133010) or code is None:
		note_problem(reason)


def explain(code, detail) -> str:
	if code in FRIENDLY:
		return FRIENDLY[code]
	detail = cstr(detail)[:300]
	return f"Meta said: {detail} (code {code})" if code else detail


def note_problem(reason):
	"""Show the latest account-wide problem on /whatsapp and in WhatsApp Settings."""
	frappe.db.set_single_value(SETTINGS, {"last_error": reason, "last_error_at": now_datetime()})


# --- Meta's webhook: delivery reports and parents' replies -----------------------------------------


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def webhook():
	"""Meta calls this. GET: the one-time check when the webhook is set up. POST: events."""
	from werkzeug.wrappers import Response

	s = settings()
	request = frappe.request
	if request.method == "GET":
		args = request.args
		if (
			args.get("hub.mode") == "subscribe"
			and s.verify_token
			and hmac.compare_digest(cstr(args.get("hub.verify_token")), s.verify_token)
		):
			return Response(cstr(args.get("hub.challenge")), mimetype="text/plain")
		return Response("Forbidden", status=403, mimetype="text/plain")

	raw = request.get_data() or b""
	secret = s.get_password("app_secret", raise_exception=False) if s.app_secret else None
	signature = cstr(request.headers.get("X-Hub-Signature-256"))
	expected = "sha256=" + hmac.new(cstr(secret).encode(), raw, hashlib.sha256).hexdigest() if secret else ""
	if not secret or not hmac.compare_digest(signature, expected):
		return Response("Bad signature", status=403, mimetype="text/plain")

	try:
		data = json.loads(raw)
	except ValueError:
		return Response("Bad body", status=400, mimetype="text/plain")
	for entry in data.get("entry") or []:
		for change in entry.get("changes") or []:
			value = change.get("value") or {}
			for st in value.get("statuses") or []:
				record_status(st)
			if value.get("messages"):
				record_replies(value)
	frappe.db.commit()
	return Response("ok", mimetype="text/plain")


def record_status(st):
	"""Meta's delivery report for one message: sent, delivered, read or failed."""
	name = frappe.db.get_value(MESSAGE, {"wa_id": st.get("id")}, "name") if st.get("id") else None
	if not name:
		return
	current = frappe.db.get_value(MESSAGE, name, "status")
	new = {"sent": SENT, "delivered": DELIVERED, "read": READ, "failed": FAILED}.get(st.get("status"))
	if not new:
		return
	when = from_timestamp(st.get("timestamp"))
	if new == FAILED:
		if current in (DELIVERED, READ):
			return
		err = (st.get("errors") or [{}])[0]
		detail = (err.get("error_data") or {}).get("details") or err.get("message") or err.get("title")
		frappe.db.set_value(
			MESSAGE,
			name,
			{"status": FAILED, "error": explain(cint(err.get("code")), detail), "status_at": when},
			update_modified=False,
		)
	elif PROGRESS.get(new, 0) > PROGRESS.get(current, -1):
		frappe.db.set_value(MESSAGE, name, {"status": new, "status_at": when}, update_modified=False)


def record_replies(value):
	"""Parents' messages to a school number, logged for the office to see on /whatsapp."""
	from greendot.logins import guardians_with_mobile, parse_mobile

	number_id = (value.get("metadata") or {}).get("phone_number_id")
	number = next((r for r in settings().numbers if r.phone_number_id == number_id), None)
	for msg in value.get("messages") or []:
		if not msg.get("id") or frappe.db.exists(MESSAGE, {"wa_id": msg["id"]}):
			continue
		mobile = parse_mobile(msg.get("from")) or cstr(msg.get("from"))[:20]
		student = first_child(guardians_with_mobile(mobile)) if parse_mobile(mobile) else None
		school, branch = school_of(student) if student else ((number.school if number else None), None)
		if school not in (INTERNATIONAL, MONTESSORI):
			school = None
		frappe.get_doc(
			{
				"doctype": MESSAGE,
				"kind": WROTE,
				"student": student,
				"day": today(),
				"mobile": mobile,
				"status": RECEIVED,
				"text": message_text(msg),
				"school": school,
				"branch": branch or (number.branch if number else None),
				"phone_number_id": number_id,
				"wa_id": msg["id"],
				"sent_at": from_timestamp(msg.get("timestamp")),
				"status_at": now_datetime(),
			}
		).insert(ignore_permissions=True)


def first_child(guardians) -> str | None:
	if not guardians:
		return None
	rows = frappe.get_all(
		"Student Guardian",
		filters={"parenttype": "Student", "guardian": ["in", guardians]},
		fields=["parent"],
		order_by="creation asc",
	)
	enabled = set(
		frappe.get_all(
			"Student", filters={"name": ["in", [r.parent for r in rows] or [""]], "enabled": 1}, pluck="name"
		)
	)
	return next((r.parent for r in rows if r.parent in enabled), rows[0].parent if rows else None)


def message_text(msg) -> str:
	kind = msg.get("type")
	if kind == "text":
		return cstr((msg.get("text") or {}).get("body"))[:4000]
	if kind == "button":
		return cstr((msg.get("button") or {}).get("text"))
	if kind == "interactive":
		i = msg.get("interactive") or {}
		return cstr((i.get("button_reply") or i.get("list_reply") or {}).get("title"))
	if kind == "reaction":
		return f"Reacted {cstr((msg.get('reaction') or {}).get('emoji'))}"
	caption = cstr((msg.get(kind) or {}).get("caption")) if isinstance(msg.get(kind), dict) else ""
	label = {
		"image": "A photo",
		"document": "A document",
		"audio": "A voice message",
		"video": "A video",
		"sticker": "A sticker",
		"location": "A location",
		"contacts": "A contact",
	}.get(kind, "A message")
	return f"[{label}, open WhatsApp on the school phone to see it]" + (f" {caption}" if caption else "")


def from_timestamp(value):
	try:
		return datetime.fromtimestamp(int(value)).replace(microsecond=0) if value else now_datetime()
	except TypeError, ValueError, OSError:
		return now_datetime()


# --- the /whatsapp page ----------------------------------------------------------------------------

PAGE_ROLES = {
	"System Manager",
	"Academics User",
	"Education Manager",
	"Accounts Manager",
	"Accounts User",
	"Montessori Director",
	"Montessori Central Admin",
	"Montessori Accountant",
}
CHANGE_ROLES = {"System Manager"}


def can_open(user=None) -> bool:
	return bool(PAGE_ROLES & set(frappe.get_roles(user)))


def check_open():
	if not can_open():
		frappe.throw(_("Only the office can see the school's WhatsApp messages."), frappe.PermissionError)


@frappe.whitelist(methods=["GET"])
def get_page(day: str | None = None):
	from frappe.utils import get_url

	check_open()
	s = settings()
	manager = bool(CHANGE_ROLES & set(frappe.get_roles()))
	day = getdate(day) if day else getdate(today())
	templates = []
	for kind, t in TEMPLATES.items():
		set_as = template_for(kind, s)
		templates.append(
			{
				"kind": kind,
				"suggested": t["name"],
				"category": t["category"],
				"body": t["body"],
				"sample": t["sample"],
				"set": f"{set_as[0]} ({set_as[1]})" if set_as else None,
			}
		)
	return {
		"on": is_on(s=s),
		"enabled": bool(cint(s.enabled)),
		"has_token": bool(s.access_token),
		"has_secret": bool(s.app_secret),
		"manager": manager,
		"numbers": [
			{
				"label": r.label,
				"number": r.display_number,
				"school": r.school,
				"branch": r.branch,
				"id": r.phone_number_id,
			}
			for r in s.numbers
		],
		"templates": templates,
		"automatic": automatic_summary(s),
		"webhook": get_url("/api/method/greendot.whatsapp.webhook") if manager else None,
		"verify_token": s.verify_token if manager else None,
		"problem": {"text": s.last_error, "at": str(s.last_error_at)} if s.last_error else None,
		"day": str(day),
		"messages": day_messages(day),
		"conversations": conversations(),
	}


def automatic_summary(s) -> list[dict]:
	def at(value):
		t = get_datetime(f"2000-01-01 {value}") if value else None
		return t.strftime("%-I:%M %p").lower() if t else ""

	day = cint(s.reminder_day)
	return [
		{
			"label": "Absence messages",
			"on": bool(cint(s.auto_absence)),
			"when": f"each school day at {at(s.absence_time)}",
		},
		{
			"label": "Birthday wishes",
			"on": bool(cint(s.auto_birthday)),
			"when": f"each school day at {at(s.birthday_time)}",
		},
		{
			"label": "Fee receipts",
			"on": bool(cint(s.auto_receipt)),
			"when": "when fees are paid at the counter",
		},
		{
			"label": "New notices and circulars",
			"on": bool(cint(s.auto_notice)),
			"when": "when one is posted for parents",
		},
		{
			"label": "Fee reminders",
			"on": bool(day),
			"when": f"on day {day} of each month at {at(s.reminder_time)}" if day else "off",
		},
	]


def day_messages(day) -> list[dict]:
	from greendot.parent_messages import sender_name

	rows = frappe.get_all(
		MESSAGE,
		filters={
			"creation": ["between", [f"{day} 00:00:00", f"{day} 23:59:59"]],
			"kind": ["not in", [WROTE]],
		},
		fields=[
			"name",
			"kind",
			"student",
			"student_name",
			"mobile",
			"status",
			"error",
			"owner",
			"creation",
			"text",
			"school",
			"branch",
			"automatic",
		],
		order_by="creation desc",
		limit=2000,
	)
	names = {}
	out = []
	for r in rows:
		if r.owner not in names:
			names[r.owner] = sender_name(r.owner)
		out.append(
			{
				"name": r.name,
				"kind": r.kind,
				"child": r.student_name or "",
				"mobile": r.mobile,
				"status": r.status or OPENED,
				"error": r.error,
				"by": "Automatic" if r.automatic else names[r.owner],
				"at": r.creation.strftime("%-I:%M %p").lower(),
				"text": r.text,
				"school": school_name(r.school, r.branch) if r.school else "",
			}
		)
	return out


def conversations() -> list[dict]:
	"""Parents who wrote in the last week, newest first, with the office's answers."""
	from greendot.parent_messages import sender_name

	since = add_days(now_datetime(), -7)
	wrote = frappe.get_all(
		MESSAGE,
		filters={"kind": WROTE, "creation": [">=", since]},
		fields=["mobile", "phone_number_id"],
		order_by="creation desc",
	)
	threads = list(dict.fromkeys((r.mobile, r.phone_number_id) for r in wrote))[:100]
	if not threads:
		return []
	mobiles = list({m for m, _ in threads})
	rows = frappe.get_all(
		MESSAGE,
		filters={"kind": ["in", [WROTE, REPLY]], "mobile": ["in", mobiles], "creation": [">=", since]},
		fields=[
			"name",
			"kind",
			"mobile",
			"phone_number_id",
			"text",
			"status",
			"error",
			"owner",
			"creation",
			"sent_at",
			"student",
			"student_name",
		],
		order_by="creation asc",
	)
	numbers = {r.phone_number_id: r.label for r in settings().numbers}
	out = []
	for mobile, number_id in threads:
		msgs = [r for r in rows if r.mobile == mobile and r.phone_number_id == number_id]
		last_in = max((r.sent_at or r.creation for r in msgs if r.kind == WROTE), default=None)
		child = next((r.student_name for r in reversed(msgs) if r.student_name), None)
		out.append(
			{
				"key": msgs[-1].name if msgs else mobile,
				"mobile": mobile,
				"child": child,
				"to": numbers.get(number_id) or "School number",
				"can_reply": bool(last_in and now_datetime() - get_datetime(last_in) < REPLY_WINDOW),
				"messages": [
					{
						"in": r.kind == WROTE,
						"text": r.text,
						"at": (r.sent_at or r.creation).strftime("%-d %b, %-I:%M %p").lower(),
						"status": r.status,
						"error": r.error,
						"by": None if r.kind == WROTE else sender_name(r.owner),
					}
					for r in msgs
				],
			}
		)
	return out


@frappe.whitelist(methods=["POST"])
def reply(key: str, text: str):
	"""The office's written answer to a parent who wrote in the last 24 hours."""
	check_open()
	text = cstr(text).strip()
	if not text:
		frappe.throw(_("Write the reply."))
	if len(text) > 2000:
		frappe.throw(_("Please keep the reply under 2,000 characters."))
	if not is_on():
		frappe.throw(_("WhatsApp sending is off."))
	last = frappe.db.get_value(
		MESSAGE, key, ["mobile", "phone_number_id", "student", "school", "branch"], as_dict=True
	)
	if not last:
		frappe.throw(_("That conversation wasn't found. Reload the page."))
	last_in = frappe.db.sql(
		f"""select max(ifnull(sent_at, creation)) from `tab{MESSAGE}`
		where kind = %s and mobile = %s and ifnull(phone_number_id, '') = %s""",
		(WROTE, last.mobile, last.phone_number_id or ""),
	)[0][0]
	if not last_in or now_datetime() - get_datetime(last_in) >= REPLY_WINDOW:
		frappe.throw(_("More than 24 hours have passed since the parent wrote. Please call them instead."))
	queue(
		REPLY,
		last.mobile,
		[],
		student=last.student,
		school=last.school,
		branch=last.branch,
		text=text,
		phone_number_id=last.phone_number_id,
	)
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def retry(names):
	"""Send failed messages again."""
	check_open()
	names = json.loads(names) if isinstance(names, str) else names or []
	failed = frappe.get_all(MESSAGE, filters={"name": ["in", names or [""]], "status": FAILED}, pluck="name")
	for name in failed:
		frappe.db.set_value(
			MESSAGE,
			name,
			{"status": QUEUED, "attempts": 0, "next_try": now_datetime(), "error": None},
			update_modified=False,
		)
	if failed:
		kick()
	return {"queued": len(failed)}


@frappe.whitelist(methods=["POST"])
def send_test(mobile: str, number: str | None = None):
	"""Meta's hello_world template to one number, to check the setup."""
	from greendot.logins import normalise_mobile

	if not CHANGE_ROLES & set(frappe.get_roles()):
		frappe.throw(_("Only a System Manager can send a test."), frappe.PermissionError)
	s = settings()
	if not is_on(s=s):
		frappe.throw(
			_("Turn WhatsApp sending on, with the access token and a number, in WhatsApp Settings first.")
		)
	row = next((r for r in s.numbers if r.phone_number_id == number), None) or s.numbers[0]
	name = queue(
		TEST, normalise_mobile(mobile), [], school=INTERNATIONAL, phone_number_id=row.phone_number_id
	)
	return {"name": name}
