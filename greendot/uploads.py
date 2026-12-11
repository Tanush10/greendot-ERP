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
	name = re.sub(r"[^\w.\- ]+", "", name).strip() or "attachment" + Path(name).suffix.lower()
	if len(content) <= 4 * MAX_BYTES:  # a big phone photo is made smaller first
		name, content = shrink_image(name, content)
	if len(content) > MAX_BYTES:
		frappe.throw(_("The file is too big. Please attach one under 10 MB."))
	return name, content


SHRINK_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
SMALL_ENOUGH = 600 * 1024  # a photo under this size and within max_side is kept as it is


def shrink_image(file_name: str, content: bytes, max_side: int = 2000) -> tuple[str, bytes]:
	"""A phone photo made smaller before it is saved: at most max_side pixels on its longest side,
	turned the right way up, and saved as a compressed JPEG (or PNG/WebP when it has see-through
	parts). A 4 MB worksheet photo becomes about 300 KB and stays easy to read. Anything that isn't
	a photo, or can't be read, is returned unchanged."""
	suffix = Path(file_name).suffix.lower()
	if suffix not in SHRINK_TYPES:
		return file_name, content
	try:
		from io import BytesIO

		from PIL import Image, ImageOps

		image = Image.open(BytesIO(content))
		if getattr(image, "is_animated", False):
			return file_name, content
		if max(image.size) <= max_side and len(content) <= SMALL_ENOUGH:
			return file_name, content
		image = ImageOps.exif_transpose(image)
		image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
		new_name = file_name
		see_through = image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)
		out = BytesIO()
		if suffix == ".webp":
			image.save(out, format="WEBP", quality=80, method=4)
		elif see_through:
			image.save(out, format="PNG", optimize=True)
		else:
			image.convert("RGB").save(out, format="JPEG", quality=80, optimize=True, progressive=True)
			new_name = str(Path(file_name).with_suffix(".jpg"))
	except Exception:
		return file_name, content
	smaller = out.getvalue()
	return (new_name, smaller) if len(smaller) < len(content) else (file_name, content)


def attach(upload: tuple[str, bytes], doctype: str, name: str, fieldname: str = "attachment") -> str:
	"""Save the upload as a private file on the record, fill the record's field, return the file URL."""
	file_name, content = shrink_image(*upload)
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
