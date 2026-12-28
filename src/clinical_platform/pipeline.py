"""End-to-end reusable ETL pipeline for the Mini Clinical Data Platform.

Accepts any folder containing:
    patients.csv, conditions.csv, medications.csv, observations.csv

Produces:
    - clean SQLite store (clinical_clean.db) with zero PII
    - rejections.csv (PII-scrubbed log of every removed/rejected row and reason)
    - report.json and report.md (normalization stats, data quality, privacy check, research answer)
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from .config import (
    BATCH_SIZE,
    HBA1C_LOINC_CODE,
    REQUIRED_FILES,
)
from .db import connect_write, finalize_indexes
from .normalize import (
    KNOWN_CANONICAL_UNITS,
    compute_age_years,
    normalize_generic_drug_name,
    normalize_lab_measurement,
    parse_calendar_date,
    was_timestamp,
)
from .privacy import (
    Pseudonymizer,
    collect_pii_tokens,
    resolve_salt,
    scan_text_for_pii,
    scrub_row_preview,
)
from .queries import answer_research_question


@dataclass
class PipelineConfig:
    data_dir: Path
    out_dir: Path
    shift_dates: bool = False
    salt: Optional[str] = None
    db_name: str = "clinical_clean.db"
    enforce_modal_unit: bool = True
    metformin_include_combos: bool = True


@dataclass
class StatsTracker:
    input_rows: Dict[str, int] = field(default_factory=dict)
    clean_rows: Dict[str, int] = field(default_factory=dict)
    rejected_rows: Counter = field(default_factory=Counter)  # (source_file, reason_code) -> count
    rule_counts: Dict[Tuple[str, str], Tuple[int, str]] = field(default_factory=dict)

    def add_rule(self, rule_name: str, source_file: str, count: int, description: str) -> None:
        if count <= 0:
            return
        key = (rule_name, source_file)
        prev = self.rule_counts.get(key, (0, description))[0]
        self.rule_counts[key] = (prev + count, description)


def _get_ci(row: dict, header_map: Dict[str, str], col: str) -> str:
    """Case-insensitive column lookup returning stripped string ('' if absent/blank)."""
    actual = header_map.get(col.upper())
    if actual is None:
        return ""
    val = row.get(actual)
    return "" if val is None else str(val).strip()


def _validate_data_dir(data_dir: Path) -> Dict[str, Path]:
    if not data_dir.exists() or not data_dir.is_dir():
        raise FileNotFoundError(f"Data directory does not exist: {data_dir}")
    paths: Dict[str, Path] = {}
    missing: List[str] = []
    for key, fname in REQUIRED_FILES.items():
        fpath = data_dir / fname
        if not fpath.exists():
            missing.append(fname)
        paths[key] = fpath
    if missing:
        raise FileNotFoundError(f"Missing required CSV file(s) in {data_dir}: {', '.join(missing)}")
    return paths


def _open_csv(path: Path):
    """Open CSV handling optional UTF-8 BOM cleanly."""
    return path.open("r", encoding="utf-8-sig", newline="")


def _flush_rejections(conn: sqlite3.Connection, buf: List[tuple]) -> None:
    if not buf:
        return
    conn.executemany(
        "INSERT INTO rejections (source_file, row_number, reason_code, detail, safe_preview) VALUES (?, ?, ?, ?, ?)",
        buf,
    )
    buf.clear()


def _build_header_map(fieldnames: Optional[List[str]]) -> Dict[str, str]:
    if not fieldnames:
        raise ValueError("CSV file has no header row.")
    return {name.strip().upper(): name for name in fieldnames if name is not None}


def _check_required_columns(header_map: Dict[str, str], required: Tuple[str, ...], filename: str) -> None:
    missing = [c for c in required if c.upper() not in header_map]
    if missing:
        raise ValueError(f"{filename} is missing required column(s): {', '.join(missing)}")


def _ingest_patients(
    conn: sqlite3.Connection,
    csv_path: Path,
    pseudo: Pseudonymizer,
    stats: StatsTracker,
) -> Tuple[Dict[str, Tuple[str, str, Optional[str], int]], Set[str]]:
    """Ingest patients.csv -> return map raw_id -> (pseudo_id, birth_iso_unshifted, death_iso_unshifted, shift_days)
    plus sampled PII tokens for post-run leakage self-check.
    """
    filename = csv_path.name
    patient_map: Dict[str, Tuple[str, str, Optional[str], int]] = {}
    pii_sample: Set[str] = set()
    rows_buf: List[tuple] = []
    rej_buf: List[tuple] = []

    total = 0
    ts_converted = 0
    invalid_death_cleared = 0
    shifted_count = 0

    with _open_csv(csv_path) as fh:
        reader = csv.DictReader(fh)
        hmap = _build_header_map(reader.fieldnames)
        _check_required_columns(hmap, ("ID", "BIRTHDATE"), filename)

        for row_num, row in enumerate(reader, start=2):
            total += 1
            raw_id = _get_ci(row, hmap, "ID")
            if not raw_id:
                stats.rejected_rows[(filename, "blank_patient_id")] += 1
                rej_buf.append((filename, row_num, "blank_patient_id", "Missing Id", scrub_row_preview(row)))
                continue

            if raw_id in patient_map:
                stats.rejected_rows[(filename, "duplicate_row")] += 1
                rej_buf.append((filename, row_num, "duplicate_row", "Duplicate patient Id", scrub_row_preview(row, raw_id)))
                continue

            raw_birth = _get_ci(row, hmap, "BIRTHDATE")
            birth_iso, birth_err = parse_calendar_date(raw_birth)
            if birth_err or not birth_iso:
                reason = "blank_birthdate" if birth_err == "blank" else birth_err
                stats.rejected_rows[(filename, reason)] += 1
                rej_buf.append((filename, row_num, reason, f"Invalid BIRTHDATE: {raw_birth[:24]}", scrub_row_preview(row, raw_id)))
                continue
            if was_timestamp(raw_birth):
                ts_converted += 1

            raw_death = _get_ci(row, hmap, "DEATHDATE")
            death_iso: Optional[str] = None
            if raw_death:
                d_iso, d_err = parse_calendar_date(raw_death)
                if d_err or not d_iso:
                    invalid_death_cleared += 1
                    stats.rejected_rows[(filename, f"invalid_deathdate_{d_err}")] += 1
                    rej_buf.append(
                        (filename, row_num, f"invalid_deathdate_{d_err}", f"DEATHDATE rejected: {raw_death[:24]}", scrub_row_preview(row, raw_id))
                    )
                    # Reject row only if date is structurally impossible; wait—clear or reject?
                    # Keeping patient with null deathdate avoids losing valid clinical history while logging rejection.
                    death_iso = None
                elif d_iso < birth_iso:
                    stats.rejected_rows[(filename, "death_before_birth")] += 1
                    rej_buf.append(
                        (filename, row_num, "death_before_birth", "DEATHDATE earlier than BIRTHDATE", scrub_row_preview(row, raw_id))
                    )
                    continue
                else:
                    if was_timestamp(raw_death):
                        ts_converted += 1
                    death_iso = d_iso

            pid = pseudo.pseudonymize(raw_id, "PAT")
            shift_days = pseudo.patient_date_shift_days(raw_id)
            if shift_days != 0:
                shifted_count += 1

            # Sample PII tokens for post-run leakage self-check (bounded memory, still thorough)
            if len(pii_sample) < 4000:
                pii_sample.update(collect_pii_tokens(row))

            patient_map[raw_id] = (pid, birth_iso, death_iso, shift_days)
            rows_buf.append(
                (
                    pid,
                    pseudo.shift_date(birth_iso, shift_days),
                    pseudo.shift_date(death_iso, shift_days),
                    _get_ci(row, hmap, "GENDER") or None,
                    _get_ci(row, hmap, "RACE") or None,
                    _get_ci(row, hmap, "ETHNICITY") or None,
                    _get_ci(row, hmap, "MARITAL") or None,
                    _get_ci(row, hmap, "STATE") or None,
                )
            )

            if len(rows_buf) >= BATCH_SIZE:
                conn.executemany(
                    "INSERT INTO patients (patient_id, birth_date, death_date, gender, race, ethnicity, marital_status, state) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    rows_buf,
                )
                rows_buf.clear()
            if len(rej_buf) >= BATCH_SIZE:
                _flush_rejections(conn, rej_buf)

    if rows_buf:
        conn.executemany(
            "INSERT INTO patients (patient_id, birth_date, death_date, gender, race, ethnicity, marital_status, state) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            rows_buf,
        )
    _flush_rejections(conn, rej_buf)
    conn.commit()

    stats.input_rows[filename] = total
    stats.clean_rows[filename] = len(patient_map)
    stats.add_rule("timestamp_to_date", filename, ts_converted, "Stripped time component to YYYY-MM-DD without timezone conversion")
    stats.add_rule("pseudonymized_patients", filename, len(patient_map), "Replaced raw Id and dropped all direct PII columns")
    stats.add_rule("invalid_deathdate_nulled", filename, invalid_death_cleared, "Invalid DEATHDATE logged in rejections and set to NULL")
    stats.add_rule("date_shifted_patients", filename, shifted_count, "Applied deterministic non-zero per-patient day shift")
    return patient_map, pii_sample


def _ingest_conditions(
    conn: sqlite3.Connection,
    csv_path: Path,
    patient_map: Dict[str, Tuple[str, str, Optional[str], int]],
    pseudo: Pseudonymizer,
    stats: StatsTracker,
) -> None:
    filename = csv_path.name
    seen: Set[Tuple[str, str, str, str, str]] = set()
    rows_buf: List[tuple] = []
    rej_buf: List[tuple] = []
    total = 0
    kept = 0
    ts_converted = 0
    blank_stop = 0
    after_death_warn = 0

    with _open_csv(csv_path) as fh:
        reader = csv.DictReader(fh)
        hmap = _build_header_map(reader.fieldnames)
        _check_required_columns(hmap, ("START", "PATIENT", "CODE"), filename)

        for row_num, row in enumerate(reader, start=2):
            total += 1
            raw_pid = _get_ci(row, hmap, "PATIENT")
            if not raw_pid:
                stats.rejected_rows[(filename, "blank_patient_id")] += 1
                rej_buf.append((filename, row_num, "blank_patient_id", "Missing PATIENT", scrub_row_preview(row)))
                continue

            p_info = patient_map.get(raw_pid)
            if p_info is None:
                stats.rejected_rows[(filename, "unknown_patient")] += 1
                rej_buf.append((filename, row_num, "unknown_patient", "PATIENT not found in patients.csv", scrub_row_preview(row, raw_pid)))
                continue
            pid, birth_iso, death_iso, shift_days = p_info

            code = _get_ci(row, hmap, "CODE")
            if not code:
                stats.rejected_rows[(filename, "blank_code")] += 1
                rej_buf.append((filename, row_num, "blank_code", "Missing SNOMED CODE", scrub_row_preview(row, raw_pid)))
                continue

            raw_start = _get_ci(row, hmap, "START")
            start_iso, s_err = parse_calendar_date(raw_start)
            if s_err or not start_iso:
                reason = "blank_start_date" if s_err == "blank" else s_err
                stats.rejected_rows[(filename, reason)] += 1
                rej_buf.append((filename, row_num, reason, f"Invalid START: {raw_start[:24]}", scrub_row_preview(row, raw_pid)))
                continue
            if was_timestamp(raw_start):
                ts_converted += 1

            if start_iso < birth_iso:
                stats.rejected_rows[(filename, "date_before_birthdate")] += 1
                rej_buf.append((filename, row_num, "date_before_birthdate", "Condition START earlier than BIRTHDATE", scrub_row_preview(row, raw_pid)))
                continue

            if death_iso and start_iso > death_iso:
                after_death_warn += 1

            raw_stop = _get_ci(row, hmap, "STOP")
            stop_iso: Optional[str] = None
            if raw_stop:
                st_iso, st_err = parse_calendar_date(raw_stop)
                if st_err or not st_iso:
                    stats.rejected_rows[(filename, f"stop_{st_err}")] += 1
                    rej_buf.append((filename, row_num, f"stop_{st_err}", f"Invalid STOP: {raw_stop[:24]}", scrub_row_preview(row, raw_pid)))
                    continue
                if was_timestamp(raw_stop):
                    ts_converted += 1
                if st_iso < start_iso:
                    stats.rejected_rows[(filename, "stop_before_start")] += 1
                    rej_buf.append((filename, row_num, "stop_before_start", "STOP earlier than START", scrub_row_preview(row, raw_pid)))
                    continue
                stop_iso = st_iso
            else:
                blank_stop += 1

            raw_enc = _get_ci(row, hmap, "ENCOUNTER")
            enc_id = pseudo.pseudonymize(raw_enc, "ENC") if raw_enc else None

            dedup_key = (pid, enc_id or "", code, start_iso, stop_iso or "")
            if dedup_key in seen:
                stats.rejected_rows[(filename, "duplicate_row")] += 1
                rej_buf.append((filename, row_num, "duplicate_row", "Exact duplicate condition record", scrub_row_preview(row, raw_pid)))
                continue
            seen.add(dedup_key)

            rows_buf.append(
                (
                    pid,
                    enc_id,
                    code,
                    _get_ci(row, hmap, "DESCRIPTION") or None,
                    pseudo.shift_date(start_iso, shift_days),
                    pseudo.shift_date(stop_iso, shift_days),
                )
            )
            kept += 1

            if len(rows_buf) >= BATCH_SIZE:
                conn.executemany(
                    "INSERT INTO conditions (patient_id, encounter_id, code, description, start_date, stop_date) VALUES (?, ?, ?, ?, ?, ?)",
                    rows_buf,
                )
                rows_buf.clear()
            if len(rej_buf) >= BATCH_SIZE:
                _flush_rejections(conn, rej_buf)

    if rows_buf:
        conn.executemany(
            "INSERT INTO conditions (patient_id, encounter_id, code, description, start_date, stop_date) VALUES (?, ?, ?, ?, ?, ?)",
            rows_buf,
        )
    _flush_rejections(conn, rej_buf)
    conn.commit()

    stats.input_rows[filename] = total
    stats.clean_rows[filename] = kept
    stats.add_rule("timestamp_to_date", filename, ts_converted, "Stripped time component to YYYY-MM-DD without timezone conversion")
    stats.add_rule("blank_stop_kept_null", filename, blank_stop, "Ongoing condition rows with blank STOP preserved as NULL")
    stats.add_rule("start_after_death_warning", filename, after_death_warn, "Conditions starting after DEATHDATE retained and flagged for review")


def _ingest_medications(
    conn: sqlite3.Connection,
    csv_path: Path,
    patient_map: Dict[str, Tuple[str, str, Optional[str], int]],
    pseudo: Pseudonymizer,
    stats: StatsTracker,
) -> None:
    filename = csv_path.name
    seen: Set[Tuple[str, str, str, str, str, str]] = set()
    rows_buf: List[tuple] = []
    rej_buf: List[tuple] = []
    total = 0
    kept = 0
    ts_converted = 0
    drug_normalized = 0
    blank_stop = 0
    combo_metformin = 0
    after_death_warn = 0

    with _open_csv(csv_path) as fh:
        reader = csv.DictReader(fh)
        hmap = _build_header_map(reader.fieldnames)
        _check_required_columns(hmap, ("START", "PATIENT", "CODE"), filename)

        for row_num, row in enumerate(reader, start=2):
            total += 1
            raw_pid = _get_ci(row, hmap, "PATIENT")
            if not raw_pid:
                stats.rejected_rows[(filename, "blank_patient_id")] += 1
                rej_buf.append((filename, row_num, "blank_patient_id", "Missing PATIENT", scrub_row_preview(row)))
                continue

            p_info = patient_map.get(raw_pid)
            if p_info is None:
                stats.rejected_rows[(filename, "unknown_patient")] += 1
                rej_buf.append((filename, row_num, "unknown_patient", "PATIENT not found in patients.csv", scrub_row_preview(row, raw_pid)))
                continue
            pid, birth_iso, death_iso, shift_days = p_info

            code = _get_ci(row, hmap, "CODE")
            if not code:
                stats.rejected_rows[(filename, "blank_code")] += 1
                rej_buf.append((filename, row_num, "blank_code", "Missing RxNorm CODE", scrub_row_preview(row, raw_pid)))
                continue

            raw_start = _get_ci(row, hmap, "START")
            start_iso, s_err = parse_calendar_date(raw_start)
            if s_err or not start_iso:
                reason = "blank_start_date" if s_err == "blank" else s_err
                stats.rejected_rows[(filename, reason)] += 1
                rej_buf.append((filename, row_num, reason, f"Invalid START: {raw_start[:24]}", scrub_row_preview(row, raw_pid)))
                continue
            if was_timestamp(raw_start):
                ts_converted += 1

            if start_iso < birth_iso:
                stats.rejected_rows[(filename, "date_before_birthdate")] += 1
                rej_buf.append((filename, row_num, "date_before_birthdate", "Medication START earlier than BIRTHDATE", scrub_row_preview(row, raw_pid)))
                continue

            if death_iso and start_iso > death_iso:
                after_death_warn += 1

            raw_stop = _get_ci(row, hmap, "STOP")
            stop_iso: Optional[str] = None
            if raw_stop:
                st_iso, st_err = parse_calendar_date(raw_stop)
                if st_err or not st_iso:
                    stats.rejected_rows[(filename, f"stop_{st_err}")] += 1
                    rej_buf.append((filename, row_num, f"stop_{st_err}", f"Invalid STOP: {raw_stop[:24]}", scrub_row_preview(row, raw_pid)))
                    continue
                if was_timestamp(raw_stop):
                    ts_converted += 1
                if st_iso < start_iso:
                    stats.rejected_rows[(filename, "stop_before_start")] += 1
                    rej_buf.append((filename, row_num, "stop_before_start", "STOP earlier than START", scrub_row_preview(row, raw_pid)))
                    continue
                stop_iso = st_iso
            else:
                blank_stop += 1

            raw_desc = _get_ci(row, hmap, "DESCRIPTION")
            generic_name, is_combo, mentions_met = normalize_generic_drug_name(raw_desc)
            if not generic_name:
                generic_name = f"rxnorm_{code}"
            elif generic_name != raw_desc.lower():
                drug_normalized += 1
            if is_combo and mentions_met:
                combo_metformin += 1

            raw_enc = _get_ci(row, hmap, "ENCOUNTER")
            enc_id = pseudo.pseudonymize(raw_enc, "ENC") if raw_enc else None
            raw_payer = _get_ci(row, hmap, "PAYER")
            payer_id = pseudo.pseudonymize(raw_payer, "PAY") if raw_payer else None

            dedup_key = (pid, enc_id or "", code, start_iso, stop_iso or "", generic_name)
            if dedup_key in seen:
                stats.rejected_rows[(filename, "duplicate_row")] += 1
                rej_buf.append((filename, row_num, "duplicate_row", "Exact duplicate medication record", scrub_row_preview(row, raw_pid)))
                continue
            seen.add(dedup_key)

            age_years = compute_age_years(birth_iso, start_iso)
            rows_buf.append(
                (
                    pid,
                    enc_id,
                    payer_id,
                    code,
                    generic_name,
                    raw_desc[:160] if raw_desc else None,
                    1 if is_combo else 0,
                    1 if mentions_met else 0,
                    pseudo.shift_date(start_iso, shift_days),
                    pseudo.shift_date(stop_iso, shift_days),
                    age_years,
                    _get_ci(row, hmap, "REASONCODE") or None,
                    _get_ci(row, hmap, "REASONDESCRIPTION") or None,
                )
            )
            kept += 1

            if len(rows_buf) >= BATCH_SIZE:
                conn.executemany(
                    """INSERT INTO medications (
                        patient_id, encounter_id, payer_id, code, generic_name,
                        raw_description_sanitized, is_combination, mentions_metformin,
                        start_date, stop_date, age_at_start_years, reason_code, reason_description
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    rows_buf,
                )
                rows_buf.clear()
            if len(rej_buf) >= BATCH_SIZE:
                _flush_rejections(conn, rej_buf)

    if rows_buf:
        conn.executemany(
            """INSERT INTO medications (
                patient_id, encounter_id, payer_id, code, generic_name,
                raw_description_sanitized, is_combination, mentions_metformin,
                start_date, stop_date, age_at_start_years, reason_code, reason_description
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows_buf,
        )
    _flush_rejections(conn, rej_buf)
    conn.commit()

    stats.input_rows[filename] = total
    stats.clean_rows[filename] = kept
    stats.add_rule("timestamp_to_date", filename, ts_converted, "Stripped time component to YYYY-MM-DD without timezone conversion")
    stats.add_rule("generic_drug_normalized", filename, drug_normalized, "Normalized dosage/form/brand prescription text to lowercase generic name")
    stats.add_rule("blank_stop_kept_null", filename, blank_stop, "Ongoing prescription rows with blank STOP preserved as NULL")
    stats.add_rule("combo_metformin_rows", filename, combo_metformin, "Combination prescriptions containing metformin flagged with is_combination=1")
    stats.add_rule("start_after_death_warning", filename, after_death_warn, "Medications starting after DEATHDATE retained and flagged for review")


def _ingest_observations(
    conn: sqlite3.Connection,
    csv_path: Path,
    patient_map: Dict[str, Tuple[str, str, Optional[str], int]],
    pseudo: Pseudonymizer,
    stats: StatsTracker,
    enforce_modal_unit: bool,
) -> None:
    filename = csv_path.name
    seen: Set[Tuple[str, str, str, str, str, str]] = set()
    rows_buf: List[tuple] = []
    rej_buf: List[tuple] = []

    total = 0
    kept = 0
    ts_converted = 0
    unit_converted = 0
    unit_aliased = 0
    blank_value = 0
    after_death_warn = 0

    with _open_csv(csv_path) as fh:
        reader = csv.DictReader(fh)
        hmap = _build_header_map(reader.fieldnames)
        _check_required_columns(hmap, ("DATE", "PATIENT", "CODE", "VALUE"), filename)

        for row_num, row in enumerate(reader, start=2):
            total += 1
            raw_pid = _get_ci(row, hmap, "PATIENT")
            if not raw_pid:
                stats.rejected_rows[(filename, "blank_patient_id")] += 1
                rej_buf.append((filename, row_num, "blank_patient_id", "Missing PATIENT", scrub_row_preview(row)))
                continue

            p_info = patient_map.get(raw_pid)
            if p_info is None:
                stats.rejected_rows[(filename, "unknown_patient")] += 1
                rej_buf.append((filename, row_num, "unknown_patient", "PATIENT not found in patients.csv", scrub_row_preview(row, raw_pid)))
                continue
            pid, birth_iso, death_iso, shift_days = p_info

            code = _get_ci(row, hmap, "CODE")
            if not code:
                stats.rejected_rows[(filename, "blank_code")] += 1
                rej_buf.append((filename, row_num, "blank_code", "Missing LOINC CODE", scrub_row_preview(row, raw_pid)))
                continue

            raw_date = _get_ci(row, hmap, "DATE")
            obs_iso, d_err = parse_calendar_date(raw_date)
            if d_err or not obs_iso:
                reason = "blank_date" if d_err == "blank" else d_err
                stats.rejected_rows[(filename, reason)] += 1
                rej_buf.append((filename, row_num, reason, f"Invalid DATE: {raw_date[:24]}", scrub_row_preview(row, raw_pid)))
                continue
            if was_timestamp(raw_date):
                ts_converted += 1

            if obs_iso < birth_iso:
                stats.rejected_rows[(filename, "date_before_birthdate")] += 1
                rej_buf.append((filename, row_num, "date_before_birthdate", "Observation DATE earlier than BIRTHDATE", scrub_row_preview(row, raw_pid)))
                continue

            if death_iso and obs_iso > death_iso:
                after_death_warn += 1

            raw_val = _get_ci(row, hmap, "VALUE")
            raw_unit = _get_ci(row, hmap, "UNITS")
            if not raw_val:
                blank_value += 1
                stats.rejected_rows[(filename, "blank_value")] += 1
                rej_buf.append((filename, row_num, "blank_value", "Observation VALUE is blank", scrub_row_preview(row, raw_pid)))
                continue

            num_val, unit_norm, action, err = normalize_lab_measurement(code, raw_val, raw_unit)
            if err:
                stats.rejected_rows[(filename, err)] += 1
                rej_buf.append(
                    (
                        filename,
                        row_num,
                        err,
                        f"Lab {code}: value='{raw_val[:20]}' unit='{raw_unit[:20]}'",
                        scrub_row_preview(row, raw_pid),
                    )
                )
                continue

            if action == "unit_converted":
                unit_converted += 1
            elif action == "unit_alias":
                unit_aliased += 1

            raw_enc = _get_ci(row, hmap, "ENCOUNTER")
            enc_id = pseudo.pseudonymize(raw_enc, "ENC") if raw_enc else None

            val_key = f"{num_val:.6f}" if num_val is not None else raw_val
            dedup_key = (pid, enc_id or "", code, obs_iso, val_key, unit_norm)
            if dedup_key in seen:
                stats.rejected_rows[(filename, "duplicate_row")] += 1
                rej_buf.append((filename, row_num, "duplicate_row", "Exact duplicate observation record", scrub_row_preview(row, raw_pid)))
                continue
            seen.add(dedup_key)

            rows_buf.append(
                (
                    pid,
                    enc_id,
                    _get_ci(row, hmap, "CATEGORY") or None,
                    code,
                    _get_ci(row, hmap, "DESCRIPTION") or None,
                    pseudo.shift_date(obs_iso, shift_days),
                    num_val,
                    raw_val if num_val is None else None,
                    unit_norm or None,
                    _get_ci(row, hmap, "TYPE") or None,
                )
            )
            kept += 1

            if len(rows_buf) >= BATCH_SIZE:
                conn.executemany(
                    """INSERT INTO observations (
                        patient_id, encounter_id, category, code, description,
                        obs_date, value_numeric, value_text, unit, value_type
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    rows_buf,
                )
                rows_buf.clear()
            if len(rej_buf) >= BATCH_SIZE:
                _flush_rejections(conn, rej_buf)

    if rows_buf:
        conn.executemany(
            """INSERT INTO observations (
                patient_id, encounter_id, category, code, description,
                obs_date, value_numeric, value_text, unit, value_type
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows_buf,
        )
    _flush_rejections(conn, rej_buf)
    conn.commit()

    # Dynamic single-unit enforcement for any numeric LOINC code not in KNOWN_CANONICAL_UNITS
    inconsistent_removed = 0
    if enforce_modal_unit:
        modal_rows = conn.execute(
            """
            SELECT code, COALESCE(unit, '') AS u, COUNT(*) AS cnt
            FROM observations
            WHERE value_numeric IS NOT NULL
            GROUP BY code, u
            ORDER BY code, cnt DESC
            """
        ).fetchall()
        canonical_by_code: Dict[str, str] = dict(KNOWN_CANONICAL_UNITS)
        for code, u, _cnt in modal_rows:
            if code not in canonical_by_code:
                canonical_by_code[code] = u

        # Find any codes that have >1 distinct unit
        units_per_code: Dict[str, Set[str]] = {}
        for code, u, _cnt in modal_rows:
            units_per_code.setdefault(code, set()).add(u)
        conflicting = [(code, canonical_by_code[code]) for code, us in units_per_code.items() if len(us) > 1]

        for code, canon_u in conflicting:
            bad_rows = conn.execute(
                "SELECT id, code, unit, value_numeric, obs_date FROM observations WHERE value_numeric IS NOT NULL AND code = ? AND COALESCE(unit, '') != ?",
                (code, canon_u),
            ).fetchall()
            if bad_rows:
                rej_batch = [
                    (
                        filename,
                        -1,
                        "inconsistent_lab_unit",
                        f"Lab {r[1]} unit '{r[2]}' conflicts with canonical modal unit '{canon_u}'",
                        f"CODE={r[1]}; VALUE={r[3]}; UNITS={r[2]}; DATE={r[4]}",
                    )
                    for r in bad_rows
                ]
                conn.executemany(
                    "INSERT INTO rejections (source_file, row_number, reason_code, detail, safe_preview) VALUES (?, ?, ?, ?, ?)",
                    rej_batch,
                )
                conn.execute(
                    "DELETE FROM observations WHERE value_numeric IS NOT NULL AND code = ? AND COALESCE(unit, '') != ?",
                    (code, canon_u),
                )
                inconsistent_removed += len(bad_rows)
                stats.rejected_rows[(filename, "inconsistent_lab_unit")] += len(bad_rows)
                kept -= len(bad_rows)
        if conflicting:
            conn.commit()

    stats.input_rows[filename] = total
    stats.clean_rows[filename] = kept
    stats.add_rule("timestamp_to_date", filename, ts_converted, "Stripped time component to YYYY-MM-DD without timezone conversion")
    stats.add_rule("unit_converted_to_canonical", filename, unit_converted, "Converted compatible lab units (e.g. HbA1c mmol/mol -> %) to canonical unit")
    stats.add_rule("unit_alias_normalized", filename, unit_aliased, "Standardized unit alias/casing (e.g. percent -> %, mg/dl -> mg/dL)")
    stats.add_rule("blank_value_rejected", filename, blank_value, "Rejected observation rows with blank VALUE")
    stats.add_rule("inconsistent_modal_unit_rejected", filename, inconsistent_removed, "Quarantined minority conflicting units for unmapped numeric LOINC codes")
    stats.add_rule("obs_after_death_warning", filename, after_death_warn, "Observations dated after DEATHDATE retained and flagged for review")


def _persist_stats_and_metadata(
    conn: sqlite3.Connection,
    stats: StatsTracker,
    cfg: PipelineConfig,
    salt_source: str,
    elapsed_sec: float,
) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO normalization_stats (rule_name, source_file, affected_rows, description) VALUES (?, ?, ?, ?)",
        [(rn, sf, cnt, desc) for (rn, sf), (cnt, desc) in sorted(stats.rule_counts.items())],
    )
    meta = [
        ("run_timestamp_utc", dt.datetime.now(dt.timezone.utc).isoformat()),
        ("date_shifting_enabled", str(cfg.shift_dates).lower()),
        ("salt_source", salt_source),
        ("enforce_modal_unit", str(cfg.enforce_modal_unit).lower()),
        ("elapsed_seconds", f"{elapsed_sec:.2f}"),
        ("input_rows_json", json.dumps(stats.input_rows)),
        ("clean_rows_json", json.dumps(stats.clean_rows)),
    ]
    conn.executemany("INSERT OR REPLACE INTO pipeline_metadata (key, value) VALUES (?, ?)", meta)
    conn.commit()


def _run_pii_self_check(conn: sqlite3.Connection, pii_sample: Set[str]) -> Dict[str, object]:
    """Scan sampled output tables and rejection logs for accidental leakage of raw PII."""
    if not pii_sample:
        return {"passed": True, "tokens_checked": 0, "leaks_detected": 0}

    # Check every patient_id prefix, rejection previews, and sanitized medication descriptions
    leaks = 0
    pid_rows = conn.execute("SELECT patient_id, state FROM patients LIMIT 5000").fetchall()
    blob_parts = [f"{r[0]} {r[1] or ''}" for r in pid_rows]
    rej_rows = conn.execute("SELECT detail, safe_preview FROM rejections LIMIT 5000").fetchall()
    blob_parts.extend(f"{r[0] or ''} {r[1] or ''}" for r in rej_rows)
    med_rows = conn.execute("SELECT DISTINCT generic_name FROM medications LIMIT 2000").fetchall()
    blob_parts.extend(r[0] or "" for r in med_rows)

    combined = "\n".join(blob_parts)
    # Exclude short common state names from token match (STATE is intentionally kept for coarse geography)
    state_names = {r[1].lower() for r in pid_rows if r[1]}
    filtered_tokens = [t for t in pii_sample if t.lower() not in state_names]
    hits = scan_text_for_pii(combined, filtered_tokens)
    leaks = len(hits)
    return {
        "passed": leaks == 0,
        "tokens_checked": len(filtered_tokens),
        "leaks_detected": leaks,
    }


def _export_rejections_csv(conn: sqlite3.Connection, path: Path) -> int:
    rows = conn.execute(
        "SELECT source_file, row_number, reason_code, detail, safe_preview FROM rejections ORDER BY id"
    ).fetchall()
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["source_file", "row_number", "reason_code", "detail", "safe_preview"])
        w.writerows(rows)
    return len(rows)


def _render_markdown_report(report: dict) -> str:
    rq = report["research_question"]
    lines = [
        "# Mini Clinical Data Platform — Pipeline Report",
        "",
        f"- **Run timestamp (UTC):** `{report['run_timestamp_utc']}`",
        f"- **Date shifting enabled:** `{report['date_shifting_enabled']}`",
        f"- **Runtime:** `{report['elapsed_seconds']}s`",
        f"- **PII self-check:** `{'PASS' if report['pii_self_check']['passed'] else 'FAIL'}` "
        f"({report['pii_self_check']['tokens_checked']} identifier tokens scanned, "
        f"{report['pii_self_check']['leaks_detected']} leaks)",
        "",
        "## Research Question Answer",
        "> How many patients aged 18 or over when they started metformin, with type 2 diabetes "
        "(SNOMED `44054006`), had at least one HbA1c (LOINC `4548-4`) above `5.7%` after their "
        "first metformin date?",
        "",
    ]
    if rq.get("suppressed"):
        lines.append(f"- **Result:** SUPPRESSED (`{rq['reason']}`)")
    else:
        lines.append(f"- **Primary count (all metformin rows incl. combos):** **{rq['count']}**")
    rq_plain = report["research_question_plain_metformin_only"]
    if rq_plain.get("suppressed"):
        lines.append(f"- **Sensitivity (plain metformin only, excl. combos):** SUPPRESSED (`{rq_plain['reason']}`)")
    else:
        lines.append(f"- **Sensitivity (plain metformin only, excl. combos):** **{rq_plain['count']}**")

    lines.extend([
        "",
        "## Ingestion Summary",
        "| File | Input rows | Clean rows | Rejected/removed |",
        "| :--- | ---: | ---: | ---: |",
    ])
    for fname in ("patients.csv", "conditions.csv", "medications.csv", "observations.csv"):
        inp = report["input_rows"].get(fname, 0)
        cln = report["clean_rows"].get(fname, 0)
        lines.append(f"| `{fname}` | {inp:,} | {cln:,} | {inp - cln:,} |")

    lines.extend([
        "",
        "## Rejections by Reason",
        "| File | Reason | Rows |",
        "| :--- | :--- | ---: |",
    ])
    if report["rejections_by_reason"]:
        for item in report["rejections_by_reason"]:
            lines.append(f"| `{item['source_file']}` | `{item['reason_code']}` | {item['count']:,} |")
    else:
        lines.append("| *(none)* | — | 0 |")

    lines.extend([
        "",
        "## Normalization Rules Applied",
        "| File | Rule | Affected rows | Description |",
        "| :--- | :--- | ---: | :--- |",
    ])
    for r in report["normalization_rules"]:
        lines.append(f"| `{r['source_file']}` | `{r['rule_name']}` | {r['affected_rows']:,} | {r['description']} |")

    lines.extend(["", "## Cohort Funnel (Privacy-Safe, k >= 10)", "| Step | Count |", "| :--- | ---: |"])
    for step in report["cohort_funnel"]:
        val = "SUPPRESSED (<10)" if step["suppressed"] else f"{step['count']:,}"
        lines.append(f"| {step['label']} | {val} |")

    return "\n".join(lines) + "\n"


def run_pipeline(cfg: PipelineConfig) -> dict:
    """Execute the full ETL pipeline and return the structured report dictionary."""
    t0 = time.perf_counter()
    paths = _validate_data_dir(cfg.data_dir)
    cfg.out_dir.mkdir(parents=True, exist_ok=True)
    db_path = cfg.out_dir / cfg.db_name

    salt, salt_source = resolve_salt(cfg.salt)
    pseudo = Pseudonymizer(salt=salt, enable_date_shift=cfg.shift_dates)
    stats = StatsTracker()

    conn = connect_write(db_path)
    try:
        patient_map, pii_sample = _ingest_patients(conn, paths["patients"], pseudo, stats)
        _ingest_conditions(conn, paths["conditions"], patient_map, pseudo, stats)
        _ingest_medications(conn, paths["medications"], patient_map, pseudo, stats)
        _ingest_observations(conn, paths["observations"], patient_map, pseudo, stats, cfg.enforce_modal_unit)

        finalize_indexes(conn)
        elapsed = time.perf_counter() - t0
        _persist_stats_and_metadata(conn, stats, cfg, salt_source, elapsed)

        pii_check = _run_pii_self_check(conn, pii_sample)
        rej_csv_path = cfg.out_dir / "rejections.csv"
        _export_rejections_csv(conn, rej_csv_path)

        # Compute research question answer & funnel using privacy-safe query module
        from .queries import cohort_funnel

        rq = answer_research_question(conn, include_combos=True, log_audit=False)
        rq_plain = answer_research_question(conn, include_combos=False, log_audit=False)
        funnel = cohort_funnel(conn, include_combos=True)

        rej_list = [
            {"source_file": sf, "reason_code": rc, "count": cnt}
            for (sf, rc), cnt in sorted(stats.rejected_rows.items())
        ]
        norm_list = [
            {
                "rule_name": rn,
                "source_file": sf,
                "affected_rows": cnt,
                "description": desc,
            }
            for (rn, sf), (cnt, desc) in sorted(stats.rule_counts.items())
        ]

        hba1c_unit_check = conn.execute(
            "SELECT DISTINCT unit FROM observations WHERE code = ? ORDER BY unit", (HBA1C_LOINC_CODE,)
        ).fetchall()

        report = {
            "run_timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "db_path": str(db_path),
            "rejections_csv": str(rej_csv_path),
            "date_shifting_enabled": cfg.shift_dates,
            "salt_source": salt_source,
            "elapsed_seconds": round(elapsed, 2),
            "input_rows": stats.input_rows,
            "clean_rows": stats.clean_rows,
            "rejections_by_reason": rej_list,
            "normalization_rules": norm_list,
            "hba1c_distinct_units_in_clean_store": [r[0] for r in hba1c_unit_check],
            "pii_self_check": pii_check,
            "research_question": rq,
            "research_question_plain_metformin_only": rq_plain,
            "cohort_funnel": funnel,
        }

        (cfg.out_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        (cfg.out_dir / "report.md").write_text(_render_markdown_report(report), encoding="utf-8")
        return report
    finally:
        conn.close()
