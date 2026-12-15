"""Daily FX ingestion for every configured provider.

There is no in-process scheduler. Run this command once a day after both
publications are out. ECB reference rates are typically published around
16:00 CET. Qatar Central Bank's table is usually on the public list by about
09:00 Asia/Qatar. One cron entry after the later of those times is enough:

    python -m relay.fx

Historical QAR coverage is not inferred from today's table. Backfill once,
then let the daily command append new observations:

    python -m relay.fx --backfill --from 2024-01-24 --to 2026-12-14

The job is idempotent. A repeated observation is unchanged. A later value
from the same provider for the same pair and date is copied to
``exchange_rate_revisions`` before it is replaced. A different provider never
overwrites that row. Source financial datasets are never rewritten.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from sqlalchemy.orm import Session

from relay.core.logging import get_logger
from relay.fx.errors import FxError
from relay.fx.provider import FrankfurterProvider, FxProvider, RateQuote
from relay.fx.qcb import QCB_PUBLISHED, QcbProvider
from relay.fx.store import persist_quote

logger = get_logger(__name__)


@dataclass
class IngestReport:
    provider: str = "frankfurter"
    observation_date: str | None = None
    observation_end: str | None = None
    inserted: int = 0
    unchanged: int = 0
    corrected: int = 0
    failed: int = 0
    requested_pairs: int = 0
    fetched_pairs: int = 0
    missing_pairs: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    finished_at: datetime | None = None

    @property
    def status(self) -> str:
        if self.fetched_pairs == 0 and (self.failed or self.errors):
            return "failed"
        if self.failed or self.missing_pairs:
            return "partial"
        return "succeeded"


def ingest_latest_rates(
    session: Session,
    *,
    provider: FxProvider | None = None,
    base_currency: str = "EUR",
) -> IngestReport:
    active = provider if provider is not None else FrankfurterProvider()
    report = IngestReport(provider=getattr(active, "name", "frankfurter"))
    try:
        quotes = active.get_latest_rates(base_currency)
    except FxError as exc:
        report.failed += 1
        report.errors.append(exc.message)
        logger.warning("fx_ingest_failed provider=%s code=%s", report.provider, exc.code)
        _finish(session, report)
        return report
    _apply_quotes(session, report, quotes, expected=_expected_codes(active))
    _finish(session, report)
    return report


def ingest_configured_rates(session: Session) -> tuple[IngestReport, ...]:
    """Latest Frankfurter observation, then the latest Qatar Central Bank batch."""

    frankfurter = ingest_latest_rates(session, provider=FrankfurterProvider(), base_currency="EUR")
    qcb = ingest_latest_rates(session, provider=QcbProvider(), base_currency="QAR")
    return (frankfurter, qcb)


def backfill_rates(
    session: Session,
    *,
    provider: FxProvider,
    start: date,
    end: date,
) -> IngestReport:
    active_name = getattr(provider, "name", "fx")
    report = IngestReport(provider=active_name)
    if not hasattr(provider, "observations_between"):
        report.failed += 1
        report.errors.append(f"{active_name} does not support historical backfill.")
        _finish(session, report)
        return report
    try:
        quotes = provider.observations_between(start, end)
    except FxError as exc:
        report.failed += 1
        report.errors.append(exc.message)
        logger.warning("fx_backfill_failed provider=%s code=%s", active_name, exc.code)
        _finish(session, report)
        return report
    _apply_quotes(session, report, quotes, expected=None)
    if quotes:
        report.observation_date = min(quote.observation_date for quote in quotes).isoformat()
        report.observation_end = max(quote.observation_date for quote in quotes).isoformat()
    _finish(session, report)
    return report


def _apply_quotes(
    session: Session,
    report: IngestReport,
    quotes: tuple[RateQuote, ...],
    *,
    expected: frozenset[str] | None,
) -> None:
    seen: set[str] = set()
    if quotes:
        report.observation_date = min(quote.observation_date for quote in quotes).isoformat()
        report.observation_end = max(quote.observation_date for quote in quotes).isoformat()
    for quote in quotes:
        seen.add(quote.base_currency)
        _persist_both(session, report, quote)
    report.fetched_pairs = len(seen)
    if expected is None:
        report.requested_pairs = len(seen)
        return
    report.requested_pairs = len(expected)
    report.missing_pairs = sorted(expected - seen)
    if report.missing_pairs:
        logger.warning(
            "fx_ingest_missing provider=%s pairs=%s",
            report.provider,
            ",".join(report.missing_pairs),
        )


def _persist_both(session: Session, report: IngestReport, quote: RateQuote) -> None:
    _persist_one(session, report, quote)
    if quote.base_currency == quote.quote_currency or quote.provider == "qcb":
        return
    _persist_one(session, report, _inverse(quote))


def _persist_one(session: Session, report: IngestReport, quote: RateQuote) -> None:
    try:
        outcome = persist_quote(session, quote)
    except FxError as exc:
        report.failed += 1
        report.errors.append(exc.message)
        logger.warning(
            "fx_ingest_quote_failed provider=%s code=%s pair=%s/%s",
            report.provider,
            exc.code,
            quote.base_currency,
            quote.quote_currency,
        )
        return
    if outcome == "inserted":
        report.inserted += 1
    elif outcome == "corrected":
        report.corrected += 1
    else:
        report.unchanged += 1


def _finish(session: Session, report: IngestReport) -> None:
    report.finished_at = datetime.now(timezone.utc)
    if hasattr(session, "flush"):
        session.flush()
    _record_run(session, report)
    logger.info(
        "fx_ingest_complete provider=%s status=%s observation=%s inserted=%s unchanged=%s corrected=%s failed=%s missing=%s",
        report.provider,
        report.status,
        report.observation_date,
        report.inserted,
        report.unchanged,
        report.corrected,
        report.failed,
        ",".join(report.missing_pairs),
    )


def _record_run(session: Session, report: IngestReport) -> None:
    if not hasattr(session, "add"):
        return
    from relay.models.fx import FxIngestionRun

    session.add(
        FxIngestionRun(
            provider=report.provider,
            started_at=report.started_at,
            finished_at=report.finished_at or datetime.now(timezone.utc),
            status=report.status,
            requested_pairs=report.requested_pairs,
            fetched_pairs=report.fetched_pairs,
            missing_pairs=",".join(report.missing_pairs)[:512],
            failed_requests=report.failed,
            observation_start=_iso_date(report.observation_date),
            observation_end=_iso_date(report.observation_end or report.observation_date),
            error_summary="; ".join(report.errors)[:2000],
        )
    )
    if hasattr(session, "flush"):
        session.flush()


def _expected_codes(provider: FxProvider) -> frozenset[str] | None:
    published = getattr(provider, "published_currencies", None)
    if callable(published):
        return frozenset(published())
    if getattr(provider, "name", "") == "qcb":
        return QCB_PUBLISHED
    return None


def _iso_date(value: str | None) -> date | None:
    if not value:
        return None
    return date.fromisoformat(value)


def _inverse(quote: RateQuote) -> RateQuote:
    from dataclasses import replace
    from decimal import Decimal

    return replace(
        quote,
        base_currency=quote.quote_currency,
        quote_currency=quote.base_currency,
        rate=Decimal("1") / quote.rate,
    )
