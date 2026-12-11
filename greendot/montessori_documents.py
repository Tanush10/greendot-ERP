# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot Montessori's documents, at /montessori-documents. Three parts:

- School documents: policies and guidelines, forms and templates, certificates, letters, for every
  branch or one branch (Montessori Document, the file private to the school). The director and
  central admin add them for any branch or all; branch and centre heads for their own branch.
  Every Montessori login sees its own branches' documents and the ones for all branches, except
  those marked "heads only", which teachers and the accountant don't see.
- Checklist: in each branch, how many children have each kind of document on /montessori-children
  (photo, birth certificate…) and how many staff on /montessori-staff, with who is missing one.
- Certificates: a bonafide (study) certificate or a leaving certificate for a child, numbered per
  kind and school year ("BC/2026-27/001", "LC/2026-27/001") and printed at /montessori-certificate
  on the school's own header and footer. Montessori Certificate keeps what was printed, so a reprint
  is the same certificate. Heads issue them for their own branches.

Each child's and member of staff's own documents stay on their pages; the circular archive is
/montessori-circulars.
"""

import base64
import re

import frappe
from frappe import _
from frappe.utils import cint, formatdate, getdate, today

from greendot.attendance import current_year
from greendot.montessori import (
	ACCOUNTANT,
	BRANCH_FIELD,
	DIRECTOR,
	REG_FIELD,
	ROLES,
	branches,
)
from greendot.montessori import can_open as can_open_dashboard
from greendot.montessori_attendance import HEAD_ROLES
from greendot.parent_home import display_name
from greendot.uploads import shrink_image

DOC = "Montessori Document"
CERT = "Montessori Certificate"
CATEGORIES = ("Policy and guideline", "Form and template", "Certificate", "Letter and circular", "Other")
FILE_TYPES = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "jpg", "jpeg", "png", "webp", "txt", "csv"}
MAX_MB = 15
EVERY_BRANCH_EDIT = {"System Manager", DIRECTOR, "Montessori Central Admin"}
BONAFIDE, LEAVING = "Bonafide certificate", "Leaving certificate"
KINDS = {BONAFIDE: "BC", LEAVING: "LC"}
PURPOSES = ("Admission to another school", "Passport", "Bank account", "Visa", "Other")


# --- who may do what --------------------------------------------------------------------------


def roles() -> set:
	return set(frappe.get_roles())


def can_open(user=None) -> bool:
	return bool(({"System Manager", *ROLES}) & set(frappe.get_roles(user)))


def check_open():
	if not can_open():
		frappe.throw(_("This page is for Green Dot Montessori's staff."), frappe.PermissionError)


def is_head() -> bool:
	return bool(HEAD_ROLES & roles())


def check_head():
	if not is_head():
		frappe.throw(
			_("Only the director, central admin and branch heads can do this."), frappe.PermissionError
		)


def every_branch_editor() -> bool:
	return bool(EVERY_BRANCH_EDIT & roles())


def sees_staff() -> bool:
	return bool((HEAD_ROLES | {ACCOUNTANT}) & roles())


# --- the page ---------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_page():
	check_open()
	mine = branches()
	return {
		"today": today(),
		"branches": mine,
		"categories": CATEGORIES,
		"is_head": is_head(),
		"all_branches": every_branch_editor(),
		"sees_staff": sees_staff(),
		"purposes": PURPOSES,
		"kinds": list(KINDS),
		"types": sorted(FILE_TYPES),
		"max_mb": MAX_MB,
		"dashboard": can_open_dashboard(),
	}


# --- school documents -------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def list_documents(category=None, branch=None, query=None):
	check_open()
	mine = branches()
	filters = {}
	if category in CATEGORIES:
		filters["category"] = category
	if not is_head():
		filters["heads_only"] = 0
	rows = frappe.get_all(
		DOC,
		filters=filters,
		fields=[
			"name",
			"title",
			"category",
			"branch",
			"heads_only",
			"description",
			"file_name",
			"creation",
			"owner",
		],
		order_by="creation desc",
		limit=500,
	)
	query = " ".join((query or "").split()).lower()
	out = []
	for r in rows:
		if r.branch and r.branch not in mine:
			continue
		if branch and branch != "all" and r.branch and r.branch != branch:
			continue
		if query and query not in f"{r.title} {r.description or ''} {r.file_name or ''}".lower():
			continue
		out.append(
			{
				"name": r.name,
				"title": r.title,
				"category": r.category,
				"branch": r.branch or "",
				"heads_only": bool(r.heads_only),
				"description": r.description or "",
				"type": (r.file_name or "").rsplit(".", 1)[-1].upper() if "." in (r.file_name or "") else "",
				"when": formatdate(r.creation, "d MMM yyyy"),
				"by": display_name(frappe.db.get_value("User", r.owner, "full_name") or ""),
				"can_remove": may_change(r),
			}
		)
	counts = {}
	for r in out:
		counts[r["category"]] = counts.get(r["category"], 0) + 1
	return {"rows": out, "counts": counts}


def may_change(r) -> bool:
	if every_branch_editor():
		return True
	return is_head() and bool(r.branch) and r.branch in branches()


def document_row(name):
	r = frappe.db.get_value(
		DOC, name, ["name", "branch", "heads_only", "file", "file_name", "title"], as_dict=True
	)
	if not r or (r.branch and r.branch not in branches()) or (r.heads_only and not is_head()):
		frappe.throw(_("No such document."), frappe.DoesNotExistError)
	return r


@frappe.whitelist(methods=["POST"])
def upload(title: str, category: str, filename: str, data: str, branch=None, heads_only=0, description=None):
	"""Keep a document for every branch (branch empty) or one branch. `data` is the file in base64."""
	check_open()
	check_head()
	title = " ".join((title or "").split())[:140]
	if not title:
		frappe.throw(_("Give the document a title."))
	if category not in CATEGORIES:
		frappe.throw(_("Choose what kind of document it is."))
	branch = branch if branch and branch != "all" else None
	if branch:
		if branch not in branches():
			frappe.throw(_("Choose one of your branches."), frappe.PermissionError)
	elif not every_branch_editor():
		frappe.throw(
			_("Choose your branch. Only the director and central admin add documents for every branch.")
		)
	filename = re.sub(r"[\\/:*?\"<>|]+", " ", " ".join((filename or "").split()))[-100:]
	ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
	if ext not in FILE_TYPES:
		frappe.throw(_("Upload a PDF, Word, Excel, PowerPoint or photo file."))
	try:
		content = base64.b64decode((data or "").split(",", 1)[-1], validate=True)
	except Exception:
		frappe.throw(_("That file couldn't be read. Try again."))
	if not content:
		frappe.throw(_("That file is empty."))
	filename, content = shrink_image(filename, content)
	if len(content) > MAX_MB * 1024 * 1024:
		frappe.throw(_("Files can be at most {0} MB.").format(MAX_MB))
	doc = frappe.get_doc(
		{
			"doctype": DOC,
			"title": title,
			"category": category,
			"branch": branch,
			"heads_only": 1 if cint(heads_only) else 0,
			"description": " ".join((description or "").split())[:500] or None,
			"file_name": filename,
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	f = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": filename,
			"attached_to_doctype": DOC,
			"attached_to_name": doc.name,
			"attached_to_field": "file",
			"is_private": 1,
			"content": content,
		}
	)
	f.flags.ignore_permissions = True
	try:
		f.insert()
	except Exception as e:
		if type(e).__module__.startswith("pypdf"):  # Frappe checks PDFs as they are saved
			frappe.throw(_("That PDF seems damaged. Save it again as a PDF and upload that."))
		raise
	frappe.db.set_value(DOC, doc.name, "file", f.file_url, update_modified=False)
	return {"name": doc.name}


@frappe.whitelist(methods=["GET"])
def download(name: str):
	"""The file itself, to view in the browser (PDFs and photos) or download."""
	check_open()
	r = document_row(name)
	f = frappe.db.get_value("File", {"attached_to_doctype": DOC, "attached_to_name": r.name}, "name")
	if not f:
		frappe.throw(_("The file is missing."), frappe.DoesNotExistError)
	frappe.local.response.update(
		{
			"type": "download",
			"filename": r.file_name or r.title,
			"filecontent": frappe.get_doc("File", f).get_content(),
			"display_content_as": "inline",
		}
	)


@frappe.whitelist(methods=["POST"])
def remove(name: str):
	check_open()
	r = document_row(name)
	if not may_change(r):
		frappe.throw(_("You can't remove this document."), frappe.PermissionError)
	for f in frappe.get_all(
		"File", filters={"attached_to_doctype": DOC, "attached_to_name": r.name}, pluck="name"
	):
		frappe.delete_doc("File", f, ignore_permissions=True)
	frappe.delete_doc(DOC, r.name, ignore_permissions=True)
	return {"removed": r.title}


# --- checklist --------------------------------------------------------------------------------


def kinds_held(doctype, names, kinds) -> dict:
	"""{record: {kind, …}} from the files kept on each record ("Birth certificate - scan.pdf")."""
	held = {n: set() for n in names}
	if not names:
		return held
	for f in frappe.get_all(
		"File",
		filters={"attached_to_doctype": doctype, "attached_to_name": ["in", names], "is_folder": 0},
		fields=["attached_to_name", "file_name"],
	):
		kind = (f.file_name or "").partition(" - ")[0]
		if kind in kinds:
			held[f.attached_to_name].add(kind)
	return held


@frappe.whitelist(methods=["GET"])
def checklist(branch=None, who="children", kind=None):
	"""Per branch: how many children (or staff) have each kind of document; with `kind`, who lacks it."""
	from greendot.montessori_children import DOCUMENT_KINDS as CHILD_KINDS
	from greendot.montessori_staff import DOCUMENT_KINDS as STAFF_KINDS

	check_open()
	mine = branches()
	shown = [branch] if branch in mine else mine
	if who == "staff":
		if not sees_staff():
			frappe.throw(_("Only the heads and the accountant see staff documents."), frappe.PermissionError)
		kinds = [k for k in STAFF_KINDS if k != "Other"]
		people = frappe.get_all(
			"Employee",
			filters={"gd_montessori": 1, "status": "Active", "branch": ["in", shown or [""]]},
			fields=["name", "employee_name as label", "branch", "designation as detail"],
			order_by="employee_name asc",
		)
		doctype, link = "Employee", "/montessori-staff?employee="
	else:
		kinds = [k for k in CHILD_KINDS if k != "Other"]
		people = frappe.get_all(
			"Student",
			filters={BRANCH_FIELD: ["in", shown or [""]], "enabled": 1},
			fields=["name", "student_name as label", BRANCH_FIELD + " as branch", REG_FIELD + " as detail"],
			order_by="student_name asc",
		)
		doctype, link = "Student", "/montessori-children?child="
	held = kinds_held(doctype, [p.name for p in people], set(kinds))
	rows = []
	for b in shown:
		here = [p for p in people if p.branch == b]
		rows.append(
			{
				"branch": b,
				"people": len(here),
				"have": {k: sum(1 for p in here if k in held[p.name]) for k in kinds},
			}
		)
	missing = []
	if kind in kinds:
		classes = child_classes([p.name for p in people]) if doctype == "Student" else {}
		missing = [
			{
				"name": display_name(p.label),
				"branch": p.branch,
				"detail": classes.get(p.name) or p.detail or "",
				"link": link + p.name,
			}
			for p in people
			if kind not in held[p.name]
		]
	return {"kinds": kinds, "rows": rows, "missing": missing, "kind": kind if kind in kinds else None}


def child_classes(students) -> dict:
	"""{student: "M1"} for this year's class."""
	if not students:
		return {}
	rows = frappe.db.sql(
		"""select sgs.student, sg.program from `tabStudent Group Student` sgs
		join `tabStudent Group` sg on sg.name = sgs.parent
		where sgs.student in %(s)s and sgs.active = 1 and sg.academic_year = %(y)s""",
		{"s": students, "y": current_year()},
		as_dict=True,
	)
	return {r.student: r.program for r in rows}


# --- certificates -----------------------------------------------------------------------------


def check_child(student) -> dict:
	s = frappe.db.get_value(
		"Student",
		student,
		[
			"name",
			"student_name",
			BRANCH_FIELD + " as branch",
			REG_FIELD + " as reg",
			"date_of_birth",
			"gender",
			"joining_date",
			"date_of_leaving",
			"enabled",
		],
		as_dict=True,
	)
	if not s or not s.branch or s.branch not in branches():
		frappe.throw(_("That child isn't in your branch."), frappe.PermissionError)
	return s


def last_class(student) -> tuple[str, str]:
	"""The child's class and school year: this year's, else the latest one they were in."""
	rows = frappe.db.sql(
		"""select sg.name, sg.program, sg.academic_year, sgs.active from `tabStudent Group Student` sgs
		join `tabStudent Group` sg on sg.name = sgs.parent
		where sgs.student = %s and ifnull(sg.gd_branch, '') != ''
		order by sg.academic_year desc, sgs.active desc limit 1""",
		student,
		as_dict=True,
	)
	return (rows[0].program, rows[0].academic_year) if rows else ("", current_year() or "")


def parents_of(student) -> dict:
	out = {"Father": "", "Mother": ""}
	for g in frappe.get_all(
		"Student Guardian",
		filters={"parent": student, "parenttype": "Student"},
		fields=["relation", "guardian_name"],
	):
		name = (g.guardian_name or "").strip()
		# stand-ins made when only a mobile was known ("Father of …", "Parent of …") aren't names
		if (
			g.relation in out
			and not out[g.relation]
			and name
			and not re.match(r"^(Father|Mother|Parent) of ", name)
		):
			out[g.relation] = name
	return out


def money_due(student) -> float:
	customer = frappe.db.get_value("Student", student, "customer")
	if not customer:
		return 0
	return float(
		frappe.db.sql(
			"select ifnull(sum(outstanding_amount), 0) from `tabSales Invoice` where customer=%s and docstatus=1",
			customer,
		)[0][0]
		or 0
	)


@frappe.whitelist(methods=["GET"])
def certificate_form(student: str, kind: str):
	"""What the certificate will say, for the office to check before issuing."""
	check_open()
	check_head()
	if kind not in KINDS:
		frappe.throw(_("Choose the kind of certificate."))
	s = check_child(student)
	program, year = last_class(student)
	parents = parents_of(student)
	due = money_due(student)
	earlier = frappe.get_all(
		CERT,
		filters={"student": student, "kind": kind},
		fields=["name", "issued_on", "purpose"],
		order_by="issued_on desc",
	)
	return {
		"student": s.name,
		"child_name": display_name(s.student_name),
		"branch": s.branch,
		"class_name": program,
		"academic_year": year,
		"reg_no": s.reg or "",
		"date_of_birth": str(s.date_of_birth) if s.date_of_birth else None,
		"gender": s.gender or "",
		"father_name": parents["Father"],
		"mother_name": parents["Mother"],
		"joined_on": str(s.joining_date) if s.joining_date else None,
		"left_on": str(s.date_of_leaving) if s.date_of_leaving else None,
		"current": bool(s.enabled),
		"due": due,
		"earlier": [
			{"name": e.name, "when": formatdate(e.issued_on, "d MMM yyyy"), "purpose": e.purpose or ""}
			for e in earlier
		],
	}


def next_number(kind, year) -> str:
	prefix = f"{KINDS[kind]}/{year}/"
	used = frappe.get_all(
		CERT, filters={"certificate_number": ["like", prefix + "%"]}, pluck="certificate_number"
	)
	n = max([cint(u.rsplit("/", 1)[-1]) for u in used] or [0]) + 1
	return f"{prefix}{n:03d}"


@frappe.whitelist(methods=["POST"])
def issue(
	student: str,
	kind: str,
	purpose=None,
	left_on=None,
	remarks=None,
	father_name=None,
	mother_name=None,
):
	"""Number and keep the certificate; it is then printed at /montessori-certificate."""
	f = certificate_form(student, kind)
	if not f["date_of_birth"]:
		frappe.throw(_("Add {0}'s date of birth on the Children page first.").format(f["child_name"]))
	if kind == BONAFIDE and not f["current"]:
		frappe.throw(_("{0} has left; give a leaving certificate instead.").format(f["child_name"]))
	left = None
	if kind == LEAVING:
		left = getdate(left_on or f["left_on"] or today())
		if f["joined_on"] and left < getdate(f["joined_on"]):
			frappe.throw(_("The leaving date is before the child joined."))
		if left > getdate(today()) and not f["current"]:
			frappe.throw(_("The leaving date can't be in the future."))
	purpose = " ".join((purpose or "").split())[:140]
	if kind == BONAFIDE and not purpose:
		frappe.throw(_("Note what the certificate is for."))
	issued = getdate(today())
	year = f["academic_year"] or current_year()
	doc = frappe.get_doc(
		{
			"doctype": CERT,
			"certificate_number": next_number(kind, year),
			"kind": kind,
			"student": student,
			"child_name": f["child_name"],
			"branch": f["branch"],
			"class_name": f["class_name"],
			"academic_year": year,
			"reg_no": f["reg_no"],
			"issued_on": issued,
			"date_of_birth": f["date_of_birth"],
			"father_name": " ".join((father_name if father_name is not None else f["father_name"]).split())[
				:140
			],
			"mother_name": " ".join((mother_name if mother_name is not None else f["mother_name"]).split())[
				:140
			],
			"joined_on": f["joined_on"],
			"left_on": left,
			"purpose": purpose or None,
			"remarks": " ".join((remarks or "").split())[:300] or None,
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	from greendot import students as office

	office.note_change(student, _("{0} {1} issued.").format(kind, doc.name))
	return {"name": doc.name}


@frappe.whitelist(methods=["GET"])
def list_certificates(branch=None):
	check_open()
	check_head()
	mine = branches()
	shown = [branch] if branch in mine else mine
	rows = frappe.get_all(
		CERT,
		filters={"branch": ["in", shown or [""]]},
		fields=["name", "kind", "child_name", "branch", "class_name", "issued_on", "purpose", "owner"],
		order_by="creation desc",
		limit=100,
	)
	return [
		{
			"name": r.name,
			"kind": r.kind,
			"child_name": r.child_name,
			"branch": r.branch,
			"class_name": r.class_name or "",
			"when": formatdate(r.issued_on, "d MMM yyyy"),
			"purpose": r.purpose or "",
		}
		for r in rows
	]


def print_context(name) -> dict:
	"""For /montessori-certificate: the certificate as issued, if this person may see it."""
	check_open()
	check_head()
	c = frappe.db.get_value(CERT, name, "*", as_dict=True)
	if not c or c.branch not in branches():
		frappe.throw(_("No such certificate in your branches."), frappe.DoesNotExistError)
	gender = frappe.db.get_value("Student", c.student, "gender") or ""
	he, his, child = (
		("He", "his", "son")
		if gender == "Male"
		else ("She", "her", "daughter")
		if gender == "Female"
		else ("The child", "the child's", "child")
	)
	parents = " and ".join(p for p in (c.father_name, c.mother_name) if p)
	address, phone = frappe.db.get_value("Branch", c.branch, ["gd_address", "gd_phone"]) or ("", "")
	return {
		"c": c,
		"he": he,
		"his": his,
		"relation": f"{child} of {parents}" if parents else "",
		"dob": formatdate(c.date_of_birth, "d MMMM yyyy") if c.date_of_birth else "",
		"issued": formatdate(c.issued_on, "d MMMM yyyy"),
		"joined": formatdate(c.joined_on, "d MMMM yyyy") if c.joined_on else "",
		"left": formatdate(c.left_on, "d MMMM yyyy") if c.left_on else "",
		"address": address or "",
		"phone": phone or "",
	}
