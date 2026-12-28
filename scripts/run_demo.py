"""Interactive CLI demo runner for judges (uses synthetic fixtures, never real patient data)."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from fastapi.testclient import TestClient

from clinical_platform.api import create_app
from clinical_platform.pipeline import PipelineConfig, run_pipeline
from clinical_platform.queries import reset_differencing_cache
from generate_synthetic_data import generate_dataset


def _banner(title: str) -> None:
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="clinical_demo_") as tmp:
        base = Path(tmp)

        _banner("1) Clean Synthetic Cohort -> Research Question + Privacy Self-Check")
        clean_dir = base / "clean"
        generate_dataset(clean_dir, mode="clean")
        rep = run_pipeline(PipelineConfig(data_dir=clean_dir, out_dir=base / "out_clean", salt="demo-salt"))
        print(f"Primary answer (incl. metformin combos): {rep['research_question']['count']}")
        print(f"Sensitivity (plain metformin only):      {rep['research_question_plain_metformin_only']['count']}")
        print(f"HbA1c units in clean store:              {rep['hba1c_distinct_units_in_clean_store']}")
        print(f"PII self-check:                          {rep['pii_self_check']}")
        print("Cohort funnel:")
        for step in rep["cohort_funnel"]:
            val = "SUPPRESSED (<10)" if step["suppressed"] else str(step["count"])
            print(f"  - {step['label']}: {val}")

        _banner("2) Bonus 1: Deterministic Date Shifting Invariance")
        rep_shift = run_pipeline(
            PipelineConfig(data_dir=clean_dir, out_dir=base / "out_shifted", shift_dates=True, salt="demo-salt")
        )
        print(f"Unshifted answer: {rep['research_question']['count']}")
        print(f"Shifted answer:   {rep_shift['research_question']['count']} (shift_dates=True)")
        print(f"Match exact:      {rep['research_question']['count'] == rep_shift['research_question']['count']}")

        _banner("3) Break Your Own Pipeline: Adversarial Bad-Input Quarantine")
        bad_dir = base / "bad"
        generate_dataset(bad_dir, mode="bad-inputs")
        rep_bad = run_pipeline(PipelineConfig(data_dir=bad_dir, out_dir=base / "out_bad", salt="demo-salt"))
        print(f"Research answer after bad-input quarantine: {rep_bad['research_question']['count']} (expected 15)")
        print("Rejected rows logged (never silently dropped):")
        for item in rep_bad["rejections_by_reason"]:
            print(f"  - {item['source_file']} | {item['reason_code']}: {item['count']}")
        print(f"PII self-check on bad-input output & rejections: {rep_bad['pii_self_check']}")

        _banner("4) Reusability Check: Alternate Folder with Different Patients")
        alt_dir = base / "alternate"
        info = generate_dataset(alt_dir, mode="alternate")
        rep_alt = run_pipeline(PipelineConfig(data_dir=alt_dir, out_dir=base / "out_alt", salt="other-salt"))
        print(f"Alternate folder answer: {rep_alt['research_question']['count']} (expected {info['expected_research_answer_incl_combos']})")

        _banner("5) Aggregate-Only Query API: k >= 10 Block + Bonus 2 Differencing Detector")
        reset_differencing_cache()
        client = TestClient(create_app(base / "out_clean" / "clinical_clean.db"))

        r_ok = client.get("/research-question")
        print(f"GET /research-question -> HTTP {r_ok.status_code}: {json.dumps(r_ok.json())}")

        r_diff = client.get("/research-question", params={"include_combos": "false"})
        print(f"GET /research-question?include_combos=false (delta=1) -> HTTP {r_diff.status_code}:")
        print(f"  count={r_diff.json()['count']} | differencing_alert={r_diff.json()['differencing_alert']} | warning={r_diff.json()['differencing_warning']}")

        r_rare = client.get("/query/count", params={"diagnosis_code": "99999900"})
        print(f"GET /query/count?diagnosis_code=99999900 (n=3) -> HTTP {r_rare.status_code}: {json.dumps(r_rare.json())}")

    print("\nDemo completed cleanly!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
