# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Changes to other apps' doctypes, made through hooks.override_doctype_class."""

import frappe
from education.education.doctype.student_attendance.student_attendance import StudentAttendance
from erpnext.setup.doctype.holiday_list.holiday_list import is_holiday
from frappe import _
from frappe.utils import formatdate

from greendot.attendance import student_company


class GreenDotStudentAttendance(StudentAttendance):
	"""A Green Dot Montessori child's attendance is checked against Montessori's own holiday list, not
	the International School's (their holidays differ by a day here and there)."""

	def validate_is_holiday(self):
		company = student_company(self.student)
		if not company:
			return super().validate_is_holiday()
		holiday_list = frappe.get_cached_value("Company", company, "default_holiday_list")
		if holiday_list and is_holiday(holiday_list, self.date):
			frappe.throw(
				_("Attendance cannot be marked for {0} as it is a holiday.").format(
					frappe.bold(formatdate(self.date))
				)
			)
