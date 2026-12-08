# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""School events made before Green Dot Montessori joined were the International School's."""

import frappe


def execute():
	frappe.db.sql("update `tabSchool Event` set school = 'International School' where ifnull(school, '') = ''")
