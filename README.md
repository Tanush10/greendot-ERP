## Green Dot

Custom Frappe app for the Green Dot International School ERP. The ERP runs on Frappe Education and ERPNext
(version-16), replacing Entab CampusCare.

**Every Green Dot customisation lives in this app**: report card formats, Montessori reports, parent portal
pages, and the integrations (lead capture, WhatsApp, payment gateway, health checks). Never edit the core
apps (frappe, erpnext, education, hrms); upgrades would overwrite the change.

### Requirements

| App | Branch |
| --- | --- |
| frappe | version-16 (Python 3.14, Node 24) |
| erpnext | version-16 |
| hrms | version-16 |
| education | version-16 |

### Local development

You need Docker. Everything else runs in containers.

```bash
cd dev
docker compose up -d
docker compose exec frappe bash /workspace/greendot/dev/setup.sh   # first time only, ~20 min
docker compose exec frappe bash -c "cd frappe-bench && bench start"
```

Open http://greendot.localhost:8000 (or http://localhost:8000) and log in as `Administrator` / `admin`.

This repo is mounted into the bench as `apps/greendot`, so edits on your machine show up immediately.
To get a shell in the bench: `docker compose exec frappe bash`, then `cd frappe-bench`.

If `bench start` stops at once with `EADDRINUSE` (port 9000 or 8000 already in use), an earlier
server is still running inside the container; closing its Terminal window doesn't always stop it.
`docker compose restart frappe` clears it (nothing is lost), then run `bench start` again.

### School structure

Green Dot's classes and sections live in `greendot/school_structure.py`, matching Entab's class list for
2026-27: five Montessori classes (M-0 Butterfly, M-1 Caterpillar, M-2 Sapling, M-3 Seedling, M-4 Flower)
and Grade 1 A–E down to Grade 10 A, 34 sections in all. Classes are Programs, sections are Student Batch Names, and each section gets one Student Group per
academic year, named like `M-1 Caterpillar (2026-27)` or `Grade 5-A (2026-27)`. After creating a new
Academic Year, run:

```bash
bench --site greendot.localhost execute greendot.school_structure.create_school_structure --kwargs '{"academic_year": "2027-28"}'
```

It only adds what is missing. On Frappe Cloud, as a System Manager, in the browser console:
`frappe.call("greendot.school_structure.setup_school_structure", {academic_year: "2027-28"})`.

### Demo data (Phase 1 prototype)

On a fresh site, load one dummy class, Grade 5-A (2026-27), inside the full school structure. The loader runs the setup wizard for the school, admits
applicants, generates Term 1 fee invoices, records payments, marks two weeks of attendance, and makes a class teacher
login and a parent login. It prints both logins' mobile numbers and temporary passwords at the end:

```bash
bench --site greendot.localhost execute greendot.demo.setup_demo
```

To start over, drop the site and run `setup.sh` again, which recreates it:

```bash
bench drop-site greendot.localhost --db-root-username root --db-root-password 123 --no-backup --force
```

All names, emails (`@example.com`) and phone numbers are fake. Never run the demo on a production site.

### Attendance

Class teachers mark attendance on their phone at **`/attendance`**. After logging in with their
mobile number they land straight on their class: everyone starts as present, they tap **A** (absent)
or **L** (leave) for the others, and save. They can fix the last 7 days; older days go through the office.

To make someone a class teacher, give their login the **Teacher** role and pick them in the
**Class Teacher** field of their class (Student Group, for example `Grade 5-A (2026-27)`).
A teacher sees only their own class.

Office staff (Academics User, Education Manager or System Manager) open the same page to see every
class, which ones are not marked yet, and to mark or correct any class on any day.

### Logins

Staff and parents log in with their **mobile number** and a password, not an email address
(`greendot/logins.py`). The number can be typed any way (`9900578320`, `+91 99005 78320`,
`099005-78320`); it is tidied to 10 digits before Frappe looks it up.

Frappe needs an email for every user, so each phone login gets a stand-in address,
`<number>@greendot.invalid`, which nobody types and which can never receive mail. That also means
"Forgot password" can't work for these users; the office resets passwords instead (below).

**Staff logins page, `/staff-logins`** (System Managers only):

1. Upload Entab's staff export as it comes out (CSV; Teaching and Non Teaching files together), with
   no editing. Every active teacher (Status `Y`) with a mobile number gets a login with the Teacher
   role. Inactive staff, non-teaching staff and anyone without a mobile number are left out and listed.
2. The page shows a preview; **Create logins** then shows each new login's temporary password once,
   to print as slips or download. Uploading the same file again is safe.
3. **Class teachers**: pick each of the 34 classes' teacher from a dropdown; it saves at once.

Optional extra columns, if ever needed: **Role** (Office, Accountant, Principal, Coordinator or
Teacher) gives a non-teaching person a login, and **Class Teacher Of** (`5A`, `Grade 5-A`,
`Caterpillar`…) sets class teachers from the file instead of the dropdowns.

The same page resets a forgotten password: type the mobile number and it gives a new temporary one.
For a parent who has never logged in, the same box makes their first login.
For parents, the office normally uses the [login slips](#parent-login-slips) page instead.

### Student import

**`/student-import`** (System Managers only) brings students across from Entab
(`greendot/student_import.py`). Entab exports one class at a time as CSV (columns Adm No, Roll No,
Student Name, Class, Date Of Birth, SMSNo, Gender, Status); upload all the class files at once.

- Each current student becomes a Student with their admission number, enrolled in this year's class
  and listed in the class with a roll number. Entab's roll numbers are kept when the whole class has
  them; otherwise (most Montessori classes) the class is numbered alphabetically.
- Students who left (TC, Dropout) become disabled Students, with the reason and their last class.
- Each parent mobile number becomes one Guardian shared by brothers and sisters, named
  "Parent of …" until Parents from Entab (below) brings the real names. Parents get a login on
  request: the office types their number in the password box on `/staff-logins`, which makes the
  login the first time.
- Entab's `30-12-1899` means no date of birth; those are left blank and listed for the office.

The preview changes nothing. The import runs in the background (about a minute for the whole school)
and is safe to run again: admission numbers already imported are skipped.

### Parents from Entab

**`/parent-import`** (System Managers only) brings each father and mother across from Entab
(`greendot/parent_import.py`), after the students are in. In Entab, export the **Student List** for
the whole school to Excel with the columns Adm No, Father, Father Mobile No, Mother, MMobile,
Communication No., Email ID, Address (or Residence Address), DOB and DOA.

- Each father and mother becomes a Guardian of their own, one per mobile number, shared by brothers
  and sisters. Where Entab spells a parent differently for different children, the spelling used
  most is kept. A parent without a mobile is added by name, once per family.
- A "Parent of …" stand-in whose number is the father's or the mother's becomes that parent: renamed,
  with its login (and the login's name) kept. One whose number is neither stays linked, and first,
  so messages still go where Entab sends them; the preview lists those children for the office.
- Nothing is unlinked. Parents the office has already named keep their names. Each child's links get
  Father or Mother as that child's row says.
- The child gets the date they joined (DOA), replacing the 1 April estimate from the class lists
  (not a date the office typed in), and the address split into lines, city and PIN code where none
  is saved. Dates of birth are filled only where none is saved. An email goes to the parent whose
  name is in it, or the father.
- For children who have left, the TC number Entab gave them is saved (where none is saved yet), so
  new transfer certificates carry on from Entab's last number.
- Aadhaar numbers, religion, caste, category and nationality are not brought over.

The preview lists what needs a look: the same number for both parents, a number that is a father's for
one child and a mother's for another, numbers that aren't mobiles, spelling differences. The import
runs in the background (under a minute) and can be run again with a newer list: what is already here
is left as it is, and a second upload of the same list finds nothing to do.

### Logo and colours

The school's logo is `greendot/public/images/logo.png` (served at `/assets/greendot/images/logo.png`);
the green dot alone is the browser-tab icon (`favicon.png`, `icon-180.png` for phones). The pages'
green is the logo's, `#007945`, set once in `templates/includes/greendot_style.html` (the fee receipt
has its own copy for printing). On every migrate, `install.brand_site` fills in Website Settings
(app name, logo, splash image, favicon, navbar brand), so the login page and the back office show
the logo too; settings someone has already chosen there are left alone.

### Parents' page

Parents log in with their mobile number and land on **`/parent`** (`greendot/parent_home.py`,
`greendot/www/parent.html`), a page made for phones in the school's green. For each child it shows:

- the child's class, roll number and admission number, and today's attendance;
- the month's attendance as a calendar (present, absent, leave, holidays), with the percentage and
  earlier months of this school year;
- fees: the amount due (red once overdue), and each bill with its breakdown, payments received,
  what is left to pay and a link to the invoice.

Brothers and sisters are one tap apart. A parent sees only their own children: a link naming any
other student shows their own child instead. A teacher who is also a parent gets a link between
`/parent` and `/attendance`. There is no Pay button yet; it comes with the payment gateway.

Frappe Education's own portal (`/edu-portal`) still works. Parents (the Guardian role) may read
invoices only for their own children: `greendot/parent_portal.py` narrows the access that
`install.py` gives them, and staff whose roles already read invoices are unaffected.

### Homework and notices

Teachers set homework from their phone at **`/homework`** (`greendot/homework.py`): pick the class
(their own class is already chosen), the subject, what to do and when it is due, and add a photo of
the worksheet or a PDF if there is one. The same homework can go to several classes at once. Any
teacher may post to any class, since subject teachers teach classes that aren't theirs. Teachers can
delete what they posted; the office can delete anything.

The office posts notices at **`/notices`** (`greendot/notices.py`), to the whole school or to chosen
classes, with an optional circular (photo or PDF). A notice shows for two weeks unless the office
picks another date. Only office staff (System Manager, Academics User, Education Manager) can post
notices. "Whole school" means the International School: Green Dot Montessori's families get their
own school's circulars instead (see Green Dot Montessori below).

Parents see both at the top of `/parent`: notices for their child's class and the whole school, and
homework given in the last week or not yet due. Photos are shrunk on the phone before they are sent,
and files are private, so only parents of that class (and staff) can open them. Both are ordinary
record types in Desk too (**Homework**, **School Notice**), so the office can search or correct them
there.

### Fee counter

The accounts office takes fees at **`/fee-counter`** (`greendot/fee_counter.py`); it needs the Accounts
User role (the staff import's `Accountant`), Accounts Manager or System Manager.

1. Find the student by name, admission number or a parent's mobile. Brothers and sisters are linked
   from each other.
2. Tick the bills being paid (all are ticked), check the amount, and choose **Cash**, **Cheque**
   (number, date and bank), **UPI** (the UTR) or **Online** (net banking, NEFT or card: the
   transaction ID). A smaller amount is a part payment and pays the oldest bill first.
3. **Print receipt.** The receipt (`/fee-receipt`) shows the bill's fee heads (tuition separately,
   which parents need for the income-tax deduction), the amount in words, how it was paid and what is
   still due.

Each payment is an ordinary ERPNext **Payment Entry** against the student's bills, and its number is
the receipt number. The page also shows the day's collection with totals by mode, for the evening
cash count; pick a date to see another day. A bounced cheque or a mistake is cancelled in Desk by the
Accounts Manager (Payment Entry → Cancel); the receipt then prints as cancelled. Parents open their
own receipts from the fees on `/parent`. Green Dot Montessori uses the same counter at
`/fee-counter?school=montessori` (see Green Dot Montessori below).

Setup (done by migrate): the payment modes Cash, Cheque, UPI and Online. Cash goes to the cash
account; the others go to the school's bank ledger. If the chart of accounts has no bank ledger yet,
one called **School Bank Account** is made: rename it to the real bank in Chart of Accounts.

### Fees from Entab

**`/fee-import`** (System Manager or Accounts Manager) brings this year's fees across from Entab
(`greendot/fee_import.py`), after the students are in (Student import). In Entab, export the
**Student Wise Fee Details** report for the whole school to Excel and upload it. Its columns: the
fee heads (Tuition Fee, Bus Fee, Books, Uniform Fee, Annual Day and so on), then Due Amount, Con
Amount (concession), Net Amount, Paid Amount and Balance Amount, and TCDropOutDate.

- Each current student gets one bill (Sales Invoice) for the year: a line per fee head, the
  concession taken off, dated 1 April (or the day they joined), due on the date you give for the rest
  of the year's fees. Students are matched by admission number.
- What they paid in Entab is a Journal Entry against the bill from a **Fees collected in Entab**
  ledger, dated the day of the export. It is not a receipt, so the fee counter's collection and the
  overview's monthly totals stay what was taken here; the overview adds "plus ₹… paid in Entab" to
  the year. Parents see it on their bill as "Paid in Entab". The accountant moves that ledger's
  balance to the bank and cash accounts when bringing over opening balances.
- Children who have left (a TC or dropout date) are not billed. Entab still shows their year's fees
  as owed; the preview lists them with a download, to bill any who really owe in Desk.
- The preview stops on rows whose amounts don't add up or whose admission number isn't here, and
  lists current students with no row in the report (they get no bill).

The import runs in the background (a few minutes for the whole school) and can be run again:
students already brought over are skipped. To bring over a newer export (on the day the school stops
using Entab), press **Remove the fees brought over**, then upload the new file. That cancels the
bills and their Entab payments (Desk keeps them, marked cancelled); bills paid at the fee counter
since are kept.

### School overview

**`/overview`** (`greendot/dashboard.py`) is one page for the principal, the office and accounts.
The principal, the office and accounts land on it after logging in, and the school logo at the top of
the website takes them back to it (even when they are also teachers, as Administrator is).
Pick a date to see an earlier day, up to about a year back.

- **Attendance:** the percentage present, who is absent or on leave (with a button to call the
  parent), and which classes are not marked yet (with the class teacher's number).
- **Fees collected** (principal and accounts only): the day, the month and the school year so far,
  each month as a chart (with a table view), and the month by payment mode.
- **Who still owes** (principal and accounts only): the amount owed per class, split into overdue and
  not due yet. Tap a class to see each student, their parent and the amount, with buttons to call and
  to take the fees. **Download list** saves everyone who owes as a spreadsheet (CSV).
- **Using the new system:** homework set this week, notices showing, and how many teachers and
  parents have logged in.

The office (Academics User) sees attendance and activity but not the fees. Teachers and parents
can't open the page.

### School calendar

The overview has a **School calendar** card (`greendot/school_calendar.py`): a month at a time, with
‹ › to move between months. Days with something on have a dot: green for an event, amber for a
holiday from the school's holiday list (Sundays aren't marked). Tap a day to see what's on it;
otherwise the card lists the whole month.

- The school office adds events with **+ Add event**: a name, the day (or from and to, up to 60
  days), and an optional note. **Edit** and **Remove** sit under each event.
- **Show to parents** is ticked to begin with; untick it for staff-only events (a staff meeting).
  The parents' page has **Coming up at school**: the next few weeks' events for parents and the
  holidays, up to eight, with "Today" or "Tomorrow" where it fits.
- Everyone who can see the overview sees the calendar; accounts staff can't change it. Events are
  kept as **School Event** in Desk.
- An event can be for **every class** or for **Grades 1-3**, **Grades 4-10** or the **Montessori
  classes** (M-0 to M-4) only, the way the school's printed calendars are split. Parents see a
  child's own classes' events, and a break (the Christmas holidays) as one line with its dates.

#### The school calendars

The school's printed 2026-27 calendars (the International School's Grade 1-3 and Grade 4-10
calendars, and Green Dot Montessori's) are in `greendot/calendars/2026-27.json`, and every migrate
brings in what hasn't been brought in yet (`greendot/calendar_load.py`), once:

- **Holidays**: each school's red days (the days of a break named after it, "Dussehra holidays"),
  with Saturdays and Sundays as the weekly offs. The International School's become its holiday list
  **Green Dot 2026-27** (April 2026 to May 2027, as its calendars run), replacing what was there;
  Green Dot Montessori's become **Green Dot Montessori 2026-27** on its own company. Their holidays
  differ a little (Montessori's Holi is 23 March, the International School's 22 March; Montessori
  reopens after Dussehra a day later), so each school's attendance is checked against its own list
  (a Montessori child's Student Attendance through `greendot/overrides.py`).
- **Events**: the International School's for every class or for Grades 1-3 or Grades 4-10, plus the
  Montessori calendar's events for its Montessori classes ("GDIS" on that calendar); Green Dot
  Montessori's for every branch, or one event per branch where the calendar names branches (Reopening
  Day, Field Trip, Rhymes Day). Montessori's events wait for its branches, so the Montessori import
  brings them in when it makes them. Staff-only days (teachers return to school) aren't shown to
  parents.
- Each part is brought in once, so events the office changes or removes stay that way; an event
  already on the calendar that day under the same name isn't added twice. Next year's calendars go
  in as `greendot/calendars/2027-28.json` the same way.

### Birthdays

The overview's **Birthdays** card (`greendot/birthdays.py`) lists the children whose birthday is
today, with their parents' numbers. **Send wish** opens WhatsApp (the app on a phone, WhatsApp Web
on a computer) with the wish typed out to that parent, ready to send. The tap is logged as a
**Parent Message**, so the card shows "Sent by …" to the rest of the office. Nothing goes out by
itself; sending automatically would need the WhatsApp Business API.

- Birthdays on a Sunday or holiday (from the school's Holiday List) come up again on the next school
  day as belated wishes.
- Twins with the same parents get one message naming both.
- Children with no date of birth, or one that can't be right (Entab's 30-12-1899, or an age over
  21), are left out. The office sees them under **No birthday on record**, with a link to fix each
  on the Students page.
- Class teachers see a 🎂 note on their attendance register, without the parents' numbers.

### Absence messages and fee reminders

Two more WhatsApp buttons on the overview work the same way as birthday wishes
(`greendot/parent_messages.py`): the tap opens WhatsApp with the message typed out to the parent's
number, and is logged as a **Parent Message**, so the rest of the office sees "✓ Messaged by Ravi,
9:57 am" and nobody sends it twice.

- **Absent today**: in the attendance card's **Absent or on leave** list, each child marked Absent
  (not On leave) has **Message** next to **Call**. The message says the child was marked absent
  today and asks the parent to let the school know if they weren't expecting it. For the office;
  only on today's page.
- **Fee reminders**: in **Who still owes**, open a class, and each child has **Remind**. The
  reminder gives the amount owed and the date it has been due since, and asks the parent to pay at
  the school office or ignore it if they already have. For accounts and the principal. The
  downloaded list has a **Last reminder** column.

All messages, including birthday wishes, are in Desk under **Parent Message**, with who sent each
and when.

### WhatsApp from the school's numbers

Once it is set up, messages to parents go out from the school's own WhatsApp numbers through Meta's
WhatsApp Business API (Cloud API), without anyone opening WhatsApp (`greendot/whatsapp.py`,
`greendot/whatsapp_auto.py`). Until then every button works as above.

**What sends**

- The existing buttons: **Message** (absence), **Send wish** and **Remind** on /overview and
  /montessori-fees now send straight away from the school's number, with the same "✓ Sent by" mark.
- **Send to all**: "Send to all not messaged yet" in the overview's absent list, "Remind all
  overdue" on both dues lists (families reminded in the past week are left out), and "Remind them
  all on WhatsApp" on a Montessori circular (parents who haven't read or acknowledged it).
- **Automatic**, each turned on in WhatsApp Settings:
  - absence messages once a day at a set time (10:30 am by default), both schools, skipping
    children the office already messaged;
  - birthday wishes (International School) on school days, belated after a holiday;
  - a fee receipt message when fees are taken at the counter;
  - a message when a notice (International) or a circular to parents (Montessori) is posted,
    one per parent's number;
  - fee reminders on a chosen day each month, for overdue fees.
- Messages that nobody tapped wait for 8 am to 8 pm. They go to the first parent on the child's
  record. A Montessori branch's messages go from its own number if it has one, then from a
  Montessori number, then from the first number.

**/whatsapp** (office, accounts, Montessori director, central admin and accountant) shows whether
sending is on, the school numbers, the automatic messages, every message of a day with Meta's
status (Queued, Sent, Delivered, Read, Failed with the reason in plain words, and **Try again**),
**Parents' replies** from the past week with a reply box (WhatsApp allows written answers within
24 hours of the parent's last message), and **Templates**: the wording to submit to Meta for each
message. The System Manager also sees the webhook address and verify token, and can send a test.

If Meta is busy, a message is tried again after 2, 10 and 30 minutes. A problem with the whole
account (an expired token, a payment problem) shows at the top of /whatsapp.

**Setting it up** (once, by the System Manager)

1. In Meta Business Suite, create a WhatsApp Business Account and add the school's numbers to
   the Cloud API. A number already used in the WhatsApp Business app can be brought over
   ("coexistence") or moved; a moved number can no longer be used in the app.
2. Create a System User with a permanent access token (`whatsapp_business_messaging`,
   `whatsapp_business_management`) and add a payment method.
3. Submit the five templates from /whatsapp → Templates (names `gd_absence`, `gd_fee_reminder`,
   `gd_fee_receipt`, `gd_notice`, `gd_birthday`). Meta treats birthday greetings as marketing,
   which costs more than the others (utility).
4. In Desk, **WhatsApp Settings**: tick sending on, paste the access token and the app secret, add
   each number with its phone number ID, school and (for one Montessori branch) branch, add the
   approved templates, and tick the automatic messages wanted.
5. In the Meta app, WhatsApp → Configuration: paste the callback URL and verify token from
   /whatsapp, and subscribe to **messages**. This needs the live site (a public https address); on
   the laptop, delivery reports and replies can't arrive.
6. Send a test from /whatsapp.

For testing without Meta, `whatsapp_graph_url` in `site_config.json` points the sending at a stand-in
server.

### ERP health checks

`/health` (System Manager only; linked from the overview as **ERP checks**) answers "is everything
running?". Every hour the ERP checks itself and keeps the result for 60 days:

| Check | Problem when | Needs attention when |
| --- | --- | --- |
| Scheduled jobs | switched off, or nothing has run for 20 minutes | |
| Background workers | none running | over 300 jobs waiting |
| Errors | | real faults in the Error Log in the last day ("you can't open this" refusals don't count) |
| Failed scheduled jobs | | any in the last day |
| Backups (live site only) | | no database backup in 26 hours |
| Disk space | under 10% or 2 GB free | under 20% |
| WhatsApp messages | Meta refused the token, or messages stuck for 30 minutes | failures in the last day |
| Lead Manager | | the last check failed, or none for an hour |
| Attendance | | classes not marked on the last school day |
| Unfinished payments | | draft payments older than a day |
| Live-site safety | the Administrator password is still the default, or developer mode is on | |
| School year and holidays | no school year for today | a holiday list ends within 45 days |

The overview and the Montessori dashboard show a banner to the System Manager when the last check
wasn't OK, or when the hourly checks themselves stopped.

**Alerts.** In Desk, **Health Check Settings**: tick alerts on and add mobiles and/or emails. A new
problem is sent at once (each problem once a day); a summary goes at 8 am if anything still needs
attention. WhatsApp alerts need the `gd_health_alert` template (Utility) approved and added in
WhatsApp Settings as "Health alert"; email alerts need an outgoing Email Account. "Send a test
alert" on /health tries both.

**Outside monitor.** If the server itself stops, it can't warn anyone. /health shows a private
address (`/api/method/greendot.health.ping?key=…`) that answers `OK`, or `PROBLEM: …` with status
503 when scheduled jobs, workers or the disk are in trouble. Add it to a free uptime monitor
(UptimeRobot or Better Stack) as a keyword check for `OK` every 5 minutes. Without the key it only
answers `ok`, so nothing about the school is shown to strangers.

### Keeping it light

- **Photos are made smaller as they are saved.** Every upload (homework, notices, circulars,
  Montessori children's and staff documents, the progress report's pictures) goes through
  `greendot.uploads.shrink_image`: at most 2,000 pixels on the long side (1,200 for a profile
  photo, 2,400 for a report picture), turned the right way up, as a compressed JPEG. A 10 MB phone
  photo is saved at about 0.3 to 0.7 MB and stays easy to read. The phone pages also shrink photos
  before sending them, so uploads are quick on mobile data. PDFs and other files are kept as they are.
- **Old message records are cleared.** The record of each WhatsApp message to parents
  (Parent Message) is deleted after a year by Frappe's daily log clean-up; change the days in
  **Log Settings**. Frappe already clears its own logs (errors after 14 days, scheduler runs after 7),
  and the health checks keep 60 days of runs.
- **Indexes** on the columns the pages look things up by (a parent's login and mobile, a child's
  branch, class, enrolments and marks, circular reads) are added on every migrate
  (`greendot.install.INDEXES`), so pages stay quick as the years add rows.

### Students

`/students` (`greendot/students.py`) is the office's page for looking after one child at a time,
without opening Desk. Find a child by name, admission number or a parent's mobile, or open a class.
The child's page shows their details, parents, brothers and sisters, attendance this year and, for
staff who can see fees, what is still owed.

- **Edit details** corrects the name, date of birth, gender, roll number and address. A date of
  birth that makes the child younger than 1 or older than 21, or a roll number another child has,
  is refused.
- **Parents**: change a number or name, add a parent, or remove one. A new parent is added to the
  brothers and sisters too, unless that box is unticked. A number already saved for another parent
  is refused, so the same person isn't saved twice. If the parent has a login, it moves to the new
  number.
- **Change section** moves the child to another section of the same class this year, with the next
  free roll number.
- **Issue transfer certificate** fills in, numbers and prints the child's TC (see
  [Transfer certificates](#transfer-certificates)).
- **Mark as left school** records the date, reason and TC number and takes the child off the class
  lists; **Mark as current again** undoes it.
- Every change is noted in a plain sentence ("Moved from Grade 5-A to Grade 5-B, roll 34.") with who
  made it. The last few show at the bottom of the child's page; all of them are on the child's
  timeline in Desk.

The overview's **No birthday on record** list links each child straight to this page.

### Transfer certificates

A child's page on `/students` has **Issue transfer certificate** (school office;
`greendot/transfer_certificates.py`). The certificate is the school's own printed form: the school's
DISE code, Admission No. and STS Number at the top, 15 points in a ruled table, "Checked by" and the
Head Mistress / Principal's signature, and the school's address at the foot.

- The form comes filled in from what is saved: the child's name and gender, the parents' names, date
  of birth (printed in figures and words), the date they joined with their class, and the class they
  are in. Nationality is "Indian", conduct "Good" and the reason "Parent's request" until changed.
  Caste is left blank (it isn't brought over from Entab); the office writes it in if it is to be
  shown. The office adds the STS number, subjects and promotion, and checks every point.
- The date struck off the rolls is asked for but not printed: a current student leaves the class
  lists from that date.
- Each TC is numbered one on from the highest TC number so far, Entab's included (220 after Entab's
  219, once Parents from Entab has saved Entab's numbers). Two people issuing at once get different
  numbers. The number prints at the top left.
- If fees are still owed, the form says so and issuing asks first.
- Issuing keeps the certificate as a **Transfer Certificate** (in Desk too). A child who left earlier
  without a TC can be given one; a child with a TC number already can't be given a second.
- `/tc?name=TC-220` prints it on one A4 page; **Print the TC** on the child's page prints it again.
  Entab's own TCs weren't kept here, so those can't be reprinted.
- Teachers and parents can't see TCs.

### Marks and report cards

The International School's report cards follow the school's own formats (December 2026), redrawn
(`greendot/report_cards.py`):

- **Exams.** Grades 1 to 3 write Monthly Assessments I to IV (30 marks a subject). Grades 4 to 10
  write Unit Tests (50) and a Terminal Examination each term (80): Unit Test I and Terminal
  Examination I in Term I, with Unit Test II also in Term I for Grades 8 to 10 and in Term II for
  Grades 4 to 7, and Terminal Examination II in Term II. Each year gets these on migrate (School
  Exam records); the office changes them or adds more under **Exams** on `/report-cards`.
- **Subjects** are each grade's, as on the formats (`SUBJECTS`): Grades 1 and 2 have EVS, Grade 3
  Science and Social Studies, Grades 6 to 10 Physics, Chemistry, Biology, History and Geography,
  Grades 9 and 10 also Physical Education, Economics and EVS.
- **`/marks`** (teachers and the office, on a phone): choose the class, the exam and a subject, then
  type each child's marks. AB is absent (counted as 0). A box left empty is a subject the child
  doesn't take (Hindi, an elective): it stays out of their total, so they are out of 800 rather
  than 880. Halves are fine; more than the maximum is refused. Any teacher can enter marks for any
  class, since subject teachers aren't recorded; the page notes who saved last.
- **Term report** on `/marks` is the class teacher's (or the office's): the co-scholastic grades
  (A, B, C or NA; PE and Sports, Art and Craft, Dance and Yoga, with Tennis, Swimming and Martial
  Arts up to Grade 7), the personality traits (Excellent, Good, Fair, Poor) and remarks. "Same for
  most of the class" fills in everyone still blank.
- **`/report-cards`** (the office for every class, a class teacher for their own) shows a class's
  marks for an exam or a term: how many children have marks in each subject, and each child's
  marks, percentage and grade, with **Print all** and **Print** per child.
- **`/report-card`** prints one A4 page per child: an exam's statement of marks, or a term report
  with a cover (the school building, name, admission number, grade and section), then the term's
  exams side by side with each subject's total, percentage and grade, the grand total, co-scholastic
  grades, traits, remarks, the grading scale and three signatures. Attendance is the term's, from
  the register. Subjects a child has no marks in are left off. "Without the cover" leaves the cover
  out.
- Grades follow the school's scale: 90 and above A+, 80 A, 70 B+, 60 B, 50 C, 40 D, below 40 E.
- **Publishing** (office) an exam stops teachers changing its marks and shows the results to parents
  on `/parent` under **Results**, each opening the child's report card. A term's report is shown
  once its Terminal Examination is published.

### Year-end promotion

`/promotion` (System Managers; `greendot/promotion.py`) moves every child up into next school year.
It sets up next year (1 April to 31 March, with its classes, as in School structure) and puts each
child into a class for it. This year's classes, attendance and fees aren't touched, so it can run
any time before the new year starts.

- Each class's suggested destination is the next class up in the same section (Grade 5-A to Grade
  6-A). Where that section doesn't exist next year (Grade 1-E, say), its children are shared out
  across the next class's sections, girls and boys by name, each to the smallest section. Montessori
  goes M-0 to M-1 and so on, M-4 Flower to Grade 1. Grade 10 leaves.
- The office can change where a whole class goes, or open **Child by child** to keep one child back
  or move them somewhere else.
- **Move everyone up** runs in the background (about a minute for the whole school) and the page
  shows how far it has got. Each child's history notes where they are going.
- Running it again keeps children where they were put unless their choice changed, so it can be
  used to correct a few children. Next year's roll numbers go by name until the year starts.
- The joining date from Entab is kept (Education would otherwise reset it to the new enrolment).
- In the new year's first six months, the page lists last year's children who weren't given a class
  (Grade 10 who finished, and anyone left out). **Mark them as left** records them as left on 31
  March, with "Finished Grade 10" or "Didn't continue". Once that is done, the page moves on to
  planning the year after.

### Parent login slips

`/parent-logins` (`greendot/parent_logins.py`, office staff) hands out parents' logins a class at a
time. Choose a class to see each family and whether each parent has signed in, has a login they
have never used, or has none yet. Parents with no login are ticked; **Make slips** makes their
logins and shows A4 cut-out slips, eight to a page: the parent's name, their children, their mobile
number, a temporary password, and a QR code that opens the parents' page.

- The passwords are only on the slips. They aren't kept, so print them before leaving the page.
- Ticking a parent who already has a login gives them a new password; their old one stops working.
  Use this for a parent who has lost theirs: **Login slip** on the Students page opens just that
  family.
- If a parent's number is also a staff login (a teacher with a child here), their slip says to use
  their school password. The office can't change staff passwords.
- Each slip is noted on the parent's record, so the page shows "Slip printed 8 Dec by Ravi".
- Parents can choose their own password with **Change password** at the top of their page.

### Admissions

`/enquiries` (`greendot/admissions.py`, office staff) keeps every family that asks about admission,
from the first call until the child is admitted. (Education's own `/admissions` page and Student
Applicant forms are left as they are, unused.)

- **+ New enquiry**: the child, the class and year they want (this school year or the next), the
  parent's name and mobile, how they heard about the school, a note and a follow-up date. If a
  brother or sister is already at the school, the enquiry says so.
- **To follow up** lists open enquiries with the follow-ups due today, or overdue, at the top. On
  each one, note what happened (Follow up, Visited or Not joining), with a dated note and the next
  follow-up date.
- **Admit** makes the child a student in one step: the parent (the existing record, if a brother or
  sister is here, so one login shows all their children), the Student, the enrolment and a place on
  the class list with the next roll number. Then print the parent's login slip from the same page.
- Admission numbers follow Entab's: per school year from 001, `001/GDIS/2027-28` for Grades 1–10 and
  `001/GDISM/2027-28` for Montessori. The page suggests the next one after the highest below 900
  (Entab's data has a separate run from 900 up); the office can type another, and a number already
  in use is refused.
- The first admission into next year creates its Academic Year (1 April to 31 March) and classes.
- Green Dot Montessori's enquiries are kept on their own page (`/montessori-enquiries`, below) and
  don't appear here.

### Lead Manager

The school's Lead Manager (the separate `greendot-leads` app on Supabase, where the admissions team
works each enquiry from New to Admitted) is connected to Admissions here (`greendot/leads.py`).
Nothing in the Lead Manager is changed: the ERP signs in to it as one of its staff and uses its
normal API, so its own security rules apply.

- **Lead Manager → ERP.** Every 10 minutes, every lead except **Lost** comes into `/enquiries` as an
  enquiry, marked "Lead Manager: <its status there>", due for follow-up on the lead's own follow-up
  date (or today). Its status here follows the lead's — New → New, Contacted or Visit scheduled →
  Follow up, Visited, Applied or Admitted there → Visited, Lost → Not joining — until the office
  changes the status here; from then on the office's status stands. A lead the Lead Manager marks as
  a repeat of an earlier one isn't brought in again for the same child. Each lead comes in once;
  corrections made here aren't overwritten. A family the office
  had already typed in (same mobile and child's name) is linked, not doubled. The grade maps
  Playschool → M-0, Montessori 1–3 → M-1 to M-3, Grade 1–10 as they are. Leads for Grade 11–12, or
  with no 10-digit mobile, are listed on the page as "couldn't bring in". A lead without the child's
  name comes in as "Child of …", with a note to correct it before admitting.
- **ERP → Lead Manager.** When the office admits the child here, the lead is marked Admitted there
  with a note: "Admitted in the school ERP: Grade 5-A, admission no. 001/GDIS/2027-28". If the Lead
  Manager can't be reached, admitting still works and the lead is updated on the next run.
- The line under the search box on `/enquiries` shows when it last checked and what happened, with
  **Bring in now**.

**Connecting it** (once, on the live site):

1. In the Lead Manager's Supabase project, make a login for the ERP (Authentication → Users → Add
   user, with its own email and a long password, "Auto confirm" ticked). Then add it as a counsellor,
   in the SQL Editor:
   ```sql
   insert into public.staff (id, full_name, role)
   select id, 'School ERP', 'counsellor' from auth.users where email = 'the-erp-login-email';
   ```
   It shows in the Lead Manager's staff list as "School ERP", and its notes and status changes are in
   each lead's history under that name.
2. In the ERP, open Desk → **Lead Manager Settings** (or "Connect it ›" on `/enquiries` as System
   Manager). Fill in the Supabase Project URL, the **anon / publishable** key (the one the Lead
   Manager dashboard uses, never the service_role or secret key), that login's email and password.
   To bring in only some campuses, list them one per line. Tick **Bring in leads** and save.
3. Press **Bring in now** on `/enquiries`.

### Green Dot Montessori

The ERP holds both schools in one database, with the same logins (`greendot/montessori.py`).
Someone who works for both (the director, System Managers) lands on `/schools` and picks a school;
someone who works for one goes straight to it. Montessori is being built in the order of its own
plan; this is the first part.

- **Branches and classes** (`/montessori-setup`, System Managers and the Montessori Director): add
  each branch (name, address, phone), then tick which classes it runs each year: M0 to
  M4. A branch is an ERPNext **Branch** ticked "Green Dot Montessori branch"; a class is a Student
  Group named like "M1 · Whitefield (2026-27)". A Montessori child is a Student with a branch set;
  the International School's pages leave them out.
- **Who sees what**, on the same page, by mobile number:

  | Role | Sees |
  |---|---|
  | Director | All branches, reports and settings |
  | Central admin | All branches, day to day |
  | Accountant | Fees and money reports, all branches |
  | Branch head, Centre head | Their branch |
  | Teacher | Their branch; attendance, progress reports and circulars to parents for the classes they teach; their own staff page and leave |

  A branch role is limited by a User Permission on Branch, so Desk limits them too.
- **Central dashboard** (`/montessori`): children, staff, attendance today and this month's
  enquiries, for all branches or one (the branch buttons); a branch overview table; the next four
  weeks of events; quick links. Branch heads see only their branch.
- **Calendar**: a School Event is now for the International School, Green Dot Montessori or both,
  and a Montessori event can be for one branch. Each school's pages show their own and shared ones.
- **Bringing the children in** (`/montessori-import`, System Managers; `greendot/montessori_import.py`):
  upload the school's Student Master Data workbook (.xlsx, one sheet per branch). Columns are found
  by their headings (the RK sheet has its own order), and the fee instalment rows under each child
  ("1st", "2nd", "3rd") are skipped. The preview shows children per branch and class and lists, with
  downloads, rows without a class, children sharing a Reg. No., and missing boy/girl, date of birth
  or parent mobile. The import makes the branches, this year's classes (M0 to M4), a Student per
  child (branch, **Montessori Reg. No.**, date of birth, gender, address), their enrolment with an
  alphabetical roll number, and a Guardian for the father and the mother by mobile number. A parent
  already here (a brother or sister at the International School) is reused, so one parent login
  shows both children. Running it again adds only children not already in that branch (same name
  and Reg. No.). Fees come in separately, from the same workbook (below).
- **Children** (`/montessori-children`, `greendot/montessori_children.py`): find a child by name,
  Reg. No. or a parent's mobile, or open a branch's class. A child's page has their details,
  **health and emergencies** (blood group, allergies, which also flag the child in class lists,
  conditions and medicines, family doctor, up to four emergency contacts besides the parents),
  parents (shared helpers with `/students`), brothers and sisters (including at the International
  School), **documents** (photo, birth certificate, previous school's records…, kept as private
  files and opened only through this page), attendance, and recent changes. The director, central
  admin, branch heads and centre heads can correct everything, move a child to another class (or
  branch, if they see more than one), mark them withdrawn (or undo it) and **add a new child**;
  teachers and the accountant can only look. Everyone sees only their own branches.
- **Enquiries** (`/montessori-enquiries`, `greendot/montessori_enquiries.py`): families asking about
  admission, branch by branch. The same steps as the International School's `/enquiries`: the
  child, the branch, class (M0 to M4) and year they want, the parent and mobile, how they heard
  about the school, dated notes, the next follow-up (due and overdue ones first) and the status
  (New, Follow up, Visited, Not joining). Branch heads and centre heads see their own branch's
  enquiries; the director and central admin see every branch's and can move an enquiry to another
  branch. **Admit** adds the child to the branch's class in one step, as "Add a child" does: the
  parent (reused if a brother or sister is at either school), the Student with its Reg. No. (the
  page suggests the next one after the branch's highest) and the place on the class list; next
  year's classes are made on the first admission into them. Teachers and the accountant don't see
  enquiries. The dashboard's "New enquiries" tile opens the page and counts follow-ups due.
- **Documents** (`/montessori-documents`, `greendot/montessori_documents.py`):
  - *School documents*: policies and guidelines, forms and templates, certificates and letters, for
    every branch or one (Montessori Document; the file is private to the school and opened only
    through the page). The director and central admin add them for any branch; branch and centre
    heads for their own. Everyone sees their branches' documents, except "heads only" ones, which
    teachers and the accountant don't.
  - *Checklist*: for each branch, how many children (and, for heads and the accountant, staff) have
    each kind of document on their page, and who is missing one.
  - *Certificates* (heads): a bonafide (study) certificate or a leaving certificate for a child,
    numbered `BC/2026-27/001` and `LC/2026-27/001` and printed on one A4 page with the progress
    report's header and footer at `/montessori-certificate`. Montessori Certificate keeps what was
    printed, so a reprint is the same certificate; the page warns if fees are still due.
- **Reports** (`/montessori-analytics`, `greendot/montessori_analytics.py`): eight reports, each for
  one branch or every branch side by side, for the school year or one of its months, each with
  **Download Excel** (a sheet per table) and **Print / Save as PDF** (A4, landscape for wide ones):
  management summary (a row per branch), children by branch and class, admissions (by branch,
  month, source and class, conversion, why families didn't join), attendance (by branch and class,
  late and early, children below 75%), fee collection (billed, paid, owed, by month, mode, bank and
  class), staff strength (roles, children per teacher, staff attendance, leave), retention (of the
  children here this year, how many are still here; leaving reasons and months) and progress report
  status (not started, in progress, finished, by class). The director and central admin see every
  branch, branch and centre heads their own, the accountant only fees; teachers don't see reports.
- **Sample children** (laptop copy only, in developer mode): the setup page puts six made-up children
  in each class this year, and removes them again.

- **Two teachers per class and attendance** (`/montessori-attendance`,
  `greendot/montessori_attendance.py`): each class has a Class Teacher and a **Second Teacher**
  (on the Student Group), set by the branch's head from the class list ("Teachers"). Either teacher
  marks the class on their phone for today or the last 7 days: everyone starts as here, tap A
  (absent) or L (leave), and tick **came late** or **picked up early**. Heads mark any class in their
  branches on any day of the school year. A Montessori teacher's login lands here. Each class has a
  **month register** (a column a day, with each child's totals and %, downloadable for Excel), and
  the heads have a **branch summary** for the month: attendance, absences, late arrivals, early
  pick-ups and which classes missed a day. The records are Education's Student Attendance, as at the
  International School. Montessori staff can read only their own branches' classes.
- **Calendar** (`/montessori-calendar`, `greendot/montessori_calendar.py`): the month's events and
  holidays for one branch or all. The director and central admin add events for every branch or
  one; branch and centre heads for their own branch; the director also for both schools. Tick
  **Branch closed** for days with no school (a strike, a local holiday): no attendance is taken and
  they aren't working days. Holidays come from Green Dot Montessori's own holiday list (see **The
  school calendars** above), which a Montessori child's attendance is also checked against.
- **Progress reports** (`/montessori-reports`, `greendot/montessori_reports.py`): the school's
  *Observational Progress Report* Word template, built in. The activities, in the template's
  sections and colours, are in `greendot/montessori_activities.py`. Each child has one report per
  school year that the class's two teachers keep up as the year goes: for each activity they tick
  **Presented**, **Memory Exercise** (sensorial only) and **Has Mastered**, each saved as it's
  tapped, and write the teacher's notes, Art, Music & Stories, and General Remarks. The attendance
  on the report comes from the register (working days are the days it was taken, from the child's
  joining to the report date), or can be typed in. **Print or save as PDF** gives the report laid
  out like the Word file, page by page (`/montessori-report-print`), for one child or the whole
  class; in the print window choose A4 and background graphics. The header, footer and banners
  are in `greendot/public/images/report/`. The cover picture and the signatures are not kept in
  the code: the director uploads them on the reports page (they are private files), and without
  them the cover shows the title only and the signature lines are left for signing by hand.

- **Circulars** (`/montessori-circulars`, `greendot/montessori_circulars.py`): a circular goes to
  **parents**, **staff** or both, of every branch or one; for parents it can be narrowed to chosen
  classes. It can carry a photo or PDF (a private file, opened only by those it reaches), and can
  **ask to be acknowledged**, by a date if wanted. The director and central admin send to any
  branch or all; branch and centre heads to their branch; teachers to the parents of the classes
  they teach. Parents see a Montessori child's circulars on `/parent` (instead of the International
  School's notices), marked **New** until opened, with an **I have read this and acknowledge it**
  button; one tap counts for all their children it reached. Staff see circulars for them at the top
  of the same page. The sender and the heads see, for each circular, how many have read and
  acknowledged it, and class by class who hasn't, with a **WhatsApp reminder** typed out to each
  parent's number (as on `/overview`, nothing is sent by itself). Read status is kept per child
  (either parent counts) and per member of staff, in Montessori Circular Read.

- **Staff** (`/montessori-staff`, `greendot/montessori_staff.py`): each member of staff is an
  ERPNext **Employee** (HRMS's own record, so payroll can follow), ticked "Green Dot Montessori
  staff", with their branch (empty for the central office) and what they do. Their page has their
  details and photo, joining date and time here, birthday, blood group, emergency contact,
  **qualifications**, **experience** before Green Dot, **training** (a "Training" table on Employee)
  and **documents** (CV, certificates, appointment letter, ID proof…, private files opened only
  through the page). A login is linked by mobile number (the Employee's "Green Dot Montessori login"
  field, not HRMS's user_id, whose saves would give the login the Employee role). The director and
  central admin see and change every branch; branch and centre heads their branch; the accountant
  looks; a teacher sees only their own page. **Birthdays** this week show here and on the
  dashboard, with a WhatsApp wish on the day. Staff who leave are marked with their last day and
  kept. **Bring in a staff list** (director, central admin; `greendot/montessori_staff_import.py`)
  takes the school's branch-wise staff list (Excel: a column per branch with its name at the top,
  "Centre head" and the head's name, then each class's name, like "Daisy:", with its teachers under
  it; a role on its own, like "Ayah:", names the people under it instead). Blank cells or blank rows
  split the groups. It matches each column to a branch ("Bellandur branch" is Bellendur, "RK
  Township" is RK), shows the classes, who is new and who is already there, and adds the new ones to
  their branch: centre heads as Centre Head, a class's people as Teacher with the class on their page
  (**Class**, also editable there). People already on the staff with no role or class get them from
  the list. Staff entries named after one of the list's classes, with no mobile or login, are taken
  off: the first version of this upload took the class headings for people. The list has names only:
  gender, birthday, joining date and mobile (which gives a login) are filled in on each person's
  page. The school's list of December 2026 gives 51 people in 7 branches: 7 centre heads and 44
  teachers in 25 classes. Adding takes about a minute for 80 people.
- **Staff attendance and leave** (`/montessori-staff-attendance`,
  `greendot/montessori_staff_attendance.py`): the heads mark each branch's staff for the day (P
  present, A absent, H half day, L on leave; everyone starts present and approved leave is filled
  in), for any past day of the school year but not closed days. The records are HRMS's
  **Attendance**; a change cancels and amends, so the history is kept. A **month** table per branch
  (with totals and %, downloadable for Excel) shows which working days weren't marked. Anyone on the
  staff with a login asks for **leave** from their phone (dates or a half day, and the reason) and
  can take it back until it starts; the heads of their branch approve or decline it with a note, and
  a head's own leave goes to another head or the director. Leave is kept in Montessori Staff Leave,
  not HRMS's Leave Application, which needs leave types and allocations the school doesn't use yet.
  The dashboard shows staff in and away today and leave waiting for an answer.
- **Staff appraisals** (`/montessori-appraisals`, `greendot/montessori_appraisals.py`): one a year
  for each member of staff, in four stages. (1) **Self-review**: staff with a login rate themselves
  1 to 5 in each area and say what went well, what they'd like to get better at and the support
  they'd like; staff without a login skip it. (2) **Head's review**: the head rates each area (with
  an optional comment, their self-rating beside it) and writes strengths, things to work on and
  goals for next year; the year's attendance, absences, approved leave and training are shown. (3)
  **Shared**: only now does the member of staff see the ratings; the year in numbers is kept as it
  was that day, and the head can take it back to change it until it is signed. (4) **Signed**: they
  read it, add a comment if they wish and sign it on their phone. The areas suit the job: teaching
  staff (prepared environment, presenting lessons, observation and records, guiding the children,
  care and safety, parents, teamwork, reliability, learning), heads (leading the team, supporting
  teachers, children's progress, parents, admissions, safety and premises, records, reliability,
  learning) and support staff (care for the children, hygiene, the job itself, teamwork, reliability,
  courtesy). They are copied into each appraisal, so changing them later leaves past years as they
  were. Scale: 1 needs support, 2 developing, 3 good, 4 very good, 5 outstanding; the overall is the
  average. Branch and centre heads review their branch's staff; the director and central admin
  review everyone, heads and the central office included; nobody reviews themselves. "Start
  appraisals for the N not started" starts a branch's at once. The list shows each person's stage
  and, across the shared appraisals, the average in each area, lowest first (where training helps
  most). Each appraisal prints on A4 with the report's header and signature lines
  (`/montessori-appraisal-print`), and shows on the person's staff page.

- **Fees from the workbook** (`/montessori-fee-import`, `greendot/montessori_fee_import.py`; System
  Manager, Accounts Manager or Montessori Accountant), after the children are in: upload the same
  Student Master Data workbook. Under each child's row the sheet has the year's **Total Tution Fees**
  and **Total Tranportaion Fees** (on the child's row, on the first instalment row, or as each
  instalment's share; all three are read) and payments (Amount, Payment mode, Date, Receipt No.)
  under Tuition, Books, Uniform, Transport, Application fee and Annual Day, on any of the child's rows.
  Each child gets one bill (Sales Invoice) for the year, dated the first day of the school year and
  due on the date you give, with a line per fee; books, uniform, application and Annual Day are
  billed at what was paid, as the sheet has no price for them. Each payment (a receipt number on a
  day) is a Journal Entry against the bill from the **Montessori fees collected before the ERP**
  ledger, keeping its date, mode and receipt number, which parents see on `/parent`. These aren't
  receipts here, so a day's collection doesn't count them; the accountant moves that ledger's balance
  to the bank and cash accounts with the opening balances. Amounts like "10000+12900" are added up; a
  child with a cell that can't be read (a word or date in an amount column, a number too big to be a
  fee) is left out and listed with the row, to correct and upload again. The preview shows each
  branch's fees, paid and owed, fee by fee, and lists (with downloads) children not found here,
  overpayments, Balance Fees that differ from fees less payments and payments with no date. Running it
  again skips children already billed; **Remove** cancels the bills and their payments (not any paid
  at a counter since). The bills go to Green Dot Montessori's own company (below). Bills brought in
  before that company existed move to it when the workbook is brought in again: the old bill and its
  payments are cancelled and made again there, except a bill paid at a counter since, which stays.
  Montessori children's dues are left out of the International School's dues list (`/overview`).

- **Fees** (`/montessori-fees`, `greendot/montessori_fees.py`): the same as the fees on the
  International School's overview, for the Montessori branches. Fees collected today, this month and
  this school year (plus what the workbook says was paid before the ERP), each month as a chart and
  this month by how they paid; each branch's fees for the year, paid, owed and overdue; and **who
  still owes**, class by class, with a WhatsApp reminder from Green Dot Montessori, a call link and
  **Take fees**, and the whole list to download. The Director, Central Admin, Accountant and the
  accounts office see every branch (with a branch picker); a Branch Head or Centre Head sees their own
  branches and sends reminders for them.
- **Fee counter** (`/fee-counter?school=montessori`): the International School's counter, for
  Montessori children (found by name, Reg. No. or a parent's mobile), taken by the Montessori
  Accountant, Director or Central Admin as well as the accounts office. Its receipts say Green Dot
  Montessori and the branch, and its day's collection counts Montessori receipts only. Each school's
  counter refuses the other school's children, and the International School's overview no longer
  counts Montessori receipts. A Montessori role has no rights on payments in Desk, so the counter
  saves its receipt as Administrator and then puts it in their name.
- **Its own books** (`greendot/montessori_company.py`): Green Dot Montessori's fees and accounts are a
  separate company, as the school decided. Every migrate makes sure the company **Green Dot
  Montessori** (abbreviation GDM) exists once the school's own company does, with the same country,
  currency, chart of accounts and holiday list, and gives the counter's Cash, Cheque, UPI and Online
  their accounts in it. Montessori staff still in the school's company move to it, with their
  attendance. Montessori fee bills, receipts and new staff go to it from then on.
- **Each branch's bank** (`BANKS` in `greendot/montessori_company.py`): the four accounts of Green
  Dot Educational Trust become bank ledgers in Montessori's books, named by bank and the account
  number's last four digits (ICICI Bank 0242: Bidaraguppe and Marsur; HDFC Bank 4303: RK, Chandapura
  and Anekal; Union Bank of India 8529: AECS; Punjab National Bank 0036: Bellendur), each with a Bank
  Account record holding its IFSC. Every branch gets **Fees paid into** (on the Branch in Desk) set to
  its bank, and the counter puts that branch's cheque, UPI and online fees there; cash goes to Cash.
  A branch whose Fees paid into is already set keeps it, so a change made in Desk stays. A branch
  with none set uses "School Bank Account - GDM". /montessori-fees shows the month's money by where
  it went. Full account numbers are not in the code: add them on the Bank Account records in Desk if
  wanted.

All of the plan's first two levels are built. Of the third: the parent portal (/parent), staff
leave and appraisals, and automatic WhatsApp messages are built; online fee payments are left for
later, and transport only if the school needs it.

### Phone apps

`mobile/` holds the Green Dot app for the Play Store and the App Store (Capacitor). The app opens the
live site full screen, so every page works in it exactly as on the web, and any change to the site
reaches the app without a new store version. One app serves both schools and every role: parents,
teachers, the office and the Montessori branches.

- App name **Green Dot**, ID `com.greendotinternationalschool.app`. The ID can never change once the
  app is published.
- It opens the address in `mobile/capacitor.config.json` (`server.url`), set for now to
  `https://erp.greendotinternationalschool.com`. To change it: `cd mobile`, `npm install`, then
  `npm run set-address -- https://the-real-address`.
- With no internet it shows a green "No connection" page with **Try again** (`mobile/www/offline.html`).
- The icon is the school's "Dot" mark, redrawn at full size (`mobile/assets/`). After changing those
  pictures, run `npm run icons`.
- Printing doesn't work inside the app, so a Print button there says to print from a computer
  (`greendot/templates/includes/in_app.html`; the app adds `GreenDotApp` to its user agent).
- The site also has a web app manifest, so it can be added to a phone's home screen from the browser.
- `/privacy` is the privacy policy both stores ask for. The school should read it before going live.

Every push that changes `mobile/` builds both apps on GitHub (**Actions → Phone app**). The Android
run keeps a test app, `app-debug.apk`, that can be installed on an Android phone.

**Before sending it to the stores**

1. Accounts, in the school's name: a Google Play developer account (Organisation, one-time US$25) and
   the Apple Developer Program (Organisation, US$99 a year). Both need the trust's D-U-N-S number
   (free from D&B, about a week) and take a few days to verify.
2. The site must be live at its real address, and `server.url` set to it.
3. A login for the store reviewers: a parent login with one made-up child, given in the review notes.
4. Store listing: the description, the icon (`mobile/assets/icon-only.png`), phone screenshots,
   the privacy address `/privacy`, the data-safety form (Google) and privacy answers (Apple): data
   is collected for running the school, not shared, not used for tracking.

**Android (on the Mac, with Android Studio)**

1. In Terminal: `cd ~/Downloads/greendot-ERP/mobile`, `npm install`, `npx cap sync android`,
   `npx cap open android`.
2. In Android Studio: **Build → Generate Signed App Bundle or APK → Android App Bundle**, and create a
   new key store. Keep the key store file and its passwords safe and out of Git: every update must be
   signed with it.
3. Upload the `.aab` in Play Console, first to Internal testing, then Production.

**iPhone (on the Mac, with Xcode)**

1. In Terminal: `cd ~/Downloads/greendot-ERP/mobile`, `npm install`, `npx cap sync ios`,
   `npx cap open ios`.
2. In Xcode: choose the App target → **Signing & Capabilities** → the school's team. Then
   **Product → Archive → Distribute App → App Store Connect**.
3. In App Store Connect, add the build to TestFlight, then submit it for review.

For each new store version, raise `versionCode` and `versionName` in `mobile/android/app/build.gradle`
and the Version and Build in Xcode.

### Frappe Cloud

Custom apps need a **private bench group** (a paid plan, about $25 / ₹2,050 a month per site), not
shared hosting.

1. Create a bench group on version 16, in the Mumbai region, with ERPNext, HRMS and Education.
2. In the bench group's **Apps** tab, choose **Add App → Add from GitHub**, connect GitHub, and pick
   this repo on branch `main`. Then deploy the bench group.
3. Create a site on that bench group with all four apps, and finish the setup wizard (country India,
   currency INR, financial year April–March 2026-27).

There is no terminal on Frappe Cloud, so load the demo from the browser instead. Log in as a System
Manager, open any `/desk` page, open the browser console and run:

```js
frappe.call("greendot.demo.load_demo")
```

It runs in the background and shows a message when it is done. It refuses to run on a site that
already has students.

### License

MIT
