"""Central configuration constants (no hardcoded patient IDs, secrets, or answers)."""

from __future__ import annotations

# Required input files inside --data-dir
REQUIRED_FILES = {
    "patients": "patients.csv",
    "conditions": "conditions.csv",
    "medications": "medications.csv",
    "observations": "observations.csv",
}

# Research question clinical codes
T2D_SNOMED_CODE = "44054006"
HBA1C_LOINC_CODE = "4548-4"
HBA1C_CANONICAL_UNIT = "%"
HBA1C_THRESHOLD = 5.7
MIN_ADULT_AGE = 18
METFORMIN_GENERIC_NAME = "metformin"

# Privacy guardrail: refuse aggregate counts strictly below this value
MIN_CELL_SIZE = 10

# Deterministic per-patient date shift bounds (days; 0 is excluded so every patient shifts)
DATE_SHIFT_MAX_DAYS = 365

# SQLite bulk insert batch size
BATCH_SIZE = 25_000

# PII columns present in Synthea / Coherent patients.csv that MUST NEVER appear in outputs
PATIENT_PII_COLUMNS = (
    "Id",
    "SSN",
    "DRIVERS",
    "PASSPORT",
    "PREFIX",
    "FIRST",
    "LAST",
    "SUFFIX",
    "MAIDEN",
    "ADDRESS",
    "BIRTHPLACE",
    "CITY",
    "COUNTY",
    "ZIP",
    "LAT",
    "LON",
    "FIPS",
)

# Plausible calendar-date bounds (prevents corrupt sentinel dates like 0001-01-01 or 9999-12-31)
MIN_VALID_YEAR = 1850
MAX_VALID_YEAR = 2030
