"""Manual FX ingestion entry point for local development and deployment cron.

Daily:

    python -m relay.fx

Historical Qatar Central Bank backfill (idempotent):

    python -m relay.fx --backfill --from 2024-01-24 --to 2026-12-14

Schedule the daily command from cron or Task Scheduler. Relay does not run a
scheduler inside the API process.
"""

from __future__ import annotations

import argparse
from datetime import date

from relay.core.db import session_scope
from relay.fx.ingest import backfill_rates, ingest_configured_rates
from relay.fx.qcb import QcbProvider


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest FX reference rates.")
    parser.add_argument("--backfill", action="store_true", help="Load Qatar Central Bank history for a date range.")
    parser.add_argument("--from", dest="start", default="2024-01-24")
    parser.add_argument("--to", dest="end", default=date.today().isoformat())
    args = parser.parse_args(argv)
    with session_scope() as session:
        if args.backfill:
            report = backfill_rates(
                session,
                provider=QcbProvider(),
                start=date.fromisoformat(args.start),
                end=date.fromisoformat(args.end),
            )
            reports = (report,)
        else:
            reports = ingest_configured_rates(session)
        session.commit()
    failed = False
    for report in reports:
        print(
            "FX ingest "
            f"provider={report.provider} status={report.status} "
            f"observation={report.observation_date} "
            f"inserted={report.inserted} unchanged={report.unchanged} "
            f"corrected={report.corrected} failed={report.failed} "
            f"missing={','.join(report.missing_pairs) or '-'}"
        )
        for error in report.errors:
            print(f"error: {error}")
        if report.status == "failed":
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
