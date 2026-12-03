# AI Claim Pipeline

Free version (Version 1). Everything runs locally; no paid API. Upgrade path: `docs/UPGRADES.md`.

## Flow
1. **Ingest** (`ai/ingestion.py`, `ai/ocr.py`): every uploaded file is read. Text/typed PDFs are read directly; images and scanned PDFs go through Tesseract (PDFs via Poppler). Per-file OCR text and confidence are saved on `ClaimDocument`.
2. **Extract** (`ai/extractor.py`): label rules find customer name, policy number, accident date, vehicle make/model/year and damage text. The claimant's typed description fills gaps. Missing values stay `null`.
3. **Photos** (`ai/damage.py`): blur, brightness, size and duplicate checks. Severity (`minor/moderate/severe`) is guessed from damage words and the claimed amount.
4. **Validate** (`ai/validation.py`): JSON syntax, required fields, types, then consistency with what the claimant typed.
5. **Decide** (`ai/review.py`): any flag sends the claim to a person; otherwise it passes automatically.
6. **Store** (`ai/storage.py`): approved or auto-passed data becomes a signed, append-only `VerifiedClaimData` row.

## JSON format
```json
{"customer_name":"Devi Nair","policy_number":"POL-123456",
 "accident_description":"…","vehicle_details":{"make":"Maruti","model":"Swift","year":2019},
 "damage_description":"…","images":["…"]}
```
Required: `customer_name`, `policy_number`. Everything else may be `null`.

## Statuses
`processing` → `needs_review` | `auto_verified` → `verified` | `rejected`; `failed` if nothing could be read.

## Flags and thresholds
| Flag | Priority |
|---|---|
| Policy number / name / accident date mismatch with typed claim, date in the future, duplicate photos, severe damage | **High** |
| Missing required field, confidence < 0.60 (`REVIEW_MIN_CONFIDENCE`), blurry/dark/bright/small photo, vehicle or damage mismatch, low OCR quality | Normal |

Photo limits: blur score < 40, shorter side < 480 px, brightness < 40 or > 225, duplicate distance ≤ 5.
Severity amounts: moderate ≥ 50,000, severe ≥ 300,000 (`DAMAGE_AMOUNT_*`).
Confidence = completeness × OCR quality (forms only) × photo quality.

## Human review
Staff only, at **AI review**. Actions: approve, approve with edits, reject (note required). Original machine values are kept when edited. Every action is written to `AuditLog`.

## Who may decide (v1.1)
- **Agents** run the AI check and approve / edit / reject on claims they can see (unassigned + assigned to them). A note is required to reject.
- **Admins** can do the same but it counts as an **override**: a written reason is required to approve or re-open, and the audit entry is marked `override`.
- **Nobody reviews their own claim**, whatever their role.
- Admins also get `/panel/audit/` (who did what) and `/panel/integrity/` (signature check of all records).

## Security
Object-level access (404 for non-owners), staff-only review, HMAC-SHA256 signature on every stored record, append-only models (update/delete blocked in code), audit log without personal values, encrypted DB connection in production. `python manage.py verify_records` re-checks all signatures. Set `RECORD_SIGNING_KEY` in production and never change it.

## Limits (honest list)
- Cannot see damage in photos; severity is a guess from words and amount.
- Label-based extraction: unlabelled or handwritten forms will give nulls and go to review.
- English OCR by default.
- Runs when staff press the button (or in the request if `AI_AUTO_PROCESS=1`); about 1 s per claim with clean images on a laptop (4 claims in 3.6 s here), more for large scanned PDFs.
- Append-only is enforced by the application; the database itself is not locked down.

## Troubleshooting
| Message | Fix |
|---|---|
| Tesseract is not installed or not on PATH | Install it, or set `TESSERACT_CMD` |
| Poppler is not installed | Install it, or set `POPPLER_PATH` (folder with `pdftoppm.exe`) |
| language 'xxx' not found | Install that Tesseract language pack or set `OCR_LANGUAGES=eng` |
| PDF over the page limit / password-protected | Ask for a shorter or unlocked PDF |
| `verify_records` reports a changed record | Record was edited outside the app, or `RECORD_SIGNING_KEY` changed |
| Tests skipped | Tesseract not found; install it to run the OCR tests |

## Commands
`process_claim`, `extract_claim`, `process_pending`, `verify_records`, `seed_ai_demo` (needs `seed_demo` first).
