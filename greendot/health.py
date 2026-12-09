# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Health checks: is the ERP doing its work, and is anything going wrong quietly?

Every hour (`run_checks`) the checks below run and are saved as a Health Check Run. A new problem
is sent straight away to the people in Health Check Settings (WhatsApp, if set up, and email);
once a day, at the set time, a summary goes out if anything still needs attention. The System
Manager sees the checks on /health, and a banner on /overview and /montessori when something is
wrong or the checks themselves have stopped.

A server whose scheduled jobs have stopped can't send its own alert, so `ping` is there for a free
outside monitor (UptimeRobot, Better Stack…): with the monitor key it answers "OK", or HTTP 503
with the problem, and it fails outright if the site is down.

Each check gives "ok", "warn" (needs attention), "bad" (a problem) or "skip" (doesn't apply).
"""

import json
import os
import re
import secrets
import shutil
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import (
	add_days,
	cint,
	cstr,
	format_datetime,
	formatdate,
	get_datetime,
	get_time,
	get_url,
	getdate,
	now_datetime,
	pretty_date,
	today,
)

SETTINGS = "Health Check Settings"
RUN = "Health Check Run"
OK, WARN, BAD, SKIP = "ok", "warn", "bad", "skip"
STATUS_LABEL = {OK: "OK", WARN: "Needs attention", BAD: "Problem"}
ROLES = {"System Manager"}

JOBS_LATE = timedelta(minutes=20)  # scheduled jobs run every few minutes; this long means stopped
CHECKS_LATE = timedelta(hours=3)  # the hourly checks haven't run for this long
BACKUP_LATE = timedelta(hours=26)
QUEUE_BACKLOG = 300
KEEP_RUNS_DAYS = 60


def check(key, label, status, detail, fix=None) -> dict:
	return {"key": key, "label": label, "status": status, "detail": detail, "fix": fix}


def on_laptop() -> bool:
	"""The dev copy on a laptop ("greendot.localhost"), where live-site checks don't apply."""
	return cstr(frappe.local.site).endswith(".localhost") or bool(
		frappe.conf.developer_mode and not on_cloud()
	)


def on_cloud() -> bool:
	try:
		from frappe.utils.frappecloud import on_frappecloud

		return bool(on_frappecloud())
	except Exception:
		return False


def ago(when) -> str:
	return pretty_date(when) if when else "never"


# --- the checks -------------------------------------------------------------------------------------


def check_scheduler():
	from frappe.utils.scheduler import is_scheduler_inactive

	label = "Scheduled jobs"
	if is_scheduler_inactive(verbose=False):
		why = (
			"the site is in maintenance mode"
			if frappe.conf.maintenance_mode
			else "they are paused in the site's settings"
			if frappe.conf.pause_scheduler
			else "they are switched off"
		)
		return check(
			"scheduler",
			label,
			BAD,
			f"Scheduled jobs aren't running: {why}. Automatic messages, lead syncing and these checks are stopped.",
			"In Desk, open System Settings and tick Enable Scheduler. On Frappe Cloud, the site's dashboard can turn it on.",
		)
	last = frappe.db.sql("select max(last_execution) from `tabScheduled Job Type` where stopped = 0")[0][0]
	if not last or now_datetime() - get_datetime(last) > JOBS_LATE:
		return check(
			"scheduler",
			label,
			BAD,
			f"Scheduled jobs last ran {ago(last)}. Automatic messages, lead syncing and these checks are stopped.",
			"On the laptop, the window running `bench start` must stay open. On Frappe Cloud, restart the bench "
			"from the dashboard, or ask Frappe support.",
		)
	return check("scheduler", label, OK, f"Last ran {ago(last)}.")


def check_workers():
	from frappe.utils.background_jobs import get_queue, get_queue_list, get_workers

	label = "Background workers"
	workers = get_workers()
	if not workers:
		return check(
			"workers",
			label,
			BAD,
			"No background worker is running, so imports, messages and scheduled jobs wait forever.",
			"On the laptop, the window running `bench start` must stay open. On Frappe Cloud, restart the bench.",
		)
	waiting = sum(get_queue(q).count for q in get_queue_list())
	if waiting > QUEUE_BACKLOG:
		return check(
			"workers",
			label,
			WARN,
			f"{waiting} jobs are waiting for {len(workers)} worker(s).",
			"Usually it catches up by itself. If it keeps growing, restart the bench.",
		)
	return check("workers", label, OK, f"{len(workers)} running, {waiting} jobs waiting.")


# The last line of a traceback for a refusal shown to a user, not a fault in the ERP.
USER_REFUSALS = re.compile(
	r"^frappe\.exceptions\.(PermissionError|ValidationError|DoesNotExistError|AuthenticationError|"
	r"MandatoryError|DuplicateEntryError|LinkValidationError|CSRFTokenError|PageDoesNotExistError)\b"
)


def check_errors():
	since = now_datetime() - timedelta(days=1)
	counts = {}
	for e in frappe.get_all(
		"Error Log",
		filters={"creation": [">=", since]},
		fields=["method", "error"],
		limit=1000,
		order_by="creation desc",
	):
		if USER_REFUSALS.search((e.error or "").strip().splitlines()[-1] if e.error else ""):
			continue  # someone was told "you can't open this" or "please fill this in": not a fault
		counts[e.method] = counts.get(e.method, 0) + 1
	rows = sorted(counts.items(), key=lambda r: -r[1])
	total = sum(counts.values())
	if not total:
		return check("errors", "Errors", OK, "No errors in the last day.")
	top = "; ".join(f"{cstr(m)[:80] or 'unnamed'} ({n})" for m, n in rows[:3])
	return check(
		"errors",
		"Errors",
		WARN,
		f"{total} error{'s' if total != 1 else ''} in the last day: {top}.",
		"Desk, Error Log has the details. Send them to whoever looks after the ERP.",
	)


def check_failed_jobs():
	since = now_datetime() - timedelta(days=1)
	rows = frappe.db.sql(
		"""select scheduled_job_type, count(*) from `tabScheduled Job Log`
		where status = 'Failed' and creation >= %s group by scheduled_job_type order by count(*) desc""",
		(since,),
	)
	if not rows:
		return check("failed_jobs", "Failed scheduled jobs", OK, "None failed in the last day.")
	top = "; ".join(f"{cstr(j).split('.')[-1]} ({n})" for j, n in rows[:3])
	return check(
		"failed_jobs",
		"Failed scheduled jobs",
		WARN,
		f"{sum(n for _j, n in rows)} failed in the last day: {top}.",
		"Desk, Scheduled Job Log (filter Failed) has the details.",
	)


def check_backups():
	label = "Backups"
	if on_laptop():
		return check("backups", label, SKIP, "Not checked on the laptop copy.")
	folder = frappe.get_site_path("private", "backups")
	files = [os.path.join(folder, f) for f in os.listdir(folder)] if os.path.isdir(folder) else []
	databases = [f for f in files if f.endswith("-database.sql.gz") or f.endswith("-database.sql")]
	if not databases:
		return check(
			"backups",
			label,
			WARN,
			"No database backup on this server.",
			"On Frappe Cloud, check the site's Backups tab. Elsewhere, set up daily backups (`bench backup`).",
		)
	from datetime import datetime

	newest = datetime.fromtimestamp(max(os.path.getmtime(f) for f in databases))
	if now_datetime() - newest > BACKUP_LATE:
		return check(
			"backups",
			label,
			WARN,
			f"The newest database backup is from {ago(newest)}.",
			"On Frappe Cloud, check the site's Backups tab and take one now.",
		)
	return check("backups", label, OK, f"Newest database backup: {ago(newest)}.")


def check_disk():
	usage = shutil.disk_usage(frappe.get_site_path())
	free_gb = usage.free / 1024**3
	free_pct = usage.free * 100 / usage.total if usage.total else 100
	detail = f"{free_gb:.1f} GB free ({free_pct:.0f}%)."
	if free_pct < 10 or free_gb < 2:
		return check(
			"disk",
			"Disk space",
			BAD,
			detail,
			"Delete old backups or move to a bigger plan before it fills up.",
		)
	if free_pct < 20:
		return check("disk", "Disk space", WARN, detail, "Keep an eye on it; old backups can be deleted.")
	return check("disk", "Disk space", OK, detail)


def check_whatsapp():
	from greendot import whatsapp as w

	label = "WhatsApp messages"
	s = w.settings()
	if not cint(s.enabled):
		return check("whatsapp", label, SKIP, "Sending from the school's numbers is off.")
	if s.last_error:
		return check(
			"whatsapp",
			label,
			BAD,
			f"Meta reported a problem with the account: {s.last_error}",
			"Open /whatsapp. Once it's fixed, failed messages can be tried again there.",
		)
	stuck = frappe.db.count(
		w.MESSAGE, {"status": w.QUEUED, "next_try": ["<", now_datetime() - timedelta(minutes=30)]}
	)
	if stuck:
		return check(
			"whatsapp",
			label,
			BAD,
			f"{stuck} message{'s' if stuck != 1 else ''} queued for over half an hour and not sent.",
			"Scheduled jobs or background workers have probably stopped (see above).",
		)
	failed = frappe.db.count(
		w.MESSAGE, {"status": w.FAILED, "modified": [">=", now_datetime() - timedelta(days=1)]}
	)
	if failed:
		return check(
			"whatsapp",
			label,
			WARN,
			f"{failed} message{'s' if failed != 1 else ''} failed in the last day.",
			"Open /whatsapp, Messages, Failed: each shows why. Wrong numbers need correcting on the child's record.",
		)
	return check("whatsapp", label, OK, "No failures in the last day.")


def check_leads():
	label = "Lead Manager"
	s = frappe.db.get_value(
		"Lead Manager Settings",
		"Lead Manager Settings",
		["enabled", "last_sync", "last_ok", "last_result"],
		as_dict=True,
	)
	if not s or not cint(s.enabled):
		return check("leads", label, SKIP, "Bringing in leads is off.")
	if not s.last_sync or now_datetime() - get_datetime(s.last_sync) > timedelta(hours=1):
		return check(
			"leads",
			label,
			WARN,
			f"Leads were last checked {ago(s.last_sync)}.",
			"Scheduled jobs have probably stopped (see above).",
		)
	if not cint(s.last_ok):
		return check(
			"leads",
			label,
			WARN,
			f"The last check didn't work: {cstr(s.last_result)[:200]}",
			"Desk, Lead Manager Settings: check the login and password.",
		)
	return check("leads", label, OK, f"Last checked {ago(s.last_sync)}.")


def last_school_day(company=None):
	"""The latest day before today that isn't a holiday or weekly off, within the last fortnight."""
	from greendot.attendance import holidays_between

	start = add_days(today(), -14)
	off = holidays_between(start, add_days(today(), -1), company)
	day = getdate(add_days(today(), -1))
	while day >= getdate(start):
		if day not in off:
			return day
		day = getdate(add_days(day, -1))
	return None


def unmarked_classes(day, montessori) -> tuple[int, list[str]]:
	"""(classes with children, labels of those with no attendance that day) in one school."""
	from greendot.attendance import academic_years_on, short_label

	year = academic_years_on(day)[0] if academic_years_on(day) else None
	if not year:
		return 0, []
	groups = frappe.get_all(
		"Student Group",
		filters={
			"group_based_on": "Batch",
			"academic_year": year,
			"disabled": 0,
			"gd_branch": ["is", "set"] if montessori else ["is", "not set"],
		},
		fields=["name", "gd_branch"],
	)
	names = [g.name for g in groups]
	with_children = set(
		frappe.get_all(
			"Student Group Student",
			filters={"parenttype": "Student Group", "parent": ["in", names or [""]], "active": 1},
			pluck="parent",
			distinct=True,
		)
	)
	marked = set(
		frappe.get_all(
			"Student Attendance",
			filters={"date": day, "docstatus": 1, "student_group": ["in", names or [""]]},
			pluck="student_group",
			distinct=True,
		)
	)
	missing = [
		(f"{g.gd_branch} " if montessori else "") + short_label(g.name)
		for g in groups
		if g.name in with_children and g.name not in marked
	]
	return len(with_children), missing


def attendance_in_use(montessori) -> bool:
	"""Attendance has been taken in the ERP in the past fortnight (before that, there's nothing to miss)."""
	condition = "!=" if montessori else "="
	return bool(
		frappe.db.sql(
			f"""select 1 from `tabStudent Attendance` sa join `tabStudent Group` sg on sg.name = sa.student_group
			where sa.docstatus = 1 and sa.date >= %s and ifnull(sg.gd_branch, '') {condition} '' limit 1""",
			(add_days(today(), -14),),
		)
	)


def check_attendance():
	from greendot.attendance import montessori_company

	label = "Attendance"
	notes, status = [], OK
	for montessori, name in ((False, "International School"), (True, "Montessori")):
		if not attendance_in_use(montessori):
			continue
		day = last_school_day(montessori_company() if montessori else None)
		if not day:
			continue
		total, missing = unmarked_classes(day, montessori)
		if missing:
			status = WARN
			shown = ", ".join(missing[:8]) + (f" and {len(missing) - 8} more" if len(missing) > 8 else "")
			notes.append(
				f"{name}: {len(missing)} of {total} classes weren't marked on {formatdate(day, 'EEE d MMM')} ({shown})."
			)
		else:
			notes.append(f"{name}: every class marked on {formatdate(day, 'EEE d MMM')}.")
	if not notes:
		return check("attendance", label, SKIP, "Attendance isn't being taken in the ERP yet.")
	return check(
		"attendance",
		label,
		status,
		" ".join(notes),
		"Class teachers can still mark it for the past 7 days; the office can mark any day."
		if status != OK
		else None,
	)


def check_drafts():
	count = frappe.db.count(
		"Payment Entry", {"docstatus": 0, "creation": ["<", add_days(now_datetime(), -1)]}
	)
	if not count:
		return check("drafts", "Unfinished payments", OK, "None.")
	return check(
		"drafts",
		"Unfinished payments",
		WARN,
		f"{count} payment{'s are' if count != 1 else ' is'} saved as a draft for over a day, so not counted as paid.",
		"Desk, Payment Entry, filter Draft: submit or delete each.",
	)


def check_security():
	label = "Live-site safety"
	if on_laptop():
		return check("security", label, SKIP, "Not checked on the laptop copy.")
	from frappe.utils.password import check_password

	issues = []
	try:
		check_password("Administrator", "admin", delete_tracker_cache=False)
		issues.append("the Administrator password is still the default")
	except frappe.AuthenticationError:
		pass
	finally:
		frappe.clear_messages()
	if frappe.conf.developer_mode:
		issues.append("developer mode is on")
	if not issues:
		return check("security", label, OK, "Administrator password changed; developer mode off.")
	return check(
		"security",
		label,
		BAD,
		"On the live site, " + " and ".join(issues) + ".",
		"Change the Administrator password in Desk (User, Administrator). Developer mode is turned off in the site's config.",
	)


def check_school_year():
	from greendot.attendance import academic_years_on, montessori_company

	label = "School year and holidays"
	years = academic_years_on(today())
	if not years or not years[0]:
		return check(
			"year",
			label,
			BAD,
			"No school year in Education covers today, so attendance, classes and fees can't find this year.",
			"Desk, Academic Year: add the new year (the year-end steps on /promotion do this).",
		)
	notes = []
	ahead = add_days(today(), 45)
	for company, name in ((None, "International School"), (montessori_company(), "Montessori")):
		if name == "Montessori" and not company:
			continue
		company = company or frappe.defaults.get_global_default("company")
		holiday_list = company and frappe.db.get_value("Company", company, "default_holiday_list")
		if not holiday_list:
			notes.append(f"{name} has no holiday list")
			continue
		to_date = frappe.db.get_value("Holiday List", holiday_list, "to_date")
		if to_date and getdate(to_date) < getdate(ahead):
			notes.append(f"{name}'s holiday list ends on {formatdate(to_date, 'd MMM yyyy')}")
	if notes:
		return check(
			"year",
			label,
			WARN,
			"; ".join(notes) + ".",
			"Send next year's school calendar so its holidays can be added.",
		)
	return check(
		"year", label, OK, f"School year {years[0]}; holiday lists run past {formatdate(ahead, 'd MMM')}."
	)


CHECKS = (
	check_scheduler,
	check_workers,
	check_errors,
	check_failed_jobs,
	check_backups,
	check_disk,
	check_whatsapp,
	check_leads,
	check_attendance,
	check_drafts,
	check_security,
	check_school_year,
)
QUICK = (check_scheduler, check_workers, check_disk)  # for the outside monitor


def run_all(checks=CHECKS) -> list[dict]:
	results = []
	for fn in checks:
		try:
			results.append(fn())
		except Exception as e:
			frappe.db.rollback()
			results.append(
				check(
					fn.__name__.removeprefix("check_"),
					fn.__name__.removeprefix("check_").replace("_", " ").capitalize(),
					WARN,
					f"This check couldn't run: {type(e).__name__}: {cstr(e)[:150]}",
				)
			)
	return results


def overall(results) -> str:
	statuses = {r["status"] for r in results}
	return BAD if BAD in statuses else WARN if WARN in statuses else OK


def summary(results) -> str:
	bad = [r["label"] for r in results if r["status"] == BAD]
	warn = [r["label"] for r in results if r["status"] == WARN]
	parts = []
	if bad:
		parts.append(f"{len(bad)} problem{'s' if len(bad) != 1 else ''} ({', '.join(bad)})")
	if warn:
		parts.append(f"{len(warn)} to look at ({', '.join(warn)})")
	return "; ".join(parts) or "all fine"


# --- the hourly run and alerts ------------------------------------------------------------------------


def settings():
	return frappe.get_single(SETTINGS)


def on_settings_save(doc, method=None):
	"""Health Check Settings validate hook: a key for the outside monitor, and tidy contacts."""
	from greendot.logins import parse_mobile

	if not doc.monitor_key:
		doc.monitor_key = secrets.token_urlsafe(18)
	bad = [m for m in lines(doc.alert_mobiles) if not parse_mobile(m)]
	if bad:
		frappe.throw(_("Not a 10-digit mobile number: {0}").format(", ".join(bad)))
	doc.alert_mobiles = "\n".join(parse_mobile(m) for m in lines(doc.alert_mobiles))
	bad = [e for e in lines(doc.alert_emails) if "@" not in e]
	if bad:
		frappe.throw(_("Not an email address: {0}").format(", ".join(bad)))


def lines(text) -> list[str]:
	return [x.strip() for x in cstr(text).replace(",", "\n").splitlines() if x.strip()]


def run_checks():
	"""Every hour: run the checks, save them, and send any alerts that are due."""
	results = run_all()
	status = overall(results)
	frappe.get_doc(
		{
			"doctype": RUN,
			"ran_at": now_datetime(),
			"status": STATUS_LABEL[status],
			"problems": sum(1 for r in results if r["status"] == BAD),
			"warnings": sum(1 for r in results if r["status"] == WARN),
			"summary": summary(results),
			"results": json.dumps(results),
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()
	try:
		send_alerts(results)
	except Exception:
		frappe.log_error(title="Health check alerts not sent")
	frappe.db.delete(RUN, {"ran_at": ["<", add_days(now_datetime(), -KEEP_RUNS_DAYS)]})
	frappe.db.commit()


def send_alerts(results, now=None):
	"""New problems at once (each once a day); a daily summary at the set time if anything needs attention."""
	s = settings()
	if not cint(s.alerts_on) or not (lines(s.alert_mobiles) or lines(s.alert_emails)):
		return
	now = now or now_datetime()
	day = str(now.date())
	alerted = json.loads(s.alerted or "{}")
	new = [r for r in results if r["status"] == BAD and alerted.get(r["key"]) != day]
	digest_due = (
		(not s.last_digest or getdate(s.last_digest) < now.date())
		and now.time() >= get_time(s.digest_time or "08:00:00")
		and overall(results) != OK
	)
	if new:
		alert(
			s,
			f"{len(new)} problem{'s' if len(new) != 1 else ''}: " + "; ".join(r["label"] for r in new),
			new,
		)
		for r in new:
			alerted[r["key"]] = day
	if digest_due:
		alert(s, summary(results), [r for r in results if r["status"] in (BAD, WARN)])
		frappe.db.set_single_value(SETTINGS, "last_digest", now.date())
	frappe.db.set_single_value(SETTINGS, "alerted", json.dumps(alerted))
	frappe.db.commit()


def alert(s, headline, items):
	"""WhatsApp (when its template is set up) and email to the people in Health Check Settings."""
	from greendot import whatsapp as w

	link = get_url("/health")
	if w.is_on(w.HEALTH):
		for mobile in lines(s.alert_mobiles):
			w.queue(w.HEALTH, mobile, [headline, link], school=w.INTERNATIONAL, automatic=True)
	emails = lines(s.alert_emails)
	if emails and frappe.db.exists("Email Account", {"enable_outgoing": 1}):
		body = "".join(
			f"<p><b>{frappe.utils.escape_html(r['label'])}</b>: {frappe.utils.escape_html(r['detail'])}"
			+ (f"<br><i>{frappe.utils.escape_html(r['fix'])}</i>" if r.get("fix") else "")
			+ "</p>"
			for r in items
		)
		frappe.sendmail(
			recipients=emails,
			subject=f"Green Dot ERP check: {headline}"[:140],
			message=f"{body}<p><a href='{link}'>Open the checks</a></p>",
			now=True,
		)


# --- pages ---------------------------------------------------------------------------------------------


def can_open(user=None) -> bool:
	return bool(ROLES & set(frappe.get_roles(user)))


def banner() -> dict | None:
	"""For the System Manager on /overview and /montessori: the latest run, if something's wrong."""
	if not can_open():
		return None
	last = frappe.db.get_value(RUN, {}, ["ran_at", "status", "summary"], order_by="ran_at desc", as_dict=True)
	if not last:  # the hourly checks have never run: say so if the scheduler is the reason
		sched = check_scheduler()
		return {"level": BAD, "text": f"ERP check: {sched['detail']}"} if sched["status"] == BAD else None
	if now_datetime() - get_datetime(last.ran_at) > CHECKS_LATE:
		return {
			"level": BAD,
			"text": f"The ERP's hourly checks last ran {ago(last.ran_at)}: scheduled jobs may have stopped.",
		}
	if last.status == STATUS_LABEL[OK]:
		return None
	return {"level": BAD if last.status == STATUS_LABEL[BAD] else WARN, "text": f"ERP check: {last.summary}."}


@frappe.whitelist(methods=["GET"])
def get_page():
	if not can_open():
		frappe.throw(_("Only the System Manager can see the ERP's checks."), frappe.PermissionError)
	results = run_all()
	s = settings()
	runs = frappe.get_all(
		RUN,
		filters={"ran_at": [">=", add_days(today(), -13)]},
		fields=["ran_at", "status", "summary"],
		order_by="ran_at asc",
	)
	days = {}
	rank = {STATUS_LABEL[OK]: 0, STATUS_LABEL[WARN]: 1, STATUS_LABEL[BAD]: 2}
	for r in runs:
		key = str(getdate(r.ran_at))
		d = days.setdefault(key, {"date": key, "runs": 0, "worst": STATUS_LABEL[OK], "summary": ""})
		d["runs"] += 1
		if rank.get(r.status, 0) >= rank.get(d["worst"], 0) and r.status != STATUS_LABEL[OK]:
			d["worst"], d["summary"] = r.status, r.summary
	history = []
	for i in range(13, -1, -1):
		day = str(getdate(add_days(today(), -i)))
		history.append(days.get(day) or {"date": day, "runs": 0, "worst": None, "summary": ""})
	last = runs[-1] if runs else None
	from greendot import whatsapp as w

	return {
		"checked_at": format_datetime(now_datetime(), "d MMM, h:mm a"),
		"overall": overall(results),
		"summary": summary(results),
		"results": results,
		"history": [
			{**d, "label": formatdate(d["date"], "EEE d MMM"), "short": formatdate(d["date"], "d")}
			for d in history
		],
		"last_run": ago(last.ran_at) if last else None,
		"alerts": {
			"on": bool(cint(s.alerts_on)),
			"mobiles": lines(s.alert_mobiles),
			"emails": lines(s.alert_emails),
			"digest_time": get_time(s.digest_time or "08:00:00").strftime("%-I:%M %p").lower(),
			"whatsapp": w.is_on(w.HEALTH),
			"email": bool(frappe.db.exists("Email Account", {"enable_outgoing": 1})),
		},
		"monitor_url": get_url(f"/api/method/greendot.health.ping?key={s.monitor_key}")
		if s.monitor_key
		else None,
	}


@frappe.whitelist(methods=["POST"])
def send_test_alert():
	if not can_open():
		frappe.throw(_("Only the System Manager can do this."), frappe.PermissionError)
	s = settings()
	if not (lines(s.alert_mobiles) or lines(s.alert_emails)):
		frappe.throw(_("Add a mobile or an email in Health Check Settings first."))
	alert(
		s, "test alert, nothing is wrong", [check("test", "Test", OK, "This is a test of the ERP's alerts.")]
	)
	return {"ok": True}


@frappe.whitelist(allow_guest=True, methods=["GET"])
def ping(key: str | None = None):
	"""For an outside uptime monitor. Without the key: "ok" if the site answers. With it: the quick checks."""
	from werkzeug.wrappers import Response

	stored = frappe.db.get_single_value(SETTINGS, "monitor_key")
	if not key or not stored or not secrets.compare_digest(cstr(key), stored):
		return Response("ok", mimetype="text/plain")
	results = run_all(QUICK)
	bad = [r for r in results if r["status"] == BAD]
	if bad:
		return Response(
			"PROBLEM: " + " ".join(f"{r['label']}: {r['detail']}" for r in bad),
			status=503,
			mimetype="text/plain",
		)
	return Response("OK", mimetype="text/plain")
