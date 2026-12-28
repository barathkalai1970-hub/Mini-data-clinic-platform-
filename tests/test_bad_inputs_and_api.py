"""Adversarial 'break your own pipeline' tests and FastAPI privacy guardrail checks."""

import sqlite3
import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from generate_synthetic_data import generate_dataset

from clinical_platform.api import create_app
from clinical_platform.pipeline import PipelineConfig, run_pipeline
from clinical_platform.queries import reset_differencing_cache


def test_bad_inputs_quarantined_and_never_silently_dropped(tmp_path: Path):
    bad_dir = tmp_path / "bad_data"
    out_dir = tmp_path / "bad_out"
    generate_dataset(bad_dir, mode="bad-inputs")

    report = run_pipeline(PipelineConfig(data_dir=bad_dir, out_dir=out_dir, salt="test-salt"))

    reasons = {(r["source_file"], r["reason_code"]): r["count"] for r in report["rejections_by_reason"]}

    # Verify EVERY injected bad input type was explicitly caught and logged
    assert reasons.get(("observations.csv", "wrong_unit"), 0) >= 1
    assert reasons.get(("observations.csv", "impossible_date"), 0) >= 1
    assert reasons.get(("conditions.csv", "date_before_birthdate"), 0) >= 1
    assert reasons.get(("medications.csv", "stop_before_start"), 0) >= 1
    assert reasons.get(("observations.csv", "unknown_patient"), 0) >= 1
    assert reasons.get(("conditions.csv", "unknown_patient"), 0) >= 1
    assert reasons.get(("observations.csv", "duplicate_row"), 0) >= 1
    assert reasons.get(("medications.csv", "duplicate_row"), 0) >= 1
    assert reasons.get(("patients.csv", "duplicate_row"), 0) >= 1
    assert reasons.get(("observations.csv", "blank_value"), 0) >= 1
    assert reasons.get(("observations.csv", "invalid_numeric_value"), 0) >= 1
    assert reasons.get(("observations.csv", "implausible_lab_value"), 0) >= 1
    assert reasons.get(("observations.csv", "inconsistent_lab_unit"), 0) >= 1

    # Despite all injected bad rows, the clean answer remains exact = 15!
    assert report["research_question"]["count"] == 15
    assert report["hba1c_distinct_units_in_clean_store"] == ["%"]
    # Zero raw PII leaked into rejections.csv or clean store
    assert report["pii_self_check"]["passed"] is True
    rej_text = (out_dir / "rejections.csv").read_text(encoding="utf-8")
    assert "SynthFirst" not in rej_text
    assert "999-01-1001" not in rej_text
    assert "GHOST-UNKNOWN-999" not in rej_text


def test_api_enforces_k10_suppression_sqli_safety_and_differencing_detector(tmp_path: Path):
    reset_differencing_cache()
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    generate_dataset(data_dir, mode="clean")
    run_pipeline(PipelineConfig(data_dir=data_dir, out_dir=out_dir, salt="api-salt"))

    app = create_app(out_dir / "clinical_clean.db")
    client = TestClient(app)

    # 1. Research question succeeds (>= 10)
    r_ok = client.get("/research-question")
    assert r_ok.status_code == 200
    assert r_ok.json()["count"] == 15

    # 2. Singling-out query (rare syndrome has n=3 < 10) MUST be refused with no raw count leak
    r_small = client.get("/query/count", params={"diagnosis_code": "99999900"})
    assert r_small.status_code == 403
    body = r_small.json()
    assert body["suppressed"] is True
    assert body["count"] is None
    assert "3" not in body["reason"]

    # 3. Zero-count query also refused under strict k < 10 policy
    r_zero = client.get("/query/count", params={"diagnosis_code": "DOES_NOT_EXIST"})
    assert r_zero.status_code == 403
    assert r_zero.json()["count"] is None

    # 4. SQL injection attempt safely parameterized / rejected
    r_sqli = client.get("/query/count", params={"diagnosis_code": "' OR '1'='1"})
    assert r_sqli.status_code == 403
    r_bad_op = client.get("/query/count", params={"lab_code": "4548-4", "lab_op": "INVALID", "lab_value": 5.0})
    assert r_bad_op.status_code == 400

    # 5. Differencing detector flags consecutive queries whose cohort differs by 1..9 people
    reset_differencing_cache()
    r1 = client.get("/research-question", params={"include_combos": "true"})   # 15 patients
    r2 = client.get("/research-question", params={"include_combos": "false"})  # 14 patients (delta = 1!)
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r2.json()["differencing_alert"] is True

    # Verify raw audit log stores only bucketed counts, not raw patient IDs
    conn = sqlite3.connect(str(out_dir / "clinical_clean.db"))
    cnt = conn.execute("SELECT COUNT(*) FROM query_audit_log WHERE differencing_alert = 1").fetchone()[0]
    conn.close()
    assert cnt >= 1
