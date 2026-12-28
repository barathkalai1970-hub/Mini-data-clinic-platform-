"""Unit tests for date, age, generic drug name, and lab unit normalization."""

from clinical_platform.normalize import (
    compute_age_years,
    normalize_generic_drug_name,
    normalize_lab_measurement,
    parse_calendar_date,
)


def test_calendar_date_preserves_written_date_without_tz_shift():
    assert parse_calendar_date("2020-05-20T23:55:00Z") == ("2020-05-20", None)
    assert parse_calendar_date("2020-05-21T00:05:00+05:30") == ("2020-05-21", None)
    assert parse_calendar_date("2020-05-20") == ("2020-05-20", None)
    assert parse_calendar_date("05/20/2020") == ("2020-05-20", None)


def test_invalid_and_impossible_dates_rejected():
    assert parse_calendar_date("") == (None, "blank")
    assert parse_calendar_date("2021-02-30") == (None, "impossible_date")
    assert parse_calendar_date("2021-13-01") == (None, "impossible_date")
    assert parse_calendar_date("not-a-date") == (None, "invalid_date_format")
    assert parse_calendar_date("1700-01-01") == (None, "out_of_range_date")


def test_exact_calendar_age_calculation():
    assert compute_age_years("2002-05-20", "2020-05-20") == 18
    assert compute_age_years("2002-05-21", "2020-05-20") == 17
    assert compute_age_years("1980-12-31", "2020-01-01") == 39


def test_generic_drug_normalization():
    g1, c1, m1 = normalize_generic_drug_name("24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet")
    assert (g1, c1, m1) == ("metformin", False, True)

    g2, c2, m2 = normalize_generic_drug_name("Glucophage XR 750 MG Oral Tablet")
    assert (g2, c2, m2) == ("metformin", False, True)

    g3, c3, m3 = normalize_generic_drug_name("sitagliptin 50 MG / metformin hydrochloride 500 MG Oral Tablet [Janumet]")
    assert c3 is True
    assert m3 is True
    assert "metformin" in g3

    g4, c4, m4 = normalize_generic_drug_name("lisinopril 10 MG Oral Tablet")
    assert (g4, c4, m4) == ("lisinopril", False, False)


def test_lab_unit_normalization_and_conversion():
    # Standard %
    assert normalize_lab_measurement("4548-4", "6.4", "%") == (6.4, "%", "ok", None)
    # Alias
    assert normalize_lab_measurement("4548-4", "6.4", "percent") == (6.4, "%", "unit_alias", None)
    # IFCC mmol/mol -> NGSP %
    val, unit, action, err = normalize_lab_measurement("4548-4", "48", "mmol/mol")
    assert err is None
    assert action == "unit_converted"
    assert unit == "%"
    assert round(val, 2) == 6.54
    # Incompatible unit rejected
    assert normalize_lab_measurement("4548-4", "140", "mg/dL")[3] == "wrong_unit"
    # Non-numeric rejected for HbA1c
    assert normalize_lab_measurement("4548-4", "N/A", "%")[3] == "invalid_numeric_value"
    # Implausible HbA1c rejected
    assert normalize_lab_measurement("4548-4", "99.0", "%")[3] == "implausible_lab_value"
