# ClaimDesk — Insurance Claim Management System

A Django web app for submitting, tracking and managing insurance claims, with role-based access for **claimants**, **insurance agents** and **admins**.

## Features
| Requirement | Implementation |
|---|---|
| Auth + roles | Custom `User` model with `role`; registration always creates claimants; admins promote users in the Admin panel |
| Claim submission | Validated form (policy format, no future dates, min description length, amount ≥ 1) + multi-file upload (JPG/PNG/PDF, 5 MB each, max 10) |
| Tracking | Status timeline, full status history, auto-refresh via polling the status API every 10 s |
| Notifications | Email on submission/status change/new message (SMTP); SMS via optional Twilio (logs only if not configured) |
| Dashboard | Claim history, counts per status, filters (status, incident date range, search), pagination |
| Admin panel | `/panel/`: stats, user/role management, assign agents; staff update statuses and message claimants from the claim page |
| Database | Relational schema (see `docs/DATABASE.md`), FK integrity, indexes |
| Security | CSRF, hashed passwords + validators, object-level access control (404 on others' claims), uploads served only through a permission-checked view, extension/size validation, HTTPS/HSTS/secure cookies when `DEBUG=0` |
| AI claim check | OCR, field extraction, photo checks, validation, human review, signed storage (see `docs/AI_PIPELINE.md`) |
| Tests | 215 unit/integration tests (`python manage.py test`) |
| Deployment | `Procfile` (Heroku), `Dockerfile` (AWS ECS/App Runner/any), WhiteNoise for static files |

## Stack
Python 3.12+ (3.13 used) · Django 6 · Django REST Framework · SQLite (dev) / PostgreSQL (prod) · Gunicorn · WhiteNoise · Tesseract OCR · Poppler · Pydantic.
(Chosen over MERN so that auth, ORM, migrations, admin and testing come built-in and security defaults are strong.)

## Before you start: OCR tools (needed for the AI check)
The AI check reads scanned forms with **Tesseract** and scanned PDFs with **Poppler**. The site itself runs without them, but images and scanned PDFs cannot be read.
- **Windows**: install Tesseract (UB Mannheim build) and Poppler, then set `TESSERACT_CMD` and `POPPLER_PATH` in your environment (see `.env.example`).
- **macOS**: `brew install tesseract poppler`
- **Ubuntu/Debian**: `sudo apt install tesseract-ocr poppler-utils`

## Local setup
```bash
python -m venv venv && source venv/bin/activate     # Windows: venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo          # optional demo users + claims
python manage.py createsuperuser    # optional
python manage.py runserver
```
Open http://127.0.0.1:8000. Emails print to the terminal in dev.

Demo logins (after `seed_demo`, password `Demo@12345`): `claimant_demo`, `agent_demo`, `admin_demo`.
**Never run `seed_demo` or `seed_ai_demo` in production.**

Try the AI check: `python manage.py seed_ai_demo` creates four claims (clean, details mismatch, bad photo, severe damage). Log in as `admin_demo` and open **AI review**.

## AI claim check
Staff open a claim, press **Run AI check**, and the system reads the uploaded form and photos, builds the JSON record, validates it and either passes it or sends it to a person. A person approves, edits or rejects flagged claims on the **AI review** page. Approved data is stored as a signed, append-only record.
Details, thresholds and troubleshooting: `docs/AI_PIPELINE.md`.

**Important limit of this free version:** it cannot see damage in a photo. It checks photo quality (blur, light, size, duplicates) and guesses severity from the damage words and the claimed amount. Vision models are on the Version 2 list in `docs/UPGRADES.md`.

**Who decides:** agents review; an admin can step in but must write a reason (logged as an override); nobody reviews their own claim. Admins have an audit-log page and a record-integrity check under **Admin panel**.

Commands: `process_claim <CLM-…>` (show OCR text) · `extract_claim <CLM-…>` (show JSON and checks) · `process_pending` (check every claim without a result) · `verify_records` (detect tampering) · `seed_ai_demo`.

## Usage guide
- **Claimant**: Register → *New claim* → fill form, attach files → watch status on the claim page; reply to staff in *Messages*; add documents later.
- **Agent**: Sees unassigned + own assigned claims; updates status with a note (claimant is emailed/SMS'd).
- **Admin**: Everything above + assign agents, `/panel/users/` to change roles or deactivate accounts.
- To make the first admin: `python manage.py createsuperuser` (superusers have admin rights).

## Configuration (environment variables)
See `.env.example`. Key ones: `DEBUG`, `SECRET_KEY`, `ALLOWED_HOSTS`, `DATABASE_URL`, `EMAIL_*`, `TWILIO_*`, `MEDIA_ROOT`. AI check: `OCR_BACKEND`, `OCR_LANGUAGES`, `TESSERACT_CMD`, `POPPLER_PATH`, `AI_AUTO_PROCESS`, `RECORD_SIGNING_KEY`, `DB_SSL_REQUIRE`.

## Deployment
**Heroku**
```bash
heroku create && heroku addons:create heroku-postgresql
heroku config:set DEBUG=0 SECRET_KEY=$(python -c "import secrets;print(secrets.token_urlsafe(50))") \
  ALLOWED_HOSTS=<app>.herokuapp.com CSRF_TRUSTED_ORIGINS=https://<app>.herokuapp.com
heroku buildpacks:add --index 1 heroku-community/apt   # installs Tesseract/Poppler from Aptfile
git push heroku main
heroku run python manage.py createsuperuser
```
**AWS (container)**: build the `Dockerfile` (it installs Tesseract/Poppler; not yet tested by me), push to ECR, run on App Runner/ECS Fargate behind an ALB, RDS PostgreSQL for `DATABASE_URL`, SES for email.

> **Important:** Heroku/containers have ephemeral disks. Uploaded documents will be lost on restart unless you use persistent storage — switch `STORAGES["default"]` to S3 via `django-storages` before real use.

**Scalability**: stateless web tier (sessions in DB; use Redis cache/sessions if scaling out), run multiple Gunicorn workers/instances, Postgres with `conn_max_age`, indexes on `claimant,status`. Email/SMS are sent synchronously with `fail_silently`; for high volume move them to Celery.

## Testing
```bash
python manage.py test
```
215 tests (`pip install coverage; coverage run manage.py test; coverage report`). OCR tests are skipped automatically if Tesseract is not installed. Covers registration/roles, form + file validation, access control (cross-user 404s, 403s), status workflow + notifications, dashboard filters, API and user management. UAT script: `docs/UAT.md`.

## Docs
`docs/AI_PIPELINE.md` · `docs/UPGRADES.md` · `docs/API.md` · `docs/DATABASE.md` · `docs/UAT.md` · `docs/RESUME.md`

## Known limitations / next steps
SMS needs Twilio credentials; polling instead of WebSockets (Django Channels is the upgrade); no malware scanning of uploads; no password-reset email flow yet; status transitions are unrestricted for staff. AI check: no pixel-level damage analysis, English forms only by default, checks run on a button press (not in a background queue), personal data is protected by access control and an encrypted DB connection but not field-level encryption. See `docs/UPGRADES.md`.
