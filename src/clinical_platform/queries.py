"""Privacy-safe aggregate-only query engine.

Guarantees:
- Never returns individual patient rows or pseudonyms.
- Enforces k >= MIN_CELL_SIZE (10) suppression: refuses to reveal exact counts < 10.
- Uses strictly parameterized SQL (no string interpolation of user inputs).
- Includes Bonus 2: lightweight Query Audit Ledger + Differencing Risk Detector
  using in-memory session cohort sets to warn when two consecutive/recent queries
  differ by 1..9 patients (without storing raw IDs in the audit log).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
from collections import deque
from typing import Deque, Dict, List, Optional, Set, Tuple

from .config import (
    HBA1C_CANONICAL_UNIT,
    HBA1C_LOINC_CODE,
    HBA1C_THRESHOLD,
    METFORMIN_GENERIC_NAME,
    MIN_ADULT_AGE,
    MIN_CELL_SIZE,
    T2D_SNOMED_CODE,
)
from .normalize import normalize_generic_drug_name

# In-memory bounded ring buffer of recent query cohort digests for differencing detection.
# Stores ONLY opaque per-session hashed IDs, never persisted to disk.
_RECENT_COHORTS: Deque[Tuple[str, Set[str]]] = deque(maxlen=25)


def reset_differencing_cache() -> None:
    """Reset the in-memory differencing cache (useful between tests/sessions)."""
    _RECENT_COHORTS.clear()


def _bucket_count(count: int) -> str:
    if count < MIN_CELL_SIZE:
        return f"<{MIN_CELL_SIZE}"
    if count < 50:
        return "10-49"
    if count < 200:
        return "50-199"
    if count < 1000:
        return "200-999"
    return "1000+"


def _hash_cohort(patient_ids: Set[str]) -> Tuple[str, Set[str]]:
    hashed_ids = {hashlib.sha256(pid.encode("utf-8")).hexdigest()[:16] for pid in patient_ids}
    joined = ",".join(sorted(hashed_ids)).encode("utf-8")
    cohort_hash = hashlib.sha256(joined).hexdigest()[:16]
    return cohort_hash, hashed_ids


def _check_differencing_risk(new_hashed: Set[str]) -> Tuple[bool, Optional[str]]:
    """Detect if new cohort differs from any recent cohort by 1..(MIN_CELL_SIZE-1) people."""
    if not new_hashed:
        return False, None
    for prev_hash, prev_set in _RECENT_COHORTS:
        if prev_set == new_hashed:
            continue
        diff_a = len(new_hashed - prev_set)
        diff_b = len(prev_set - new_hashed)
        if (0 < diff_a < MIN_CELL_SIZE) or (0 < diff_b < MIN_CELL_SIZE):
            return (
                True,
                f"Potential differencing attack: cohort delta vs recent query {prev_hash} is below k={MIN_CELL_SIZE}.",
            )
    return False, None


def _finalize_aggregate_response(
    conn: sqlite3.Connection,
    endpoint: str,
    params: dict,
    patient_ids: Set[str],
    min_cell_size: int = MIN_CELL_SIZE,
    log_audit: bool = True,
) -> dict:
    """Apply k-anonymity suppression + differencing check + audit logging."""
    count = len(patient_ids)
    suppressed = count < min_cell_size
    cohort_hash, hashed_set = _hash_cohort(patient_ids)
    diff_alert, alert_detail = _check_differencing_risk(hashed_set)

    if log_audit:
        _RECENT_COHORTS.append((cohort_hash, hashed_set))
        try:
            conn.execute(
                """INSERT INTO query_audit_log
                   (queried_at, endpoint, params_json, cohort_hash, cohort_size_bucket, suppressed, differencing_alert, alert_detail)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    dt.datetime.now(dt.timezone.utc).isoformat(),
                    endpoint,
                    json.dumps(params, sort_keys=True),
                    cohort_hash,
                    _bucket_count(count),
                    1 if suppressed else 0,
                    1 if diff_alert else 0,
                    alert_detail,
                ),
            )
            conn.commit()
        except sqlite3.OperationalError:
            # Read-only DB connections safely skip audit persistence
            pass

    if suppressed:
        return {
            "suppressed": True,
            "count": None,
            "min_cell_size": min_cell_size,
            "reason": f"Count below minimum privacy threshold (k={min_cell_size}); exact value withheld.",
            "differencing_alert": diff_alert,
            "differencing_warning": alert_detail,
        }

    return {
        "suppressed": False,
        "count": count,
        "min_cell_size": min_cell_size,
        "differencing_alert": diff_alert,
        "differencing_warning": alert_detail,
    }


def _fetch_patient_set(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> Set[str]:
    return {row[0] for row in conn.execute(sql, params).fetchall()}


def _research_cohort_sql(include_combos: bool = True) -> str:
    combo_clause = "" if include_combos else "AND m.is_combination = 0"
    return f"""
    WITH ranked_met AS (
        SELECT
            m.patient_id,
            m.start_date AS first_met_date,
            m.age_at_start_years AS age_at_first_met,
            ROW_NUMBER() OVER (PARTITION BY m.patient_id ORDER BY m.start_date ASC, m.id ASC) AS rn
        FROM medications m
        WHERE m.mentions_metformin = 1
          {combo_clause}
    ),
    met_with_age AS (
        SELECT patient_id, first_met_date, age_at_first_met
        FROM ranked_met
        WHERE rn = 1
    )
    SELECT DISTINCT ma.patient_id
    FROM met_with_age ma
    WHERE ma.age_at_first_met >= ?
      AND EXISTS (
          SELECT 1
          FROM conditions c
          WHERE c.patient_id = ma.patient_id
            AND c.code = ?
      )
      AND EXISTS (
          SELECT 1
          FROM observations o
          WHERE o.patient_id = ma.patient_id
            AND o.code = ?
            AND o.unit = ?
            AND o.value_numeric > ?
            AND o.obs_date > ma.first_met_date
      )
    """


def answer_research_question(
    conn: sqlite3.Connection,
    include_combos: bool = True,
    min_age: int = MIN_ADULT_AGE,
    hba1c_threshold: float = HBA1C_THRESHOLD,
    min_cell_size: int = MIN_CELL_SIZE,
    log_audit: bool = True,
) -> dict:
    """Answer the hackathon research question using strictly calendar dates & canonical units."""
    sql = _research_cohort_sql(include_combos=include_combos)
    params = (min_age, T2D_SNOMED_CODE, HBA1C_LOINC_CODE, HBA1C_CANONICAL_UNIT, hba1c_threshold)
    pids = _fetch_patient_set(conn, sql, params)
    resp = _finalize_aggregate_response(
        conn,
        endpoint="research_question",
        params={
            "include_combos": include_combos,
            "min_age": min_age,
            "hba1c_threshold": hba1c_threshold,
            "snomed": T2D_SNOMED_CODE,
            "loinc": HBA1C_LOINC_CODE,
        },
        patient_ids=pids,
        min_cell_size=min_cell_size,
        log_audit=log_audit,
    )
    resp["question"] = (
        f"Patients aged >= {min_age} at first metformin start, with type 2 diabetes "
        f"(SNOMED {T2D_SNOMED_CODE}), and >= 1 HbA1c (LOINC {HBA1C_LOINC_CODE}) "
        f"> {hba1c_threshold}% strictly after first metformin calendar date."
    )
    resp["include_combos"] = include_combos
    return resp


def cohort_funnel(
    conn: sqlite3.Connection,
    include_combos: bool = True,
    min_cell_size: int = MIN_CELL_SIZE,
) -> List[dict]:
    """Return privacy-safe step-by-step aggregate counts for the research question cohort."""
    combo_clause = "" if include_combos else "AND is_combination = 0"
    steps = [
        ("All valid patients", "SELECT patient_id FROM patients", ()),
        (
            f"With Type 2 diabetes (SNOMED {T2D_SNOMED_CODE})",
            "SELECT DISTINCT patient_id FROM conditions WHERE code = ?",
            (T2D_SNOMED_CODE,),
        ),
        (
            "T2D + prescribed metformin",
            f"""
            SELECT DISTINCT c.patient_id
            FROM conditions c
            JOIN medications m ON m.patient_id = c.patient_id
            WHERE c.code = ? AND m.mentions_metformin = 1 {combo_clause}
            """,
            (T2D_SNOMED_CODE,),
        ),
        (
            f"T2D + metformin + age >= {MIN_ADULT_AGE} at first metformin",
            f"""
            WITH ranked_met AS (
                SELECT patient_id, start_date AS first_met_date, age_at_start_years,
                       ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY start_date ASC, id ASC) AS rn
                FROM medications WHERE mentions_metformin = 1 {combo_clause}
            )
            SELECT DISTINCT rm.patient_id
            FROM ranked_met rm
            JOIN conditions c ON c.patient_id = rm.patient_id AND c.code = ?
            WHERE rm.rn = 1 AND rm.age_at_start_years >= ?
            """,
            (T2D_SNOMED_CODE, MIN_ADULT_AGE),
        ),
        (
            "Above + >=1 HbA1c strictly after first metformin",
            f"""
            WITH ranked_met AS (
                SELECT patient_id, start_date AS first_met_date, age_at_start_years,
                       ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY start_date ASC, id ASC) AS rn
                FROM medications WHERE mentions_metformin = 1 {combo_clause}
            )
            SELECT DISTINCT rm.patient_id
            FROM ranked_met rm
            JOIN conditions c ON c.patient_id = rm.patient_id AND c.code = ?
            JOIN observations o ON o.patient_id = rm.patient_id AND o.code = ? AND o.unit = ? AND o.obs_date > rm.first_met_date
            WHERE rm.rn = 1 AND rm.age_at_start_years >= ?
            """,
            (T2D_SNOMED_CODE, HBA1C_LOINC_CODE, HBA1C_CANONICAL_UNIT, MIN_ADULT_AGE),
        ),
        (
            f"Above + HbA1c > {HBA1C_THRESHOLD}% (final cohort)",
            _research_cohort_sql(include_combos=include_combos),
            (MIN_ADULT_AGE, T2D_SNOMED_CODE, HBA1C_LOINC_CODE, HBA1C_CANONICAL_UNIT, HBA1C_THRESHOLD),
        ),
    ]
    out: List[dict] = []
    for label, sql, params in steps:
        cnt = len(_fetch_patient_set(conn, sql, params))
        if cnt < min_cell_size:
            out.append({"label": label, "suppressed": True, "count": None})
        else:
            out.append({"label": label, "suppressed": False, "count": cnt})
    return out


def count_patients_filtered(
    conn: sqlite3.Connection,
    diagnosis_code: Optional[str] = None,
    drug_name: Optional[str] = None,
    drug_code: Optional[str] = None,
    lab_code: Optional[str] = None,
    lab_op: Optional[str] = None,
    lab_value: Optional[float] = None,
    min_age: Optional[int] = None,
    max_age: Optional[int] = None,
    gender: Optional[str] = None,
    min_cell_size: int = MIN_CELL_SIZE,
    log_audit: bool = True,
) -> dict:
    """Count unique patients matching optional filters (aggregate-only, k >= 10 enforced).

    Allowed lab_op values: '>', '>=', '<', '<=', '='.
    """
    allowed_ops = {">", ">=", "<", "<=", "="}
    if lab_op is not None and lab_op not in allowed_ops:
        raise ValueError(f"Unsupported lab operator '{lab_op}'. Use one of: {sorted(allowed_ops)}")

    clauses: List[str] = ["1=1"]
    params: List[object] = []

    if gender:
        clauses.append("UPPER(COALESCE(p.gender, '')) = UPPER(?)")
        params.append(gender.strip())

    # Reference year for optional static age range filter uses latest observation/condition/medication date
    # or simple year-based filter against latest dataset date for reproducibility.
    if min_age is not None or max_age is not None:
        max_date_row = conn.execute("SELECT MAX(obs_date) FROM observations").fetchone()
        ref_year = int(max_date_row[0][:4]) if (max_date_row and max_date_row[0]) else dt.date.today().year
        if min_age is not None:
            clauses.append("(? - CAST(strftime('%Y', p.birth_date) AS INTEGER)) >= ?")
            params.extend([ref_year, int(min_age)])
        if max_age is not None:
            clauses.append("(? - CAST(strftime('%Y', p.birth_date) AS INTEGER)) <= ?")
            params.extend([ref_year, int(max_age)])

    if diagnosis_code:
        clauses.append(
            "EXISTS (SELECT 1 FROM conditions c WHERE c.patient_id = p.patient_id AND c.code = ?)"
        )
        params.append(diagnosis_code.strip())

    if drug_code:
        clauses.append(
            "EXISTS (SELECT 1 FROM medications m WHERE m.patient_id = p.patient_id AND m.code = ?)"
        )
        params.append(drug_code.strip())

    if drug_name:
        norm_drug, _, _ = normalize_generic_drug_name(drug_name)
        target_drug = norm_drug or drug_name.strip().lower()
        if target_drug == METFORMIN_GENERIC_NAME:
            clauses.append(
                "EXISTS (SELECT 1 FROM medications m WHERE m.patient_id = p.patient_id AND m.mentions_metformin = 1)"
            )
        else:
            clauses.append(
                "EXISTS (SELECT 1 FROM medications m WHERE m.patient_id = p.patient_id AND m.generic_name LIKE ?)"
            )
            params.append(f"%{target_drug}%")

    if lab_code:
        if lab_op and lab_value is not None:
            # Strict allowlist lookup guarantees lab_op cannot inject SQL
            op_sql = {">": ">", ">=": ">=", "<": "<", "<=": "<=", "=": "="}[lab_op]
            clauses.append(
                f"EXISTS (SELECT 1 FROM observations o WHERE o.patient_id = p.patient_id AND o.code = ? AND o.value_numeric {op_sql} ?)"
            )
            params.extend([lab_code.strip(), float(lab_value)])
        else:
            clauses.append(
                "EXISTS (SELECT 1 FROM observations o WHERE o.patient_id = p.patient_id AND o.code = ?)"
            )
            params.append(lab_code.strip())

    sql = f"SELECT p.patient_id FROM patients p WHERE {' AND '.join(clauses)}"
    pids = _fetch_patient_set(conn, sql, tuple(params))

    filter_summary = {
        "diagnosis_code": diagnosis_code,
        "drug_name": drug_name,
        "drug_code": drug_code,
        "lab_code": lab_code,
        "lab_op": lab_op,
        "lab_value": lab_value,
        "min_age": min_age,
        "max_age": max_age,
        "gender": gender,
    }
    resp = _finalize_aggregate_response(
        conn,
        endpoint="count",
        params=filter_summary,
        patient_ids=pids,
        min_cell_size=min_cell_size,
        log_audit=log_audit,
    )
    resp["filters"] = {k: v for k, v in filter_summary.items() if v is not None}
    return resp


def get_dataset_summary(conn: sqlite3.Connection) -> dict:
    """Return high-level non-identifying metadata, row counts, and normalization summary."""
    meta = {r[0]: r[1] for r in conn.execute("SELECT key, value FROM pipeline_metadata").fetchall()}
    rej = [
        {"source_file": r[0], "reason_code": r[1], "count": r[2]}
        for r in conn.execute(
            "SELECT source_file, reason_code, COUNT(*) FROM rejections GROUP BY source_file, reason_code ORDER BY source_file, reason_code"
        ).fetchall()
    ]
    norms = [
        {"rule_name": r[0], "source_file": r[1], "affected_rows": r[2], "description": r[3]}
        for r in conn.execute(
            "SELECT rule_name, source_file, affected_rows, description FROM normalization_stats ORDER BY source_file, rule_name"
        ).fetchall()
    ]
    return {
        "date_shifting_enabled": meta.get("date_shifting_enabled") == "true",
        "run_timestamp_utc": meta.get("run_timestamp_utc"),
        "input_rows": json.loads(meta.get("input_rows_json", "{}")),
        "clean_rows": json.loads(meta.get("clean_rows_json", "{}")),
        "rejections_by_reason": rej,
        "normalization_rules": norms,
    }


def get_recent_audit_log(conn: sqlite3.Connection, limit: int = 20) -> List[dict]:
    """Return recent privacy query audit entries (no patient IDs or raw counts < k)."""
    rows = conn.execute(
        """SELECT queried_at, endpoint, params_json, cohort_hash, cohort_size_bucket,
                  suppressed, differencing_alert, alert_detail
           FROM query_audit_log ORDER BY id DESC LIMIT ?""",
        (min(max(limit, 1), 100),),
    ).fetchall()
    return [
        {
            "queried_at": r[0],
            "endpoint": r[1],
            "params": json.loads(r[2]),
            "cohort_hash": r[3],
            "cohort_size_bucket": r[4],
            "suppressed": bool(r[5]),
            "differencing_alert": bool(r[6]),
            "alert_detail": r[7],
        }
        for r in rows
    ]
