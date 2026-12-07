# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Reading CSV files uploaded from the browser as [{name, text}], e.g. Entab exports."""

import csv
import io

import frappe
from frappe import _


def read_csv_files(files, columns: dict[str, list[str]], required=(), what="export") -> list[dict]:
	"""Every row of every file, keyed by our names for `columns` ({key: [header variants]}).

	Each row also carries its file name and row number as Excel shows it (the header is row 1).
	"""
	files = frappe.parse_json(files) if isinstance(files, str) else files
	rows = []
	for f in files or []:
		reader = csv.DictReader(io.StringIO((f.get("text") or "").lstrip("﻿")))
		headers = reader.fieldnames or []
		found = {
			key: next((h for h in headers if h.strip().lower() in {o.lower() for o in options}), None)
			for key, options in columns.items()
		}
		missing = [columns[key][0] for key in required if not found[key]]
		if missing:
			frappe.throw(
				_("{0} needs the column(s) {1}, like Entab's {2}.").format(
					f.get("name") or _("The file"), ", ".join(f"'{m}'" for m in missing), what
				)
			)
		for number, raw in enumerate(reader, start=2):
			rows.append(
				{"file": f.get("name"), "row": number}
				| {key: (raw.get(col) or "").strip() if col else "" for key, col in found.items()}
			)
	return rows
