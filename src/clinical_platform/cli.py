"""One-command CLI for the Mini Clinical Data Platform."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .db import connect_read
from .pipeline import PipelineConfig, run_pipeline
from .queries import answer_research_question, count_patients_filtered


def _cmd_run(args: argparse.Namespace) -> int:
    cfg = PipelineConfig(
        data_dir=Path(args.data_dir),
        out_dir=Path(args.out_dir),
        shift_dates=args.shift_dates,
        salt=args.salt,
    )
    report = run_pipeline(cfg)
    print(json.dumps(report, indent=2))
    return 0


def _cmd_query(args: argparse.Namespace) -> int:
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"Database not found: {db_path}", file=sys.stderr)
        return 1
    conn = connect_read(db_path)
    try:
        if args.research_question:
            res = answer_research_question(conn, include_combos=not args.plain_metformin_only)
        else:
            res = count_patients_filtered(
                conn,
                diagnosis_code=args.diagnosis,
                drug_name=args.drug,
                lab_code=args.lab,
                lab_op=args.lab_op,
                lab_value=args.lab_value,
                min_age=args.min_age,
                max_age=args.max_age,
                gender=args.gender,
            )
        print(json.dumps(res, indent=2))
        return 0 if not res["suppressed"] else 2
    finally:
        conn.close()


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .api import create_app

    app = create_app(Path(args.db))
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="clinical-platform",
        description="Mini Clinical Data Platform: reusable ETL pipeline and privacy-safe Query API.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Ingest, normalize, pseudonymize, and report on a CSV folder.")
    p_run.add_argument("--data-dir", required=True, help="Folder containing the 4 clinical CSV files.")
    p_run.add_argument("--out-dir", default="outputs", help="Output folder for clean DB and reports.")
    p_run.add_argument("--shift-dates", action="store_true", help="Enable deterministic per-patient date shifting (Bonus).")
    p_run.add_argument("--salt", default=None, help="Optional pseudonymization salt (prefer CLINICAL_PLATFORM_SALT env var).")
    p_run.set_defaults(func=_cmd_run)

    p_q = sub.add_parser("query", help="Run a privacy-safe aggregate query (k >= 10 enforced).")
    p_q.add_argument("--db", default="outputs/clinical_clean.db", help="Path to clean SQLite database.")
    p_q.add_argument("--research-question", action="store_true", help="Answer the hackathon research question.")
    p_q.add_argument("--plain-metformin-only", action="store_true", help="Exclude metformin combo prescriptions.")
    p_q.add_argument("--diagnosis", default=None, help="SNOMED condition code.")
    p_q.add_argument("--drug", default=None, help="Generic/brand drug name.")
    p_q.add_argument("--lab", default=None, help="LOINC lab code.")
    p_q.add_argument("--lab-op", default=None, help="Operator: >, >=, <, <=, =")
    p_q.add_argument("--lab-value", type=float, default=None, help="Numeric lab threshold.")
    p_q.add_argument("--min-age", type=int, default=None)
    p_q.add_argument("--max-age", type=int, default=None)
    p_q.add_argument("--gender", default=None)
    p_q.set_defaults(func=_cmd_query)

    p_srv = sub.add_parser("serve", help="Start the FastAPI aggregate-only Query API.")
    p_srv.add_argument("--db", default="outputs/clinical_clean.db", help="Path to clean SQLite database.")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8000)
    p_srv.set_defaults(func=_cmd_serve)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
