"""Rate meaning, valuation purpose, and deterministic suitability.

The converter multiplies Decimals. This module decides whether that product
may be presented for the purpose the user asked about. It does not invent
settlement or accounting rates, and it does not combine providers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from relay.fx.convert import MAX_LOOKBACK_DAYS
from relay.fx.errors import FxError
from relay.fx.policy import RatePolicy

RATE_REFERENCE = "reference"
RATE_OFFICIAL_BUY = "official_buy"
RATE_OFFICIAL_SELL = "official_sell"
RATE_INDICATIVE = "indicative"
RATE_SETTLEMENT = "settlement"
RATE_ACCOUNTING = "accounting_approved"
RATE_OFFICIAL_BUY_CROSS = "official_buy_cross"
RATE_IDENTITY = "identity"

STORED_RATE_TYPES = frozenset(
    {
        RATE_REFERENCE,
        RATE_OFFICIAL_BUY,
        RATE_OFFICIAL_SELL,
        RATE_INDICATIVE,
        RATE_SETTLEMENT,
        RATE_ACCOUNTING,
        RATE_OFFICIAL_BUY_CROSS,
        RATE_IDENTITY,
    }
)
REPORTING_RATE_TYPES = frozenset(
    {RATE_REFERENCE, RATE_OFFICIAL_BUY, RATE_OFFICIAL_BUY_CROSS, RATE_IDENTITY}
)
PURPOSES = frozenset(
    {
        "informational",
        "management_reporting",
        "financial_reporting",
        "accounting",
        "settlement",
    }
)
REPORTING_PURPOSES = frozenset({"informational", "management_reporting", "financial_reporting"})
PRIVILEGED_PURPOSES = frozenset({"accounting", "settlement"})
ACCEPTED_OUTCOMES = frozenset({"approved", "approved_with_disclosure"})
OUTCOMES = ACCEPTED_OUTCOMES | frozenset(
    {
        "unsupported",
        "policy_missing",
        "rate_type_incompatible",
        "provider_unavailable",
        "observation_too_old",
    }
)

# Cross-provider triangulation stays unimplemented. These are the conditions a
# later change would have to meet before a QAR leg and a non-QAR leg could be
# combined. None of them are satisfied by multiplying a stored QCB rate by a
# stored Frankfurter rate.
TRIANGULATION_STATUS = "prohibited"
TRIANGULATION_REQUIREMENTS = (
    "The workspace policy has to allow triangulation explicitly. The default is off.",
    "The two rate types need an explicit compatibility rule. A reference rate and an official buy rate are not treated as the same kind of rate.",
    "The two observation dates have to match, or fall inside a documented maximum gap. Relay does not assume that gap today.",
    "The result has to keep both providers, both rate types, both observation dates, and the pivot currency.",
    "The result has to be labelled derived. It must not be stored or shown as a rate either provider published directly.",
    "Accounting and settlement uses stay refused unless a policy explicitly allows a derived rate for that purpose.",
    "Neither provider's stored rows may be overwritten by the derived figure.",
)

_ACCOUNTING = re.compile(
    r"\b(accounting-approved|accounting value|accounting valuation|book value|carrying value|"
    r"gaap|ifrs|for accounting|accounting purposes|accounting fx|approved accounting)\b",
    re.IGNORECASE,
)
_SETTLEMENT = re.compile(
    r"\b(settlement|settle with|amount to settle|supplier settlement)\b",
    re.IGNORECASE,
)
_FINANCIAL_REPORTING = re.compile(
    r"\b(financial reporting|financial statements?|statutory reporting)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Suitability:
    """Structured result of a valuation check. ``message`` is safe to show."""

    outcome: str
    purpose: str
    indicative: bool
    derived: bool
    direct: bool
    suitable: bool
    rate_types: tuple[str, ...]
    providers: tuple[str, ...]
    missing: str
    message: str


def stored_rate_type(value: str) -> str:
    """Reject unknown tokens. Do not coerce one meaning into another."""

    token = (value or "").strip().lower()
    if token not in STORED_RATE_TYPES:
        raise FxError(
            "rate_type_incompatible",
            f"The rate type {value!r} is not a recognised FX meaning.",
        )
    return token


def detect_explicit_purpose(question: str) -> str | None:
    """Read a purpose only when the question states one. Never guess accounting."""

    text = question or ""
    if _ACCOUNTING.search(text):
        return "accounting"
    if _SETTLEMENT.search(text):
        return "settlement"
    if _FINANCIAL_REPORTING.search(text):
        return "financial_reporting"
    return None


def allowed_valuation_purposes(policy: RatePolicy) -> tuple[str, ...]:
    found: list[str] = []
    if policy.allowed_rate_types & REPORTING_RATE_TYPES:
        found.extend(["informational", "management_reporting", "financial_reporting"])
    if policy.accounting_configured and RATE_ACCOUNTING in policy.allowed_rate_types:
        found.append("accounting")
    if policy.settlement_configured and RATE_SETTLEMENT in policy.allowed_rate_types:
        found.append("settlement")
    return tuple(found)


def gate_purpose(purpose: str, policy: RatePolicy, *, mode: str) -> Suitability | None:
    """Block a purpose the policy cannot support. ``None`` means conversion may be attempted."""

    if purpose not in PURPOSES:
        return _decision(
            outcome="unsupported",
            purpose=purpose or "unsupported",
            missing="purpose",
            message="Relay did not convert this amount because the valuation purpose is not recognised.",
        )
    if purpose == "accounting":
        if not policy.accounting_configured:
            return _decision(
                outcome="policy_missing",
                purpose=purpose,
                missing="accounting_policy",
                message=(
                    "Relay cannot provide an accounting-approved valuation because this workspace "
                    "has not configured an accounting FX policy or an approved accounting-rate source."
                ),
            )
        if RATE_ACCOUNTING not in policy.allowed_rate_types:
            return _decision(
                outcome="rate_type_incompatible",
                purpose=purpose,
                missing="accounting_rate",
                message=(
                    "Relay cannot provide an accounting-approved valuation because accounting-approved "
                    "rates are not allowed by this workspace policy. Reference and official buy rates "
                    "were not used in their place."
                ),
            )
        return None
    if purpose == "settlement":
        if not policy.settlement_configured:
            return _decision(
                outcome="policy_missing",
                purpose=purpose,
                missing="settlement_policy",
                message=(
                    "Relay cannot determine the supplier settlement amount from the available reference "
                    "and official buy rates. A settlement-specific rate source or policy is required."
                ),
            )
        if RATE_SETTLEMENT not in policy.allowed_rate_types:
            return _decision(
                outcome="rate_type_incompatible",
                purpose=purpose,
                missing="settlement_rate",
                message=(
                    "Relay cannot determine a settlement amount because settlement rates are not allowed "
                    "by this workspace policy. Reference and official buy rates were not used in their place."
                ),
            )
        return None
    if mode == "current" and not policy.allow_indicative:
        return _decision(
            outcome="unsupported",
            purpose=purpose,
            missing="indicative_disabled",
            indicative=True,
            message=(
                "Relay did not apply an indicative conversion because this workspace policy "
                "does not permit indicative rates."
            ),
        )
    if purpose in REPORTING_PURPOSES:
        if not (policy.allowed_rate_types & REPORTING_RATE_TYPES):
            return _decision(
                outcome="rate_type_incompatible",
                purpose=purpose,
                missing="reporting_rate",
                message=(
                    "Relay did not convert this amount because the workspace policy does not allow "
                    "reference or official buy rates for this valuation."
                ),
            )
        return None
    return _decision(
        outcome="unsupported",
        purpose=purpose,
        missing="purpose",
        message="Relay did not convert this amount because the requested valuation is not supported.",
    )


def accept_rate(
    *,
    purpose: str,
    policy: RatePolicy,
    mode: str,
    rate_type: str,
    provider: str,
    derived: bool,
    observation_date,
    as_of,
) -> Suitability:
    """Decide whether one selected rate may be included in the answer."""

    indicative = mode == "current"
    token = stored_rate_type(rate_type) if rate_type != RATE_IDENTITY else RATE_IDENTITY
    common = {
        "purpose": purpose,
        "indicative": indicative,
        "derived": derived,
        "direct": not derived,
        "rate_types": (token,),
        "providers": (provider,),
    }
    if mode == "historical" and as_of is not None and token != RATE_IDENTITY:
        if observation_date > as_of or (as_of - observation_date).days > MAX_LOOKBACK_DAYS:
            return _decision(
                outcome="observation_too_old",
                missing="observation",
                message=(
                    "Relay did not use this rate because the observation is outside the "
                    f"{MAX_LOOKBACK_DAYS}-day previous-observation limit."
                ),
                **common,
            )
    if purpose in PRIVILEGED_PURPOSES:
        required = RATE_ACCOUNTING if purpose == "accounting" else RATE_SETTLEMENT
        if derived or token != required:
            missing = "accounting_rate" if purpose == "accounting" else "settlement_rate"
            if purpose == "accounting":
                message = (
                    "Relay cannot provide an accounting-approved valuation because no accounting-approved "
                    "rate is available for this conversion. Reference and official buy rates were not used in its place."
                )
            else:
                message = (
                    "Relay cannot determine the supplier settlement amount from the available reference "
                    "and official buy rates. A settlement-specific rate source is required."
                )
            return _decision(
                outcome="rate_type_incompatible",
                missing=missing,
                message=message,
                **common,
            )
        if indicative and not policy.allow_indicative:
            return _decision(
                outcome="unsupported",
                missing="indicative_disabled",
                message=(
                    "Relay did not apply an indicative conversion because this workspace policy "
                    "does not permit indicative rates."
                ),
                **common,
            )
        label = "accounting-approved rate" if purpose == "accounting" else "settlement rate"
        return _decision(
            outcome="approved",
            missing="",
            suitable=True,
            message=f"The {label} from {provider} is suitable for this {purpose.replace('_', ' ')} request.",
            **common,
        )
    if token not in policy.allowed_rate_types and token != RATE_IDENTITY:
        return _decision(
            outcome="rate_type_incompatible",
            missing="rate_type",
            message=(
                f"Relay did not use the {token} rate because this workspace policy does not allow that rate type."
            ),
            **common,
        )
    if token not in REPORTING_RATE_TYPES:
        return _decision(
            outcome="rate_type_incompatible",
            missing="rate_type",
            message=(
                f"A {token.replace('_', ' ')} rate is not used for {purpose.replace('_', ' ')}. "
                "Relay did not substitute it for a reference or official buy rate."
            ),
            **common,
        )
    if indicative and not policy.allow_indicative:
        return _decision(
            outcome="unsupported",
            missing="indicative_disabled",
            message=(
                "Relay did not apply an indicative conversion because this workspace policy "
                "does not permit indicative rates."
            ),
            **common,
        )
    return _decision(
        outcome="approved_with_disclosure",
        missing="",
        suitable=True,
        message=success_disclosure(
            purpose,
            indicative=indicative,
            derived=derived,
            rate_types=(token,),
            providers=(provider,),
        ).strip(),
        **common,
    )


def classify_fx_error(exc: FxError, purpose: str, policy: RatePolicy) -> Suitability:
    """Map a converter failure onto a suitability outcome without weakening the message."""

    message = exc.message
    if exc.code in {"missing_rate", "unsupported_currency"}:
        message = (
            f"{message} Different providers were not combined. Cross-provider triangulation is not available."
        )
    elif policy.allow_triangulation:
        message = (
            f"{message} Cross-provider triangulation was not applied. "
            "Relay does not combine rates from different providers."
        )
    if exc.code == "missing_rate" and "within the previous" in exc.message:
        outcome = "observation_too_old"
        missing = "observation"
    elif exc.code in {"provider_unavailable", "provider_timeout", "missing_rate", "unsupported_currency"}:
        outcome = "provider_unavailable"
        missing = "provider"
    else:
        outcome = "unsupported"
        missing = exc.code or "provider"
    return _decision(
        outcome=outcome,
        purpose=purpose,
        missing=missing,
        message=message,
    )


def success_disclosure(
    purpose: str,
    *,
    indicative: bool,
    derived: bool,
    rate_types: tuple[str, ...],
    providers: tuple[str, ...],
) -> str:
    """Wording built only from structured conversion metadata."""

    bits = [f"Valuation purpose: {_purpose_label(purpose)}."]
    named = _rate_phrases(rate_types, providers)
    if named:
        bits.append(f"Rates used: {named}.")
    if indicative or purpose == "informational":
        bits.append("This is an indicative conversion, not a settlement quote.")
    if purpose == "management_reporting":
        bits.append("This is a management-reporting conversion, not an accounting-approved valuation.")
    elif purpose == "financial_reporting":
        bits.append(
            "This is a financial-reporting conversion. It is not an accounting-approved valuation."
        )
    elif purpose == "informational":
        bits.append("It is not an accounting-approved valuation.")
    elif purpose == "accounting":
        bits.append("This uses an accounting-approved rate configured for the workspace.")
    elif purpose == "settlement":
        bits.append("This uses a settlement rate configured for the workspace.")
    if derived:
        bits.append(
            "At least one rate was derived inside a single provider from published legs on the same observation date. "
            "It is not a direct published pair and not a cross-provider triangulation."
        )
    else:
        bits.append("The rates are direct provider observations. Different providers were not combined into one rate.")
    return " " + " ".join(bits)


def parse_allowed_rate_types(value: str | list[str] | tuple[str, ...] | frozenset[str]) -> frozenset[str]:
    if isinstance(value, str):
        parts = [item.strip().lower() for item in value.split(",") if item.strip()]
    else:
        parts = [str(item).strip().lower() for item in value if str(item).strip()]
    if not parts:
        raise FxError(
            "rate_type_incompatible",
            "The workspace FX policy does not list any allowed rate types, so no weaker default was applied.",
        )
    unknown = [item for item in parts if item not in STORED_RATE_TYPES or item == RATE_IDENTITY]
    if unknown:
        raise FxError(
            "rate_type_incompatible",
            "The workspace FX policy lists a rate type Relay does not recognise: " + ", ".join(unknown) + ".",
        )
    return frozenset(parts)


def validate_policy_update(
    *,
    allow_triangulation: bool | None,
    default_purpose: str | None,
    allowed_rate_types: frozenset[str] | None,
    accounting_configured: bool | None,
    settlement_configured: bool | None,
) -> None:
    """Reject a policy that would quietly permit something Relay cannot stand behind."""

    if allow_triangulation:
        requirements = " ".join(TRIANGULATION_REQUIREMENTS)
        raise FxError(
            "unsupported",
            "Cross-provider triangulation stays off. "
            "Relay will not combine Qatar Central Bank and Frankfurter into one rate. " + requirements,
        )
    if default_purpose is not None and default_purpose not in PURPOSES:
        raise FxError(
            "unsupported",
            "The default valuation purpose is not one Relay can enforce, so the previous policy was left unchanged.",
        )
    if allowed_rate_types is not None and not allowed_rate_types:
        raise FxError(
            "rate_type_incompatible",
            "The workspace FX policy does not list any allowed rate types, so no weaker default was applied.",
        )
    if accounting_configured and allowed_rate_types is not None and RATE_ACCOUNTING not in allowed_rate_types:
        raise FxError(
            "rate_type_incompatible",
            "Accounting valuation cannot be turned on without allowing an accounting-approved rate type.",
        )
    if settlement_configured and allowed_rate_types is not None and RATE_SETTLEMENT not in allowed_rate_types:
        raise FxError(
            "rate_type_incompatible",
            "Settlement valuation cannot be turned on without allowing a settlement rate type.",
        )


def _decision(
    *,
    outcome: str,
    purpose: str,
    missing: str,
    message: str,
    indicative: bool = False,
    derived: bool = False,
    direct: bool = True,
    suitable: bool = False,
    rate_types: tuple[str, ...] = (),
    providers: tuple[str, ...] = (),
) -> Suitability:
    return Suitability(
        outcome=outcome,
        purpose=purpose,
        indicative=indicative,
        derived=derived,
        direct=direct and not derived,
        suitable=suitable and outcome in ACCEPTED_OUTCOMES,
        rate_types=rate_types,
        providers=providers,
        missing=missing,
        message=message,
    )


def _purpose_label(purpose: str) -> str:
    labels = {
        "informational": "informational",
        "management_reporting": "management reporting",
        "financial_reporting": "financial reporting",
        "accounting": "accounting",
        "settlement": "settlement",
    }
    return labels.get(purpose, purpose)


def _rate_phrases(rate_types: tuple[str, ...], providers: tuple[str, ...]) -> str:
    phrases: list[str] = []
    types = set(rate_types)
    names = set(providers)
    if RATE_REFERENCE in types or "frankfurter" in names:
        if "frankfurter" in names or RATE_REFERENCE in types:
            phrases.append("Frankfurter reference rates" if "frankfurter" in names else "reference rates")
    if RATE_OFFICIAL_BUY in types or RATE_OFFICIAL_BUY_CROSS in types or "qcb" in names:
        phrases.append("Qatar Central Bank official buy rates" if "qcb" in names else "official buy rates")
    if RATE_OFFICIAL_SELL in types:
        phrases.append("official sell rates")
    if RATE_ACCOUNTING in types:
        phrases.append("accounting-approved rates")
    if RATE_SETTLEMENT in types:
        phrases.append("settlement rates")
    if RATE_INDICATIVE in types:
        phrases.append("indicative rates")
    # Preserve provider ids that the disclosure tests look for when a phrase omitted them.
    return "; ".join(phrases)
