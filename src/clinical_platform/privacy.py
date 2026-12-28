"""Privacy utilities: salted HMAC pseudonymization, deterministic date shifting,
and automated PII leakage scanning.

Rules:
- Never embed secrets/salts in source code. Read from env var CLINICAL_PLATFORM_SALT
  or generate an ephemeral CSPRNG salt per pipeline run.
- Same patient ID + same salt => identical pseudonym AND identical day shift across
  all four CSV files.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import os
import secrets
from typing import Iterable, List, Optional, Set, Tuple

from .config import DATE_SHIFT_MAX_DAYS, PATIENT_PII_COLUMNS


def resolve_salt(explicit_salt: Optional[str] = None) -> Tuple[str, str]:
    """Return (salt_value, source_label). Never logs or persists the salt."""
    if explicit_salt:
        return explicit_salt, "cli_arg"
    env_salt = os.environ.get("CLINICAL_PLATFORM_SALT")
    if env_salt:
        return env_salt, "env"
    return secrets.token_hex(32), "ephemeral_csprng"


class Pseudonymizer:
    """Stable salted HMAC-SHA256 pseudonymizer with optional per-patient date shifting."""

    def __init__(self, salt: str, enable_date_shift: bool = False, max_shift_days: int = DATE_SHIFT_MAX_DAYS):
        self._key = salt.encode("utf-8")
        self.enable_date_shift = enable_date_shift
        self.max_shift_days = max_shift_days

    def _digest(self, namespace: str, raw_id: str) -> bytes:
        msg = f"{namespace}:{raw_id.strip()}".encode("utf-8")
        return hmac.new(self._key, msg, hashlib.sha256).digest()

    def pseudonymize(self, raw_id: str, prefix: str = "PAT") -> str:
        """Return a stable, non-reversible token such as 'PAT_9f2a1c04b8e1'."""
        return f"{prefix}_{self._digest(prefix, raw_id).hex()[:12]}"

    def patient_date_shift_days(self, raw_patient_id: str) -> int:
        """Return a deterministic non-zero integer shift in [-max_shift_days, +max_shift_days]."""
        if not self.enable_date_shift:
            return 0
        digest = self._digest("DATE_SHIFT", raw_patient_id)
        span = 2 * self.max_shift_days
        # Map into [0, span-1], then exclude 0 so every patient's dates genuinely shift
        idx = int.from_bytes(digest[:8], "big") % span
        offset = idx - self.max_shift_days
        return offset if offset < 0 else offset + 1

    def shift_date(self, iso_date: Optional[str], shift_days: int) -> Optional[str]:
        """Shift an ISO YYYY-MM-DD calendar date by shift_days."""
        if not iso_date or shift_days == 0:
            return iso_date
        return (dt.date.fromisoformat(iso_date) + dt.timedelta(days=shift_days)).isoformat()


def collect_pii_tokens(raw_patient_row: dict) -> Set[str]:
    """Collect non-trivial identifying strings from a raw patient row for leakage scanning."""
    tokens: Set[str] = set()
    # Skip LAT/LON/numeric short tokens to avoid false positives on unrelated lab numbers
    skip_short = {"LAT", "LON", "FIPS"}
    for col in PATIENT_PII_COLUMNS:
        if col in skip_short:
            continue
        val = (raw_patient_row.get(col) or "").strip()
        if not val:
            continue
        # Only scan tokens long enough to avoid matching e.g. 'M', 'Jr.', or 'MA'
        min_len = 4 if col in {"FIRST", "LAST", "MAIDEN", "CITY"} else 3
        if len(val) >= min_len:
            tokens.add(val)
    return tokens


def scan_text_for_pii(text: str, pii_tokens: Iterable[str], limit: int = 10) -> List[str]:
    """Scan an output string for accidental leakage of raw identifiers (boundary-aware)."""
    import re

    hits: List[str] = []
    for token in pii_tokens:
        if not token:
            continue
        pattern = r"(?<![A-Za-z0-9])" + re.escape(token) + r"(?![A-Za-z0-9])"
        if re.search(pattern, text, flags=re.IGNORECASE):
            hits.append("<REDACTED_MATCH>")
            if len(hits) >= limit:
                break
    return hits


def scrub_row_preview(row: dict, raw_patient_id: Optional[str] = None) -> str:
    """Create a PII-free compact summary of a rejected row for the audit table.

    Intentionally excludes names, addresses, SSN, drivers license, passport, raw IDs.
    """
    safe_keys = ("CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE", "START", "STOP", "DATE", "BIRTHDATE", "GENDER")
    parts = []
    for k in safe_keys:
        if k in row and row[k] not in (None, ""):
            val = str(row[k]).strip()
            if raw_patient_id and raw_patient_id in val:
                val = val.replace(raw_patient_id, "[PATIENT_ID]")
            parts.append(f"{k}={val[:48]}")
    return "; ".join(parts) if parts else "empty_safe_fields"
