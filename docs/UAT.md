# User Acceptance Testing Plan

Use 3–5 testers per role (friends/classmates). Seed with `python manage.py seed_demo` or deploy a staging copy.

| # | Role | Scenario | Expected | Pass? |
|---|---|---|---|---|
| 1 | Claimant | Register with new email | Logged in, empty dashboard | |
| 2 | Claimant | Submit claim with 2 photos + 1 PDF | Claim `Received`, confirmation email | |
| 3 | Claimant | Submit with future date / short description / .exe file | Clear inline errors, nothing saved | |
| 4 | Claimant | Filter dashboard by status and date | Only matching claims shown | |
| 5 | Agent | Move claim to *Under Review* with note | Claimant gets email; timeline updates; claimant's open page refreshes within ~10 s | |
| 6 | Claimant | Reply to agent in Messages | Agent gets email | |
| 7 | Admin | Promote a user to Agent; assign them a claim | Agent sees claim in queue | |
| 8 | Claimant B | Open claimant A's claim URL | 404 | |
| 9 | Any | Use on phone | Layout usable | |

## AI check scenarios
Run `python manage.py seed_demo` then `python manage.py seed_ai_demo`. Log in as `admin_demo` (password `Demo@12345`) and open **AI review**. Needs Tesseract installed.

| # | Role | Scenario | Expected | Pass? |
|---|---|---|---|---|
| 10 | Admin | Open the "Clean claim" | Passed automatic checks, JSON link works | |
| 11 | Admin | Open "Details do not match" | Needs review, High priority, mismatch reasons listed | |
| 12 | Admin | Open "Bad photo" | Needs review, Normal priority, blur reason | |
| 13 | Admin | Open "Severe damage" | Needs review, High priority, severity reason | |
| 14 | Admin | Edit a field and approve | Status Verified, new version stored, original kept | |
| 15 | Admin | Reject without a note | Refused, note required | |
| 16 | Claimant | Open `/reviews/` | 403 | |
| 17 | Admin | Run `python manage.py verify_records` after approving | All records unchanged | |
| 18 | Claimant | Upload a form with the wrong policy number | Mismatch flagged for staff | |
| 19 | Admin | Approve a flagged claim without a note | Refused: reason required (override) | |
| 20 | Admin | Approve with a note, then open Audit log | Entry shows an "override" badge | |
| 21 | Agent | Open `/panel/audit/` and `/panel/integrity/` | 403 | |
| 22 | Agent | Review a claim where you are the claimant | Notice shown, no approve/reject buttons | |
| 23 | Admin | Press "Check all records now" | All records unchanged | |

## Feedback form (ask each tester)
1. Was anything confusing? Where did you get stuck? 2. How long did submitting a claim take? 3. Were notifications clear/timely? 4. What's missing? 5. Rate ease of use 1–5.

Record results, then list changes made. (Put these in your README/resume — "Improved X after UAT feedback" is a strong talking point.)
