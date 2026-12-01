# AP IGRS Assistant

**An AI legal & property-registration assistant for Andhra Pradesh (IGRS / CARD 2.0) that calculates exact stamp duty and searches 4,363 pages of laws and circulars — without ever letting an LLM guess your money math.**

### What Does This Project Actually Do?

If you are buying, selling, gifting, leasing, exchanging, partitioning property, or reviewing an audit in **Andhra Pradesh**, you normally have to dig through decades of Revenue Government Orders (G.O.s), the Indian Stamp Act (Schedule I-A), the Registration Act, and Sub-Registrar Office (SRO) circulars just to answer two basic questions:

1. **"How much money do I actually have to pay at the SRO?"**
   Ask in plain English — e.g. *"50L flat sale deed in Vijayawada"*, *"exchange of 45L and 62L plots"*, *"what if it has 22 pages?"*, *"home loan closed, charges to release deposit of title deeds"*, or *"how much delay fine if presented 5 months late?"*.
   Instead of letting Gemini guess numbers, the backend runs **strict Python calculators against a temporal SQL database (`igrs_ap.db`)** to compute exact Stamp Duty, Transfer Duty, Registration Fee, extra-sheet CARD User Charges, structure depreciation, Section 41-A historical differences, land unit conversions (Acres/Cents/Guntas/Ankanams → Sq. Yards), and generates an **HMAC-SHA256 tamper-proof Check-Slip**.

2. **"What does the law / latest AP circular say about my situation?"**
   Ask legal questions — e.g. *"does an 11-month residential lease need registration in AP?"*, *"seller wants to unilaterally cancel a registered sale deed under Rule 26(i)(k)"*, *"Sub-Registrar refused registration u/s 71, how many days to appeal?"*, *"did AP abolish transfer duty in March 2026?"*, or *"step-mother / brother's wife gift duty exemptions"*.
   The system searches **4,363 privacy-cleaned statutory chunks (`stage7_hybrid_rag.db`)** spanning AP Stamp Act, Registration Act, G.O.s (`394`, `395`, `463`, `581`, `588`, `1481`), and AP Registration Diaries, fusing keyword (BM25) + vector similarity so Gemini (when enabled) answers strictly from retrieved legal citations.

3. **Built-in Admin Rate Governance (Maker-Checker Console)**
   Department admins can log into the Governance tab (`POST /api/auth/login`), submit draft G.O. rates (`PENDING_REVIEW`, like `G.O.Ms.No. 478`), **Approve & Publish** (automatically closing prior rate windows), **Reject** bad drafts, or **Revert** a published mistake — with every change recorded in an immutable audit log.

> **Honest Scope Note:** This is an **independent working engineering prototype**, not an official Andhra Pradesh Government portal. Local Section 22-A prohibited land checks never claim parcel clearance — they always direct users to verify live records on [`registration.ap.gov.in`](https://registration.ap.gov.in).

---

## Verified Snapshot (Code & Local Stores)

| Subsystem | Verified Metric | Source / Store |
| :--- | :--- | :--- |
| **Runtime Duty Schedule (`duty_rates`)** | **206 rows** (`204 VERIFIED`, `2 PENDING_REVIEW` for `G.O.Ms.No. 478`) across **155 distinct codes** (`1999-04-01` – `2025-12-05`) | `data/verified_seeds/duty_rates.csv` (`198`) + `lease_rates.csv` (`8`) → `igrs_ap.db` |
| **CARD Instrument Catalog** | **111** official CARD 2.0 deed classifications | `data/deeds_111.json` / `staged_deed_rates` |
| **Structure Valuation (`structure_rates`)** | **69 rows** across **15 structure categories** & **3 rate eras** (`2008`, `2023`, `2026`) | `data/verified_seeds/structure_rates.csv` → `igrs_ap.db` |
| **CARD User Charges (`user_charges`)** | **15 rows** (`VERIFIED` Book I–IV, extra sheets, EC/CC, Marriage fees) | `data/verified_seeds/user_charges.csv` → `igrs_ap.db` |
| **Offline Source Staging** | **29 source documents**, **21 legal domains**, **4,464 staged provisions**, **4,062 review events** | `data/source_staging.db` |
| **Stage 7 Hybrid RAG Index** | **4,363 indexed chunks** across **25 files** (`101` excluded: `90 privacy`, `9 personal`, `2 TOC`) | `data/stage7_hybrid_rag.db` + `stage7_hybrid_rag_manifest.json` |
| **Legacy Statutory Baseline** | **268 curated legal chunks** (FTS5 + normalized sections/G.O.s) | `data/legal_knowledge.db` |
| **HTTP API Surface** | **30 application routes** (`16` calculator/chat/auth + `13` admin governance + `/health`) + static SPA `/` | `backend/app/main.py`, `calculator.py`, `admin.py` |
| **Backend Codebase & UI** | **27 Python modules** (`backend/app/`) + single-file HTML/CSS/JS workspace UI (`frontend/index.html`) | `backend/app/` |
| **Automated Test Suite** | **176 / 176 passing pytest checks** across **13 test files** | `backend/tests/` (`pytest backend/tests -q`) |

---

## System Architecture

![AP IGRS Assistant — Two-Track Hybrid Architecture](docs/architecture.jpg)

The platform splits **offline curation & indexing** cleanly from **live request serving**, then enforces three isolated runtime tracks so an LLM can **never** invent stamp duty percentages, alter transfer duty math, or bypass statutory prohibitions.

### 1. Offline Data & Indexing Pipeline (How Knowledge Enters the System)

```mermaid
flowchart LR
    Raw["Raw AP Acts, GOs and Diaries"] --> Stage["Staging and Curated Extraction"]
    Stage --> StagingDB[("source_staging.db: 4464 Provisions")]
    StagingDB --> Gate{"Pre-Index Safety Gate"}
    Gate -->|101 Excluded PII or TOC| Dropped["Withheld from Search"]
    Gate -->|4363 Clean Chunks| Index7[("stage7_hybrid_rag.db: BM25 and Vectors")]
    Seeds["Verified CSV Seeds and 111 Deeds"] --> RuntimeDB[("igrs_ap.db: Temporal Rates and Logs")]
    Stage6["Stage 6 Reconciliation Queue"] --> RuntimeDB
```

1. **Raw Acquisition & Structural Staging (`scripts/staging_pipeline/`):** Parses raw statutory acts, Government Orders (`.PDF`), circulars, and diary extracts (`Dairy 2010.pdf`, `Dairy 2024.txt`, `BSR - Indian Stamp Act 1899(1).txt`, `BSR - Registration Act 1908.txt`) into `data/source_staging.db` with page/line locators, temporal windows (`effective_from`/`effective_to`), authority class (`PRIMARY`, `DEPARTMENTAL_ORDER`, `SECONDARY`), and review status.
2. **Curated Statutory Provisions (`scripts/curate_stage7_dotted_and_go1129.py`):** Extracts verified statutory clauses cleanly where OCR/chunking breaks context — including `Sec. 17(1)(d)` (AP Act 4 of 1999 11-month lease rule), `Secs. 71/72/73` (Refusal & 30-day District Registrar appeal), `Rule 26(i)(k)` + `RC.No.General/Can/18492/2009` (unilateral vs. mutual cancellation), `Art. 46` Release vs. *K.V. Subba Rao* (`AIR 1986 AP 42 (FB)`), `G.O.Ms.No. 581`, `G.O.Ms.No. 1481` / `CCRA.3/6216/08A`, `Sec. 56(2)` / `G.O.Ms.No. 395`, Clerical vs. Material Rectification, Dotted Lands (`REV01-LANAOLAND`), Sec. 22-B (`CARD/e-1730463`), and flags historical `Dairy 2010` Transfer Duty (`2%–3%`) rows with `effective_to='2014-11-25'`.
3. **Privacy-Gated Hybrid Vector & Lexical Build (`scripts/build_stage7_hybrid_rag.py`):** Filters out records matching PII patterns (emails, Indian mobile numbers, 12-digit Aadhaar-like numbers, PAN patterns), personal contact pages, and table-of-contents fragments (`101` records dropped out of `4,464`), indexing **`4,363`** chunks into:
   - **Lexical index:** SQLite **FTS5 BM25** (`rag_fts`)
   - **Dense vector index:** **512-dimensional signed feature-hash cosine vectors** (word unigrams + character 3/4-grams, batch size `256`) stored in `rag_vectors` (with optional offline `--embedding-model` local `sentence-transformers` swap).
4. **Deterministic Seed Loading (`backend/app/db/seed.py`):** On startup (in `development` mode when tables are empty) loads `#`-filtered CSV rows from `data/verified_seeds/` into `igrs_ap.db` (or PostgreSQL via `DATABASE_URL`).

---

### 2. Live Runtime Request Flow (Step-by-Step Execution)

```mermaid
flowchart TD
    UI["Web UI: Chat and Admin Tabs"] --> API["FastAPI Backend and Session Memory"]
    API --> Carry{"Follow-up Slot Carryover"}
    Carry -->|Modified Pages Date or Subtype| TrackA["Track A: Python Calculator and HMAC Slip"]
    Carry -->|New Request| Mode{"Gemini Enabled"}
    Mode -->|No| Orch["Local Orchestrator Fallback"]
    Mode -->|Yes| Plan["Gemini Planner and Rule Overrides"]
    Plan --> Route{"Route by Intent"}
    Route -->|Duty Fine Lease Structure Area| TrackA
    Route -->|Legal Circular or Statute Query| TrackB["Track B: Hybrid RAG and Cited Synthesis"]
    Route -->|Sec 22A Telangana or Missing Source| TrackC["Track C: Safety Stop or CARD PRIMME"]
    TrackA --> Done["Verified Reply and Save Session Slots"]
    TrackB --> Done
```

Every `/api/chat` call executes in strict order:
1. **Session Auth & Carryover Inspection (`calculator.py` + `session_context.py`):**
   - `frontend/index.html` persists an ephemeral `igrs_chat_session_id` in `sessionStorage` and passes `session_id` on every turn; clicking **Reset Chat** calls `POST /api/chat/reset` and rotates the ID.
   - Before invoking any planner, `_apply_followup_slot_carryover()` inspects `session_context._SESSIONS` (thread-safe bounded LRU of `500` sessions). If the follow-up adjusts only pages (`"what if it has 22 pages?"`), execution date (`"10 june 2008"`), jurisdiction, property subtype, or rupee amount without naming a new deed/topic, it recalculates deterministically from saved slots and returns a new HMAC-signed check-slip.
2. **Routing & Normalization (`gemini_agent.py` or `chatbot_orchestrator.py`):**
   - When `ALLOW_EXTERNAL_LLM=true` and `GEMINI_API_KEY` is configured (and `IS_PRODUCTION=false`), `_plan_with_gemini()` emits a strict Pydantic `ChatPlan` JSON schema, followed immediately by deterministic `_normalize_plan_from_message()`:
     - Forces **server `date.today()`** whenever the user omits an explicit date or uses relative phrasing (`"today"`, `"now"`), preventing LLM date drift.
     - Enforces **procedural/math classification** for Section 25/34 delay fines, standalone User Charges, Structure Valuations, Lease rent formulas, Partition VSS (`04_01`/`04_02`), Marriage SQL fees (`MARRIAGE_*`), Exchange two-value maximums (`06_01`), DOTD/MODT Loan Closures (`05_05`/`05_04`), and small agricultural bit geometry (`evaluate_small_agri_bit`).
     - Forces **Stage 7 RAG + `_synthesize()`** (`LEGAL_QUERY`) for statutory/circular prose (`Rule 26(i)(k)` unilateral/mutual cancellation, `G.O.Ms.No. 1481` 2008 AGPA, Rectification clerical vs. material alteration, Dotted Lands, `Sec. 17(1)(d)` AP Act 4/1999, `Secs. 71/72/73`, `Art. 46` Release vs. *K.V. Subba Rao*, `Sec. 56(2)`, `Sec. 22-B`, Transfer Duty 2026 checks) so reverse-polarity follow-ups are answered faithfully from retrieved statutory evidence rather than canned templates.
3. **Execution Across the Three Isolated Tracks:**
   - **Track A (Deterministic Calculation + Cryptographic Check-Slip):** Queries temporal `duty_rates`, `user_charges`, and `structure_rates` using `effective_from <= exec_date` and `(effective_to IS NULL OR effective_to >= exec_date)`. Rounds heads using statutory AP rules, persists active slots to `session_context`, signs `SRO|DOC|VAL|TOT|DATE` with HMAC-SHA256 (`AP-CARD-YYYY-XXXXXXXXXX`), archives in `card_check_slip_records`, and injects domain-mandatory clarifications (women buyer non-concession note on `01_01`, Article 27 `max(A,B)` note on `06_01`, Reconveyance `05_04` vs. Receipt `05_05` note on loan discharge).
   - **Track B (Hybrid RAG + Grounded Synthesis):** `search_legal_knowledge()` executes parallel search across **Stage 7 (`hybrid_rag.search_stage7`)** + **legacy FTS5/BM25 (`legal_knowledge.db`)**, fuses BM25 + 512-dim dense cosine scores with Reciprocal-Rank Fusion (`RRF`), applies exact statutory identifier scoring (`exact_reference_score`: Sections with digit boundaries so `Sec. 71` never collides with `G.O.Ms.No. 719`, multi-paren `Rule 26(i)(k)`, `G.O.` refs, act/date alignment), filters superseded `Dairy 2010` Transfer Duty prose on current TD queries, attaches live SQL `DutyRate` rows when `include_rates=True`, and passes redacted/provenance-tagged excerpts to `_synthesize()`. If Gemini attempts to emit its own `Fee & Duty Breakdown` rupee table when no deterministic calculation ran, `gemini_agent.py` strips it and falls back cleanly.
   - **Track C (Hard Safety Stops):** Out-of-scope jurisdictions (Telangana/Hyderabad), pre-2005 unverified rate windows (`NOT_FOUND`), empty statutory evidence (`LEGAL_NOT_FOUND`), missing calculation parameters (`NEED_CLARIFICATION`), and Section 22-A queries (local sample index is never treated as clearance; always directs to official `https://registration.ap.gov.in` CARD PRIMME).

---

### 3. Maker-Checker Rate Governance & RAG Synchronization (`admin.py`)

```mermaid
flowchart LR
    Draft["Submit Draft Rate PENDING_REVIEW"] --> Queue["Governance Review Queue"]
    Queue -->|Approve and Publish| Active["VERIFIED in SQL - Closes Prior Window"]
    Queue -->|Reject Mistake| Discarded["Deleted from Queue"]
    Active -->|Revert Published Mistake| Reverted["REVERTED - Restores Prior Active Window"]
    Active -.->|Logged| Audit[("admin_audit_logs")]
    Discarded -.->|Logged| Audit
    Reverted -.->|Logged| Audit
```

- **Auth & RBAC (`core/auth.py`):** Stateless HS256 JWT (`POST /api/auth/login`, 12-hour TTL) issuing `OFFICER` (chat & pilot feedback) and `ADMIN` (full governance tab + APIs) tokens, alongside `x-admin-token` header validation (`ADMIN_API_TOKEN` mandatory on `/bulk-approval-preview` and `/bulk-approve`).
- **Temporal Window Integrity:** Approving a rate sets `verification_status = 'VERIFIED'`, automatically finds any active prior row matching `(instrument_code, area_type, property_subtype)` with overlapping/open window, and closes it to `new_rate.effective_from - 1 day`. Reverting marks the mistaken row `REVERTED` and restores `effective_to = NULL` on any prior `VERIFIED` row closed at `reverted.effective_from - 1 day`.
- **SQL vs. Vector DB Clarification:** Admin Approve/Reject/Revert immediately governs **runtime SQL calculations and SQL-backed chat tables (`duty_rates`, `user_charges`, `Marriage`, `Gift/GPA clarifications`, `Transfer Duty checks`)**. The offline document index (`stage7_hybrid_rag.db`) stores static legal prose and G.O. extracts and is rebuilt separately via `python scripts/build_stage7_hybrid_rag.py`, guaranteeing numeric rates never depend on noisy PDF/OCR vector retrieval.

---

## Core Deterministic Capabilities

| Capability | Module | Key Rules & Statutory Formula Implemented |
| :--- | :--- | :--- |
| **Deed Duty & Fees** | `duty_calculator.py` | **155 temporal codes**: Sale `01_01` (`5% SD + 1.5% TD + 0.5% RF`), Exchange `06_01` (`max(A, B)` Art. 27), DAGPA `01_10` (`G.O. 581` `5%` w/ `4%` adjustable), Gift Relative `03_05`/`03_06` (`2%`), Family Settlement `03_02` (`2%`), Partition `04_02`/`04_01` (`1%`/`2%` VSS excluding largest share) & `04_02_AGRI_INTESTATE_*` (`G.O. 478` `PENDING_REVIEW`), Release `05_01`/`05_02`, DOTD Closure `05_05` (`₹1 SD + ₹1,000 RF + ₹500 UC = ₹1,501`) / Reconveyance `05_04` (`₹1,050`) separated from fresh DOTD `02_08`, Leases (`LEASE`, `LEASE_PERPETUAL` u/G.O. 588), GPAs (`09_04`, `09_05`, `41_03`), Extra Sheets (`₹10/sheet` >10 sheets; `₹5/sheet` 2002–2015). |
| **41-A Audit Delta** | `duty_calculator.py` | Evaluates historical vs. current payable amounts across exact calendar dates (`effective_from`/`effective_to`), including pre-2014 `FLAT_APARTMENT` vs. `NON_FLAT` subtype splits. |
| **Structure Value** | `structure_calc.py` | Temporal RCC/slab/shed rates (`2008`, `2023`, `2026`); unfinished stages (`25%` foundation, `65%` slab, `85%` finishing); non-industrial depreciation (`0%` 1–10y, `1%/yr` max `70%`) vs. industrial (`5%/yr` max `50%`); apartment composite formula `(site_rate / 20) + base_rcc + extra_floors`. |
| **Delay Fine (Sec 25/34)** | `fines_calc.py` | Calendar-exact `add_months()`: `<=4m` (`0`), `<=1w` (`1x RF`), `<=1m` (`2x RF`), `<=2m` (`5x RF`), `<=4m` (`10x RF`, max `8m` presentation; `12m` appearance u/s 34), `>8m` presentation (`VOID` / `S.O. 240`). |
| **Land Area & Small Bits** | `area_converter.py` | Multi-unit parser (`2 Acres 50 Cents 3 Ankanams`) normalized via Sq. Yards (`1 Acre = 4,840 sq.yds = 100 Cents = 40 Guntas = 605 Ankanams = 0.404686 Ha`); evaluates `MV1/34372/92` boundary rule for `<= 10 cents / 4 guntas` urban dry bits. |
| **Tamper Check-Slips** | `verification.py` | Deterministic `HMAC-SHA256` signature (`SRO|DOC|VAL|TOT|DATE`) generating `AP-CARD-YYYY-XXXXXXXXXX`, archived in `card_check_slip_records` and verifiable via `/api/verify-slip/{reference_no}`. |
| **Prohibited Land (22-A)** | `prohibited_land.py` | Survey normalization (`102 - 1` → `102/1`), 5 statutory categories (`22-A(1)(a)`–`(e)`), production `NOT_VERIFIED` safety lock + official `registration.ap.gov.in` redirect. |

---

## Project Structure

```text
igrs-ap-assistant/
├── backend/
│   ├── app/
│   │   ├── main.py                      # FastAPI entry, lifespan auto-seeding, CORS, static SPA mount
│   │   ├── api/
│   │   │   ├── calculator.py            # 16 endpoints: /calculate, /compare, /chat, /chat/reset, /auth, /feedback
│   │   │   └── admin.py                 # 13 endpoints: rate drafts, approve/reject/revert, bulk preview/approve, Stage 6, logs
│   │   ├── core/
│   │   │   ├── config.py                # Env settings, fail-closed production secret guards
│   │   │   └── auth.py                  # HS256 JWT issue/verify + RBAC (OFFICER / ADMIN) + x-admin-token
│   │   ├── db/
│   │   │   ├── models.py                # 8 SQLAlchemy tables (DutyRate, StructureRate, UserCharge, CheckSlip, Prohibited, Audits, Feedback)
│   │   │   ├── seed.py                  # Comment-filtering CSV seed loader into SQLite/PostgreSQL
│   │   │   ├── seed_prohibited.py       # Dev test fixture helper (not seeded in runtime app)
│   │   │   ├── stage6_bridge.py         # Read/import bridge for Stage 6 reconciliation queue
│   │   │   └── staging_models.py        # ORM/schema models for source_staging.db
│   │   └── engine/
│   │       ├── chatbot_orchestrator.py  # Offline/deterministic NLU router, slot carryover, SQL comparisons
│   │       ├── gemini_agent.py          # Gemini ChatPlan parser, _normalize_plan_from_message, _synthesize & table guardrails
│   │       ├── duty_calculator.py       # Temporal rate engine (SD, TD, RF, UC, Partition VSS, Exchange, DOTD release, Leases)
│   │       ├── hybrid_rag.py            # Stage 7 FTS5 BM25 + 512-dim dense cosine RRF + statutory exact scorer
│   │       ├── legal_search.py          # Unified RAG orchestrator fusing Stage 7 + legacy index with temporal/rule filters
│   │       ├── session_context.py       # Thread-safe LRU session slot store (500 sessions max)
│   │       ├── structure_calc.py        # Temporal structure & apartment composite valuation + depreciation
│   │       ├── fines_calc.py            # Sec 23/25/34 delay fine calculator (S.O. 240 / Rule 38)
│   │       ├── area_converter.py        # Composite AP unit converter -> Sq. Yards / Acres / Cents / Guntas / Ankanams
│   │       ├── prohibited_land.py       # Sec 22-A checker + production CARD PRIMME redirect
│   │       ├── verification.py          # HMAC-SHA256 slip signing & tamper verification
│   │       └── formatting.py            # Indian rupee & number formatting helpers
│   └── tests/                           # 13 test suites (176 total tests)
├── data/
│   ├── verified_seeds/                  # duty_rates.csv (198), lease_rates.csv (8), structure_rates.csv (69), user_charges.csv (15)
│   ├── deeds_111.json                   # 111 official CARD 2.0 deed classifications
│   ├── legal_knowledge.db               # Legacy SQLite FTS5 baseline (268 chunks)
│   ├── source_staging.db                # Staged statutory/diary corpus (29 docs, 4,464 provisions)
│   ├── stage7_hybrid_rag.db             # Active Stage 7 index (4,363 BM25 + 512-dim vector records)
│   └── stage7_hybrid_rag_manifest.json  # Build manifest, domain distribution, exclusion counts, policy hashes
├── docs/
│   └── architecture.jpg                 # Two-Track Hybrid Architecture diagram
├── frontend/
│   └── index.html                       # Single-file Assistant UI + Governance Admin Console (JWT login, Draft/Approve/Reject/Revert)
├── scripts/
│   ├── curate_stage7_dotted_and_go1129.py # Curates primary Act/Rule/GO provisions & marks historical Dairy 2010 rows
│   ├── build_stage7_hybrid_rag.py       # Rebuilds stage7_hybrid_rag.db with PII/TOC exclusions & RRF vectors
│   ├── approve_stage6_to_runtime.py     # CLI helper for Stage 6 -> runtime promotion
│   └── staging_pipeline/                # 24 extraction, audit, OCR, and reconciliation scripts
├── Dockerfile                           # Multi-stage Python 3.11 container image
├── docker-compose.yml                   # App + PostgreSQL 16 local stack
├── requirements.txt                     # Core runtime & test dependencies
└── requirements-ai.txt                  # Optional google-genai, chromadb, sentence-transformers, openpyxl
```

---

## Complete HTTP API Reference

### Calculator, Search & Verification (`backend/app/api/calculator.py`)

| Method | Endpoint | Auth | Purpose |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/calculate` | Public | Deterministic SD, TD, RF, UC & total breakdown + archived HMAC check-slip |
| `POST` | `/api/compare` | Public | Section 41-A historical vs. current duty delta across two dates |
| `POST` | `/api/structure-value` | Public | Temporal structure, depreciation & apartment composite valuation |
| `POST` | `/api/delay-fine` | Public | Registration Act Secs. 23/25/34 delay fine (`1x`–`10x` RF or `VOID` >8m) |
| `POST` | `/api/convert-area` | Public | Single-unit & composite AP land unit converter |
| `GET` | `/api/deeds` | Public | Lists all `111` CARD 2.0 classifications (`data/deeds_111.json`) |
| `GET` | `/api/legal-search` | Public | Queries fused Stage 7 Hybrid RAG + legacy statutory index with metadata |
| `POST` | `/api/check-prohibited` | Public | Section 22-A local fixture check (returns `NOT_VERIFIED` in production) |
| `GET` | `/api/verify-slip/{reference_no}` | Public | Recomputes & verifies archived check-slip HMAC-SHA256 integrity |
| `GET` | `/api/system-status` | Public | Live counts (`verified_rates`, `pending_review_rates`, `reverted_rates`, `stage7_rag_records`, `archived_slips`) |

### Conversational Assistant, Auth & Feedback (`backend/app/api/calculator.py`)

| Method | Endpoint | Auth | Purpose |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/chat` | Public | Main assistant turn; auto-routes to Gemini + Stage 7 RAG (`use_gemini=true`) or offline orchestrator; carries `session_id` slots |
| `POST` | `/api/chat/gemini` | Public | Explicitly invokes the Gemini planner + local tool/RAG synthesis path |
| `POST` | `/api/chat/reset` | Public | Clears multi-turn calculation slot carryover for `session_id` |
| `POST` | `/api/auth/login` | Public | Authenticates pilot `OFFICER` / `ADMIN` credentials and issues signed HS256 JWT |
| `GET` | `/api/auth/me` | `OFFICER`/`ADMIN` | Returns current authenticated user & role |
| `POST` | `/api/feedback` | Optional User | Stores officer `UP`/`DOWN` feedback & correction notes in `pilot_feedback` |

### Admin Maker-Checker Governance (`backend/app/api/admin.py`)

| Method | Endpoint | Auth | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/admin/rates` | `ADMIN` | Filter runtime rates by `instrument_code`, `area_type`, `verification_status` (`PENDING_REVIEW`, `VERIFIED`, `REVERTED`) |
| `POST` | `/api/admin/rates` | `ADMIN` | Submit a new draft rate (`PENDING_REVIEW`, percentage caps validated) |
| `POST` | `/api/admin/rates/{rate_id}/approve` | `ADMIN` | Approve & publish draft rate (`VERIFIED`), auto-closing prior overlapping window |
| `DELETE` | `/api/admin/rates/{rate_id}/reject` | `ADMIN` | Discard mistaken `PENDING_REVIEW` draft (`400` if already `VERIFIED`), logs `REJECT_DRAFT_RATE` |
| `POST` | `/api/admin/rates/{rate_id}/revert` | `ADMIN` | Marks `VERIFIED` rate `REVERTED` & restores `effective_to = NULL` on closed prior schedule (`effective_from - 1d`) |
| `POST` | `/api/admin/rates/bulk-approval-preview` | `ADMIN_API_TOKEN` | Validates blockers, date overlaps & computes immutable SHA-256 preview fingerprints |
| `POST` | `/api/admin/rates/bulk-approve` | `ADMIN_API_TOKEN` | Atomic batch approval enforcing exact fingerprints & reviewer attestation |
| `GET` | `/api/admin/governance-audit` | `ADMIN` | Lists recent Governance approvals, rejections, reversions & submissions |
| `GET` | `/api/admin/feedback` | `ADMIN` | Reviews officer chat feedback submissions |
| `POST` | `/api/admin/prohibited` | `ADMIN` | Adds/updates Section 22-A register entry + audit log |
| `GET` | `/api/admin/audit-logs` | `ADMIN` | Queries `query_audit_logs` |
| `GET` | `/api/admin/stage6/queue` | `ADMIN` | Lists Stage 6 candidate rate reconciliations |
| `POST` | `/api/admin/stage6/import-approve` | `ADMIN` | Imports & approves a verified Stage 6 candidate into runtime `duty_rates` |

*(Plus `GET /health`, `GET /docs`, `GET /redoc`, and `GET /` SPA mount.)*

---

## Automated Verification Ledger (`176 Passed`)

All tests run offline against an isolated per-process SQLite DB (`conftest.py` sets `ALLOW_EXTERNAL_LLM=false`, mocking Gemini only in planner/synthesis contract tests):

| Test Module | Tests | Coverage |
| :--- | :---: | :--- |
| `test_audit_fixes.py` | 43 | Delay-fine precision, `small bits` geometry, `Sec. 22-B`, `Sec. 41-A` limits, `Challan` refunds, `DAGPA`, historical `Sale`, `Lease` subtypes, deterministic planner normalizer |
| `test_calculator.py` | 23 | Core SD/TD/RF/UC math across jurisdictions, historical timelines, caps, adjustability |
| `test_chatbot.py` | 20 | End-to-end offline orchestration, legal refusals, area conversions, check-slip archiving |
| `test_api.py` | 19 | All FastAPI HTTP contracts (`/calculate`, `/compare`, `/chat`, `/deeds`, `/verify-slip`, `/health`, SPA mount) |
| `test_legal_rag.py` | 19 | Exact Section/G.O. precision (`22-A`, `41-A`, `47-A`, `25`, `G.O. 192`, `G.O. 394`), Freedom Fighter NOC OCR limits, Art. 20 vs. 46 case law, Sec. 41-A/S3/7423/93 manual examples |
| `test_admin.py` | 14 | Draft/approve/reject/revert maker-checker lifecycle, bulk fingerprint validation, overlap rejection, RBAC (`OFFICER` vs. `ADMIN`), audit logs |
| `test_gemini_agent.py` | 9 | Strict server `date.today()` injection, no ungrounded LLM tables, planner entity overrides, offline fallback |
| `test_area_converter.py` | 8 | Exact conversions & composite strings (`Acres`, `Cents`, `Guntas`, `Ankanams`, `Grounds`, `Hectares`, `Sq.Mtrs`, `Sq.Ft`) |
| `test_hardening_and_torture.py` | 8 | Live SQL Marriage & Gift updates, clean `ANSWER_PROMPT`, Gemini legal prose routing (unilateral vs. mutual cancellation), multi-turn slot carryover + `/api/chat/reset`, Exchange (`06_01` max), DOTD Closure (`05_05`/`05_04`), `Sec. 17(1)(d)` AP lease, `Sec. 72` 30-day appeal, TD 2026 grounding (`1.5%` / `0.5%`), Women buyer note |
| `test_hybrid_rag.py` | 5 | Stage 7 FTS5 + 512-dim vector fusion, metadata preservation, PII/TOC exclusion |
| `test_stage6_and_111_deeds.py` | 3 | All `111` CARD classifications, Stage 6 CSV reconciliation & review queue integrity |
| `test_verification.py` | 3 | HMAC-SHA256 slip signature, tamper detection, reference lookup |
| `test_prohibited.py` | 2 | Survey normalization, Sec. 22-A refusal & production `NOT_VERIFIED` safety |

---

## Run Locally (Windows PowerShell)

Use **Python 3.11** explicitly (`<3.14` per `pyproject.toml`):

```powershell
cd d:\gov\igrs-ap-assistant
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt

# Optional AI & Stage 7 indexing packages (Gemini SDK, Sentence-Transformers, openpyxl)
python -m pip install -r requirements-ai.txt

# Configure local environment (never commit .env)
Copy-Item .env.example .env
# Edit .env: set ALLOW_EXTERNAL_LLM=true + GEMINI_API_KEY + PILOT_ADMIN_PASSWORD / PILOT_OFFICER_PASSWORD / ADMIN_API_TOKEN

# Run full test suite (176 tests)
python -m pytest backend/tests -q

# Start API & SPA on http://127.0.0.1:8000
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

- **UI Workspace:** `http://127.0.0.1:8000` (Chat Assistant + Admin Governance Tab)
- **Swagger / OpenAPI:** `http://127.0.0.1:8000/docs`
- **Health & Diagnostics:** `http://127.0.0.1:8000/health` and `http://127.0.0.1:8000/api/system-status`

### Rebuild Stage 7 Hybrid RAG Index

```powershell
# Re-apply curated statutory provisions + historical Dairy 2010 tags into source_staging.db
python scripts/curate_stage7_dotted_and_go1129.py

# Rebuild data/stage7_hybrid_rag.db (FTS5 BM25 + 512-dim offline hashed vectors)
python scripts/build_stage7_hybrid_rag.py

# Optional: build with a locally cached sentence-transformers model directory (zero network calls)
python scripts/build_stage7_hybrid_rag.py --embedding-model "D:\models\your-local-model"
```

### Local Docker Compose (FastAPI + PostgreSQL 16)

```powershell
cd d:\gov\igrs-ap-assistant
docker compose up --build
```

Docker Compose binds both `web` (`127.0.0.1:8000`) and `db` (`127.0.0.1:5432`) strictly to loopback with local-development defaults.

### Production Hardening Requirements

Startup with `APP_ENV=production` **fails closed** unless:
- `CARD_HMAC_SECRET` (`>= 32` characters) and `ADMIN_API_TOKEN` (`>= 32` characters) are configured.
- `PILOT_AUTH_SECRET` is set cleanly; `ALLOW_EXTERNAL_LLM` is disabled inside `IS_PRODUCTION` mode (`run_gemini_chat` routes strictly to deterministic local logic).
- `seed_all` is disabled on startup in production; rates must be promoted strictly through authenticated governance workflows and legal/Gazette sign-off (`PRODUCTION_RATE_DATA_APPROVED=true` only after authorized rate verification).
