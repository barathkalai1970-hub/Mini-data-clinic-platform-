"""Tests for pseudonymization stability, PII removal, and date-shifting invariance."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from generate_synthetic_data import generate_dataset

from clinical_platform.pipeline import PipelineConfig, run_pipeline
from clinical_platform.privacy import Pseudonymizer


def test_pseudonymizer_stability_and_shift_determinism():
    p1 = Pseudonymizer(salt="test-salt-A", enable_date_shift=True)
    p2 = Pseudonymizer(salt="test-salt-A", enable_date_shift=True)
    p3 = Pseudonymizer(salt="test-salt-B", enable_date_shift=True)

    assert p1.pseudonymize("RAW-123") == p2.pseudonymize("RAW-123")
    assert p1.pseudonymize("RAW-123") != p3.pseudonymize("RAW-123")
    assert p1.patient_date_shift_days("RAW-123") == p2.patient_date_shift_days("RAW-123")
    assert p1.patient_date_shift_days("RAW-123") != 0


def test_date_shifting_preserves_research_question_answer(tmp_path: Path):
    data_dir = tmp_path / "data"
    generate_dataset(data_dir, mode="clean")

    rep_unshifted = run_pipeline(
        PipelineConfig(data_dir=data_dir, out_dir=tmp_path / "out_plain", shift_dates=False, salt="salt-1")
    )
    rep_shifted = run_pipeline(
        PipelineConfig(data_dir=data_dir, out_dir=tmp_path / "out_shifted", shift_dates=True, salt="salt-1")
    )

    assert rep_unshifted["pii_self_check"]["passed"] is True
    assert rep_shifted["pii_self_check"]["passed"] is True
    assert rep_shifted["date_shifting_enabled"] is True
    assert rep_shifted["research_question"]["count"] == rep_unshifted["research_question"]["count"] == 15
    assert (
        rep_shifted["research_question_plain_metformin_only"]["count"]
        == rep_unshifted["research_question_plain_metformin_only"]["count"]
        == 14
    )
