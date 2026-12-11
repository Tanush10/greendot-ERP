app_name = "greendot"
app_title = "Green Dot"
app_publisher = "Green Dot International School"
app_description = "Custom ERP app for Green Dot International School (Frappe Education + ERPNext)"
app_email = "tanushreddy10@gmail.com"
app_license = "mit"

# Apps
# ------------------

# Green Dot runs on Frappe Education, which itself requires ERPNext.
required_apps = ["erpnext", "education"]

# A Green Dot tile on the desk's apps screen, back to the school's own pages.
add_to_apps_screen = [
	{
		"name": "greendot",
		"logo": "/assets/greendot/images/icon-180.png",
		"title": "Green Dot",
		"route": "/overview",
		# only for those who can open it: Frappe sends a login to the only app it lists, so without
		# this teachers would land on the overview instead of their class register
		"has_permission": "greendot.dashboard.can_open_overview",
	}
]

# The dock, the rail down the left of the desk, is a document rather than a hook. Author it in
# Manage Dock on a developer-mode site and press Export to App, and it is written to
# `greendot/dock/greendot/greendot.json` for git to carry. An app that ships none has no
# rail: its sidebar gets a switcher in the header instead.
#
# A companion app, one that extends a host app rather than standing on its own, says so with
# `mount_on` on that same record, and its entries are appended to the host's rail. Mounting keeps
# the companion off the apps screen, so it takes precedence over any add_to_apps_screen above.

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/greendot/css/greendot.css"
# app_include_js = "/assets/greendot/js/greendot.js"

# include js, css files in header of web template
# web_include_css = "/assets/greendot/css/greendot.css"
# web_include_js = "/assets/greendot/js/greendot.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "greendot/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_kanban_js = {"doctype" : "public/js/doctype_kanban.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "greendot/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# The office and the principal land on the school overview (also where the logo goes), teachers on
# their class register and parents on their children's page.
get_website_user_home_page = "greendot.dashboard.home_page"

# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# automatically load and sync documents of this doctype from downstream apps
# importable_doctypes = [doctype_1]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "greendot.utils.jinja_methods",
# 	"filters": "greendot.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "greendot.install.before_install"
# Phone logins, the Teacher role and the Class Teacher field (see install.py). Safe to repeat.
after_install = "greendot.install.after_install"
after_migrate = ["greendot.install.after_migrate"]

# Uninstallation
# ------------

# before_uninstall = "greendot.uninstall.before_uninstall"
# after_uninstall = "greendot.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "greendot.utils.before_app_install"
# after_app_install = "greendot.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "greendot.utils.before_app_uninstall"
# after_app_uninstall = "greendot.utils.after_app_uninstall"

# Build
# ------------------
# To hook into the build process

# after_build = "greendot.build.after_build"

# To hook into the build process of other apps
# The list of apps being built is passed as an argument

# after_app_build = "greendot.build.after_app_build"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "greendot.notifications.get_notification_config"

# Awesome Bar
# -----------
# Extra search results: list of dicts with label, description, route, index.
# route: ["List", "ToDo"], "/desk/docs/some/page", or "https://example.com"
# awesomebar_search = ["greendot.search.awesomebar_results"]

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# Frappe's daily log clean-up (Log Settings) deletes these after the days given: the record of
# each message sent to parents is kept for a school year.
default_log_clearing_doctypes = {
	"Parent Message": 365,
}

scheduler_events = {
	"cron": {
		"*/10 * * * *": ["greendot.leads.scheduled"],
		# WhatsApp: queued messages that are due (retries, ones waiting for 8 am), then the
		# automatic absence messages, birthday wishes and fee reminders once their time comes
		"* * * * *": ["greendot.whatsapp.send_queued"],
		"*/5 * * * *": ["greendot.whatsapp_auto.run"],
		# the ERP's own health checks, alerts and daily summary (greendot.health)
		"23 * * * *": ["greendot.health.run_checks"],
	},
}

doc_events = {
	"WhatsApp Settings": {"validate": "greendot.whatsapp.on_settings_save"},
	"Health Check Settings": {"validate": "greendot.health.on_settings_save"},
	"School Notice": {"after_insert": "greendot.whatsapp_auto.notice_posted_hook"},
	"Montessori Circular": {"after_insert": "greendot.whatsapp_auto.circular_posted_hook"},
}

# scheduler_events = {
# 	"all": [
# 		"greendot.tasks.all"
# 	],
# 	"daily": [
# 		"greendot.tasks.daily"
# 	],
# 	"hourly": [
# 		"greendot.tasks.hourly"
# 	],
# 	"weekly": [
# 		"greendot.tasks.weekly"
# 	],
# 	"monthly": [
# 		"greendot.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "greendot.install.before_tests"

# Extend DocType Class
# ------------------------------
#
# Specify custom mixins to extend the standard doctype controller.
# extend_doctype_class = {
# 	"Task": "greendot.custom.task.CustomTaskMixin"
# }

# Overriding Methods
# ------------------------------
#
# A Montessori child's attendance follows Green Dot Montessori's own holiday list (overrides.py).
override_doctype_class = {
	"Student Attendance": "greendot.overrides.GreenDotStudentAttendance",
}

# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "greendot.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "greendot.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["greendot.utils.before_request"]
# after_request = ["greendot.utils.after_request"]

# Job Events
# ----------
# before_job = ["greendot.utils.before_job"]
# after_job = ["greendot.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"greendot.auth.validate"
# ]

# on_social_login = "greendot.auth.on_social_login"

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

# Login
# -----
# Tidy a typed mobile number ("+91 99005 78320") into the stored 10 digits before Frappe looks it up.
before_login = ["greendot.logins.tidy_login_mobile"]

# Permissions
# -----------
# Teachers may read only the classes they are class teacher of (see attendance.py).
# Parents may read only their own children's invoices, homework and notices (see parent_portal.py).
has_permission = {
	"Student Group": "greendot.attendance.student_group_permission",
	"Sales Invoice": "greendot.parent_portal.invoice_permission",
	"Homework": "greendot.parent_portal.homework_permission",
	"School Notice": "greendot.parent_portal.notice_permission",
}
permission_query_conditions = {
	"Student Group": "greendot.attendance.student_group_query",
	"Sales Invoice": "greendot.parent_portal.invoice_query",
	"Homework": "greendot.parent_portal.homework_query",
	"School Notice": "greendot.parent_portal.notice_query",
}
