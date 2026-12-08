# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Phone-number logins for staff and parents.

Everyone at Green Dot logs in with their mobile number and a password, not an email address.

Frappe still needs an email for every user, because the email is the user's ID. So each phone
login gets a stand-in address, <number>@greendot.invalid, which nobody types and which can never
receive mail (".invalid" is reserved for this). Numbers are stored as 10 digits, and whatever is
typed on the login page ("+91 99005 78320", "099005-78320") is tidied to the same 10 digits first.

No email reaches these users, so Frappe's "Forgot password" link and its "force password reset"
setting cannot help them. The office resets a password with reset_phone_login(), which returns a
new temporary password to pass on. Sending it on WhatsApp comes with the WhatsApp work in Phase 3.
"""

import re
import secrets

import frappe
from frappe import _
from frappe.utils.password import update_password

LOGIN_DOMAIN = "greendot.invalid"
# No 0/o, 1/l/i: the office reads these out over the phone.
PASSWORD_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def parse_mobile(text) -> str | None:
	"""Return the 10-digit Indian mobile number in `text`, or None if it isn't one."""
	digits = re.sub(r"[\s\-()+.]", "", str(text or ""))
	if not digits.isdigit():
		return None
	if len(digits) == 12 and digits.startswith("91"):
		digits = digits[2:]
	elif len(digits) == 11 and digits.startswith("0"):
		digits = digits[1:]
	return digits if re.fullmatch(r"[6-9]\d{9}", digits) else None


def normalise_mobile(text) -> str:
	mobile = parse_mobile(text)
	if not mobile:
		frappe.throw(_("{0} is not a 10-digit Indian mobile number.").format(text))
	return mobile


def guardians_with_mobile(mobile: str, unlinked_only: bool = False) -> list[str]:
	"""Guardians whose number is this 10-digit mobile, however it was typed ("+91 98450 12345")."""
	filters = {"mobile_number": ["like", "%" + "%".join(mobile) + "%"]}
	if unlinked_only:
		filters["user"] = ["is", "not set"]
	rows = frappe.get_all(
		"Guardian", filters=filters, fields=["name", "mobile_number"], order_by="creation asc"
	)
	return [r.name for r in rows if parse_mobile(r.mobile_number) == mobile]


def tidy_login_mobile(login_manager=None):
	"""`before_login` hook: turn a typed mobile number into the stored 10-digit form."""
	mobile = parse_mobile(frappe.form_dict.get("usr"))
	if mobile:
		frappe.form_dict.usr = mobile


def configure_phone_login():
	"""Let users log in with their mobile number. Runs on install and before any phone login is made."""
	if frappe.db.get_single_value("System Settings", "allow_login_using_mobile_number"):
		return
	# Set the one field directly: saving the whole form fails before the setup wizard has run,
	# because language and time zone are still empty.
	frappe.db.set_single_value("System Settings", "allow_login_using_mobile_number", 1)
	frappe.local.system_settings = None  # drop this request's cached copy


def make_phone_user(full_name: str, mobile: str, roles: list[str]):
	"""Make the login for a mobile number and return (user, temporary password).

	If the number already has a login (a teacher who is also a parent), the roles are added to it and
	the password is left alone, so the temporary password returned is None.
	"""
	configure_phone_login()
	mobile = normalise_mobile(mobile)

	existing = frappe.db.get_value("User", {"mobile_no": mobile})
	if existing:
		user = frappe.get_doc("User", existing)
		user.add_roles(*roles)
		return user, None

	first_name, _space, last_name = full_name.strip().partition(" ")
	email = f"{mobile}@{LOGIN_DOMAIN}"
	n = 1
	while frappe.db.exists("User", email):
		# the number once belonged to a login that has since moved to another number
		n += 1
		email = f"{mobile}.{n}@{LOGIN_DOMAIN}"
	user = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": first_name,
			"last_name": last_name,
			"mobile_no": mobile,
			"send_welcome_email": 0,
			"roles": [{"role": role} for role in roles],
		}
	).insert(ignore_permissions=True)
	password = make_temporary_password()
	update_password(user.name, password)
	return user, password


def make_guardian_login(guardian: str):
	"""Give a Guardian a phone login and link it, so the parent portal shows their children."""
	doc = frappe.get_doc("Guardian", guardian)
	user, password = make_phone_user(doc.guardian_name, doc.mobile_number, ["Guardian"])
	if doc.user != user.name:
		doc.db_set("user", user.name)
	return user, password


@frappe.whitelist(methods=["POST"])
def reset_phone_login(mobile: str):
	"""Give a phone login a new temporary password, or a parent their first login. System Managers only.

	Parents are imported without logins; the first time the office types a parent's number here,
	the login is made, so passwords are only handed out to parents who ask for one.
	"""
	frappe.only_for("System Manager")
	mobile = normalise_mobile(mobile)
	user = frappe.db.get_value("User", {"mobile_no": mobile})
	if not user:
		guardian = next(iter(guardians_with_mobile(mobile)), None)
		if not guardian:
			frappe.throw(_("No staff login or parent uses the mobile number {0}.").format(mobile))
		user, password = make_guardian_login(guardian)
		return {
			"mobile": mobile,
			"temporary_password": password,
			"new_login": True,
			"name": frappe.db.get_value("Guardian", guardian, "guardian_name"),
		}
	# A teacher who is also a parent: the same login opens their children in the parent portal.
	for guardian in guardians_with_mobile(mobile, unlinked_only=True):
		make_guardian_login(guardian)
	password = make_temporary_password()
	update_password(user, password)
	return {
		"mobile": mobile,
		"temporary_password": password,
		"new_login": False,
		"name": frappe.db.get_value("User", user, "full_name"),
	}


def make_temporary_password() -> str:
	"""Like "k7pm-x3qa-9vte": easy to read out, and well past Frappe's password-strength check."""
	return "-".join("".join(secrets.choice(PASSWORD_ALPHABET) for _i in range(4)) for _j in range(3))
