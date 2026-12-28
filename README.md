# Mini Clinical Data Platform

A reusable, privacy-safe ETL pipeline and aggregate-only Query API for clinical CSV datasets (`patients.csv`, `conditions.csv`, `medications.csv`, `observations.csv`). Built for **Dumroo Hackathon 2026 — Problem 3 (Healthcare)**.

> **No patient data is included in this repository.** Pass any folder with the Coherent/Synthea CSV layout via `--data-dir`.

## Quick Setup

```powershell
# Windows (PowerShell)
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\pip install -e .
```

```bash
# macOS / Linux
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pip install -e .
```

## One-Command Pipeline Run

```powershell
# Optional: set a salt for stable pseudonyms across runs (never commit secrets)
$env:CLINICAL_PLATFORM_SALT = "replace-with-random-secret"

# Run on any folder containing the 4 CSVs (add --shift-dates for Bonus 1)
.\.venv\Scripts\clinical-platform run --data-dir "C:\path\to\coherent-clinical-data-csv" --out-dir outputs
```

Outputs generated in `outputs/`:
- `clinical_clean.db` — cleaned, de-identified SQLite store + audit tables
- `rejections.csv` — every rejected/removed row with reason code and PII-scrubbed preview
- `report.json` & `report.md` — ingestion counts, normalization rule counts, PII self-check, cohort funnel, and the research question answer

### Enable Deterministic Date Shifting (Bonus 1)

```powershell
.\.venv\Scripts\clinical-platform run --data-dir "C:\path\to\coherent-clinical-data-csv" --out-dir outputs_shifted --shift-dates
```

Every patient's dates across all 4 files shift by the exact same HMAC-derived non-zero day offset (`[-365, +365]`).

## Query API (Aggregate-Only, `k >= 10`)

```powershell
.\.venv\Scripts\clinical-platform serve --db outputs/clinical_clean.db --port 8000
```

Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`

| Endpoint | Purpose |
| :--- | :--- |
| `GET /health` | Service status and active `min_cell_size` |
| `GET /summary` | Non-identifying row counts, normalization rules, rejections by reason |
| `GET /research-question` | Answers the T2D + metformin + age ≥ 18 + HbA1c > 5.7% question (`include_combos` toggle) |
| `GET /research-question/funnel` | Step-by-step cohort funnel (`k >= 10` enforced per step) |
| `GET /query/count` | Filtered unique patient count by SNOMED code, drug name/RxNorm, LOINC lab threshold, age, gender |
| `GET /audit/queries` | Recent privacy audit ledger (bucketed counts & differencing alerts only) |

Counts strictly below `10` return **HTTP 403** with `"count": null` so exact small counts (including `0..9`) are never leaked.

## Run Tests & Demo

```powershell
# Full automated test suite (normalization, privacy, date shift, reusability, bad inputs, API)
.\.venv\Scripts\pytest -v

# Self-contained judge demo using synthetic fixtures
.\.venv\Scripts\python scripts\run_demo.py
```

## Project Layout

```text
src/clinical_platform/
  config.py      # Clinical codes (SNOMED 44054006, LOINC 4548-4), k=10 threshold, PII column list
  normalize.py   # Calendar-date parser, exact age math, generic drug normalizer, lab unit converter
  privacy.py     # Salted HMAC-SHA256 pseudonymizer, date shifter, PII leakage scanner
  db.py          # Clean de-identified SQLite schema + rejections/stats/audit tables
  pipeline.py    # Streaming ETL with rejection logging, dynamic modal-unit check, reports
  queries.py     # Parameterized aggregate queries, cohort funnel, differencing risk detector
  api.py         # FastAPI aggregate-only server with HTTP 403 suppression below k=10
  cli.py         # Single-command CLI (run, query, serve)
scripts/
  generate_synthetic_data.py  # Clean, alternate, and adversarial bad-input fixture generator
tests/                        # Automated pytest suite
DESIGN.md                     # One-page design doc + differencing attack writeup
AI_LOG.md                     # Honest log of AI usage, mistakes caught, and decisions
```
