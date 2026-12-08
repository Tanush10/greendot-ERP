# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Reading an Excel or CSV report uploaded from the browser, e.g. Entab's exports.

The page sends the file as {name, data}: its name and its content in base64.
"""

import base64
import csv
import io
import re
from datetime import date, datetime
from pathlib import Path

import frappe
from frappe import _
from frappe.utils import getdate

MAX_BYTES = 5 * 1024 * 1024


def read_sheet_file(file, what: str) -> tuple[str, list[list]]:
	"""(file name, rows of cells) of the first sheet. `what` names the report in messages."""
	file = frappe.parse_json(file) if isinstance(file, str) else file or {}
	name = Path(file.get("name") or "").name
	try:
		content = base64.b64decode(file.get("data") or "", validate=True)
	except ValueError:
		frappe.throw(_("Couldn't read that file. Please choose it again."))
	if not content:
		frappe.throw(_("Choose Entab's {0} file.").format(what))
	if len(content) > MAX_BYTES:
		frappe.throw(_("That file is too big for {0}.").format(what))
	if name.lower().endswith(".csv"):
		return name, list(csv.reader(io.StringIO(content.decode("utf-8-sig", errors="replace"))))
	if not name.lower().endswith((".xlsx", ".xlsm")):
		frappe.throw(_("Upload {0} as an Excel (.xlsx) or CSV file.").format(what))
	from openpyxl import load_workbook

	try:
		book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
		return name, [list(row) for row in book.worksheets[0].iter_rows(values_only=True)]
	except Exception:
		frappe.throw(_("Couldn't open {0} as an Excel file.").format(name))


def header_row(table, name: str, what: str, anchors=("admno", "admissionno")) -> int:
	"""Where the column headings are: the first row (of 20) with an admission number heading."""
	for i, row in enumerate(table[:20]):
		if set(map(key, row)) & set(anchors):
			return i
	frappe.throw(_("{0} has no 'Adm No' column. Upload Entab's {1}.").format(name, what))


def find_columns(headings, columns: dict[str, tuple[str, ...]]) -> dict[str, int | None]:
	"""{our name: column number} for each of `columns` ({our name: heading keys}), None if missing."""
	keys = [key(h) for h in headings]
	return {
		ours: next((keys.index(k) for k in theirs if k in keys), None) for ours, theirs in columns.items()
	}


def key(heading) -> str:
	"""A heading with only its letters and digits, lower case: "Residence  Address" -> "residenceaddress"."""
	return re.sub(r"[^a-z0-9]", "", text(heading).lower())


def text(value) -> str:
	return "" if value is None else " ".join(str(value).split())


def as_date(value) -> date | None:
	"""A date cell, or text like 24/01/2024 or 24-01-2024 (day first, as Entab writes them)."""
	if isinstance(value, datetime):
		return value.date()
	if isinstance(value, date):
		return value
	first = text(value).split(" ")[0]
	m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", first)
	try:
		return date(int(m[3]), int(m[2]), int(m[1])) if m else getdate(first) if first else None
	except Exception:
		return None
