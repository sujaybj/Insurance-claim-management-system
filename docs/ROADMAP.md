# ClaimDesk Roadmap and Release Plan

Each release is one GitHub tag. "UPGRADES row" numbers refer to `docs/UPGRADES.md`.

| Version | Theme | Contents | UPGRADES rows |
|---|---|---|---|
| **v1.0.0** | AI claim check (free version) - DONE | Steps 1-8: ingestion/OCR, extraction, photo checks, validation, human review, signed storage, tests, docs | - |
| **v1.1.0** | Roles and governance - DONE | AI review for agents; admin audit-log page and integrity check in the site; no approving your own claim; admin override (logged); admin can see but not edit verified records | - |
| **v1.2.0** | UI/UX redesign | Dashboard status cards, side-by-side review page, priority colours, mobile polish, screenshots in README | - |
| **v1.3.0** | Production ready | Deploy (Heroku or Docker, test the Docker build); S3 file storage; password reset by email; malware scan of uploads; fixes from UAT with 3-5 testers per role; project report + viva Q&A | 6, 9, 10 |
| **v1.4.0** | Background work and alerts | Celery + Redis for the AI check and notifications; alert reviewers on high-priority flags; WebSockets instead of polling | 5, 7, 8, 14 |
| **v1.5.0** | Data protection | Field-level encryption of personal data; separate DB user without UPDATE/DELETE on record tables; backups; RECORD_SIGNING_KEY rotation plan | 15, 16 |
| **v2.0.0** | Smarter AI (paid API / vision) | Vision LLM or cloud OCR; LLM field extraction for any form layout; vision damage analysis (or local detector - check licence); better confidence score; Hindi/regional OCR | 1, 2, 3, 4, 11, 12, 13 |

## Per-release routine
```bash
git checkout -b release/v1.1.0
# build the upgrade, then:
python manage.py test            # all tests must pass
git add . && git commit -m "v1.1.0: roles and governance"
git checkout main && git merge release/v1.1.0
git tag -a v1.1.0 -m "Roles and governance" && git push origin main --tags
```
On GitHub, create a Release from the tag and paste that row's contents as the notes.

## Rules
- One theme per release; tests added with every feature; update README and docs in the same release.
- Update `docs/UPGRADES.md` whenever a shortcut is taken.
- v2.0.0 only starts after v1.3.0 is deployed and tested by real users.
