"""SQLite storage schema for the cleaned, de-identified clinical store and audit tables."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_SQL = """
PRAGMA foreign_keys = OFF;

-- Clean, de-identified tables (NO names, SSNs, addresses, raw patient IDs, or lat/lon)
CREATE TABLE IF NOT EXISTS patients (
    patient_id TEXT PRIMARY KEY,
    birth_date TEXT NOT NULL,
    death_date TEXT,
    gender TEXT,
    race TEXT,
    ethnicity TEXT,
    marital_status TEXT,
    state TEXT
);

CREATE TABLE IF NOT EXISTS conditions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id TEXT NOT NULL,
    encounter_id TEXT,
    code TEXT NOT NULL,
    description TEXT,
    start_date TEXT NOT NULL,
    stop_date TEXT,
    FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
);

CREATE TABLE IF NOT EXISTS medications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id TEXT NOT NULL,
    encounter_id TEXT,
    payer_id TEXT,
    code TEXT NOT NULL,
    generic_name TEXT NOT NULL,
    raw_description_sanitized TEXT,
    is_combination INTEGER NOT NULL DEFAULT 0,
    mentions_metformin INTEGER NOT NULL DEFAULT 0,
    start_date TEXT NOT NULL,
    stop_date TEXT,
    age_at_start_years INTEGER NOT NULL,
    reason_code TEXT,
    reason_description TEXT,
    FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
);

CREATE TABLE IF NOT EXISTS observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id TEXT NOT NULL,
    encounter_id TEXT,
    category TEXT,
    code TEXT NOT NULL,
    description TEXT,
    obs_date TEXT NOT NULL,
    value_numeric REAL,
    value_text TEXT,
    unit TEXT,
    value_type TEXT,
    FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
);

-- Audit & governance tables
CREATE TABLE IF NOT EXISTS rejections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_file TEXT NOT NULL,
    row_number INTEGER NOT NULL,
    reason_code TEXT NOT NULL,
    detail TEXT,
    safe_preview TEXT
);

CREATE TABLE IF NOT EXISTS normalization_stats (
    rule_name TEXT NOT NULL,
    source_file TEXT NOT NULL,
    affected_rows INTEGER NOT NULL,
    description TEXT,
    PRIMARY KEY (rule_name, source_file)
);

CREATE TABLE IF NOT EXISTS pipeline_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Privacy query audit ledger (powers Bonus 2: differencing attack detector)
CREATE TABLE IF NOT EXISTS query_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    queried_at TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    params_json TEXT NOT NULL,
    cohort_hash TEXT NOT NULL,
    cohort_size_bucket TEXT NOT NULL,
    suppressed INTEGER NOT NULL,
    differencing_alert INTEGER NOT NULL DEFAULT 0,
    alert_detail TEXT
);
"""

INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_conditions_code_patient ON conditions(code, patient_id);
CREATE INDEX IF NOT EXISTS idx_conditions_patient ON conditions(patient_id);

CREATE INDEX IF NOT EXISTS idx_medications_metformin ON medications(mentions_metformin, patient_id, start_date);
CREATE INDEX IF NOT EXISTS idx_medications_generic_patient ON medications(generic_name, patient_id);
CREATE INDEX IF NOT EXISTS idx_medications_code_patient ON medications(code, patient_id);

CREATE INDEX IF NOT EXISTS idx_observations_code_patient_date ON observations(code, patient_id, obs_date);
CREATE INDEX IF NOT EXISTS idx_observations_patient ON observations(patient_id);

CREATE INDEX IF NOT EXISTS idx_rejections_file_reason ON rejections(source_file, reason_code);
"""


def connect_write(db_path: Path) -> sqlite3.Connection:
    """Open a high-throughput SQLite connection for ETL writes."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = OFF;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    conn.execute("PRAGMA cache_size = -65536;")  # ~64 MB page cache
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    return conn


def finalize_indexes(conn: sqlite3.Connection) -> None:
    """Create query indexes after bulk loading and restore durable journal settings."""
    conn.executescript(INDEX_SQL)
    conn.commit()
    conn.execute("PRAGMA journal_mode = DELETE;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.commit()


def connect_read(db_path: Path) -> sqlite3.Connection:
    """Open a read/audit connection to an existing clean clinical store."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn
