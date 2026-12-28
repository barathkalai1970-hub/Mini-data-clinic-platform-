"""Generate synthetic Coherent-layout CSV datasets for testing and demos.

Modes:
- clean:      Realistic synthetic cohort (20 qualifying adults + edge cases)
- alternate:  Completely different synthetic patients to prove pipeline reusability
- bad-inputs: Injects wrong units, impossible dates, orphan patient IDs, duplicates,
              blank values, non-numeric labs, and a small singling-out cohort (n < 10)
"""

from __future__ import annotations

import argparse
import csv
import random
from pathlib import Path

PATIENT_HEADERS = [
    "Id", "BIRTHDATE", "DEATHDATE", "SSN", "DRIVERS", "PASSPORT", "PREFIX", "FIRST", "LAST",
    "SUFFIX", "MAIDEN", "MARITAL", "RACE", "ETHNICITY", "GENDER", "BIRTHPLACE", "ADDRESS",
    "CITY", "STATE", "COUNTY", "ZIP", "LAT", "LON", "HEALTHCARE_EXPENSES", "HEALTHCARE_COVERAGE",
]
CONDITION_HEADERS = ["START", "STOP", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION"]
MEDICATION_HEADERS = [
    "START", "STOP", "PATIENT", "PAYER", "ENCOUNTER", "CODE", "DESCRIPTION",
    "BASE_COST", "PAYER_COVERAGE", "DISPENSES", "TOTALCOST", "REASONCODE", "REASONDESCRIPTION",
]
OBSERVATION_HEADERS = ["DATE", "PATIENT", "ENCOUNTER", "CATEGORY", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"]


def _write_csv(path: Path, headers: list[str], rows: list[list[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        w.writerows(rows)


def _make_patient(pid: str, birth: str, gender: str, idx: int, state: str = "MA", death: str = "") -> list[object]:
    return [
        pid, birth, death, f"999-{idx:02d}-{1000 + idx:04d}", f"S{idx:08d}", f"P{idx:07d}",
        "Mr." if gender == "M" else "Ms.", f"SynthFirst{idx}", f"SynthLast{idx}", "", "", "M",
        "white", "nonhispanic", gender, "Boston MA US", f"{100 + idx} Example Street",
        "Cambridge", state, "Middlesex County", f"021{idx % 99:02d}", "42.37", "-71.11",
        "1234.50", "567.80",
    ]


def generate_dataset(out_dir: Path, mode: str = "clean", seed: int = 42) -> dict:
    rng = random.Random(seed)
    patients: list[list[object]] = []
    conditions: list[list[object]] = []
    medications: list[list[object]] = []
    observations: list[list[object]] = []

    if mode == "alternate":
        # Completely different patient IDs and expected answer = 12
        for i in range(1, 13):
            pid = f"ALT-PAT-{i:04d}"
            patients.append(_make_patient(pid, "1975-03-10", "F" if i % 2 == 0 else "M", 500 + i, state="CA"))
            conditions.append(["2021-01-15", "", pid, f"ALT-ENC-{i}", "44054006", "Diabetes"])
            medications.append([
                "2021-02-01T23:55:00Z", "", pid, "PAY-1", f"ALT-ENC-{i}", "860975",
                "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet",
                "10.0", "5.0", "1", "10.0", "44054006", "Diabetes",
            ])
            observations.append([
                "2021-02-02T00:05:00Z", pid, f"ALT-ENC-{i}", "laboratory", "4548-4",
                "Hemoglobin A1c/Hemoglobin.total in Blood", "6.4", "%", "numeric",
            ])
        # Add 3 non-qualifying (HbA1c <= 5.7)
        for i in range(13, 16):
            pid = f"ALT-PAT-{i:04d}"
            patients.append(_make_patient(pid, "1980-06-01", "M", 500 + i, state="CA"))
            conditions.append(["2021-01-15", "", pid, f"ALT-ENC-{i}", "44054006", "Diabetes"])
            medications.append(["2021-02-01", "", pid, "PAY-1", f"ALT-ENC-{i}", "860975", "Glucophage 500 MG", "10.0", "5.0", "1", "10.0", "", ""])
            observations.append(["2021-05-01", pid, f"ALT-ENC-{i}", "laboratory", "4548-4", "HbA1c", "5.7", "%", "numeric"])
        expected_answer = 12

    else:
        # Primary synthetic clean cohort: exact known ground truth = 15 (14 plain + 1 combo metformin)
        # 1..14: qualify via plain metformin (includes timestamp/date mix, IFCC mmol/mol conversion, alias unit)
        for i in range(1, 15):
            pid = f"SYN-PAT-{i:04d}"
            gender = "F" if i % 2 == 0 else "M"
            birth = "1982-05-20" if i != 1 else "2002-05-20"  # Patient 1 turns 18 EXACTLY on metformin start
            patients.append(_make_patient(pid, birth, gender, i))
            conditions.append(["2019-06-15", "", pid, f"ENC-{i}-1", "44054006", "Diabetes"])
            met_start = "2020-05-20T23:30:00Z" if i == 1 else f"2020-03-{(i % 20) + 1:02d}T19:45:00Z"
            medications.append([
                met_start, "", pid, "PAY-A", f"ENC-{i}-2", "860975",
                "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet" if i % 2 == 1 else "Glucophage 850 MG Oral Tablet",
                "12.0", "8.0", "1", "12.0", "44054006", "Diabetes",
            ])
            # Later calendar day HbA1c > 5.7%
            if i == 1:
                # Next calendar day (00:10Z on 2020-05-21 > 2020-05-20)
                observations.append(["2020-05-21T00:10:00Z", pid, f"ENC-{i}-3", "laboratory", "4548-4", "HbA1c", "6.1", "%", "numeric"])
            elif i == 2:
                # IFCC mmol/mol: 48 mmol/mol => 0.09148*48+2.152 = 6.543% > 5.7%
                observations.append(["2020-06-10", pid, f"ENC-{i}-3", "laboratory", "4548-4", "HbA1c", "48", "mmol/mol", "numeric"])
            elif i == 3:
                # Unit alias 'percent'
                observations.append(["2020-07-10", pid, f"ENC-{i}-3", "laboratory", "4548-4", "HbA1c", "6.8", "percent", "numeric"])
            else:
                observations.append(["2020-08-01", pid, f"ENC-{i}-3", "laboratory", "4548-4", "HbA1c", f"{rng.uniform(5.9, 8.5):.1f}", "%", "numeric"])

        # 15: qualifies ONLY via combo metformin (sitagliptin / metformin [Janumet])
        pid15 = "SYN-PAT-0015"
        patients.append(_make_patient(pid15, "1970-01-10", "M", 15))
        conditions.append(["2022-01-01", "", pid15, "ENC-15-1", "44054006", "Diabetes"])  # diagnosis AFTER met still counts!
        medications.append([
            "2020-04-01", "", pid15, "PAY-A", "ENC-15-2", "744845",
            "sitagliptin 50 MG / metformin hydrochloride 500 MG Oral Tablet [Janumet]",
            "40.0", "20.0", "1", "40.0", "44054006", "Diabetes",
        ])
        observations.append(["2020-04-15", pid15, "ENC-15-3", "laboratory", "4548-4", "HbA1c", "7.2", "%", "numeric"])

        # Edge-case NON-qualifying patients (should NOT be counted):
        # 16: Under 18 by ONE day at first metformin start
        pid16 = "SYN-PAT-0016"
        patients.append(_make_patient(pid16, "2002-05-21", "F", 16))
        conditions.append(["2019-01-01", "", pid16, "ENC-16-1", "44054006", "Diabetes"])
        medications.append(["2020-05-20", "", pid16, "PAY-A", "ENC-16-2", "860975", "metformin 500 MG", "10", "5", "1", "10", "", ""])
        observations.append(["2020-09-01", pid16, "ENC-16-3", "laboratory", "4548-4", "HbA1c", "7.9", "%", "numeric"])

        # 17: HbA1c on SAME calendar day as first metformin (not strictly later day!)
        pid17 = "SYN-PAT-0017"
        patients.append(_make_patient(pid17, "1975-01-01", "M", 17))
        conditions.append(["2019-01-01", "", pid17, "ENC-17-1", "44054006", "Diabetes"])
        medications.append(["2020-05-20T08:00:00Z", "", pid17, "PAY-A", "ENC-17-2", "860975", "metformin 500 MG", "10", "5", "1", "10", "", ""])
        observations.append(["2020-05-20T22:00:00Z", pid17, "ENC-17-3", "laboratory", "4548-4", "HbA1c", "8.2", "%", "numeric"])

        # 18: HbA1c exactly 5.7% (NOT strictly above 5.7%)
        pid18 = "SYN-PAT-0018"
        patients.append(_make_patient(pid18, "1975-01-01", "F", 18))
        conditions.append(["2019-01-01", "", pid18, "ENC-18-1", "44054006", "Diabetes"])
        medications.append(["2020-05-20", "", pid18, "PAY-A", "ENC-18-2", "860975", "metformin 500 MG", "10", "5", "1", "10", "", ""])
        observations.append(["2020-06-20", pid18, "ENC-18-3", "laboratory", "4548-4", "HbA1c", "5.7", "%", "numeric"])

        # 19: NO type 2 diabetes diagnosis (different SNOMED code)
        pid19 = "SYN-PAT-0019"
        patients.append(_make_patient(pid19, "1975-01-01", "M", 19))
        conditions.append(["2019-01-01", "", pid19, "ENC-19-1", "38341003", "Hypertension"])
        medications.append(["2020-05-20", "", pid19, "PAY-A", "ENC-19-2", "860975", "metformin 500 MG", "10", "5", "1", "10", "", ""])
        observations.append(["2020-06-20", pid19, "ENC-19-3", "laboratory", "4548-4", "HbA1c", "6.9", "%", "numeric"])

        # 20: Rare diagnosis cohort (n = 3) for k < 10 singling-out test
        for j in range(20, 23):
            pid = f"SYN-PAT-{j:04d}"
            patients.append(_make_patient(pid, "1968-02-14", "F", j, state="VT"))
            conditions.append(["2021-01-01", "", pid, f"ENC-{j}-1", "99999900", "Rare Synthetic Syndrome"])
            observations.append(["2021-02-01", pid, f"ENC-{j}-2", "laboratory", "2339-0", "Glucose", "110", "mg/dL", "numeric"])
            observations.append(["2021-02-02", pid, f"ENC-{j}-2", "laboratory", "2339-0", "Glucose", "6.0", "mmol/L", "numeric"])

        # Add a generic unmapped lab (consistent unit) to test modal-unit checker
        for j in range(1, 6):
            observations.append([f"2021-03-0{j}", f"SYN-PAT-{j:04d}", f"ENC-{j}-9", "laboratory", "7777-7", "Custom Marker", "12.5", "units/L", "numeric"])

        expected_answer = 15

        if mode == "bad-inputs":
            # 1. Wrong unit on HbA1c (mg/dL is incompatible with %)
            observations.append(["2021-08-01", "SYN-PAT-0001", "ENC-BAD-1", "laboratory", "4548-4", "HbA1c", "150", "mg/dL", "numeric"])
            # 2. Impossible calendar date (Feb 30)
            observations.append(["2021-02-30", "SYN-PAT-0001", "ENC-BAD-2", "laboratory", "4548-4", "HbA1c", "8.0", "%", "numeric"])
            # 3. Date before patient birthdate
            conditions.append(["1950-01-01", "", "SYN-PAT-0001", "ENC-BAD-3", "44054006", "Diabetes"])
            # 4. STOP before START
            medications.append(["2021-05-10", "2021-05-01", "SYN-PAT-0002", "PAY-A", "ENC-BAD-4", "860975", "metformin 500 MG", "10", "5", "1", "10", "", ""])
            # 5. Orphan records (unknown PATIENT ID)
            observations.append(["2021-08-01", "GHOST-UNKNOWN-999", "ENC-BAD-5", "laboratory", "4548-4", "HbA1c", "9.1", "%", "numeric"])
            conditions.append(["2021-08-01", "", "GHOST-UNKNOWN-999", "ENC-BAD-5", "44054006", "Diabetes"])
            # 6. Duplicate exact rows
            observations.append(list(observations[0]))
            medications.append(list(medications[0]))
            # 7. Blank and non-numeric HbA1c values
            observations.append(["2021-09-01", "SYN-PAT-0003", "ENC-BAD-7", "laboratory", "4548-4", "HbA1c", "", "%", "numeric"])
            observations.append(["2021-09-02", "SYN-PAT-0003", "ENC-BAD-8", "laboratory", "4548-4", "HbA1c", "N/A", "%", "numeric"])
            # 8. Implausible HbA1c value (99%)
            observations.append(["2021-09-03", "SYN-PAT-0003", "ENC-BAD-9", "laboratory", "4548-4", "HbA1c", "99.0", "%", "numeric"])
            # 9. Minority conflicting unit on unmapped lab 7777-7
            observations.append(["2021-03-09", "SYN-PAT-0001", "ENC-BAD-10", "laboratory", "7777-7", "Custom Marker", "1.2", "wrong_unit", "numeric"])
            # 10. Duplicate patient Id row
            patients.append(list(patients[0]))

    _write_csv(out_dir / "patients.csv", PATIENT_HEADERS, patients)
    _write_csv(out_dir / "conditions.csv", CONDITION_HEADERS, conditions)
    _write_csv(out_dir / "medications.csv", MEDICATION_HEADERS, medications)
    _write_csv(out_dir / "observations.csv", OBSERVATION_HEADERS, observations)

    return {
        "out_dir": str(out_dir),
        "mode": mode,
        "expected_research_answer_incl_combos": expected_answer,
        "rows": {
            "patients.csv": len(patients),
            "conditions.csv": len(conditions),
            "medications.csv": len(medications),
            "observations.csv": len(observations),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate synthetic clinical CSV folders.")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--mode", choices=("clean", "bad-inputs", "alternate"), default="clean")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    info = generate_dataset(Path(args.out_dir), mode=args.mode, seed=args.seed)
    print(info)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
