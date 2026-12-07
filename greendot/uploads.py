# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""A photo or PDF sent with a form from the phone pages (homework worksheets, notice circulars).

Files are kept private: Frappe lets someone open one only if they may read the record it is
attached to, so a parent sees a worksheet only for their own child's class (parent_portal.py).
"""

import re
from pathlib import Path

import frappe
from frappe import _

MAX_BYTES = 10 * 1024 * 1024
ALLOWED = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".pdf"}


def read_upload(field: str = "file") -> tuple[str, bytes] | None:
	"""(file name, content) of the uploaded file, checked; None if nothing was sent."""
	upload = frappe.request and frappe.request.files.get(field)
	if not upload or not upload.filename:
		return None
	name = Path(upload.filename).name
	if Path(name).suffix.lower() not in ALLOWED:
		frappe.throw(_("Please attach a photo or a PDF."))
	content = upload.stream.read()
	if len(content) > MAX_BYTES:
		frappe.throw(_("The file is too big. Please attach one under 10 MB."))
	name = re.sub(r"[^\w.\- ]+", "", name).strip() or "attachment" + Path(name).suffix.lower()
	return name, content


def attach(upload: tuple[str, bytes], doctype: str, name: str, fieldname: str = "attachment") -> str:
	"""Save the upload as a private file on the record, fill the record's field, return the file URL."""
	file_name, content = upload
	file = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": file_name,
			"content": content,
			"attached_to_doctype": doctype,
			"attached_to_name": name,
			"attached_to_field": fieldname,
			"is_private": 1,
		}
	).insert(ignore_permissions=True)
	frappe.db.set_value(doctype, name, fieldname, file.file_url, update_modified=False)
	return file.file_url


def is_image(url) -> bool:
	return Path(url or "").suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
