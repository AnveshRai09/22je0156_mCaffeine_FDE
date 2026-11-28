# PEP Brands — PO Approval Tool

**Admission number:** 22JE0156 · **Full name:** Anvesh Rai

A small internal web app that replaces the inbox-and-spreadsheet Purchase Order process: login with
roles, an approval workflow enforced by the server, an append-only action history, original PDFs in
object storage, and automatic reading of digital PO PDFs.

---

## 1. Live URL and test logins

**Live URL:** https://two2je0156-mcaffeine-fde.onrender.com
· Health: https://two2je0156-mcaffeine-fde.onrender.com/health · API docs: `/docs`

| User | Password | Role | Why it exists |
|---|---|---|---|
| `creator1` | `PepTest@2026` | Creator | Raises POs |
| `creator2` | `PepTest@2026` | Creator | Tests that creators can't see each other's POs |
| `approver1` | `PepTest@2026` | Approver | Decides POs |
| `lead1` | `PepTest@2026` | Creator + Approver | Tests that nobody can approve their own PO |

Render's free tier sleeps when idle, so the first request can take 30–60 s.

## 2. Which Part 1 levels work

| Level | Status |
|---|---|
| **L1** — digital PDF → PO number, date, vendor, PO total; all checks; editable form; extraction method saved and shown | ✅ Working |
| **L2** — line items (SKU, description, qty, unit price, line total) in an editable table | ✅ Working |
| Optional OCR challenge | ❌ Not attempted. Unreadable PDFs show "can't be read automatically" and go to manual entry |

No seeded sample data: POs are created by uploading PDFs or with **Enter by hand**. Results on the live
site with the four samples:

| File | Result |
|---|---|
| `sample_1_digital.pdf` | All 4 header fields + 5 line items (wrapped MC-027 description joined), all checks pass |
| `sample_2_mismatch.pdf` | `P.O. #`, `20.11.2026`, `INR` parsed; **PO total flagged**: lines = ₹1,24,500, printed ₹1,42,500; submit blocked |
| `sample_3_resent.pdf` | **Rejected:** "PO number PO-2026-001 already exists" (any creator, any status); nothing stored |
| `sample_4_garbled.pdf` | "Text layer is garbled… enter the details by hand"; empty form; PDF still stored |

Checks run on the server on every save and again on submit: required fields, positive qty/price,
qty × price = line total (±₹1), sum of lines = PO total (±₹1), "Line items not checked" when there are no
lines, and duplicates via the DB unique constraint. Failed fields are highlighted.

## 3. How to run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env     # DATABASE_URL, SESSION_SECRET, SEED_PASSWORD, SUPABASE_URL, SUPABASE_SERVICE_KEY, SUPABASE_BUCKET
uvicorn app.main:app --reload     # creates tables + the 4 test users on startup
pytest -q                         # 16 tests: checks, parser on the 4 samples, every permission rule
bash tests/live_check.sh <URL> <SEED_PASSWORD>   # 26 curl checks of every rule against a running app
```
Without Postgres, `DATABASE_URL=sqlite:///local.db` works for a quick run (uploads still need Supabase).

## 4. Architecture diagram and request journey

```mermaid
flowchart LR
  B[Browser<br/>Jinja pages + fetch] -- "session cookie" --> A[FastAPI app<br/>Docker on Render]
  A -- "401 / 403 checks" --> W[workflow.py<br/>ownership + status rules]
  A -- "pdfplumber" --> P[parser.py → checks.py]
  A -- "REST, service key" --> S[(Supabase Storage<br/>private bucket)]
  W -- "SQLAlchemy" --> D[(Neon Postgres<br/>users · purchase_orders<br/>line_items · action_history)]
  A -- "10-min signed URL" --> B
```

**Request journey — creator clicks "Upload and read":**
1. **Browser** checks the size (≤ 5 MB) and sends `POST /api/pos/upload` (multipart) with the session cookie.
2. **Backend:** `current_user` loads the user from the signed cookie (no session → 401); `require_creator` checks the role (→ 403).
3. **Validation:** > 5 MB → 413; file not starting with `%PDF` → 400.
4. **Read:** `parser.read_po()` extracts the text layer, decides if it is readable, and parses the header and line items. If it isn't readable: empty fields, `extraction_method = manual`.
5. **Duplicate pre-check:** an existing PO number → 409, nothing stored.
6. **Storage:** PDF uploaded to the private bucket as `pos/<uuid>/<filename>`.
7. **Database:** one transaction inserts the DRAFT PO + line items. `UNIQUE(po_number)` is the real guard against two uploads at the same moment; if the insert fails, the stored PDF is deleted.
8. **Response:** the PO plus check results as JSON. The browser opens `/pos/<id>`, with failing fields highlighted for the creator to fix and submit.

Every request is logged to stdout as `timestamp level logger: METHOD path -> status (ms) uid=…`, which
shows in Render's log viewer. Unhandled errors log the traceback; users only see a friendly message. `/health`
runs `SELECT 1` and returns 503 when the DB is unreachable. Render uses it as its health-check path.

## 5. Readable vs unreadable PDFs

`app/services/parser.py` → `text_quality()` (l. 32) and `is_usable()` (l. 45). Having text is not enough
(sample 4 has 328 characters, all garbage), so the tool checks that the text **makes sense**:
- fewer than 30 characters → no text layer (scan or photo);
- under 85 % normal characters (letters, digits, punctuation, ₹) → garbled (sample 4: 11 %; samples 1–3: 100 %);
- fewer than 2 PO keywords (purchase, order, total, vendor, qty, date, PO…) → not readable as a PO;
- under 50 % of words containing a vowel → random letter soup.

Any failure → the form stays empty and the user is told why. The form is never filled with garbage.

**How I would add OCR:** when `is_usable()` fails, render each page to an image at 300 dpi, deskew and
threshold it, and run Tesseract (`apt-get install tesseract-ocr` in the Dockerfile + `pytesseract`). The OCR
text goes through the **same** `is_usable` → parser → `checks.py` path, with `extraction_method = "ocr"`.
OCR mistakes (0↔O, 1↔l, dropped commas or decimal points) are caught by the existing maths checks
(qty × price ≠ line total, lines ≠ total) and highlighted for the creator. The parser already accepts
sample 4's labels ("Purchase Order No.", "Order Date", "Grand Total", `Sr.` column, `Rs.`).

## 6. 401 / 403 / 404 choices and where each check lives

| Rule | Code | Where in the code |
|---|---|---|
| No valid login | **401** | `app/auth.py` `current_user` (l. 38), a dependency of every API route |
| Wrong role (creator approving; approver creating/editing) | **403** | `app/auth.py` `require_creator` (l. 46), `require_approver` (l. 52) |
| Approving/rejecting a PO you created (e.g. `lead1`) | **403** | `app/services/workflow.py` `decide()` (l. 177), and again in the SQL `WHERE creator_id != user` (l. 187) |
| Opening/editing/submitting another creator's PO | **404** | `workflow.py` `_can_view()` / `get_visible_po()` (l. 44–54) |
| Editing a SUBMITTED/APPROVED PO | **409** | `workflow.py` `save_po()` (l. 98) |
| Deciding a non-SUBMITTED PO; second approve | **409** | `workflow.py` `decide()` (l. 182) + atomic `UPDATE … WHERE status='SUBMITTED'` (l. 187–193) |
| Reject without a reason | **400** | `workflow.py` `decide()` (l. 180) |
| Submit while checks fail | **422** | `workflow.py` `submit()` (l. 151), which re-runs `checks.py` on stored data |
| Duplicate PO number | **409** | `UNIQUE(po_number)` in `app/models.py` (l. 42), caught in `save_po()` (l. 115) |

**Why 404 (not 403) for another creator's PO:** a 403 would confirm that the id exists and belongs to
someone else, so a creator could probe ids. A 404 reveals nothing. Approvers can open other creators'
POs once submitted, never their drafts. The duplicate message also never says whose PO it is.

**Atomic transitions:** submit, approve and reject are one conditional `UPDATE` with the expected status in the
`WHERE`. If `rowcount != 1`, someone else got there first → 409, so two Approve clicks can't both succeed.
**History:** one `action_history` row per SUBMIT / RESUBMIT / APPROVE / REJECT with user, from→to status,
reason, and the database clock time. There are no update/delete routes; it is shown on the PO page. Hiding buttons
in the UI is only for convenience. The rules are tested by calling the API directly (`tests/test_workflow.py`, `tests/live_check.sh`).

## 7. Key decisions and libraries

- **FastAPI** (Python 3.11): small and typed, with automatic `/docs`; Python has the best PDF tooling. **Jinja2 + plain JS** pages served by the same app (one deploy, no CORS); the pages call the same JSON API as curl.
- **Neon Postgres** via **SQLAlchemy 2 + psycopg 3**. Tables are created on startup (`create_all`).
- **bcrypt** (cost 12) for passwords; **Starlette SessionMiddleware** for a signed, httpOnly, 8 h cookie. Test users are created on startup with the password from the `SEED_PASSWORD` env var, so it's never in code.
- **Money** as integer **paise** (`BigInteger`), parsed through `Decimal`, never float. `₹1,24,500.00`, `Rs. 124500`, `INR 1,24,500` and `124,500` all give `12450000`. **Dates** stored as ISO `DATE`, shown as DD-MM-YYYY; accepts `-` `/` `.` and `15 Nov 2026`, assuming day-month-year.
- **pdfplumber** for the text layer, with a regex parser for label variants (`PO Number`, `P.O. #`, `Order No.`, `Purchase Order No.`) and wrapped descriptions.
- **Supabase Storage**, private bucket over REST (`httpx`). PDFs open through 10-minute signed URLs issued after the same visibility check as the PO.
- **Docker on Render** (free), with `/health` as Render's health-check path. Secrets only in Render env vars; `.env.example` holds the names.
- **No starter template.** Built in one Claude session: share link https://claude.ai/share/49fbb158-42b7-4073-90ad-53bc8b7016ec, export in `/ai-session/`.

## 8. Known limitations and next steps

- **No OCR** yet: scans and garbled PDFs are manual entry (plan in section 5).
- The parser is regex/line based. It handles the sample layouts and common label variants; very different tables (numbers on a second line, multi-page tables) may need manual correction.
- Users are seeded only. Next: admin-managed roles (RBAC table), deactivate instead of delete, company SSO, and amount-based approval limits.
- No login rate limiting or CSRF tokens (cookie is `SameSite=Lax`, writes are JSON fetches). I'd add both for production.
- `create_all` instead of migrations; next step is Alembic.
- Free tiers: Render sleeps, Neon suspends when idle, Supabase pauses after about a week idle (Dashboard → project → **Restore**).
