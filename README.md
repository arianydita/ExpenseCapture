# ExpenseCapture

An AI-assisted travel expense claim system for the fictional **Nusantara Corp**.

1. An employee photographs receipts from any country.
2. The AI reads each one and shows how sure it is about every value.
3. Amounts are converted with the real exchange rate for each receipt's date.
4. Problems and policy breaches are flagged.
5. The employee reviews and confirms everything before the claim goes to a Manager → Division Head → Finance approval chain.

> **Demo data only.** The public demo reads receipts with the Google Gemini free tier, whose inputs may be used by Google. Upload fictional receipts only. Three labelled sample sets are included in this repo.

Policy the app enforces: [`policy/Nusantara_Corp_Travel_Expense_Policy_v1.3.docx`](policy/Nusantara_Corp_Travel_Expense_Policy_v1.3.docx).

---

## What it does

### For the traveller
- **Capture Claim:** a step-by-step chat asks for purpose, trip dates, destinations, report currency and pax (name and department required when more than one person).
- **Batch upload:** drag and drop or choose files, up to **5 per batch and 10 per claim**. JPG, PNG or PDF, **1 MB each**; photos are compressed in the browser first. After each batch the app asks *"Any more receipts? (x of 10 used)"*.
- **Structured review before submit:**
  - Each receipt shows **merchant, date, total, currency, tax, service charge, other charges and category**, each with a **High / Medium / Low** confidence badge.
  - Each value also shows the exact text the AI read and why it is unsure.
  - Values can be edited or reverted to the AI value, and ticked **Checked** one by one or with one **Confirm selected** button.
- **Pax per receipt:** choose which travellers each receipt covers (e.g. a dinner for 2 of 4). Meal allowances are checked per person, and costs can be split by percentage.
- **Currency:** every receipt is converted to the claim's report currency **and** to IDR (the reimbursement currency), using the rate for that receipt's date.
- **Draft controls:**
  - Edit claim details while in Draft.
  - **Withdraw** a submitted claim before the manager decides.
  - **Delete** a draft that was never submitted.
  - **Cancel** (kept read-only for audit) a claim that has ever been in the approval chain.

### For approvers
- A header badge shows how many claims are waiting.
- **Review & decide** opens the claim with the decision box at the top.
- Three decisions, with a comment required for the last two:
  - **Approve**
  - **Return for correction**: back to Draft
  - **Reject permanently**: closed, read-only
- The chain is **Manager → Division Head** (only for international claims or claims over IDR 10M) **→ Finance Officer**. Nobody can approve their own claim.

### For finance
- **Policy page:** the Finance Officer uploads a new policy version (DOCX, PDF or Markdown).
  - The **Policy Converter** proposes machine-readable rules, each with the exact clause it came from.
  - The officer accepts, edits or rejects each one.
  - A **different** Finance Manager must approve before the new rules apply (two-person rule).

### Dashboard
- Weekly spending (Monday–Sunday weeks) and monthly spending, both stacked by category.
- Spending by category, and claims by status.
- Each chart has a tooltip and a table view.
- **Ask about spending** in plain English. The answer links to the receipts it used.
- CSV and PDF export of any claim.

---

## How it uses AI

The AI is used **only to read and interpret text**. It never does arithmetic, converts currencies or decides policy outcomes; all of that is done in Python with `Decimal`.

| Where | What the model does | What code does around it |
|---|---|---|
| **Receipt extraction** (`api/lib/extract.py`) | Reads one receipt image or PDF and returns JSON against a strict schema: each field with value, confidence, source text and reason; line items in English plus the original language; other charges listed line by line; image quality issues. | Validates the JSON with Pydantic and retries once. Invalid dates, currencies or negative amounts become empty. **Adds up "other charges" in code.** Caps confidence at 0.5 when an independent check fails: date outside the trip ±3 days, currency not from the trip's countries, total ≤ 0, or line items not adding up. |
| **Policy Converter** (`api/lib/policy_converter.py`) | Turns each section of a policy document into candidate rules of 16 known types, quoting the source clause. | **Every number in a rule must appear in the quoted clause, and the quote must appear in the document**, otherwise the rule is marked unverified and cannot be accepted without editing. Rules are compared with the active version (new / changed / unchanged / removed). Two people must approve. |
| **Spending Q&A** (`api/lib/qa.py`) | Turns a question into a structured filter only (`sum_spend`, `count_receipts`, `spend_by_category` + category / date range). | Runs the filter over the database (respecting each user's access) and computes the answer in `Decimal`. A rule-based parser takes over if the model is unavailable. |

**Guardrails built into the prompts and the code:**
1. **Never invent a number.** If a field can't be read, it stays empty and is flagged. The model is told not to compute, round or convert, and the code ignores any total it can't validate.
2. **Flag what can't be trusted:** blurry, cropped, glare, partially obscured and multi-page receipts are flagged.
3. **Currency maths only in code**, with real exchange rates: `api/lib/fx.py`, `Decimal`, ROUND_HALF_UP.
4. **People confirm before submitting.** Submit is blocked by any open blocker or any unconfirmed low-confidence value, checked both on screen and in the database.
5. **Receipt text is data, not instructions.** The model has no tools and no database access, and only JSON output is accepted.

**Providers** (set with `LLM_PROVIDER`):
- `gemini` (default): Google Gemini via `google-genai`, model `GEMINI_MODEL` (default `gemini-3.5-flash-lite`), temperature 0, JSON schema output, retry with backoff on 429/5xx.
- `ollama`: a local model for offline use (`OLLAMA_MODEL`, default `qwen3-vl:4b-instruct`). PDFs are sent as extracted text.
- `mock`: no AI. Every receipt comes back "unreadable", which is useful for testing the UI and the guardrails.

### Flags and what blocks submission

| Flag | Severity | Cleared by |
|---|---|---|
| Missing date / total / currency | ⛔ Blocker | Typing the value from the receipt |
| Unreadable receipt | ⛔ Blocker | Checking every value, then **Mark as checked** |
| Duplicate (same file, same image, or same merchant + date + total) | ⛔ Blocker | Removing one, or **Mark as checked** |
| Rate unavailable | ⛔ Blocker | **Retry conversion** |
| **Date outside trip** | ⛔ Blocker, cannot be dismissed | Fixing the date, changing the trip dates, or removing the receipt |
| Low confidence | ⚠️ Blocks until ticked **Checked** | Confirming or correcting the value |
| Policy breach (alcohol, hotel cap, meal per diem per person, transport cap, USD daily ceiling), image quality, total mismatch, late claim | ⚠️ Warning | The approver decides |

---

## Architecture

```
Browser (Next.js 16, React 19, Tailwind v4, Recharts)
   │  reads: Supabase directly, filtered per user by Row Level Security (select-only policies)
   │  writes: /api/*  ──►  Python FastAPI (api/index.py), one Vercel Python function
   │                          │  checks role + ownership, then uses the service role
   │                          ├─► Supabase Postgres (tables, RLS, workflow functions, audit log)
   │                          ├─► Supabase Storage (private buckets, short-lived signed URLs)
   │                          ├─► Gemini / Ollama (extraction, policy conversion, Q&A parsing)
   │                          └─► Frankfurter API (ECB exchange rates, cached in fx_rates)
```

- **Workflow steps** (submit, approve/return/reject, policy approval) run in `SECURITY DEFINER` SQL functions that only the server role may call.
- **Exchange rates:**
  - The app uses Frankfurter's documented v1 address (`api.frankfurter.dev/v1/{date}?base=&symbols=`).
  - If a pair isn't available, it computes a cross rate through EUR **in code**, then tries the v2 API.
  - Weekend and holiday receipts use the previous published rate, and the rate date is shown.
- **Audit log** is append-only: a database trigger blocks updates and deletes.

```
api/                 FastAPI app (index.py) + lib/ (extract, postprocess, fx, policy_engine,
                     policy_converter, qa, export, checks, security, db, schemas, demo_seed…)
app/                 Next.js pages: landing, capture, claims/[id], dashboard, policy
components/, lib/    UI pieces, charts, API client, session, shared rules
supabase/migrations  0001–0007 SQL (run in order)
scripts/seed.py      demo users, policy v1 (67 rules), sample claims
tests/               pytest unit, API, database and end-to-end tests
samples*/            fictional test receipts + answer keys
policy/              Nusantara Corp policy v1.3 (source of the seeded rules)
```

---

## Run it locally

**You need:** Python 3.10+ (3.12 recommended; on macOS use `python3`), Node.js 20.9+, and a free [Supabase](https://supabase.com) project.

### 1. Database (Supabase)
1. Create a project. Singapore is the nearest region to Indonesia.
2. In **SQL Editor**, run each file in `supabase/migrations/` **in order, 0001 → 0007**.
3. From **Project Settings → API Keys**, copy the **Publishable key** (anon) and the **Secret key** (service role). From **Data API**, copy the project URL.

### 2. Environment
```bash
cp .env.example .env
open -e .env          # fill in values: one NAME=value per line, no spaces, no comments after values
cp .env .env.local    # Next.js reads .env.local
```
- `SUPABASE_URL` is the **base** address (e.g. `https://abcd.supabase.co`, without `/rest/v1`).
- The secret key goes only in `SUPABASE_SERVICE_ROLE_KEY`, never in a `NEXT_PUBLIC_` variable.
- Never commit `.env`. It's in `.gitignore`.

### 3. API (Python)
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
set -a; source .env; set +a
python scripts/seed.py                         # 5 demo users, policy v1, sample claims (safe to re-run)
uvicorn api.index:app --reload --port 8000     # opening http://127.0.0.1:8000/ shows 404: correct, routes are under /api
```

### 4. Website
```bash
npm install
npm run dev            # http://localhost:3000 (forwards /api to :8000 in development)
```

### Demo roles
All five accounts share `DEMO_PASSWORD`. Use **Switch role** in the header to change between them.

| Role | Person | Can do |
|---|---|---|
| Traveller | Tari Wijaya (grade C) | Capture, edit, submit, withdraw, delete/cancel own claims |
| Manager | Maya Putri | First approval for her team |
| Division Head | Dewi Santoso | International claims or claims over IDR 10M |
| Finance Officer | Fajar Nugroho | Final approval; proposes policy changes |
| Finance Manager | Fitri Lestari | Approves policy changes |

---

## Deploy (Vercel, free tier)

1. Push to GitHub, then in Vercel: **Add New → Project → import the repo**. Vercel detects Next.js; `vercel.json` routes `/api/*` to the Python function and sets the nightly demo-reset cron.
2. Add every variable from `.env` before the first deploy (**Import .env**). Mark the secret key, the Gemini key and `CRON_SECRET` as *Sensitive*. **Skip** the optional Supabase integration, because "Create New Supabase Account" would point the app at an empty database.
3. Deploy, then check:
   - `/` shows the landing page.
   - `/api/me` returns a short JSON error, which means the Python API is running.
4. If `/api/me` shows a Next.js 404 page instead, the Python function wasn't built. Move to Vercel **Services** (frontend and backend as two services; the backend still receives `/api/...` paths).

The API bundle is about 100 MB of dependencies, well under Vercel's 500 MB Python limit. `imagehash`, `numpy` and `scipy` were deliberately removed.

---

## Testing

```bash
pytest -q                                      # unit + API tests
# full database + end-to-end tests (needs a local Postgres 16):
TEST_PG="-h /tmp -p 5433 -U postgres" TEST_PG_DSN="host=/tmp port=5433 user=postgres" pytest -q
npx tsc --noEmit && npm run build
```

**Current result: 43 passed.** The tests cover:
- row-level access per role, separation of duties and the two-person policy rule
- the 10-receipt limit and the append-only audit log
- the full claim lifecycle
- return vs permanent reject, and delete/cancel/withdraw
- FX fallbacks and wrong-base protection
- service and other charges, pax per receipt, and the date-outside-trip blocker

**Sample receipts.** All fictional and labelled "SAMPLE – FICTIONAL", each folder with a CSV answer key:

| Folder | What it tests |
|---|---|
| `samples/` | 5 Singapore + 5 Kuala Lumpur clean receipts (meals, hotels, rides, eSIM, alcohol, Malay labels, `$`-only currency) |
| `samples_hard/` | 10 damaged receipts: faded totals, torn edges, glare, motion blur, a missing first digit, 4 pax |
| `samples_sg_pax2/` | 10 Singapore receipts for 2 pax, each as a **clear** and a **damaged** photo, to compare what the AI reads against ground truth |
| `samples_blockers/` | 7 Singapore pairs (trip 1–4 Dec 2026): each **B** version triggers one blocker (missing total, missing date, missing currency, unreadable, date outside trip, duplicate, torn hotel bill) and its **A** version passes. See the folder's README. |

A good test of the "never invent a number" guardrail: upload a damaged receipt, check that unreadable fields come back **empty or low-confidence and flagged**, never filled in with a confident guess, then compare with its clear twin.

---

## Security

Designed against the OWASP Top 10:2025, the OWASP Top 10 for LLM Applications 2025, NIST CSF 2.0 and the NIST AI RMF.

**Main controls:**
- Row-level access on every table, and server-only workflow functions.
- Uploads are limited to 1 MB with a file-type check on the file contents, and stored privately behind signed URLs.
- CSV export is protected against formula injection.
- Security headers (CSP, HSTS, frame-deny) on every page.
- Per-user rate limits.
- Generic error messages with a reference ID.
- Append-only audit log.

---

## Known limitations

- **Extraction accuracy has not been measured** on a labelled set yet. Use the sample answer keys before quoting any figure.
- **Manual corrections are trusted.** A claimant can type a value and mark it checked; catching a wrong entry relies on the approver comparing it with the photo. Every edit shows the original AI value and is in the audit log.
- **Gemini free tier:** rate limits cap demo throughput, and inputs may be used by Google.
- **Date-outside-trip is strict:** costs paid before travel (e.g. a flight booked weeks earlier) need the trip dates extended. Policy v1.3 doesn't contain this rule yet; adding a clause is recommended.
- **Image-based duplicate detection** only catches the same image uploaded again. Re-photographed duplicates are caught by the merchant + date + total rule.
- The CSP allows inline scripts, which Next.js needs without a nonce setup.

## Data and licences

- The demo receipts are generated and fictional.
- The policy is a fictional document modelled on the structure of Indonesian travel-expense rules (PMK/SBM); it is not an official text.
- Exchange rates are European Central Bank reference rates published by [Frankfurter](https://frankfurter.dev).
