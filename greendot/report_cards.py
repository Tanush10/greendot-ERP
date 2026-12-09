# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The International School's marks and report cards, from the school's own formats (December 2026).

Grades 1 to 3 write four Monthly Assessments a year (30 marks a subject); Grades 4 to 10 write Unit
Tests (50) and a Terminal Examination each term (80). Each exam has a statement of marks; each term
has a report: a cover, the term's exams side by side with the total, percentage and grade of every
subject, then the co-scholastic grades, personality traits and the class teacher's remarks.

- Exams are School Exam records, one per exam and academic year, for the grades that write it.
  The year's usual exams are made on migrate (DEFAULT_EXAMS); the office changes or adds more on
  /report-cards.
- Teachers enter one class's marks in one subject at a time on /marks (an Exam Mark Sheet): a
  number, AB for absent (counted as 0), or nothing for a child who doesn't take the subject (left
  out of their totals, so a child without Hindi is out of 800, not 880).
- The class teacher fills in the term review (Student Term Review) on /marks too.
- Once the office publishes an exam, teachers can no longer change its marks and parents see the
  results on /parent; a term's report is there once the term's Terminal Examination (or, for Grades
  1 to 3, its last Monthly Assessment) is published.
- Grades come from the percentage, on the school's scale (GRADING_SCALE).
"""

import json
import re

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, today

from greendot.attendance import (
	CLASS_TEACHER_FIELD,
	INTERNATIONAL,
	OFFICE_ROLES,
	TEACHER_ROLE,
	class_students,
	current_year,
	natural_key,
	short_label,
)

EXAM = "School Exam"
SHEET = "Exam Mark Sheet"
REVIEW = "Student Term Review"
TERMS = ("Term I", "Term II")
TERM_II_STARTS = 10  # October: Term I is April to September (attendance on the reports)
KINDS = ("Monthly Assessment", "Unit Test", "Term Exam")
GRADES = tuple(range(1, 11))
ABSENT = "AB"

GRADING_SCALE = (  # (lowest percentage, grade), as printed on the school's reports
	(90, "A+"),
	(80, "A"),
	(70, "B+"),
	(60, "B"),
	(50, "C"),
	(40, "D"),
	(0, "E"),
)

_LANGUAGES = ["English Language", "English Literature"]
_SCIENCES = ["Physics", "Chemistry", "Biology", "History", "Geography"]
SUBJECTS = {  # the subjects on each grade's report, in the school's order
	1: [*_LANGUAGES, "Kannada", "Hindi", "Mathematics", "EVS", "Computer Application"],
	3: [*_LANGUAGES, "Kannada", "Hindi", "Mathematics", "Science", "Social Studies", "Computer Application"],
	4: [
		*_LANGUAGES,
		"II Language Kannada",
		"II Language Hindi",
		"Mathematics",
		"Science",
		"Social Studies",
		"Computer Science",
	],
	6: [
		*_LANGUAGES,
		"II Language Kannada",
		"II Language Hindi",
		"Mathematics",
		*_SCIENCES,
		"Computer Application",
	],
	9: [
		*_LANGUAGES,
		"II Language Kannada",
		"II Language Hindi",
		"Mathematics",
		*_SCIENCES,
		"Computer Application",
		"Physical Education",
		"Economics",
		"EVS",
	],
}
SUBJECTS[2] = SUBJECTS[1]
SUBJECTS[5] = SUBJECTS[4]
SUBJECTS[7] = SUBJECTS[8] = SUBJECTS[6]
SUBJECTS[10] = SUBJECTS[9]

ACTIVITY_GRADES = ("A", "B", "C", "NA")
ACTIVITIES_JUNIOR = (
	"Physical Education & Sports",
	"Art and Craft",
	"Dance",
	"Yoga",
	"Tennis",
	"Swimming",
	"Martial Arts",
)
ACTIVITIES_SENIOR = ACTIVITIES_JUNIOR[:4]  # Grades 8 to 10
TRAITS = ("Responsibility / Conscientiousness", "Adaptability", "Obedience", "Cleanliness", "Discipline")
RATINGS = ("Excellent", "Good", "Fair", "Poor")

# The year's usual exams: (title, short title, kind, term, maximum marks, grades)
DEFAULT_EXAMS = (
	("Monthly Assessment I", "MA-I", "Monthly Assessment", "Term I", 30, (1, 2, 3)),
	("Monthly Assessment II", "MA-II", "Monthly Assessment", "Term I", 30, (1, 2, 3)),
	("Unit Test I", "UT-I", "Unit Test", "Term I", 50, (4, 5, 6, 7, 8, 9, 10)),
	("Unit Test II", "UT-II", "Unit Test", "Term I", 50, (8, 9, 10)),
	("Terminal Examination I", "Term-I", "Term Exam", "Term I", 80, (4, 5, 6, 7, 8, 9, 10)),
	("Monthly Assessment III", "MA-III", "Monthly Assessment", "Term II", 30, (1, 2, 3)),
	("Monthly Assessment IV", "MA-IV", "Monthly Assessment", "Term II", 30, (1, 2, 3)),
	("Unit Test II", "UT-II", "Unit Test", "Term II", 50, (4, 5, 6, 7)),
	("Terminal Examination II", "Term-II", "Term Exam", "Term II", 80, (4, 5, 6, 7, 8, 9, 10)),
)


# --- who ----------------------------------------------------------------------------------------


def roles(user=None) -> set:
	return set(frappe.get_roles(user))


def is_office(user=None) -> bool:
	return bool(OFFICE_ROLES & roles(user))


def is_teacher(user=None) -> bool:
	return TEACHER_ROLE in roles(user) or is_office(user)


def check_teacher():
	if frappe.session.user == "Guest" or not is_teacher():
		frappe.throw(_("Only teachers and the office can do this."), frappe.PermissionError)


def check_office():
	if not is_office():
		frappe.throw(_("Only the office can do this."), frappe.PermissionError)


def is_class_teacher(student_group, user=None) -> bool:
	return frappe.db.get_value("Student Group", student_group, CLASS_TEACHER_FIELD) == (
		user or frappe.session.user
	)


def check_review(student_group):
	"""The class teacher writes their class's term review; the office any class's."""
	check_teacher()
	if not (is_office() or is_class_teacher(student_group)):
		frappe.throw(_("Only the class teacher fills in the term report."), frappe.PermissionError)


def check_results(student_group):
	"""The office sees every class's results; a class teacher their own class's."""
	check_teacher()
	if not (is_office() or is_class_teacher(student_group)):
		frappe.throw(
			_("Only the class teacher and the office see this class's results."), frappe.PermissionError
		)


# --- the year's exams ---------------------------------------------------------------------------


def setup_year(year=None) -> int:
	"""Make the year's usual exams if it has none yet (on migrate and when the pages open)."""
	year = year or current_year()
	if not year or frappe.db.exists(EXAM, {"academic_year": year}):
		return 0
	for order, (title, short, kind, term, most, grades) in enumerate(DEFAULT_EXAMS, start=1):
		frappe.get_doc(
			{
				"doctype": EXAM,
				"academic_year": year,
				"title": title,
				"short_title": short,
				"kind": kind,
				"term": term,
				"max_marks": most,
				"grades": ", ".join(str(g) for g in grades),
				"sort_order": order,
			}
		).insert(ignore_permissions=True)
	return len(DEFAULT_EXAMS)


def grades_of(text) -> list[int]:
	return sorted({int(g) for g in re.findall(r"\d+", text or "") if int(g) in GRADES})


def grade_of_group(student_group) -> int | None:
	program = frappe.db.get_value("Student Group", student_group, "program") or ""
	m = re.match(r"Grade (\d+)$", program)
	return int(m[1]) if m else None


def year_exams(year=None) -> list[dict]:
	year = year or current_year()
	rows = frappe.get_all(
		EXAM,
		filters={"academic_year": year or ""},
		fields=[
			"name",
			"title",
			"short_title",
			"kind",
			"term",
			"max_marks",
			"grades",
			"sort_order",
			"published",
		],
		order_by="sort_order asc, creation asc",
	)
	return [
		{
			"exam": r.name,
			"title": r.title,
			"short": r.short_title or r.title,
			"kind": r.kind,
			"term": r.term,
			"max": cint(r.max_marks),
			"grades": grades_of(r.grades),
			"grades_text": grades_text(grades_of(r.grades)),
			"order": cint(r.sort_order),
			"published": bool(r.published),
		}
		for r in rows
	]


def grades_text(grades) -> str:
	"""[4, 5, 6, 7, 9] -> "Grades 4-7, 9"."""
	runs, start = [], None
	for i, g in enumerate(grades):
		if start is None:
			start = g
		if i + 1 == len(grades) or grades[i + 1] != g + 1:
			runs.append(f"{start}\u2013{g}" if g != start else str(g))
			start = None
	return ("Grade " if len(grades) == 1 else "Grades ") + ", ".join(runs) if grades else ""


def get_exam(exam) -> dict:
	found = next(
		(e for e in year_exams(frappe.db.get_value(EXAM, exam, "academic_year")) if e["exam"] == exam), None
	)
	if not found:
		frappe.throw(_("That exam isn't there any more."), frappe.DoesNotExistError)
	return found


def term_exams(student_group, term) -> list[dict]:
	year = frappe.db.get_value("Student Group", student_group, "academic_year")
	grade = grade_of_group(student_group)
	return [e for e in year_exams(year) if e["term"] == term and grade in e["grades"]]


@frappe.whitelist(methods=["POST"])
def save_exam(values, exam=None):
	"""Add an exam to the year, or change one (the office)."""
	check_office()
	values = frappe.parse_json(values) if isinstance(values, str) else values or {}
	title = clean(values.get("title"), 80)
	if not title:
		frappe.throw(_("Type the exam's name."))
	kind = values.get("kind")
	if kind not in KINDS:
		frappe.throw(_("Choose what kind of exam it is."))
	term = values.get("term")
	if term not in TERMS:
		frappe.throw(_("Choose the term."))
	most = cint(values.get("max_marks"))
	if not 1 <= most <= 200:
		frappe.throw(_("Type the maximum marks per subject (1 to 200)."))
	grades = [g for g in grades_of(",".join(str(x) for x in values.get("grades") or [])) if g in GRADES]
	if not grades:
		frappe.throw(_("Choose the grades that write it."))
	doc = frappe.get_doc(EXAM, exam) if exam else frappe.new_doc(EXAM)
	if not exam:
		doc.academic_year = current_year()
		doc.sort_order = (
			frappe.db.sql(
				f"select max(sort_order) from `tab{EXAM}` where academic_year = %s", doc.academic_year
			)[0][0]
			or 0
		) + 1
	doc.update(
		{
			"title": title,
			"short_title": clean(values.get("short_title"), 20) or None,
			"kind": kind,
			"term": term,
			"max_marks": most,
			"grades": ", ".join(str(g) for g in grades),
		}
	)
	if exam and most < cint(frappe.db.get_value(EXAM, exam, "max_marks")):
		over = frappe.db.sql(
			f"""select count(*) from `tabExam Mark` m join `tab{SHEET}` s on s.name = m.parent
			where s.exam = %s and m.marks > %s""",
			(exam, most),
		)[0][0]
		if over:
			frappe.throw(_("{0} marks already entered are more than {1}.").format(over, most))
	doc.flags.ignore_permissions = True
	doc.save()
	return results_page()


@frappe.whitelist(methods=["POST"])
def delete_exam(exam):
	check_office()
	if frappe.db.exists(SHEET, {"exam": exam}):
		frappe.throw(_("Marks have been entered for this exam, so it can't be removed."))
	frappe.delete_doc(EXAM, exam, ignore_permissions=True)
	return results_page()


@frappe.whitelist(methods=["POST"])
def publish(exam, published=1):
	"""Show an exam's results to parents (and stop teachers changing them), or take them back."""
	check_office()
	get_exam(exam)
	frappe.db.set_value(EXAM, exam, "published", 1 if cint(published) else 0)
	return results_page()


# --- classes ------------------------------------------------------------------------------------


def year_classes(year=None) -> list[dict]:
	"""The year's Grade 1 to 10 classes (Montessori classes have no report cards here)."""
	year = year or current_year()
	rows = frappe.get_all(
		"Student Group",
		filters={"academic_year": year or "", "group_based_on": "Batch", "disabled": 0, **INTERNATIONAL},
		fields=["name", "program", CLASS_TEACHER_FIELD],
	)
	out = []
	for r in rows:
		m = re.match(r"Grade (\d+)$", r.program or "")
		if not m:
			continue
		out.append(
			{
				"student_group": r.name,
				"label": short_label(r.name),
				"grade": int(m[1]),
				"mine": r.get(CLASS_TEACHER_FIELD) == frappe.session.user,
			}
		)
	out.sort(key=lambda c: natural_key(c["label"]))
	return out


def students_of(student_group) -> list[dict]:
	rows = class_students(student_group)
	numbers = dict(
		frappe.get_all(
			"Student",
			filters={"name": ["in", [r.student for r in rows] or [""]]},
			fields=["name", "admission_number"],
			as_list=True,
		)
	)
	return [
		{
			"student": r.student,
			"name": r.student_name,
			"roll": r.roll or "",
			"admission": numbers.get(r.student) or "",
		}
		for r in rows
	]


# --- marks entry (/marks) -----------------------------------------------------------------------


@frappe.whitelist()
def marks_page():
	check_teacher()
	setup_year()
	year = current_year()
	return {
		"name": frappe.db.get_value("User", frappe.session.user, "full_name"),
		"year": year,
		"office": is_office(),
		"exams": year_exams(year),
		"classes": year_classes(year),
		"subjects": {g: SUBJECTS[g] for g in GRADES},
		"activities": {g: activities_of(g) for g in GRADES},
		"activity_grades": ACTIVITY_GRADES,
		"traits": TRAITS,
		"ratings": RATINGS,
		"terms": TERMS,
	}


def activities_of(grade) -> tuple:
	return ACTIVITIES_SENIOR if grade and grade >= 8 else ACTIVITIES_JUNIOR


def check_sheet(exam, student_group, subject) -> tuple[dict, int]:
	check_teacher()
	e = get_exam(exam)
	grade = grade_of_group(student_group)
	if grade not in e["grades"]:
		frappe.throw(_("{0} doesn't write {1}.").format(short_label(student_group), e["title"]))
	if subject not in SUBJECTS[grade]:
		frappe.throw(_("{0} isn't a Grade {1} subject.").format(subject, grade))
	return e, grade


def sheet_name(exam, student_group, subject):
	return frappe.db.get_value(
		SHEET, {"exam": exam, "student_group": student_group, "subject": subject}, "name"
	)


@frappe.whitelist()
def get_sheet(exam, student_group, subject):
	"""The class's marks in the subject, with what has been entered in the exam's other subjects."""
	e, grade = check_sheet(exam, student_group, subject)
	name = sheet_name(exam, student_group, subject)
	marks = {}
	if name:
		for r in frappe.get_all(
			"Exam Mark", filters={"parent": name, "parenttype": SHEET}, fields=["student", "marks", "absent"]
		):
			marks[r.student] = ABSENT if r.absent else fmt(r.marks)
	entered = dict(
		frappe.db.sql(
			f"""select s.subject, count(m.name) from `tab{SHEET}` s
			left join `tabExam Mark` m on m.parent = s.name and m.parenttype = %s
			where s.exam = %s and s.student_group = %s group by s.subject""",
			(SHEET, exam, student_group),
		)
	)
	who = None
	if name:
		modified_by = frappe.db.get_value(SHEET, name, "modified_by")
		who = frappe.db.get_value("User", modified_by, "full_name")
	return {
		"exam": e,
		"student_group": student_group,
		"label": short_label(student_group),
		"subject": subject,
		"students": [s | {"marks": marks.get(s["student"], "")} for s in students_of(student_group)],
		"locked": e["published"] and not is_office(),
		"entered": {s: entered.get(s, 0) for s in SUBJECTS[grade]},
		"saved_by": who,
	}


def fmt(value) -> str:
	if value is None:
		return ""
	value = flt(value, 1)
	return str(int(value)) if value == int(value) else str(value)


@frappe.whitelist(methods=["POST"])
def save_sheet(exam, student_group, subject, marks):
	"""Save one class's marks in one subject: {student: "45" | "AB" | ""}."""
	e, _grade = check_sheet(exam, student_group, subject)
	if e["published"] and not is_office():
		frappe.throw(
			_("The results of {0} are published; ask the office to change a mark.").format(e["title"])
		)
	marks = frappe.parse_json(marks) if isinstance(marks, str) else marks or {}
	students = {s["student"]: s for s in students_of(student_group)}
	rows, wrong = [], []
	for student, value in marks.items():
		if student not in students:
			continue
		text = str(value if value is not None else "").strip().upper()
		if not text:
			continue
		if text in (ABSENT, "A", "ABSENT"):
			rows.append({"student": student, "student_name": students[student]["name"], "absent": 1})
			continue
		try:
			number = float(text)
		except ValueError:
			wrong.append(students[student]["name"])
			continue
		if number < 0 or number > e["max"] or round(number * 2) != number * 2:
			wrong.append(students[student]["name"])
			continue
		rows.append({"student": student, "student_name": students[student]["name"], "marks": number})
	if wrong:
		frappe.throw(
			_(
				"Please check the marks of {0}: a number from 0 to {1} (halves are fine), or AB if absent."
			).format(", ".join(wrong[:5]) + (" …" if len(wrong) > 5 else ""), e["max"])
		)
	name = sheet_name(exam, student_group, subject)
	doc = frappe.get_doc(SHEET, name) if name else frappe.new_doc(SHEET)
	doc.update({"exam": exam, "student_group": student_group, "subject": subject})
	doc.set("marks", rows)
	doc.flags.ignore_permissions = True
	doc.save()
	return get_sheet(exam, student_group, subject)


# --- the class teacher's term review (/marks) -------------------------------------------------------


@frappe.whitelist()
def get_reviews(student_group, term):
	check_review(student_group)
	if term not in TERMS:
		frappe.throw(_("Choose the term."))
	grade = grade_of_group(student_group)
	saved = {r["student"]: r for r in reviews_of(student_group, term)}
	return {
		"student_group": student_group,
		"label": short_label(student_group),
		"term": term,
		"activities": activities_of(grade),
		"students": [
			s
			| {
				"activities": saved.get(s["student"], {}).get("activities", {}),
				"traits": saved.get(s["student"], {}).get("traits", {}),
				"remarks": saved.get(s["student"], {}).get("remarks", ""),
			}
			for s in students_of(student_group)
		],
	}


def reviews_of(student_group, term, students=None) -> list[dict]:
	year = frappe.db.get_value("Student Group", student_group, "academic_year")
	students = students or [s["student"] for s in students_of(student_group)]
	rows = frappe.get_all(
		REVIEW,
		filters={"student": ["in", students or [""]], "academic_year": year, "term": term},
		fields=["name", "student", "activities", "traits", "remarks"],
	)
	return [
		{
			"name": r.name,
			"student": r.student,
			"activities": loads(r.activities),
			"traits": loads(r.traits),
			"remarks": r.remarks or "",
		}
		for r in rows
	]


def loads(text) -> dict:
	try:
		value = json.loads(text or "{}")
	except ValueError:
		return {}
	return value if isinstance(value, dict) else {}


@frappe.whitelist(methods=["POST"])
def save_reviews(student_group, term, reviews):
	"""{student: {"activities": {activity: grade}, "traits": {trait: rating}, "remarks": "…"}}."""
	check_review(student_group)
	if term not in TERMS:
		frappe.throw(_("Choose the term."))
	reviews = frappe.parse_json(reviews) if isinstance(reviews, str) else reviews or {}
	year = frappe.db.get_value("Student Group", student_group, "academic_year")
	activities = activities_of(grade_of_group(student_group))
	students = {s["student"] for s in students_of(student_group)}
	saved = {r["student"]: r["name"] for r in reviews_of(student_group, term)}
	for student, review in reviews.items():
		if student not in students or not isinstance(review, dict):
			continue
		chosen = {
			a: g
			for a, g in (review.get("activities") or {}).items()
			if a in activities and g in ACTIVITY_GRADES
		}
		rated = {t: r for t, r in (review.get("traits") or {}).items() if t in TRAITS and r in RATINGS}
		remarks = clean(review.get("remarks"), 600)
		if not (chosen or rated or remarks or student in saved):
			continue
		doc = frappe.get_doc(REVIEW, saved[student]) if student in saved else frappe.new_doc(REVIEW)
		doc.update(
			{
				"student": student,
				"student_group": student_group,
				"academic_year": year,
				"term": term,
				"activities": json.dumps(chosen),
				"traits": json.dumps(rated),
				"remarks": remarks or None,
			}
		)
		doc.flags.ignore_permissions = True
		doc.save()
	return get_reviews(student_group, term)


def clean(value, most) -> str:
	return re.sub(r"\s+", " ", str(value or "")).strip()[:most]


# --- working out the results ----------------------------------------------------------------------


def grade_for(percentage) -> str:
	if percentage is None:
		return ""
	return next(g for lowest, g in GRADING_SCALE if percentage >= lowest - 1e-9)


def percent(secured, most):
	return round(secured * 100 / most, 2) if most else None


def class_marks(student_group, exams) -> dict:
	"""{(exam, subject, student): marks or ABSENT} for the class."""
	out = {}
	for r in frappe.db.sql(
		f"""select s.exam, s.subject, m.student, m.marks, m.absent from `tab{SHEET}` s
		join `tabExam Mark` m on m.parent = s.name and m.parenttype = %s
		where s.student_group = %s and s.exam in %s""",
		(SHEET, student_group, tuple(e["exam"] for e in exams) or ("",)),
		as_dict=True,
	):
		out[(r.exam, r.subject, r.student)] = ABSENT if r.absent else flt(r.marks)
	return out


def results(student_group, exams, only=None) -> list[dict]:
	"""Each child's marks in these exams (one exam's statement, or a term's report): per subject the
	marks in each exam, the total, percentage and grade; and the overall total, percentage and grade.
	A subject a child has no marks in for any of the exams is left off their report."""
	grade = grade_of_group(student_group)
	marks = class_marks(student_group, exams)
	out = []
	for s in students_of(student_group):
		if only and s["student"] not in only:
			continue
		subjects, secured, most = [], 0.0, 0
		for subject in SUBJECTS.get(grade, []):
			cells, sub_secured, sub_most = [], 0.0, 0
			for e in exams:
				value = marks.get((e["exam"], subject, s["student"]))
				if value is None:
					cells.append({"exam": e["exam"], "max": e["max"], "marks": None})
					continue
				cells.append({"exam": e["exam"], "max": e["max"], "marks": value})
				sub_most += e["max"]
				sub_secured += 0 if value == ABSENT else value
			if not sub_most:
				continue
			p = percent(sub_secured, sub_most)
			subjects.append(
				{
					"subject": subject,
					"cells": [
						c | {"text": fmt(c["marks"]) if c["marks"] != ABSENT else ABSENT} for c in cells
					],
					"secured": sub_secured,
					"max": sub_most,
					"percentage": p,
					"grade": grade_for(p),
				}
			)
			secured += sub_secured
			most += sub_most
		p = percent(secured, most)
		out.append(
			s
			| {
				"subjects": subjects,
				"secured": secured,
				"secured_text": fmt(secured),
				"max": most,
				"percentage": p,
				"percentage_text": f"{p:.2f}".rstrip("0").rstrip(".") + "%" if p is not None else "",
				"grade": grade_for(p),
			}
		)
	return out


def term_dates(year, term) -> tuple:
	start, end = frappe.db.get_value("Academic Year", year, ["year_start_date", "year_end_date"])
	start, end = getdate(start), getdate(end)
	split = getdate(
		f"{start.year if start.month < TERM_II_STARTS else start.year + 1}-{TERM_II_STARTS:02d}-01"
	)
	return (start, add_days(split, -1)) if term == TERMS[0] else (split, end)


def attendance(students, year, term) -> dict:
	"""{student: (days present, days marked)} in the term, up to today."""
	start, end = term_dates(year, term)
	end = min(end, getdate(today()))
	out = {}
	if start > end or not students:
		return out
	for r in frappe.db.sql(
		"""select student, sum(status = 'Present') as present, count(*) as marked
		from `tabStudent Attendance` where docstatus = 1 and student in %s and date between %s and %s
		group by student""",
		(tuple(students), start, end),
		as_dict=True,
	):
		out[r.student] = (cint(r.present), cint(r.marked))
	return out


def attendance_text(days) -> str:
	if not days or not days[1]:
		return ""
	present, marked = days
	return f"{present} / {marked} days ({round(present * 100 / marked)}%)"


# --- results and printing (/report-cards, /report-card) ---------------------------------------------


@frappe.whitelist()
def results_page(student_group=None, exam=None, term=None):
	"""The classes and exams; with a class and an exam (or term), each child's total and grade and how
	far marks entry has got."""
	check_teacher()
	setup_year()
	year = current_year()
	classes = [c for c in year_classes(year) if is_office() or c["mine"]]
	page = {
		"year": year,
		"office": is_office(),
		"exams": year_exams(year),
		"classes": classes,
		"kinds": KINDS,
		"terms": TERMS,
		"grades": GRADES,
		"scale": [{"from": lowest, "grade": g} for lowest, g in GRADING_SCALE],
	}
	if not student_group:
		return page
	if student_group not in {c["student_group"] for c in classes}:
		check_results(student_group)
	grade = grade_of_group(student_group)
	if exam:
		chosen = [get_exam(exam)]
	elif term in TERMS:
		chosen = term_exams(student_group, term)
	else:
		return page
	if not chosen or grade not in chosen[0]["grades"]:
		frappe.throw(_("{0} doesn't write that exam.").format(short_label(student_group)))
	rows = results(student_group, chosen)
	filled = frappe.db.sql(
		f"""select s.exam, s.subject, count(m.name) from `tab{SHEET}` s
		join `tabExam Mark` m on m.parent = s.name and m.parenttype = %s
		where s.student_group = %s and s.exam in %s group by s.exam, s.subject""",
		(SHEET, student_group, tuple(e["exam"] for e in chosen)),
	)
	entered = {(e, s): n for e, s, n in filled}
	reviews = len(reviews_of(student_group, term)) if term else None
	page["shown"] = {
		"student_group": student_group,
		"label": short_label(student_group),
		"exam": exam,
		"term": term,
		"exams": chosen,
		"strength": len(rows),
		"progress": [
			{"subject": s, "entered": [entered.get((e["exam"], s), 0) for e in chosen]}
			for s in SUBJECTS[grade]
		],
		"reviews": reviews,
		"students": [
			{k: r[k] for k in ("student", "name", "roll", "secured_text", "max", "percentage_text", "grade")}
			for r in rows
		],
	}
	return page


def print_context(student_group=None, exam=None, term=None, student=None) -> dict:
	"""Everything /report-card prints: one class's report cards, or one child's."""
	if student and not student_group:
		student_group = child_class(student, exam, term)
	if not student_group:
		frappe.throw(_("Choose the class."))
	guardian = viewer_is_parent_of(student) if student else False
	if not guardian:
		check_results(student_group)
	year = frappe.db.get_value("Student Group", student_group, "academic_year")
	if exam:
		e = get_exam(exam)
		exams, term = [e], e["term"]
		if guardian and not e["published"]:
			frappe.throw(_("These results aren't out yet."), frappe.PermissionError)
	elif term in TERMS:
		exams = term_exams(student_group, term)
		if guardian and not term_published(exams):
			frappe.throw(_("This term's report isn't out yet."), frappe.PermissionError)
	else:
		frappe.throw(_("Choose the exam or the term."))
	if not exams:
		frappe.throw(_("{0} has no exams in {1}.").format(short_label(student_group), term))
	rows = results(student_group, exams, only={student} if student else None)
	ids = [r["student"] for r in rows]
	days = attendance(ids, year, term)
	reviews = {r["student"]: r for r in reviews_of(student_group, term, ids)} if not exam else {}
	grade = grade_of_group(student_group)
	section = short_label(student_group).rsplit("-", 1)[-1]
	teacher = frappe.db.get_value("Student Group", student_group, CLASS_TEACHER_FIELD)
	return {
		"kind": "exam" if exam else "term",
		"title": exams[0]["title"] if exam else f"{term} Report",
		"year": year,
		"term": term,
		"exams": exams,
		"grade": grade,
		"grade_roman": ROMAN.get(grade, str(grade)),
		"section": section,
		"label": short_label(student_group),
		"class_teacher": frappe.db.get_value("User", teacher, "full_name") if teacher else "",
		"activities": activities_of(grade),
		"traits": TRAITS,
		"ratings": RATINGS,
		"scale": scale_rows(),
		"students": [
			r
			| {
				"attendance": attendance_text(days.get(r["student"])),
				"review": reviews.get(r["student"], {}),
			}
			for r in rows
		],
		"back": "/parent" if guardian else f"/report-cards?class={student_group}",
	}


ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI", 7: "VII", 8: "VIII", 9: "IX", 10: "X"}


def scale_rows() -> list[dict]:
	out, upper = [], 100
	for lowest, g in GRADING_SCALE:
		out.append({"range": f"{lowest}\u2013{upper}" if lowest else f"Below {upper + 1}", "grade": g})
		upper = lowest - 1
	return out


def term_published(exams) -> bool:
	"""A term's report is out once its last exam (the Terminal Examination) is published."""
	return bool(exams) and exams[-1]["published"]


def child_class(student, exam=None, term=None) -> str | None:
	"""The child's class in the exam's (or this) year."""
	year = frappe.db.get_value(EXAM, exam, "academic_year") if exam else current_year()
	return (
		frappe.db.sql(
			"""select g.name from `tabStudent Group` g join `tabStudent Group Student` s on s.parent = g.name
		where s.student = %s and s.active = 1 and g.academic_year = %s and g.group_based_on = 'Batch'
		and g.disabled = 0 and ifnull(g.gd_branch, '') = '' limit 1""",
			(student, year or ""),
		)[0][0]
		if frappe.db.exists("Student", student)
		else None
	)


def viewer_is_parent_of(student) -> bool:
	if is_teacher():
		return False
	from education.education.api import get_guardians_for_user

	from greendot.parent_home import current_children

	children = current_children(get_guardians_for_user(frappe.session.user))
	return student in {c["name"] for c in children}


# --- parents (/parent) --------------------------------------------------------------------------------


def for_parent(student) -> list[dict]:
	"""The child's published results this year, newest first: each exam, then each term report."""
	student_group = child_class(student)
	if not student_group:
		return []
	grade = grade_of_group(student_group)
	exams = [
		e
		for e in year_exams(frappe.db.get_value("Student Group", student_group, "academic_year"))
		if grade in e["grades"]
	]
	shown = [e for e in exams if e["published"]]
	if not shown:
		return []
	out = []
	for e in shown:
		r = results(student_group, [e], only={student})
		if r and r[0]["max"]:
			out.append(
				{
					"title": e["title"],
					"percentage": r[0]["percentage_text"],
					"grade": r[0]["grade"],
					"url": f"/report-card?student={student}&exam={e['exam']}",
				}
			)
	for term in TERMS:
		in_term = [e for e in exams if e["term"] == term]
		if term_published(in_term):
			r = results(student_group, in_term, only={student})
			if r and r[0]["max"]:
				out.append(
					{
						"title": f"{term} report",
						"percentage": r[0]["percentage_text"],
						"grade": r[0]["grade"],
						"url": f"/report-card?student={student}&term={term.replace(' ', '+')}",
					}
				)
	return list(reversed(out))
