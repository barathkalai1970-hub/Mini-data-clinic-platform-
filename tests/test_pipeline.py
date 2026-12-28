"""End-to-end ETL tests including research question accuracy and folder reusability."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from generate_synthetic_data import generate_dataset

from clinical_platform.pipeline import PipelineConfig, run_pipeline


def test_clean_pipeline_answers_exact_research_question(tmp_path: Path):
    data_dir = tmp_path / "clean_data"
    out_dir = tmp_path / "out"
    generate_dataset(data_dir, mode="clean")

    report = run_pipeline(PipelineConfig(data_dir=data_dir, out_dir=out_dir, salt="fixed-test-salt"))

    assert report["research_question"]["suppressed"] is False
    assert report["research_question"]["count"] == 15
    assert report["research_question_plain_metformin_only"]["count"] == 14
    assert report["hba1c_distinct_units_in_clean_store"] == ["%"]
    assert report["pii_self_check"]["passed"] is True
    assert (out_dir / "clinical_clean.db").exists()
    assert (out_dir / "rejections.csv").exists()
    assert (out_dir / "report.md").exists()
    loaded = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert loaded["research_question"]["count"] == 15


def test_pipeline_reusable_on_alternate_folder(tmp_path: Path):
    alt_dir = tmp_path / "alternate_data"
    out_dir = tmp_path / "alt_out"
    info = generate_dataset(alt_dir, mode="alternate")

    report = run_pipeline(PipelineConfig(data_dir=alt_dir, out_dir=out_dir, salt="other-salt"))

    assert report["research_question"]["count"] == info["expected_research_answer_incl_combos"] == 12
    assert report["pii_self_check"]["passed"] is True
