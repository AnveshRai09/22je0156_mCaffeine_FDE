# PEP Brands — PO Approval Tool

**Admission number:** 22JE0156 · **Name:** Anvesh Rai

A small internal web app that replaces the inbox-and-spreadsheet Purchase Order process:
login with roles, an approval workflow enforced by the server, an append-only action
history, PDFs kept in object storage, and automatic reading of digital PO PDFs.

## Live app and test logins

**URL:** https://two2je0156-mcaffeine-fde.onrender.com · **Health:** https://two2je0156-mcaffeine-fde.onrender.com/health · API docs: https://two2je0156-mcaffeine-fde.onrender.com/docs

| Username | Password | Role | Why it exists |
|---|---|---|---|
| `creator1` | `__SEED_PASSWORD__` | Creator | Raises POs |
| `creator2` | `__SEED_PASSWORD__` | Creator | Can't see creator1's POs |
| `approver1` | `__SEED_PASSWORD__` | Approver | Decides POs |
| `lead1` | `__SEED_PASSWORD__` | Creator + Approver | Can't approve own POs |

> Render's free tier sleeps when idle — the first request can take 30–60 s.
> Neon also suspends when idle; the first query after a pause is a bit slower.

## What works

| Part | Status |
|---|---|
| Core A — login (bcrypt), roles, status flow, approve/reject rules, action history | ✅ |
| Core B — Render + Neon Postgres + Supabase Storage (private bucket, signed links), `/health`, friendly errors, logs, env-var secrets | ✅ |
| Part 1 L1 — digital PDF → PO number, date, vendor, total, all checks, editable form, extraction method shown | ✅ |
| Part 1 L2 — line items (SKU, description, qty, unit price, line total) in an editable table | ✅ |
| OCR (optional) | ❌ not attempted — scans/garbled PDFs get a clear "enter by hand" message (see below) |

Tested with all four sample PDFs (`tests/samples/`):
sample 1 → all fields + 5 lines (incl. the wrapped MC-027 description), checks pass ·
sample 2 → PO total flagged (lines = ₹1,24,500, printed ₹1,42,500), submit blocked ·
sample 3 → "PO number PO-2026-001 already exists" (any creator) ·
sample 4 → "text layer is garbled… enter by hand", empty form, PDF still stored.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill in DATABASE_URL, SUPABASE_*, SESSION_SECRET, SEED_PASSWORD
uvicorn app.main:app --reload   # tables + the 4 test users are created on startup
pytest -q                       # 16 tests: checks, parser on samples, every permission rule
bash tests/live_check.sh <URL> <SEED_PASSWORD>   # 26 curl checks of every rule against a running app
```
For a quick local run without Postgres, `DATABASE_URL=sqlite:///local.db` works (uploads need Supabase).

## Architecture

```mermaid
flowchart LR
  B[Browser<br/>Jinja pages + fetch] -- "cookie session" --> A[FastAPI on Render<br/>Docker, free tier]
  A -- "auth deps: 401/403" --> W[workflow.py<br/>ownership + status rules]
  A -- "pdfplumber" --> P[parser.py + checks.py]
  A -- "REST, service key" --> S[(Supabase Storage<br/>private bucket)]
  W -- "SQLAlchemy" --> D[(Neon Postgres<br/>users · purchase_orders<br/>line_items · action_history)]
  A -- "signed URL, 10 min" --> B
```

**Request journey — creator clicks "Upload and read":**

1. **Browser** checks size (≤ 5 MB) and sends `POST /api/pos/upload` (multipart) with the session cookie.
2. **Backend auth**: `current_user` loads the user from the signed session cookie (no session → 401);
   `require_creator` checks the role (approver-only → 403).
3. **Validation**: rejects > 5 MB (413) or files not starting with `%PDF` (400).
4. **Read**: `parser.read_po()` extracts the text layer, scores whether it's readable, and if so parses
   header + line items. Unreadable → empty fields, `extraction_method = manual`.
5. **Duplicate pre-check**: if the PO number already exists → 409, nothing stored.
6. **Storage**: PDF uploaded to the private Supabase bucket under `pos/<uuid>/<filename>`.
7. **Database**: one transaction inserts the DRAFT PO + line items. The `UNIQUE(po_number)` constraint is
   the real duplicate guard (two uploads at once); if the insert fails the stored PDF is deleted.
8. **Checks** run on the saved values and come back with the PO as JSON.
9. **Browser** redirects to `/pos/<id>`: review form with failing fields highlighted; the
   creator edits, saves and submits. Submit re-runs every check on the server.

Every request is logged as `timestamp level logger: METHOD path -> status (ms) uid=…` to stdout,
which is what Render's log viewer shows. Unhandled errors log a full traceback but the user only
sees "Something went wrong on our side".

## Readable vs unreadable PDFs

`app/services/parser.py` → `text_quality()` / `is_usable()`. Having text isn't enough
(sample 4 has 328 characters of text, all garbage), so the tool checks if the text *makes sense*:

- **< 30 characters** → no text layer (a scan or photo).
- **< 85 % normal characters** (letters, digits, punctuation, ₹) → garbled. Sample 4 scores 11 %; samples 1–3 score 100 %.
- **< 2 PO keywords** (purchase, order, total, vendor, qty, date, PO…) → not a PO / garbled.
- **< 50 % of words contain a vowel** → random letter soup.

If any of these fail, the form is left empty, the user sees why, and enters it by hand. The form is never filled with garbage.

**How I'd add OCR:** when `is_usable()` fails, rasterise each page (pdf2image/pdfplumber at
300 dpi), deskew/threshold it, run Tesseract (`pytesseract`, installed via `apt` in the
Dockerfile), then send that text through the **same** `is_usable` → parser → `checks.py` path
with `extraction_method = "ocr"`. OCR misreads (0↔O, 1↔l, dropped commas or decimal points)
show up in the existing checks: qty × price ≠ line total, lines ≠ PO total, non-numeric amounts.
Those fields get highlighted for the creator. The parser also accepts the sample-4 template
labels ("Purchase Order No.", "Order Date", "Grand Total", an `Sr.` column, `Rs.`).

## Permission rules: status codes and where they live

| Rule | Code | Where |
|---|---|---|
| No valid login | **401** | `app/auth.py` `current_user` (l. 38) — a dependency on every API route |
| Wrong role (creator approving, approver creating/editing) | **403** | `app/auth.py` `require_creator` (l. 46), `require_approver` (l. 52) |
| Approving/rejecting your own PO (`lead1`) | **403** | `app/services/workflow.py` `decide()` (l. 177), and again in the SQL `WHERE creator_id != user` (l. 187) |
| Opening/editing/submitting another creator's PO | **404** | `workflow.py` `get_visible_po()` / `_can_view()` (l. 44–54) |
| Editing a SUBMITTED/APPROVED PO | **409** | `workflow.py` `save_po()` (l. 98) |
| Deciding a PO that isn't SUBMITTED, second approve | **409** | `workflow.py` `decide()` (l. 182) + atomic `UPDATE … WHERE status='SUBMITTED'` (l. 187–193) |
| Reject without a reason | **400** | `workflow.py` `decide()` (l. 180) |
| Submit with failing checks | **422** | `workflow.py` `submit()` (l. 151), which re-runs `checks.py` on stored data |
| Duplicate PO number | **409** | DB `UNIQUE(po_number)` (`app/models.py`), caught in `save_po()` (l. 115) |

**Why 404 and not 403 for other people's POs:** a 403 would confirm that PO id 17 exists and
belongs to someone else, so a creator could probe ids. A 404 says nothing. Approvers can
open other creators' POs once they are submitted (never their drafts). The duplicate message
also only says the number exists, never whose PO it is.

**Atomic transitions:** approve, reject and submit are a single conditional `UPDATE` (status
in the `WHERE`); if `rowcount != 1` someone else got there first → 409. Two Approve clicks at
once can't both succeed. The UI hides buttons for convenience only; `tests/test_workflow.py`
calls the API directly to test every rule.

**History** (`action_history` table): one row per SUBMIT, RESUBMIT, APPROVE and REJECT, with the user,
the from→to status, the reason, and `created_at` from the database clock (server time). There is no
update or delete route for it.

## Key decisions and libraries

- **FastAPI** (Python 3.11): small, typed, and gives `/docs` for free. Python has the best PDF libraries.
- **Jinja2 + plain JS**, served by the same app: one deploy and no CORS. The pages call the same JSON API as curl does.
- **SQLAlchemy 2 + psycopg 3** on **Neon Postgres**. Tables are created on startup (`create_all`); no migration tool, to save time.
- **bcrypt** (direct, cost 12) for passwords. **Starlette SessionMiddleware** for a signed, httpOnly, 8 h cookie.
- **Money** stored as integer **paise** (`BigInteger`); parsing goes through `Decimal`, never float.
  `₹1,24,500.00`, `Rs. 124500`, `INR 1,24,500` and `124,500` all become `12450000`. Tolerance is ₹1.
- **Dates** stored as `DATE` (ISO) and shown as DD-MM-YYYY. Accepts `-` `/` `.` separators, `15 Nov 2026`, assumes day-month-year.
- **pdfplumber** for the text layer; regex parser for label variants (`PO Number`, `P.O. #`, `Order No.`, `Purchase Order No.`) and wrapped descriptions.
- **Supabase Storage** private bucket over REST (`httpx`), served through 10-minute signed URLs minted after the same visibility check as the PO.
- **Docker on Render**, so Tesseract can be added later with one `apt-get` line.
- No starter template was used. Built with Claude (transcript in `/ai-session/`).

## Known limitations / next steps

- No OCR yet. Scans and garbled PDFs are manual entry (plan above).
- The parser is regex/line-based. It handles the sample layouts and common label variants, but a very different table layout (multi-line rows with numbers on the second line, multi-page tables) may need fixing by hand.
- Seeded users only, with no user management or password reset. There's no rate limiting on login.
- No CSRF token: session cookie is `SameSite=Lax` and all writes are JSON/fetch. I'd add CSRF tokens for production.
- `create_all` instead of real migrations; I'd move to Alembic.
- Free tiers: Render sleeps, Neon suspends, and Supabase pauses after about a week idle (Dashboard → project → **Restore**).

## Interview scenario: "Approve is failing and 12 POs are due by noon"

1. Open `/health`. A 503 with `db: unreachable` means it's the database (Neon suspended or the connection string changed). A 503 with `not configured` means `DATABASE_URL` is missing.
2. Check Render → Logs and filter for `approve` around the reported time. Every request is logged with status and uid; a 409 means it was already decided, a 403 means the user isn't an approver or is the PO's creator, and a 500 shows the traceback.
3. Reproduce as `approver1` with curl: `POST /api/pos/<id>/approve`.
4. Check config: Render env vars (`SESSION_SECRET` changed → everyone logged out), recent deploys (roll back in Render), Neon and Supabase status.
