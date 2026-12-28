"""FastAPI aggregate-only Query API.
Safety design:
- NO endpoint returns individual patient records, identifiers, or pseudonyms.
- Every count strictly < 10 returns HTTP 403 with `count: null` (never leaks raw count).
- SQL queries are 100% parameterized with allowlisted operators.
"""
from __future__ import annotations
import os
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse
from .config import HBA1C_THRESHOLD, MIN_ADULT_AGE, MIN_CELL_SIZE
from .dashboard import DASHBOARD_HTML
from .db import connect_read
from .queries import (
    answer_research_question,
    cohort_funnel,
    count_patients_filtered,
    get_dataset_summary,
    get_recent_audit_log,
)
def create_app(db_path: Optional[Path] = None) -> FastAPI:
    resolved_db = Path(db_path) if db_path else Path(os.environ.get("CLINICAL_DB_PATH", "outputs/clinical_clean.db"))
    app = FastAPI(
        title="Mini Clinical Data Platform — Query API",
        version="1.0.0",
        description=(
            "Privacy-safe aggregate-only clinical query API. "
            f"Refuses any cohort count below k={MIN_CELL_SIZE} and logs potential multi-query differencing attacks."
        ),
    )
    app.state.db_path = resolved_db
    def _open_db():
        p: Path = app.state.db_path
        if not p.exists():
            raise HTTPException(status_code=503, detail=f"Clinical database not found at {p}. Run pipeline first.")
        return connect_read(p)
