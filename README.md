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

> **Honest Scope Note:** This is an **independent working engineering prototype**, not an official Andhra Pradesh Government website. Local Section 22-A prohibited land checks never claim parcel clearance — they always direct users to verify live records on [`registration.ap.gov.in`](https://registration.ap.gov.in).

---

## Verified Snapshot (Code & Local Stores)

| Subsystem | Verified Metric | Source / Store |
| :--- | :--- | :--- |
| **Runtime Duty Schedule (`duty_rates`)** | **206 rows** (`204 VERIFIED`, `2 PENDING_REVIEW` for `G.O.Ms.No. 478`) across **155 distinct codes** (`1999-04-01` – `2025-12-05`) | `igrs-ap-assistant/data/verified_seeds/duty_rates.csv` (`198`) + `lease_rates.csv` (`8`) → `igrs_ap.db` |
| **CARD Instrument Catalog** | **111** official CARD 2.0 deed classifications | `igrs-ap-assistant/data/deeds_111.json` / `staged_deed_rates` |
| **Structure Valuation (`structure_rates`)** | **69 rows** across **15 structure categories** & **3 rate eras** (`2008`, `2023`, `2026`) | `igrs-ap-assistant/data/verified_seeds/structure_rates.csv` → `igrs_ap.db` |
| **CARD User Charges (`user_charges`)** | **15 rows** (`VERIFIED` Book I–IV, extra sheets, EC/CC, Marriage fees) | `igrs-ap-assistant/data/verified_seeds/user_charges.csv` → `igrs_ap.db` |
| **Offline Source Staging** | **29 source documents**, **21 legal domains**, **4,464 staged provisions**, **4,062 review events** | `igrs-ap-assistant/data/source_staging.db` |
| **Stage 7 Hybrid RAG Index** | **4,363 indexed chunks** across **25 files** (`101` excluded: `90 privacy`, `9 personal`, `2 TOC`) | `igrs-ap-assistant/data/stage7_hybrid_rag.db` + `stage7_hybrid_rag_manifest.json` |
| **Legacy Statutory Baseline** | **268 curated legal chunks** (FTS5 + normalized sections/G.O.s) | `igrs-ap-assistant/data/legal_knowledge.db` |
| **HTTP API Surface** | **30 application routes** (`16` calculator/chat/auth + `13` admin governance + `/health`) + static SPA `/` | `igrs-ap-assistant/backend/app/` (`main.py`, `calculator.py`, `admin.py`) |
| **Backend & UI Modules** | **27 Python modules** + single-file HTML/CSS/JS workspace (`frontend/index.html`) | `igrs-ap-assistant/` |
| **Automated Test Suite** | **176 / 176 passing pytest checks** across **13 test files** | `igrs-ap-assistant/backend/tests/` (`pytest backend/tests -q`) |

---

## System Architecture

![AP IGRS Assistant — Two-Track Hybrid Architecture](igrs-ap-assistant/docs/architecture.jpg)

The system separates **offline source curation & indexing** from **live request serving**, and isolates every live request into one of three deterministic/verifiable execution tracks so an LLM can never hallucinate tax math or invent parcel clearances.

### 1. Offline Data & Indexing Pipeline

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

1. **Raw Extraction & Normalization (`scripts/staging_pipeline/`):** Parses primary statutory Acts, Revenue Department G.O.s (`2014REV_MS393.PDF`, `2014REV_MS394.PDF`), and reference books/diaries (`BSR - Indian Stamp Act 1899(1).txt`, `BSR - Registration Act 1908.txt`, `Dairy 2010.pdf`, `Dairy 2024.txt`) into `data/source_staging.db` with exact line/page provenance and authority metadata.
2. **Curated Statutory Provisions (`scripts/curate_stage7_dotted_and_go1129.py`):** Injects clean provision slices for critical AP rules (`Sec. 17(1)(d)` AP Act 4 of 1999 on 11-month leases, `Secs. 71/72/73` refusal & 30-day appeal, `Rule 26(i)(k)` + `RC.No.General/Can/18492/2009`, `Art. 46` Release vs. *K.V. Subba Rao*, `G.O.Ms.No. 581`, `G.O.Ms.No. 1481` / `CCRA.3/6216/08A`, `Sec. 56(2)` / `G.O.Ms.No. 395`, Rectification rules, Dotted Lands) and closes temporal validity (`effective_to='2014-11-25'`) on legacy `Dairy 2010` Transfer Duty (`2%–3%`) chunks.
3. **Privacy-Gated Hybrid Vector & Lexical Build (`scripts/build_stage7_hybrid_rag.py`):** Filters out PII-matched records (`90 privacy_scope`), personal pages (`9`), and TOC noise (`2`), indexing **`4,363`** records into **FTS5 BM25 (`rag_fts`)** + **512-dimensional signed feature-hash cosine vectors (`rag_vectors`)**, with optional local `--embedding-model` (`sentence-transformers`) support.
4. **Runtime DB Seeding (`backend/app/db/seed.py`):** Populates `duty_rates` (`198 + 8 = 206`), `structure_rates` (`69`), and `user_charges` (`15`) cleanly on local startup (`APP_ENV != "production"`).

---

### 2. Live Runtime Request Flow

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

1. **Multi-Turn Slot Carryover (`session_context.py` + `calculator.py`):** Tracks resolved calculation slots (`instrument_code`, `area_type`, `execution_date`, `consideration_value`, `market_value`, `property_subtype`, `lease_months`, `shares`, `sheet_count`) per `session_id` (bounded 500-session LRU). Parameter-override follow-ups (`"what if it has 22 pages?"`, `"and what if it was executed on 10 june 2008 instead?"`) recalculate deterministically without needing the deed renamed; `POST /api/chat/reset` (triggered by **Reset Chat**) clears session state.
2. **Gemini Planning + Deterministic Overrides (`gemini_agent.py`):** `_plan_with_gemini()` produces a typed Pydantic `ChatPlan`, then `_normalize_plan_from_message()` enforces server `date.today()` (unless explicit calendar dates exist), handles deterministic math routing (Exchange `max(val_A, val_B)`, DOTD Release `05_05`/`05_04`, Partition shares, Leases, Delay fines, Marriage SQL fees), and routes legal/circular prose directly to Stage 7 RAG + `_synthesize()`.
3. **Track Execution & Post-Synthesis Guardrails:**
   - **Track A (Zero LLM Math):** Exact Decimal arithmetic from SQL rates, HMAC-SHA256 Check-Slip signing (`AP-CARD-YYYY-XXXXXXXXXX`), and contextual notes (Article 27 highest-value Exchange rule, AP non-concession note for women buyers, `05_04`/`05_05` vs. `02_08`).
   - **Track B (Hybrid RAG + Grounded Prose):** RRF fusion over Stage 7 BM25 + 512-dim vectors (`search_stage7`) and legacy FTS5 (`legal_knowledge.db`), boundary-safe statutory regex scoring, historical TD suppression, and ungrounded-table stripping post-synthesis.
   - **Track C (Safety Stops):** Rejects Telangana queries, refuses pre-2005 unverified rate requests (`NOT_FOUND`), refuses missing statutory matches (`LEGAL_NOT_FOUND`), and refuses parcel-level clearance inference on Section 22-A (`registration.ap.gov.in` redirect).

---

### 3. Admin Maker-Checker Governance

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

- **Role-Based Auth (`core/auth.py`):** HS256 JWT tokens (`OFFICER`, `ADMIN`) via `/api/auth/login` or `ADMIN_API_TOKEN` via `x-admin-token` (required for bulk approval endpoints).
- **SQL Runtime vs. Vector RAG:** Governance approvals immediately update `duty_rates` in SQL (reflected live across duty calculations and SQL-driven clarifications/comparisons). `stage7_hybrid_rag.db` remains cleanly decoupled and rebuilt via offline scripts.

---

## Core Engines & Verified Capabilities

- **Temporal Deed Calculator (`duty_calculator.py`):** `155` codes across time windows (`1999-04-01` – `2025-12-05`); `MAX_MV_CONSID`, Exchange `06_01` (`max(A, B)` Art. 27), Partition `04_01`/`04_02` (VSS excluding largest share) & `G.O. 478` agricultural succession (`PENDING_REVIEW`), DAGPA `01_10` (`G.O. 581` `4%` adjustable credit), DOTD Release `05_05` (`₹1,501`) / Reconveyance `05_04` (`₹1,050`) separated from fresh DOTD `02_08`, Leases (`0–360m` & `LEASE_PERPETUAL` `>360m`), Book I/IV GPAs (`09_04`, `09_05`, `41_03`), Marriage fee schedules, Extra Sheets (`₹10`/sheet today; `₹5`/sheet 2002–2015).
- **Section 41-A Audit Comparator (`duty_calculator.py`):** Compares historical vs. current duty schedules with exact net variance and pre-2014 subtype handling.
- **Structure Valuation (`structure_calc.py`):** `2008` (`MV6/10440/2008`), `2023` (`MV1/752/2022`), and `2026` (`REV08-25025/16/2022`) eras; completion stage percentages (`25%` / `65%` / `85%`), depreciation (`0%` 1–10y then `1%/yr` max `70%` non-industrial; `5%/yr` max `50%` industrial), and `(site_rate/20) + base_rcc + floor_adders` apartment formula.
- **Delayed Presentation Fine (`fines_calc.py`):** Registration Act Secs. 23, 25, 34 & Rule 38 / S.O. 240 calendar logic (`4m` normal, `1x`–`10x` RF tiers up to `8m` presentation / `12m` appearance, `VOID` beyond `8m`).
- **AP Area Converter (`area_converter.py`):** Composite parser & Sq. Yards base (`1 Acre = 4,840 sq.yds = 100 Cents = 40 Guntas = 605 Ankanams`, `1 Ground = 266.2 sq.yds`, `1 Hectare = 11,959.88 sq.yds`) + `MV1/34372/92` small-bits urban dry boundary logic.
- **Tamper-Evident Check-Slips (`verification.py`):** `HMAC-SHA256` signature verified via `/api/verify-slip/{reference_no}`.

---

## Repository Layout

```text
gov/                                   # Git root (https://github.com/letsjoyn/ap-bot.git)
├── README.md                          # Repository overview & complete architecture guide
├── data/                              # Raw acts, circulars, and PDF source files
└── igrs-ap-assistant/                 # Main FastAPI + Hybrid RAG + SPA application
    ├── backend/
    │   ├── app/
    │   │   ├── main.py                # App entrypoint, lifespan seeding, CORS, SPA mount
    │   │   ├── api/
    │   │   │   ├── calculator.py      # 16 calculation, chat, search, auth & feedback endpoints
    │   │   │   └── admin.py           # 13 maker-checker governance, Stage 6 & audit endpoints
    │   │   ├── core/                  # config.py (prod secret checks), auth.py (HS256 JWT + RBAC)
    │   │   ├── db/                    # models.py (8 ORM tables), seed.py, stage6_bridge.py, staging_models.py
    │   │   └── engine/                # duty_calculator, chatbot_orchestrator, gemini_agent, hybrid_rag, legal_search, session_context, structure_calc, fines_calc, area_converter, prohibited_land, verification
    │   └── tests/                     # 13 pytest files (176 passing checks)
    ├── data/
    │   ├── verified_seeds/            # duty_rates.csv (198), lease_rates.csv (8), structure_rates.csv (69), user_charges.csv (15)
    │   ├── deeds_111.json             # 111 CARD 2.0 deed classifications
    │   ├── legal_knowledge.db         # Legacy FTS5 store (268 chunks)
    │   ├── source_staging.db          # Staged source DB (29 docs, 4,464 provisions)
    │   ├── stage7_hybrid_rag.db       # Stage 7 index (4,363 FTS5 BM25 + 512-dim vector records)
    │   └── stage7_hybrid_rag_manifest.json
    ├── docs/architecture.jpg          # Two-Track Hybrid Architecture diagram
    ├── frontend/index.html            # Assistant UI + Governance Admin Console
    ├── scripts/                       # curate_stage7_dotted_and_go1129.py, build_stage7_hybrid_rag.py, staging_pipeline/ (24 scripts)
    ├── Dockerfile & docker-compose.yml
    ├── pyproject.toml, requirements.txt, requirements-ai.txt
    └── README.md                      # Module-local guide
```

---

## Complete API Surface (`30` Endpoints)

See the full schema at `http://127.0.0.1:8000/docs` when running locally, or [igrs-ap-assistant/README.md](igrs-ap-assistant/README.md#complete-http-api-reference) for per-endpoint tables:
- **Deterministic Calculators & Search (`10`):** `POST /api/calculate`, `POST /api/compare`, `POST /api/structure-value`, `POST /api/delay-fine`, `POST /api/convert-area`, `GET /api/deeds`, `GET /api/legal-search`, `POST /api/check-prohibited`, `GET /api/verify-slip/{reference_no}`, `GET /api/system-status`.
- **Chat, Session & Auth (`6`):** `POST /api/chat`, `POST /api/chat/gemini`, `POST /api/chat/reset`, `POST /api/auth/login`, `GET /api/auth/me`, `POST /api/feedback`.
- **Admin Governance (`13`):** `GET/POST /api/admin/rates`, `POST /api/admin/rates/{id}/approve`, `DELETE /api/admin/rates/{id}/reject`, `POST /api/admin/rates/{id}/revert`, `POST /api/admin/rates/bulk-approval-preview`, `POST /api/admin/rates/bulk-approve`, `GET /api/admin/governance-audit`, `GET /api/admin/feedback`, `POST /api/admin/prohibited`, `GET /api/admin/audit-logs`, `GET /api/admin/stage6/queue`, `POST /api/admin/stage6/import-approve`.
- **Health (`1`):** `GET /health` (+ `/` SPA & `/docs`, `/redoc`, `/openapi.json`).

---

## Quick Start (Windows PowerShell)

```powershell
cd d:\gov\igrs-ap-assistant
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt

# Optional AI & indexing extras (google-genai, sentence-transformers, openpyxl)
python -m pip install -r requirements-ai.txt

# Configure local .env (copy from .env.example; never commit .env)
Copy-Item .env.example .env

# Run all 176 automated tests (100% offline/isolated)
python -m pytest backend/tests -q

# Rebuild Stage 7 Hybrid RAG index (optional, after source curation edits)
python scripts/curate_stage7_dotted_and_go1129.py
python scripts/build_stage7_hybrid_rag.py

# Start FastAPI server + Web UI on http://127.0.0.1:8000
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

Docker Compose local run (`uvicorn` on `127.0.0.1:8000` + PostgreSQL 16 on `127.0.0.1:5432`):

```powershell
cd d:\gov\igrs-ap-assistant
docker compose up --build
```

For production checklist and test breakdown (`176 passed` across `13` test suites), see [igrs-ap-assistant/README.md](igrs-ap-assistant/README.md).
