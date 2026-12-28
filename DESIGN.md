# Design Summary — Mini Clinical Data Platform

## 1. Architecture

```text
[Raw CSV Folder: --data-dir]
   patients.csv · conditions.csv · medications.csv · observations.csv
         │
         ▼  (streaming, batched, zero hardcoded IDs/answers)
[Ingestion & Validation] ──invalid/orphan/duplicate──► [rejections table + rejections.csv] (PII-scrubbed)
         │
         ▼
[Normalization & Audit]  (calendar dates, generic drugs, canonical units, modal-unit check)
         │
         ▼
[Privacy Transform]      (salted HMAC-SHA256 pseudonyms, drop PII, optional per-patient date shift)
         │
         ▼
[SQLite Clean Store]     (clinical_clean.db + normalization_stats + query_audit_log)
         │
         ▼
[FastAPI Aggregate API]  (k >= 10 suppression, parameterized SQL, differencing risk alerts)
```

**Why SQLite?** Zero external server and zero C++ wheel compilation friction on Python 3.11–3.14 across Windows/macOS/Linux. With batched inserts (`25k` rows) and post-load indexes, it easily processes 1.9M rows locally while keeping the live-call modification workflow trivial (plain SQL).

## 2. Key Normalization & Clinical Rules (All Counts Logged in `report.json` / `report.md`)

- **Dates (no timezone drift):** Extracts `YYYY-MM-DD` directly from dates or ISO timestamps (`2020-05-20T23:30:00Z` → `2020-05-20`) without UTC/local conversion, matching *"Use the calendar dates as written in the files."* Rejects impossible dates (`2021-02-30`), out-of-range years (`<1850` or `>2030`), `date_before_birthdate`, and `stop_before_start`.
- **Generic drug names:** Strips dosages, routes, salts, release forms, and maps common brands (`Glucophage` → `metformin`, `Janumet` → `sitagliptin / metformin`). Combination drugs are flagged (`is_combination=1`) and included in the primary answer (matching *"any metformin row"*), with a **plain-only sensitivity count** reported alongside.
- **One unit per lab test:** Normalizes aliases (`percent` → `%`, `mg/dl` → `mg/dL`), converts known compatible units (HbA1c `mmol/mol` → `%` via IFCC–NGSP `0.09148 * v + 2.152`; glucose `mmol/L` → `mg/dL`), rejects incompatible/implausible HbA1c values (`<1%` or `>25%`), and dynamically enforces the **modal unit** for any unmapped numeric LOINC code.
- **Blanks & duplicates:** Open-ended `STOP` dates remain `NULL` (clinically valid ongoing care). Missing required identifiers/codes/dates/observation values are rejected. Exact duplicate rows are removed and logged with `reason_code="duplicate_row"`.
- **Exact research cohort logic:** Exact calendar-date age `>= 18` at `MIN(start_date)` of metformin rows, T2D SNOMED `44054006` at any date, and `>= 1` HbA1c (`4548-4`, unit `%`) `> 5.7` on a strictly later calendar day (`obs_date > first_met_date`).

## 3. Privacy Model & Multi-Query Differencing Attacks

- **De-identification:** Drops `FIRST`, `LAST`, `SSN`, `DRIVERS`, `PASSPORT`, `ADDRESS`, `CITY`, `ZIP`, `BIRTHPLACE`, `COUNTY`, `LAT`, `LON`, `MAIDEN`, `PREFIX`, `SUFFIX`. Replaces `Id`, `ENCOUNTER`, and `PAYER` with stable salted HMAC-SHA256 tokens (`PAT_<12hex>`). Salt comes from `CLINICAL_PLATFORM_SALT` or an ephemeral CSPRNG—never hardcoded.
- **PII self-check:** After every run, scans output tables, medication names, and `rejections.csv` for raw identifying tokens.
- **Single-query protection:** Aggregate-only API with **strict `k >= 10` suppression** (`count < 10`, including `0..9`, returns HTTP `403` with `count: null`).
- **How to handle multi-query (differencing / composition) attacks:** A single `k >= 10` rule cannot stop an attacker who runs Query A (*all T2D patients*, `n = 120`) and Query B (*all T2D patients except age = 42*, `n = 119`) to infer 1 person's status. In production, I would combine:
  1. **Query auditing & overlap detection** (prototyped here as Bonus 2): flag any query pair whose symmetric cohort difference `|A \ B|` or `|B \ A|` falls in `1..k-1`.
  2. **Per-user privacy budgets (Differential Privacy):** Add calibrated Laplace/Gaussian noise (`ε`-DP) and halt queries once a researcher's cumulative `ε` budget is spent.
  3. **Canonical binning & rounded outputs:** Restrict ages/dates/lab thresholds to fixed bins (e.g., 5-year bands) and round counts to multiples of 5 to block razor-thin filter edits.
  4. **Rate limiting & RBAC:** Require authenticated researcher sessions, tie budgets to institutions (preventing Sybil accounts), and enforce human review on repeated alerts.

## 4. Bonuses & Original Thinking

1. **Deterministic Per-Patient Date Shifting (`--shift-dates`):** HMAC-derived non-zero day shift in `[-365, +365]` applied uniformly across all 4 tables. Preserves event ordering and HbA1c-after-metformin intervals.
2. **Differencing Risk Detector + Cohort Funnel:** Turns the written privacy requirement into a working session-level overlap detector (using ephemeral hashed cohort digests only—no raw IDs stored) plus a privacy-safe step-by-step cohort funnel.

## 5. Limits & What Was Left Out

- **Leap-year boundary on date shift (solved for cohort query, noted for ad-hoc SQL):** Shifting both `BIRTHDATE` and `first_met_date` by a day offset across `Feb 29` can flip exact calendar age by ±1 day (caught by our automated test: `15 → 16` on a 1-day-under-18 patient!). The cohort query uses `age_at_start_years` computed pre-shift on the earliest metformin row to guarantee exact invariance; ad-hoc external SQL run directly on shifted `birth_date` still carries that known ±1-day caveat.
- **In-memory differencing cache:** The prototype tracks the last 25 queries per server process; a production deployment would persist salted HyperLogLog/MinHash sketches in Redis/Postgres with cross-session privacy budgets.
- **No differential privacy noise yet:** Omitted so judges can verify exact aggregate correctness against the research question; recommended as the next layer for external access.
- **No web UI:** Kept minimal on purpose—FastAPI `/docs` and clean CLI reports are faster to audit and less brittle than a rushed frontend.
- **Verified on real `coherent-clinical-data-csv` (not committed):** `1.89M` rows processed in `154.7s` — `66` duplicate meds, `70` `stop_before_start` meds, `1,289` duplicate obs, `14,650` conflicting-unit obs quarantined (`14,640` eGFR `mL/min` + `10` Globulin `g/dL` where raw inspection caught a Synthea label quirk), `30` `[iU]/L → U/L` aliases normalized. Independent raw-CSV check matched the pipeline answer (`66`). Zero real PII leaks (initial `4` substring hits were ZIP digits inside `PAT_` hex tokens; fixed with boundary regex).

## 6. AI Log Summary

See [`AI_LOG.md`](AI_LOG.md) for the full living record. Key AI-assisted catches/changes:
- **Caught timezone drift risk:** Initial mental model used `datetime.fromisoformat()` + UTC conversion, which could shift `2020-05-20T23:30:00Z` to the next day locally; switched to prefix regex parsing to preserve written calendar dates.
- **Caught leap-year date-shifting subtlety & strict `< 10` policy:** Ensured `count == 0` is also suppressed (not leaking absence) and rejected `date_before_birthdate` / `stop_before_start` before applying shifts.
- **Caught PII risk in rejection logs:** Replaced raw row dumps with `scrub_row_preview()` so rejected rows never re-introduce names, SSNs, or patient IDs into `rejections.csv`.
- **Adjusted storage choice:** Chose stdlib SQLite over DuckDB after checking Python 3.14 wheel availability risks, ensuring zero-friction reproducibility on any judge machine.
