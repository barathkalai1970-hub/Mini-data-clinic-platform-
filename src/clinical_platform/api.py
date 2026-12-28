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
from fastapi.responses import JSONResponse

from .config import HBA1C_THRESHOLD, MIN_ADULT_AGE, MIN_CELL_SIZE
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

    @app.get("/health")
    def health():
        return {"status": "ok", "db_exists": app.state.db_path.exists(), "min_cell_size": MIN_CELL_SIZE}

    @app.get("/summary")
    def summary():
        conn = _open_db()
        try:
            return get_dataset_summary(conn)
        finally:
            conn.close()

    @app.get("/research-question")
    def research_question(
        include_combos: bool = Query(True, description="Include combination drugs containing metformin"),
        min_age: int = Query(MIN_ADULT_AGE, ge=0, le=130),
        hba1c_threshold: float = Query(HBA1C_THRESHOLD, ge=1.0, le=25.0),
    ):
        conn = _open_db()
        try:
            result = answer_research_question(
                conn,
                include_combos=include_combos,
                min_age=min_age,
                hba1c_threshold=hba1c_threshold,
            )
            if result["suppressed"]:
                return JSONResponse(status_code=403, content=result)
            return result
        finally:
            conn.close()

    @app.get("/research-question/funnel")
    def research_question_funnel(include_combos: bool = Query(True)):
        conn = _open_db()
        try:
            return {"min_cell_size": MIN_CELL_SIZE, "steps": cohort_funnel(conn, include_combos=include_combos)}
        finally:
            conn.close()

    @app.get("/query/count")
    def query_count(
        diagnosis_code: Optional[str] = Query(None, description="SNOMED condition code, e.g. 44054006"),
        drug_name: Optional[str] = Query(None, description="Generic or brand drug name, e.g. metformin"),
        drug_code: Optional[str] = Query(None, description="RxNorm drug code"),
        lab_code: Optional[str] = Query(None, description="LOINC lab code, e.g. 4548-4"),
        lab_op: Optional[str] = Query(None, description="Comparison operator: >, >=, <, <=, ="),
        lab_value: Optional[float] = Query(None, description="Numeric threshold in canonical lab unit"),
        min_age: Optional[int] = Query(None, ge=0, le=130),
        max_age: Optional[int] = Query(None, ge=0, le=130),
        gender: Optional[str] = Query(None, max_length=16),
    ):
        conn = _open_db()
        try:
            try:
                result = count_patients_filtered(
                    conn,
                    diagnosis_code=diagnosis_code,
                    drug_name=drug_name,
                    drug_code=drug_code,
                    lab_code=lab_code,
                    lab_op=lab_op,
                    lab_value=lab_value,
                    min_age=min_age,
                    max_age=max_age,
                    gender=gender,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            if result["suppressed"]:
                return JSONResponse(status_code=403, content=result)
            return result
        finally:
            conn.close()

    @app.get("/audit/queries")
    def audit_queries(limit: int = Query(20, ge=1, le=100)):
        conn = _open_db()
        try:
            return {"entries": get_recent_audit_log(conn, limit=limit)}
        finally:
            conn.close()

    return app


app = create_app()
