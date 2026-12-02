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

### Demo data (Phase 1 prototype)

On a fresh site, load one dummy class, Grade 5-A. The loader runs the setup wizard for the school, admits
applicants, generates Term 1 fee invoices, records payments, and marks two weeks of attendance:

```bash
bench --site greendot.localhost execute greendot.demo.setup_demo
```

To start over: `bench --site greendot.localhost reinstall --yes` and then run `setup.sh` again.

All names, emails (`@example.com`) and phone numbers are fake. Never run the demo on a production site.

### Deploying

Frappe Cloud installs this app straight from its Git repository. Add the repo as a private app on the
bench group that also has erpnext, hrms and education on version-16.

### License

MIT
