# Resume Section

**ClaimDesk — Insurance Claim Management System** | Python, Django, DRF, PostgreSQL, Docker, Heroku/AWS | [GitHub link] · [Live demo]
- Built a full-stack web app letting claimants submit/track insurance claims, with role-based access (claimant, agent, admin) and an admin panel for user and claim management.
- Designed a relational schema (users, claims, documents, status history, messages) with FK constraints, indexing and an audit trail of every status change.
- Implemented validated multi-file uploads (type/size checks) and permission-checked file serving; enforced object-level access control so users can only see their own claims.
- Added email/SMS notifications on status changes and a REST status API powering live claim tracking.
- Built an AI claim-processing pipeline (Tesseract OCR, rule-based extraction, Pydantic validation, photo-quality checks) that outputs structured JSON, flags uncertain or high-severity claims for human review, and stores approved records as HMAC-signed, append-only rows with an audit log.
- Wrote 215 automated tests covering access control, validation, workflow, API, OCR failures and the AI pipeline; containerised with Docker and deployed on <Heroku/AWS> with PostgreSQL.

**Challenges & how I solved them (for interviews):**
- *Data privacy*: users could guess claim/document IDs → scoped every query through one `claims_visible_to()` helper and return 404 for non-owners; tests assert it.
- *Privilege escalation*: public signup must never create admins → role is not a form field; promotion only via admin panel; admins can't demote themselves.
- *Unsafe uploads*: whitelisted extensions, size limits, random filenames, served via authenticated view instead of public media URL.
- *Notification reliability*: email/SMS failures must not roll back a status update → `fail_silently`/try-except; documented Celery as the scale-up path.
- *Ephemeral cloud disks*: identified that container storage loses uploads → documented S3 migration.
- *Messy OCR text*: labels broke across columns and noise became data → column splitting, lead-word protection, and sending anything uncertain to a person instead of guessing.
- *Trust in stored data*: made records append-only with HMAC signatures and a `verify_records` command so tampering is detected; audit log holds no personal values.
- *Governance*: separated duties (agents decide, admins audit; admin overrides need a written reason; no self-review) with an admin audit-log page and signature integrity check.
- *Honest limits*: the free version cannot see damage in photos, so severity is labelled a guess and vision models are planned for Version 2 (`docs/UPGRADES.md`).
