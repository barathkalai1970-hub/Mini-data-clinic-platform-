# AI Usage Log — Mini Clinical Data Platform

An honest record of what AI was used for, what it got wrong (or nearly got wrong), and what was changed or rejected.

## 1. Architecture & Dependency Choices
- **What AI was used for:** Comparing the three hackathon problem statements and scaffolding the initial Python package (`src/clinical_platform/`).
- **What changed / rejected:**
  - Initially considered DuckDB; switched to Python's stdlib **SQLite** with batched bulk inserts (`25k` rows) + post-load indexes so setup works reliably on Python 3.14 and every judge machine without native wheel/build issues.
  - Dropped a planned React/Streamlit frontend to prioritize data correctness, automated bad-input tests, and FastAPI `/docs`.

## 2. Date Parsing & Age Calculation
- **What AI was used for:** Drafting `parse_calendar_date()` and `compute_age_years()`.
- **What was caught / corrected:**
  - Avoided `datetime.fromisoformat()` timezone conversion because converting UTC timestamps to local time (IST `+05:30`) shifts `2020-05-20T23:30:00Z` to `2020-05-21`, violating the prompt's rule: *"Use the calendar dates as written in the files."*
  - Replaced approximate `days / 365.25` age math with exact `(year diff) - ((month, day) < (b_month, b_day))` calendar comparison in both Python and SQL.
  - **Real bug caught by tests — leap-year date-shift drift (`15` → `16`):** During our first `pytest` run, `test_date_shifting_preserves_research_question_answer` FAILED! A boundary patient born `2002-05-21` starting metformin `2020-05-20` (age 17, 1 day shy of 18) shifted backwards across the `2020-02-29` leap day to `2002-01-21` and `2020-01-21` — making recomputed SQL calendar age flip from `17` to `18`! Fixed by using `age_at_start_years` (computed once on exact unshifted calendar dates during ingestion) on the patient's earliest metformin row via `ROW_NUMBER()`, restoring exact invariance (`15 == 15`).

## 3. Privacy & Rejection Logging
- **What AI was used for:** Designing `privacy.py` and the `rejections` table.
- **What was caught / corrected:**
  - Standard ETL rejection logs often dump raw CSV rows—that would leak names, SSNs, and raw patient IDs straight into `rejections.csv`! Added `scrub_row_preview()` to emit only safe clinical fields (`CODE`, `DESCRIPTION`, `VALUE`, `UNITS`, dates) with patient IDs masked.
  - Tightened `k >= 10` suppression so **even `0` is refused** with HTTP `403` and `count: null` (distinguishing `0` from `1` leaks presence/absence).
  - Avoided hardcoding any default salt string; used `CLINICAL_PLATFORM_SALT` env var with ephemeral CSPRNG fallback.

## 4. Drug & Unit Normalization
- **What AI was used for:** Writing regexes for `normalize_generic_drug_name()` and the IFCC → NGSP HbA1c unit conversion.
- **What was caught / corrected:**
  - Combination drugs like `sitagliptin / metformin [Janumet]` could silently be excluded or double-counted; resolved by flagging `is_combination=1`, including them in the primary count (*"any metformin row"*), and always reporting the plain-only sensitivity count alongside.
  - Verified the official NGSP–IFCC equation (`NGSP % = 0.09148 * IFCC mmol/mol + 2.152`, so `48 mmol/mol ≈ 6.54%`) and added a physiologic sanity guard (`1.0% <= HbA1c <= 25.0%`).

## 5. Testing on Real `coherent-clinical-data-csv` Dataset
- **Runtime:** `154.71s` on ~1.89M rows (`patients`: 3,539, `conditions`: 35,874, `medications`: 371,210, `observations`: 1,480,409).
- **Verified research question answer (independent raw-CSV cross-check matches exactly):** **66** patients (both primary and plain-metformin-only; cohort funnel: `3,539` → `382` T2D → `215` metformin → `215` age ≥ 18 → `206` HbA1c after first metformin → **`66`** HbA1c > 5.7%).
- **Real data anomalies caught & handled (all logged, never silently dropped):**
  - `observations.csv` has **no `CATEGORY` column** in the real dataset (handled gracefully via optional case-insensitive column lookup).
  - `medications.csv`: `66` `duplicate_row`, `70` `stop_before_start` (warfarin/verapamil/digoxin; `0` metformin rows), `11,819` blank `STOP` kept `NULL`, `141` `start_after_death_warning`, `730,601` timestamp fields normalized to calendar dates.
  - `observations.csv`: `1,289` `duplicate_row` (including `8` duplicate HbA1c rows), `2,081` `obs_after_death_warning`, `1,480,409` timestamps normalized to calendar dates, all `31,234` HbA1c (`4548-4`) rows verified numeric in `%` (`2.3–9.6%`).
  - **Caught `[iU]/L` vs `U/L` UCUM synonym:** Added `[iu]/l -> U/L` alias, preserving `30` valid ALP/ALT/AST rows (`6768-6`, `1742-6`, `1920-8`).
  - **Refused unsafe conversion on Globulin (`10834-0`):** Profiled raw values first — `12,773` rows labeled `g/L` had values `2.0–3.5` (avg `2.7`) and `10` rows labeled `g/dL` had `2.4–4.0` (avg `3.2`). Because `g/dL` is the true physiologic scale, multiplying `g/dL × 10` would have corrupted data! Quarantined the `10` conflicting-unit rows (`inconsistent_lab_unit`) along with `14,640` eGFR `33914-3` rows (`mL/min` vs modal `mL/min/{1.73_m2}`).
  - **Caught PII self-check substring false positive:** Initial run reported `4` hits — inspection showed all `4` were 5-digit `ZIP` codes (e.g. `02184`) randomly matching hex digits inside `PAT_02184ed00fb2` pseudonyms (zero real leaks!). Fixed `scan_text_for_pii()` to use alphanumeric word-boundary regexes.
