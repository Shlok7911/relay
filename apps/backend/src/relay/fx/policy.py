"""Deterministic FX provider selection.

Frankfurter remains the default for pairs it can publish. Qatar Central Bank
is used when a pair needs QAR, or when the workspace explicitly prefers it.
Fallback to the other provider runs only when ``allow_fallback`` is set, and
the conversion records that fact. One provider's stored row is never replaced
by the other provider's row.
"""

from __future__ import annotations

from dataclasses import dataclass

from relay.fx.codes import normalize_currency
from relay.fx.qcb import QCB_SUPPORTED

PROVIDER_FRANKFURTER = "frankfurter"
PROVIDER_QCB = "qcb"
KNOWN_PROVIDERS = frozenset({PROVIDER_FRANKFURTER, PROVIDER_QCB})
DEFAULT_ALLOWED_RATE_TYPES = frozenset({"reference", "official_buy", "official_buy_cross"})
DEFAULT_VALUATION_PURPOSE = "management_reporting"


@dataclass(frozen=True)
class RatePolicy:
    """Workspace FX rules. Defaults match R3.11: Frankfurter, no fallback, no triangulation."""

    preferred_provider: str = PROVIDER_FRANKFURTER
    allow_fallback: bool = False
    allowed_rate_types: frozenset[str] = DEFAULT_ALLOWED_RATE_TYPES
    allow_triangulation: bool = False
    allow_indicative: bool = True
    accounting_configured: bool = False
    settlement_configured: bool = False
    default_purpose: str = DEFAULT_VALUATION_PURPOSE

    def __post_init__(self) -> None:
        preferred = self.preferred_provider.strip().lower()
        if preferred not in KNOWN_PROVIDERS:
            preferred = PROVIDER_FRANKFURTER
        object.__setattr__(self, "preferred_provider", preferred)
        object.__setattr__(self, "allowed_rate_types", frozenset(self.allowed_rate_types))


def provider_order(
    base_currency: str,
    quote_currency: str,
    policy: RatePolicy,
    *,
    available: set[str],
) -> tuple[tuple[str, str], ...]:
    """Return ``(provider, selection)`` in the only order Relay will try.

    ``selection`` is ``preferred``, ``coverage``, or ``fallback``.
    """

    base = normalize_currency(base_currency)
    quote = normalize_currency(quote_currency)
    allowed = policy.allowed_rate_types
    frankfurter_ok = (
        "frankfurter" in available
        and base != "QAR"
        and quote != "QAR"
        and "reference" in allowed
    )
    qcb_ok = (
        "qcb" in available
        and base in QCB_SUPPORTED
        and quote in QCB_SUPPORTED
        and base != quote
        and ("official_buy" in allowed or "official_buy_cross" in allowed)
    )
    preferred = policy.preferred_provider
    steps: list[tuple[str, str]] = []
    if preferred == "qcb" and qcb_ok:
        steps.append(("qcb", "preferred"))
        if policy.allow_fallback and frankfurter_ok:
            steps.append(("frankfurter", "fallback"))
        return tuple(steps)
    if frankfurter_ok and preferred == "frankfurter":
        steps.append(("frankfurter", "preferred"))
    if qcb_ok:
        if not steps:
            steps.append(("qcb", "coverage" if preferred != "qcb" else "preferred"))
        elif policy.allow_fallback:
            steps.append(("qcb", "fallback"))
    elif frankfurter_ok and not steps:
        steps.append(("frankfurter", "preferred"))
    return tuple(steps)
