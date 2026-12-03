# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot's classes and sections, created the same way on every site.

Grades are Programs ("Grade 5"), sections are Student Batch Names ("A"), and each section gets one
Student Group per academic year ("Grade 5-A (2026-27)"), so last year's classes stay as history.

Run once per academic year, after creating the Academic Year:
	bench --site <site> execute greendot.school_structure.create_school_structure \
		--kwargs '{"academic_year": "2026-27"}'

On a site without a terminal (Frappe Cloud), as a System Manager, in the browser console:
	frappe.call("greendot.school_structure.setup_school_structure", {academic_year: "2026-27"})

It only adds what is missing, so running it again is safe.
"""

import frappe

# Sections in each grade, as confirmed by the school (2026-12-03).
SECTIONS = {
	1: "ABCDE",
	2: "ABCD",
	3: "ABCD",
	4: "ABC",
	5: "ABC",
	6: "AB",
	7: "AB",
	8: "AB",
	9: "AB",
	10: "A",
}


def program_name(grade: int) -> str:
	return f"Grade {grade}"


def group_name(grade: int, section: str, academic_year: str) -> str:
	return f"Grade {grade}-{section} ({academic_year})"


@frappe.whitelist(methods=["POST"])
def setup_school_structure(academic_year: str):
	frappe.only_for("System Manager")
	return create_school_structure(academic_year)


def create_school_structure(academic_year: str) -> str:
	if not frappe.db.exists("Academic Year", academic_year):
		frappe.throw(f"Create the Academic Year {academic_year} first.")

	created = {"Program": 0, "Student Batch Name": 0, "Student Group": 0}
	for section in sorted(set("".join(SECTIONS.values()))):
		created["Student Batch Name"] += insert_if_missing("Student Batch Name", section, batch_name=section)

	for grade, sections in SECTIONS.items():
		program = program_name(grade)
		created["Program"] += insert_if_missing(
			"Program", program, program_name=program, program_abbreviation=f"G{grade}"
		)
		for section in sections:
			created["Student Group"] += insert_if_missing(
				"Student Group",
				group_name(grade, section, academic_year),
				student_group_name=group_name(grade, section, academic_year),
				group_based_on="Batch",
				academic_year=academic_year,
				program=program,
				batch=section,
			)

	summary = ", ".join(f"{n} {doctype}" for doctype, n in created.items())
	return f"School structure for {academic_year}: created {summary}."


def insert_if_missing(doctype, name, **fields) -> int:
	if frappe.db.exists(doctype, name):
		return 0
	frappe.get_doc({"doctype": doctype, **fields}).insert()
	return 1
