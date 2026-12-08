# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Green Dot's classes and sections, created the same way on every site.

Classes are Programs ("Grade 5", "M-1"), sections are Student Batch Names ("A", "Caterpillar"), and
each section gets one Student Group per academic year, so last year's classes stay as history:
"Grade 5-A (2026-27)" for the grades and "M-1 Caterpillar (2026-27)" for the Montessori classes.

Run once per academic year, after creating the Academic Year:
	bench --site <site> execute greendot.school_structure.create_school_structure \
		--kwargs '{"academic_year": "2026-27"}'

On a site without a terminal (Frappe Cloud), as a System Manager, in the browser console:
	frappe.call("greendot.school_structure.setup_school_structure", {academic_year: "2026-27"})

It only adds what is missing, so running it again is safe.
"""

from functools import partial

import frappe

# Montessori (pre-primary) classes, each with one named section, as Entab's class-wise statistics list
# them for 2026-27 (exported 2026-12-07). They are part of the international school.
MONTESSORI = {
	"M-0": "Butterfly",
	"M-1": "Caterpillar",
	"M-2": "Sapling",
	"M-3": "Seedling",
	"M-4": "Flower",
}

# Sections in each grade: given by the school (2026-12-03), then checked against the same Entab export,
# which added Grade 4 D.
SECTIONS = {
	1: "ABCDE",
	2: "ABCD",
	3: "ABCD",
	4: "ABCD",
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


def montessori_group_name(program: str, section: str, academic_year: str) -> str:
	return f"{program} {section} ({academic_year})"


def school_classes(academic_year: str):
	"""Every class in school order, youngest first: (program, abbreviation, section, group name)."""
	for program, section in MONTESSORI.items():
		yield program, program.replace("-", ""), section, montessori_group_name(program, section, academic_year)
	for grade, sections in SECTIONS.items():
		for section in sections:
			yield program_name(grade), f"G{grade}", section, group_name(grade, section, academic_year)


def find_class(text: str, academic_year: str) -> str | None:
	"""The Student Group for a class written any way: "Grade 5-A", "G-5-A", "5A", "M-1 Caterpillar",
	"M-1" or "Caterpillar". None if there is no such class (or it has not been created this year)."""
	key = class_key(text)
	for program, _abbr, section, group in school_classes(academic_year):
		if program.startswith("M-"):
			names = {class_key(program), class_key(section), class_key(f"{program} {section}")}
		else:
			grade = program.removeprefix("Grade ")
			names = {class_key(f"{grade}{section}"), class_key(f"G{grade}{section}")}
		if key in names:
			return group if frappe.db.exists("Student Group", group) else None
	return None


def class_key(text: str) -> str:
	"""Upper case, without spaces, dashes, dots or the words GRADE/CLASS/STD: "Grade 5-A" -> "5A"."""
	key = "".join(ch for ch in (text or "").upper() if ch.isalnum())
	for word in ("GRADE", "CLASS", "STD"):
		key = key.removeprefix(word)
	return key


# Program names in school order, for sorting class lists (Montessori first, Grade 10 last).
PROGRAM_ORDER = list(dict.fromkeys(program for program, *_rest in school_classes("")))


@frappe.whitelist(methods=["POST"])
def setup_school_structure(academic_year: str):
	frappe.only_for("System Manager")
	return create_school_structure(academic_year)


def create_school_structure(academic_year: str, ignore_permissions: bool = False) -> str:
	if not frappe.db.exists("Academic Year", academic_year):
		frappe.throw(f"Create the Academic Year {academic_year} first.")

	created = {"Program": 0, "Student Batch Name": 0, "Student Group": 0}
	for program, abbreviation, section, group in school_classes(academic_year):
		insert = partial(insert_if_missing, ignore_permissions=ignore_permissions)
		created["Student Batch Name"] += insert("Student Batch Name", section, batch_name=section)
		created["Program"] += insert("Program", program, program_name=program, program_abbreviation=abbreviation)
		created["Student Group"] += insert(
			"Student Group",
			group,
			student_group_name=group,
			group_based_on="Batch",
			academic_year=academic_year,
			program=program,
			batch=section,
		)

	summary = ", ".join(f"{n} {doctype}" for doctype, n in created.items())
	return f"School structure for {academic_year}: created {summary}."


def insert_if_missing(doctype, name, ignore_permissions=False, **fields) -> int:
	if frappe.db.exists(doctype, name):
		return 0
	frappe.get_doc({"doctype": doctype, **fields}).insert(ignore_permissions=ignore_permissions)
	return 1
