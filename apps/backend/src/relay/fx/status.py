"""Read-only FX coverage for the data explorer. Provider credentials are not included."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from relay.fx.qcb import QCB_PUBLISHED
from relay.models.fx import ExchangeRate, FxIngestionRun


def coverage_snapshot(session: Session) -> dict:
    rows = session.execute(
        select(
            ExchangeRate.provider,
            ExchangeRate.base_currency,
            ExchangeRate.quote_currency,
            ExchangeRate.rate_type,
            func.max(ExchangeRate.rate_date),
        ).group_by(
            ExchangeRate.provider,
            ExchangeRate.base_currency,
            ExchangeRate.quote_currency,
            ExchangeRate.rate_type,
        )
    ).all()
    by_provider: dict[str, dict] = {
        "frankfurter": _blank("frankfurter", "reference"),
        "qcb": _blank("qcb", "official_buy"),
    }
    for provider, base, quote, rate_type, latest in rows:
        bucket = by_provider.setdefault(str(provider), _blank(str(provider), "reference"))
        bucket["currencies"].add(str(base))
        bucket["currencies"].add(str(quote))
        if rate_type:
            bucket["rate_types"].add(str(rate_type))
        current = bucket["latest_observation"]
        if current is None or (latest is not None and latest > current):
            bucket["latest_observation"] = latest
        bucket["pairs"].add(f"{base}/{quote}")
    runs = session.scalars(select(FxIngestionRun).order_by(FxIngestionRun.started_at.desc()).limit(40)).all()
    seen: set[str] = set()
    for run in runs:
        if run.provider in seen:
            continue
        seen.add(run.provider)
        bucket = by_provider.setdefault(run.provider, _blank(run.provider, "reference"))
        bucket["last_status"] = run.status
        bucket["last_finished_at"] = run.finished_at
        bucket["last_error"] = run.error_summary or None
        bucket["missing_pairs"] = [part for part in run.missing_pairs.split(",") if part]
        if run.status == "succeeded":
            bucket["last_success_at"] = run.finished_at
    qcb_pairs = by_provider["qcb"]["pairs"]
    if "USD/QAR" not in qcb_pairs and "QAR/USD" not in qcb_pairs:
        missing = set(by_provider["qcb"]["missing_pairs"])
        missing.add("USD/QAR")
        by_provider["qcb"]["missing_pairs"] = sorted(missing)
    frankfurter_codes = by_provider["frankfurter"]["currencies"]
    if frankfurter_codes and "QAR" not in frankfurter_codes:
        note = set(by_provider["frankfurter"]["missing_pairs"])
        note.add("QAR")
        by_provider["frankfurter"]["missing_pairs"] = sorted(note)
    providers = []
    for name in ("frankfurter", "qcb"):
        bucket = by_provider[name]
        if name == "qcb":
            unsupported = sorted(QCB_PUBLISHED - bucket["currencies"]) if bucket["currencies"] else []
        else:
            unsupported = []
        providers.append(
            {
                "name": name,
                "rate_type": bucket["rate_type"],
                "rate_types": sorted(bucket["rate_types"]) or [bucket["rate_type"]],
                "latest_observation": bucket["latest_observation"],
                "last_success_at": bucket["last_success_at"],
                "last_finished_at": bucket["last_finished_at"],
                "last_status": bucket["last_status"],
                "last_error": bucket["last_error"],
                "currencies": sorted(bucket["currencies"]),
                "missing_pairs": bucket["missing_pairs"],
                "unsupported_currencies": unsupported,
            }
        )
    return {"providers": providers}


def _blank(name: str, rate_type: str) -> dict:
    return {
        "name": name,
        "rate_type": rate_type,
        "currencies": set(),
        "rate_types": set(),
        "pairs": set(),
        "latest_observation": None,
        "last_success_at": None,
        "last_finished_at": None,
        "last_status": None,
        "last_error": None,
        "missing_pairs": [],
    }
