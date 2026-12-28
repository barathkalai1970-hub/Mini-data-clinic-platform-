"""Pure normalization helpers for dates, generic drug names, lab units, and numbers.

Design rule:
- Preserve calendar dates *as written in the source CSV* (no timezone conversion).
- Never crash on malformed rows; return explicit (value, reason_code) tuples so
  every rejected or transformed value is accounted for.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Optional, Tuple

from .config import HBA1C_CANONICAL_UNIT, HBA1C_LOINC_CODE, MAX_VALID_YEAR, MIN_VALID_YEAR

# Matches ISO date or ISO timestamp prefix: YYYY-MM-DD (optionally followed by T/space + time)
_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T\s].*)?$")
# Matches common US slash format MM/DD/YYYY as a fallback normalization rule
_US_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:\s.*)?$")

# Drug normalization regexes: strip dosage, release form, salt, route, and packaging noise
_DOSE_UNIT_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|mcl|unit|units|unt|hr|hrs|hour|hours|meq|mmol|%)(?:/[a-z0-9]+)?\b",
    re.IGNORECASE,
)
_NUMERIC_TOKEN_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_SALT_AND_FORM_RE = re.compile(
    r"\b("
    r"hydrochloride|hcl|sodium|potassium|calcium|maleate|tartrate|succinate|fumarate|"
    r"sulfate|sulphate|acetate|nitrate|chloride|phosphate|citrate|mesylate|besylate|"
    r"bitartrate|monohydrate|dihydrate|trihydrate|anhydrous|calcium|"
    r"extended[\s-]*release|sustained[\s-]*release|delayed[\s-]*release|"
    r"controlled[\s-]*release|modified[\s-]*release|er|xr|xl|sr|cr|dr|"
    r"oral|tablet|tablets|capsule|capsules|solution|suspension|syrup|elixir|"
    r"injection|injectable|prefilled|syringe|auto-injector|cartridge|pen|"
    r"topical|cream|ointment|lotion|gel|patch|transdermal|inhalation|inhaler|"
    r"nasal|spray|ophthalmic|otic|rectal|vaginal|sublingual|chewable|"
    r"disintegrating|film|coated|powder|granules|pack|kit|vial|box|actuat"
    r")\b",
    re.IGNORECASE,
)
_BRACKET_RE = re.compile(r"\[([^\]]+)\]")
_MULTISPACE_RE = re.compile(r"\s+")

# Common brand-to-generic mappings (lowercased)
BRAND_TO_GENERIC = {
    "glucophage": "metformin",
    "glucophage xr": "metformin",
    "fortamet": "metformin",
    "glumetza": "metformin",
    "riomet": "metformin",
    "janumet": "sitagliptin / metformin",
    "janumet xr": "sitagliptin / metformin",
    "kombiglyze": "saxagliptin / metformin",
    "invokamet": "canagliflozin / metformin",
    "synjardy": "empagliflozin / metformin",
    "xigduo": "dapagliflozin / metformin",
    "glucovance": "glyburide / metformin",
    "metaglip": "glipizide / metformin",
    "actoplus met": "pioglitazone / metformin",
    "lipitor": "atorvastatin",
    "crestor": "rosuvastatin",
    "zocor": "simvastatin",
    "norvasc": "amlodipine",
    "prinivil": "lisinopril",
    "zestril": "lisinopril",
    "tylenol": "acetaminophen",
    "advil": "ibuprofen",
    "motrin": "ibuprofen",
    "lasix": "furosemide",
    "lantus": "insulin glargine",
    "humalog": "insulin lispro",
    "novolog": "insulin aspart",
    "ozempic": "semaglutide",
    "jardiance": "empagliflozin",
    "januvia": "sitagliptin",
    "farxiga": "dapagliflozin",
}

# Explicit unit aliases -> canonical unit string
UNIT_ALIASES = {
    "%": "%",
    "percent": "%",
    "pct": "%",
    "mmol/mol": "mmol/mol",
    "mmol/mol hb": "mmol/mol",
    "mg/dl": "mg/dL",
    "mg/dL": "mg/dL",
    "mmol/l": "mmol/L",
    "mmol/L": "mmol/L",
    "g/dl": "g/dL",
    "g/l": "g/L",
    "kg": "kg",
    "g": "g",
    "lb": "[lb_av]",
    "lbs": "[lb_av]",
    "[lb_av]": "[lb_av]",
    "cm": "cm",
    "m": "m",
    "in": "[in_i]",
    "[in_i]": "[in_i]",
    "mm[hg]": "mm[Hg]",
    "mmhg": "mm[Hg]",
    "mm hg": "mm[Hg]",
    "kg/m2": "kg/m2",
    "kg/m^2": "kg/m2",
    "/min": "/min",
    "beats/min": "/min",
    "bpm": "/min",
    "breaths/min": "/min",
    "cel": "Cel",
    "c": "Cel",
    "°c": "Cel",
    "degc": "Cel",
    "[degf]": "[degF]",
    "f": "[degF]",
    "°f": "[degF]",
    "degf": "[degF]",
    "u/l": "U/L",
    "iu/l": "U/L",
    "[iu]/l": "U/L",
    "ng/ml": "ng/mL",
    "pg/ml": "pg/mL",
    "ug/dl": "ug/dL",
    "ug/l": "ug/L",
    "meq/l": "mEq/L",
    "10*3/ul": "10*3/uL",
    "10*6/ul": "10*6/uL",
    "fl": "fL",
    "pg": "pg",
    "s": "s",
    "sec": "s",
    "ml/min": "mL/min",
    "ml/min/1.73m2": "mL/min/{1.73_m2}",
    "ml/min/{1.73_m2}": "mL/min/{1.73_m2}",
    "{score}": "{score}",
}

# Known linear unit conversions: (loinc_code, source_unit) -> (target_unit, callable)
# Using IFCC -> NGSP master equation for HbA1c: NGSP(%) = 0.09148 * IFCC(mmol/mol) + 2.152
_LAB_CONVERSIONS = {
    (HBA1C_LOINC_CODE, "mmol/mol"): (HBA1C_CANONICAL_UNIT, lambda v: round(0.09148 * v + 2.152, 4)),
    ("2339-0", "mmol/L"): ("mg/dL", lambda v: round(v * 18.0182, 2)),  # Glucose
    ("2345-7", "mmol/L"): ("mg/dL", lambda v: round(v * 18.0182, 2)),  # Serum glucose
    ("29463-7", "[lb_av]"): ("kg", lambda v: round(v * 0.45359237, 2)),  # Body weight
    ("8302-2", "[in_i]"): ("cm", lambda v: round(v * 2.54, 2)),  # Body height
    ("8302-2", "m"): ("cm", lambda v: round(v * 100.0, 2)),
    ("8310-5", "[degF]"): ("Cel", lambda v: round((v - 32.0) * 5.0 / 9.0, 2)),  # Body temp
}

# Explicit required canonical unit for key clinical labs
KNOWN_CANONICAL_UNITS = {
    HBA1C_LOINC_CODE: HBA1C_CANONICAL_UNIT,
    "2339-0": "mg/dL",
    "2345-7": "mg/dL",
    "29463-7": "kg",
    "8302-2": "cm",
    "8310-5": "Cel",
}


def parse_calendar_date(raw: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """Parse a date or timestamp string into ISO calendar date YYYY-MM-DD.

    Never converts timezones — uses the calendar date exactly as written.
    Returns (iso_date, error_code). For blank input returns (None, "blank").
    """
    if raw is None:
        return None, "blank"
    text = raw.strip()
    if not text:
        return None, "blank"

    m = _ISO_DATE_PREFIX_RE.match(text)
    if m:
        year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m_us = _US_DATE_RE.match(text)
        if m_us:
            month, day, year = int(m_us.group(1)), int(m_us.group(2)), int(m_us.group(3))
        else:
            return None, "invalid_date_format"

    try:
        parsed = dt.date(year, month, day)
    except ValueError:
        return None, "impossible_date"

    if parsed.year < MIN_VALID_YEAR or parsed.year > MAX_VALID_YEAR:
        return None, "out_of_range_date"

    return parsed.isoformat(), None


def was_timestamp(raw: Optional[str]) -> bool:
    """Return True if raw value contained a time component (e.g. 'T' or space+time)."""
    if not raw:
        return False
    s = raw.strip()
    return ("T" in s) or (bool(re.search(r"\d:\d", s)))


def compute_age_years(birth_iso: str, event_iso: str) -> int:
    """Exact calendar-date age in completed years (never approximates with / 365.25)."""
    b = dt.date.fromisoformat(birth_iso)
    e = dt.date.fromisoformat(event_iso)
    return (e.year - b.year) - ((e.month, e.day) < (b.month, b.day))


def normalize_generic_drug_name(raw_description: Optional[str]) -> Tuple[str, bool, bool]:
    """Normalize a prescription DESCRIPTION into a canonical lowercase generic drug name.

    Returns: (generic_name, is_combination, mentions_metformin)
    Examples:
        "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet"
            -> ("metformin", False, True)
        "sitagliptin 50 MG / metformin hydrochloride 500 MG Oral Tablet [Janumet]"
            -> ("sitagliptin / metformin", True, True)
    """
    if not raw_description or not raw_description.strip():
        return "", False, False

    text = raw_description.strip().lower()

    # Check if bracketed brand name maps to a known generic
    for brand_match in _BRACKET_RE.findall(text):
        bm = brand_match.strip().lower()
        if bm in BRAND_TO_GENERIC:
            mapped = BRAND_TO_GENERIC[bm]
            return mapped, ("/" in mapped), ("metformin" in mapped)

    # Remove bracketed brand annotations before stripping formulation noise
    text = _BRACKET_RE.sub(" ", text)

    # Direct brand name match
    cleaned_brand = _MULTISPACE_RE.sub(" ", text).strip()
    if cleaned_brand in BRAND_TO_GENERIC:
        mapped = BRAND_TO_GENERIC[cleaned_brand]
        return mapped, ("/" in mapped), ("metformin" in mapped)

    # Handle multi-ingredient combinations split by '/'
    raw_parts = [p.strip() for p in text.split("/") if p.strip()]
    normalized_parts = []
    for part in raw_parts:
        p = _DOSE_UNIT_RE.sub(" ", part)
        p = _SALT_AND_FORM_RE.sub(" ", p)
        p = _NUMERIC_TOKEN_RE.sub(" ", p)
        p = re.sub(r"[^a-z\s-]", " ", p)
        p = _MULTISPACE_RE.sub(" ", p).strip(" -")
        if p:
            p = BRAND_TO_GENERIC.get(p, p)
            if p not in normalized_parts:
                normalized_parts.append(p)

    if not normalized_parts:
        fallback = _MULTISPACE_RE.sub(" ", re.sub(r"[^a-z\s-]", " ", text)).strip()
        return fallback, False, ("metformin" in fallback)

    generic = " / ".join(normalized_parts)
    is_combo = len(normalized_parts) > 1
    mentions_metformin = any(
        "metformin" in part for part in normalized_parts
    ) or ("metformin" in raw_description.lower())
    return generic, is_combo, mentions_metformin


def normalize_unit_alias(raw_unit: Optional[str]) -> str:
    """Normalize unit capitalization/whitespace/alias without changing physical dimension."""
    if raw_unit is None:
        return ""
    u = raw_unit.strip()
    if not u:
        return ""
    return UNIT_ALIASES.get(u.lower(), UNIT_ALIASES.get(u, u))


def parse_numeric_value(raw_value: Optional[str]) -> Optional[float]:
    """Parse numeric lab value; return None if blank, non-finite, or non-numeric."""
    if raw_value is None:
        return None
    s = raw_value.strip()
    if not s:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    if v != v or v in (float("inf"), float("-inf")):
        return None
    return v


def normalize_lab_measurement(
    loinc_code: str,
    raw_value: Optional[str],
    raw_unit: Optional[str],
    expected_unit: Optional[str] = None,
) -> Tuple[Optional[float], str, str, Optional[str]]:
    """Normalize a lab observation value & unit to a canonical unit.

    Returns:
        (numeric_value, canonical_unit, action, error_code)
        action is one of: "ok", "unit_alias", "unit_converted", "non_numeric", "rejected"
    """
    unit_norm = normalize_unit_alias(raw_unit)
    aliased = (raw_unit or "").strip() != unit_norm and bool(unit_norm)
    target = expected_unit or KNOWN_CANONICAL_UNITS.get(loinc_code)

    num_val = parse_numeric_value(raw_value)

    # Known numeric-required lab (like HbA1c 4548-4)
    if loinc_code in KNOWN_CANONICAL_UNITS:
        if num_val is None:
            return None, unit_norm, "rejected", "invalid_numeric_value"
        if not unit_norm:
            return None, "", "rejected", "blank_unit"

        if unit_norm == target:
            # Physiologic sanity check for HbA1c (%)
            if loinc_code == HBA1C_LOINC_CODE and not (1.0 <= num_val <= 25.0):
                return None, unit_norm, "rejected", "implausible_lab_value"
            return num_val, target, ("unit_alias" if aliased else "ok"), None

        conv = _LAB_CONVERSIONS.get((loinc_code, unit_norm))
        if conv is not None and conv[0] == target:
            converted = conv[1](num_val)
            if loinc_code == HBA1C_LOINC_CODE and not (1.0 <= converted <= 25.0):
                return None, target, "rejected", "implausible_lab_value"
            return converted, target, "unit_converted", None

        return None, unit_norm, "rejected", "wrong_unit"

    # Generic lab observations: preserve non-numeric categorical values cleanly
    if num_val is None:
        return None, unit_norm, "non_numeric", None

    # Check if a known conversion exists to target unit
    if target and unit_norm != target:
        conv = _LAB_CONVERSIONS.get((loinc_code, unit_norm))
        if conv is not None and conv[0] == target:
            return conv[1](num_val), target, "unit_converted", None
        return None, unit_norm, "rejected", "wrong_unit"

    return num_val, unit_norm, ("unit_alias" if aliased else "ok"), None
