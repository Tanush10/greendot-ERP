# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""Birthday wishes were logged as "Birthday Wish"; they now sit in Parent Message with absence messages
and fee reminders. Copy them across, keeping who sent each and when, and remove the old doctype."""

import frappe

OLD = "Birthday Wish"


def execute():
	if frappe.db.table_exists(OLD):
		for r in frappe.db.sql(
			f"select name, student, student_name, birthday, mobile, owner, creation from `tab{OLD}`",
			as_dict=True,
		):
			if frappe.db.exists("Parent Message", r.name):
				continue
			doc = frappe.new_doc("Parent Message")
			doc.update(
				{
					"name": r.name,
					"kind": "Birthday",
					"student": r.student,
					"student_name": r.student_name,
					"day": r.birthday,
					"mobile": r.mobile,
					"owner": r.owner,
					"modified_by": r.owner,
					"creation": r.creation,
					"modified": r.creation,
				}
			)
			doc.db_insert()
	frappe.delete_doc("DocType", OLD, force=True, ignore_missing=True)
	frappe.db.sql_ddl(f"drop table if exists `tab{OLD}`")
