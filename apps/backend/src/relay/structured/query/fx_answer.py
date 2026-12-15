"""Apply stored reference rates after a source-currency query has executed.

The compiler and executor are unchanged. Original amounts stay on the result
until this layer multiplies them by a validated rate.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal

from relay.fx.convert import MAX_LOOKBACK_DAYS, ROUNDING_POLICY, RateBook, convert_amount, quantize_money
from relay.fx.errors import FxError
from relay.fx.policy import RatePolicy
from relay.fx.valuation import (
    ACCEPTED_OUTCOMES,
    PRIVILEGED_PURPOSES,
    accept_rate,
    classify_fx_error,
    success_disclosure,
)
from relay.schemas.structured_query import (
    ConversionProvenanceView,
    OriginalCurrencyBreakdownView,
    ResultColumnView,
    ValuationOutcomeView,
)
from relay.structured.query.extremes import _number


def as_of_date(row: dict, binding, *, fallback_end: date | None) -> date | None:
    raw = row.get("fx_date") or row.get("period")
    if raw is not None:
        text = str(raw).strip()
        if len(text) >= 10:
            try:
                return date.fromisoformat(text[:10])
            except ValueError:
                pass
        parsed = _period_end(text)
        if parsed is not None:
            return parsed
    year = row.get("period_year")
    quarter = row.get("period_quarter")
    if year is not None and quarter is not None:
        return _quarter_end(int(year), _quarter_number(str(quarter)))
    if year is not None:
        return date(int(year), 12, 31)
    if binding.date_column is None and fallback_end is not None:
        return fallback_end
    return None


def valuation_from_decision(decision) -> ValuationOutcomeView:
    return ValuationOutcomeView(
        outcome=decision.outcome,
        purpose=decision.purpose,
        indicative=decision.indicative,
        derived=decision.derived,
        direct=decision.direct,
        suitable=decision.suitable,
        rate_types=list(decision.rate_types),
        providers=list(decision.providers),
        missing=decision.missing,
    )


def convert_executed_rows(
    rows: list[dict],
    understanding,
    binding,
    book: RateBook,
    *,
    today: date,
    allow_refresh: bool = True,
    policy: RatePolicy | None = None,
) -> tuple[list[dict], list[ResultColumnView], ConversionProvenanceView, str, int]:
    target = understanding.reporting_currency
    mode = understanding.conversion_mode or "historical"
    rules = policy if policy is not None else RatePolicy()
    purpose = getattr(understanding, "valuation_purpose", None) or rules.default_purpose
    if not target:
        raise FxError("reporting_currency_required", "A reporting currency is required to convert amounts.")
    if mode == "current" and understanding.period_start is not None:
        raise FxError(
            "mixed_conversion_modes",
            "That question mixes a historical period with a current-rate conversion. "
            "Say whether I should convert each transaction on its own date, or convert a total using today's reference rate.",
        )
    grouped: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal("0"))
    original: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    converted_by_source: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    missing: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    missing_reasons: dict[str, str] = {}
    missing_rows: dict[str, int] = defaultdict(int)
    converted_rows: dict[str, int] = defaultdict(int)
    source_rows: dict[str, int] = defaultdict(int)
    currency_provider: dict[str, str] = {}
    observations: list[date] = []
    providers: set[str] = set()
    selections: set[str] = set()
    rate_types: set[str] = set()
    derived_any = False
    indicative_any = mode == "current"
    source_row_count = 0
    converted_row_count = 0
    excluded_rows = 0
    for row in rows:
        count = _row_count(row)
        amount = _number(row.get("total_amount") if "total_amount" in row else row.get("amount"))
        if amount is None:
            continue
        source_row_count += count
        currency = _currency_of(row, binding)
        if currency == "Not recorded":
            missing[""] += amount
            missing_rows[""] += count
            missing_reasons[""] = "Source currency is not recorded, so the amount was not converted."
            excluded_rows += count
            continue
        original[currency] += amount
        source_rows[currency] += count
        as_of = today if mode == "current" else as_of_date(row, binding, fallback_end=understanding.period_end)
        if as_of is None:
            missing[currency] += amount
            missing_rows[currency] += count
            missing_reasons[currency] = "No applicable financial date is available for historical conversion."
            excluded_rows += count
            continue
        try:
            converted = convert_amount(
                amount,
                currency,
                target,
                mode=mode,
                book=book,
                as_of=as_of if mode == "historical" else None,
                today=today,
                allow_refresh=allow_refresh,
                round_result=False,
            )
        except FxError as exc:
            if purpose in PRIVILEGED_PURPOSES:
                decision = classify_fx_error(exc, purpose, rules)
                raise FxError(decision.outcome, decision.message, decision=decision) from exc
            missing[currency] += amount
            missing_rows[currency] += count
            missing_reasons[currency] = exc.message
            excluded_rows += count
            continue
        decision = accept_rate(
            purpose=purpose,
            policy=rules,
            mode=mode,
            rate_type=converted.rate_type,
            provider=converted.provider,
            derived=converted.derived,
            observation_date=converted.observation_date,
            as_of=as_of if mode == "historical" else None,
        )
        if decision.outcome not in ACCEPTED_OUTCOMES:
            if purpose in PRIVILEGED_PURPOSES:
                raise FxError(decision.outcome, decision.message, decision=decision)
            missing[currency] += amount
            missing_rows[currency] += count
            missing_reasons[currency] = decision.message
            excluded_rows += count
            continue
        period = _period_of(row) if understanding.grain else ""
        if understanding.grain and not period:
            period = _period_of(row)
        group = _group_of(row)
        grouped[(period, group, target)] += converted.converted_amount
        converted_by_source[currency] += converted.converted_amount
        converted_rows[currency] += count
        converted_row_count += count
        observations.append(converted.observation_date)
        providers.add(converted.provider)
        selections.add(converted.selection)
        rate_types.add(converted.rate_type)
        derived_any = derived_any or converted.derived
        indicative_any = indicative_any or decision.indicative
        currency_provider[currency] = converted.provider
    result_rows: list[dict] = []
    for (period, group, currency), total in sorted(grouped.items()):
        result_rows.append(
            {
                "period": period,
                "group": group,
                "department": group,
                "currency_code": currency,
                "total_amount": format(quantize_money(total, target), "f"),
                "reporting_currency": target,
            }
        )
    columns = [
        ResultColumnView(key="period", label="Period", data_type="string"),
        ResultColumnView(key="group", label="Group", data_type="string"),
        ResultColumnView(key="currency_code", label="Reporting currency", data_type="string"),
        ResultColumnView(key="total_amount", label="Converted amount", data_type="decimal", is_aggregation=True),
    ]
    if not understanding.grain:
        columns = [item for item in columns if item.key != "period"]
        for row in result_rows:
            row.pop("period", None)
    if not understanding.group_by:
        columns = [item for item in columns if item.key != "group"]
    breakdown = []
    for code in sorted(set(original) | set(missing)):
        if not code:
            breakdown.append(
                OriginalCurrencyBreakdownView(
                    currency="Not recorded",
                    original_amount=format(quantize_money(missing[""], target), "f"),
                    converted_amount=None,
                    excluded=True,
                    limitation=missing_reasons.get(""),
                    source_rows=missing_rows[""],
                )
            )
            continue
        converted_value = converted_by_source.get(code)
        limitation = missing_reasons.get(code)
        if code in missing and converted_value is not None:
            excluded_amount = format(quantize_money(missing[code], code), "f")
            limitation = (
                f"{limitation} Excluded original amount {code} {excluded_amount} was left out of the converted total."
            )
        breakdown.append(
            OriginalCurrencyBreakdownView(
                currency=code,
                original_amount=format(quantize_money(original.get(code, missing.get(code, Decimal(0))), code), "f"),
                converted_amount=None if converted_value is None else format(quantize_money(converted_value, target), "f"),
                excluded=converted_value is None,
                limitation=limitation,
                provider=currency_provider.get(code),
                source_rows=source_rows.get(code, missing_rows.get(code, 0)),
            )
        )
    named = sorted(provider for provider in providers if provider and provider != "identity")
    provider_label = ", ".join(named) if named else ("identity" if providers else "frankfurter")
    named_types = sorted(rate_type for rate_type in rate_types if rate_type and rate_type != "identity")
    rate_type_label = ", ".join(named_types) if named_types else "reference"
    if "fallback" in selections:
        selection_policy = "configured_fallback"
    elif "coverage" in selections:
        selection_policy = "currency_coverage"
    else:
        selection_policy = "preferred_provider"
    complete = source_row_count > 0 and excluded_rows == 0 and converted_row_count == source_row_count
    provenance = ConversionProvenanceView(
        mode=mode,  # type: ignore[arg-type]
        target_currency=target,
        provider=provider_label,
        rate_type=rate_type_label,
        rounding_policy=ROUNDING_POLICY,
        date_basis=binding.date_column.source_name if binding.date_column is not None else _date_basis(binding),
        observation_start=min(observations) if observations else None,
        observation_end=max(observations) if observations else None,
        used_workspace_default=understanding.reporting_origin == "workspace_default",
        original_breakdown=breakdown,
        missing_rate_currencies=sorted(code for code in missing if code),
        lookback_days=MAX_LOOKBACK_DAYS,
        source_row_count=source_row_count,
        converted_row_count=converted_row_count,
        excluded_row_count=excluded_rows,
        providers=named,
        complete=complete,
        fallback_used="fallback" in selections,
        selection_policy=selection_policy,
        valuation_purpose=purpose,
        suitability="approved_with_disclosure" if converted_row_count else "provider_unavailable",
        indicative=indicative_any and converted_row_count > 0,
        derived=derived_any,
        direct=not derived_any,
        suitable_for_purpose=converted_row_count > 0,
    )
    answer = render_conversion_answer(understanding, binding, result_rows, provenance, target)
    return result_rows, columns, provenance, answer, excluded_rows


def valuation_from_provenance(provenance: ConversionProvenanceView) -> ValuationOutcomeView:
    return ValuationOutcomeView(
        outcome=provenance.suitability,
        purpose=provenance.valuation_purpose,
        indicative=provenance.indicative,
        derived=provenance.derived,
        direct=provenance.direct,
        suitable=provenance.suitable_for_purpose,
        rate_types=[part.strip() for part in provenance.rate_type.split(",") if part.strip()],
        providers=list(provenance.providers),
        missing="",
    )


def render_conversion_answer(
    understanding,
    binding,
    rows: list[dict],
    provenance: ConversionProvenanceView,
    target: str,
) -> str:
    source = f"{binding.dataset_label} version {binding.table.version_number}"
    if not rows and provenance.missing_rate_currencies:
        missing = ", ".join(provenance.missing_rate_currencies)
        return (
            f"I could not convert {binding.label} into {target} because no valid Frankfurter reference rate "
            f"was available for {missing} within a {MAX_LOOKBACK_DAYS}-day lookback. "
            "No later or substitute rate was used. Source amounts were left unchanged."
        )
    bits = []
    for row in rows:
        amount = row.get("total_amount")
        label = " ".join(part for part in (row.get("period"), row.get("group")) if part)
        bits.append(f"{label + ': ' if label else ''}{target} {amount}")
    rendered = "; ".join(bits) if bits else f"{target} 0.00"
    mode_label = (
        "historical daily reference rates"
        if provenance.mode == "historical"
        else "the latest available reference rate (indicative current equivalent, not historical expenditure)"
    )
    default_note = (
        f" The workspace default reporting currency {target} was used because no currency was requested."
        if provenance.used_workspace_default
        else ""
    )
    breakdown_lines = []
    for item in provenance.original_breakdown:
        extra = " (excluded from the converted total)" if item.excluded else ""
        converted = f", converted {target} {item.converted_amount}" if item.converted_amount else ""
        breakdown_lines.append(f"{item.currency} {item.original_amount}{converted}{extra}")
    missing_lines = []
    for item in provenance.original_breakdown:
        if item.limitation:
            missing_lines.append(f"{item.currency}: {item.limitation}")
    grouping = []
    if understanding.grain:
        grouping.append(f"transaction {understanding.grain}" if understanding.grain != "quarter" else "quarter")
    if "department" in understanding.group_by:
        grouping.append("department")
    group_note = f" grouped by {' and '.join(grouping)};" if grouping else ""
    filter_note = ""
    for item in understanding.filters:
        if item.kind == "department" and item.value:
            filter_note = f" {item.value} filter applied;"
            break
    fx_block = (
        f" Methodology: source {source}; date basis {provenance.date_basis or 'not applicable'}; "
        f"conversion {mode_label};{group_note}{filter_note} provider {provenance.provider}; rate type {provenance.rate_type} "
        f"(not a settlement or accounting rate); reporting currency {target}; "
        "original currency amounts were converted individually before aggregation; "
        f"monetary results rounded {provenance.rounding_policy} to the currency minor unit."
        f"{default_note}{_provider_note(provenance)}"
    )
    original = " Original currency breakdown: " + "; ".join(breakdown_lines) + "." if breakdown_lines else ""
    limits = " FX limitations: " + " ".join(missing_lines) if missing_lines else ""
    scoped = binding.label.capitalize()
    for item in understanding.filters:
        if item.kind == "department" and item.value:
            scoped = f"{item.value} {binding.label}"
            break
    completeness = _completeness_sentence(provenance, target)
    disclosure = success_disclosure(
        provenance.valuation_purpose,
        indicative=provenance.indicative,
        derived=provenance.derived,
        rate_types=tuple(part.strip() for part in provenance.rate_type.split(",") if part.strip()),
        providers=tuple(provenance.providers),
    )
    if provenance.mode == "current":
        prefix = f"Indicative current equivalent: {rendered}."
    elif provenance.complete:
        prefix = f"Converted {target} total for {scoped} was {rendered}."
    else:
        prefix = (
            f"Partial converted {target} total for {scoped} was {rendered}. "
            "This is not the complete expenditure total."
        )
    observed = ""
    if provenance.observation_start is not None:
        start = provenance.observation_start.isoformat()
        end = provenance.observation_end.isoformat() if provenance.observation_end is not None else start
        observed = f" Observation dates {start} to {end}." if end != start else f" Observation date {start}."
    return prefix + completeness + disclosure + observed + fx_block + original + limits


def render_spot_answer(converted, *, source_amount: Decimal, purpose: str = "informational") -> str:
    kind = "official buy" if converted.rate_type == "official_buy" else converted.rate_type
    disclosure = success_disclosure(
        purpose,
        indicative=True,
        derived=bool(getattr(converted, "derived", False)),
        rate_types=(converted.rate_type,),
        providers=(converted.provider,),
    )
    return (
        f"Indicative current equivalent: {converted.target_currency} {converted.converted_amount} "
        f"for {converted.original_currency} {source_amount}. "
        f"This uses the {converted.provider} {kind} rate of {converted.rate} "
        f"on {converted.observation_date.isoformat()}, not a settlement or accounting rate, "
        "and not historical expenditure. "
        f"Rounded {converted.rounding_policy} to the {converted.target_currency} minor unit. "
        "Completeness: the stated amount was converted."
        f"{disclosure}"
    )


def _completeness_sentence(provenance: ConversionProvenanceView, target: str) -> str:
    if provenance.complete:
        return (
            f" Completeness: all {provenance.source_row_count} source rows were converted to {target}. "
            f"Converted rows {provenance.converted_row_count}. Excluded rows 0."
        )
    return (
        " Completeness: partial converted total, not complete expenditure. "
        f"Source rows {provenance.source_row_count}; converted rows {provenance.converted_row_count}; "
        f"excluded rows {provenance.excluded_row_count}. Missing rates were not treated as zero."
    )


def _provider_note(provenance: ConversionProvenanceView) -> str:
    if provenance.fallback_used:
        return (
            " Provider selection: a configured fallback was used after the preferred provider "
            "had no rate. The fallback is disclosed and does not replace the other provider's stored observations."
        )
    if len(provenance.providers) > 1:
        names = ", ".join(provenance.providers)
        return (
            f" Provider selection: more than one provider contributed ({names}). "
            "Each source currency used one provider. Observations were not blended or overwritten."
        )
    if "qcb" in provenance.providers:
        return (
            " Provider selection: Qatar Central Bank published buy rates were used for QAR. "
            "Frankfurter does not publish QAR. This is coverage routing, not a silent substitution."
        )
    return " Provider selection: the preferred provider was used."


def _row_count(row: dict) -> int:
    raw = row.get("source_row_count")
    if raw is None:
        return 1
    try:
        count = int(raw)
    except (TypeError, ValueError):
        return 1
    return count if count > 0 else 1


def _period_end(text: str) -> date | None:
    cleaned = text.strip().upper().replace(" ", "")
    if len(cleaned) == 7 and cleaned[4] == "-" and cleaned[5] == "Q":
        try:
            return _quarter_end(int(cleaned[:4]), int(cleaned[6]))
        except ValueError:
            return None
    if "Q" in cleaned and len(cleaned) >= 6:
        year = "".join(ch for ch in cleaned if ch.isdigit())[:4]
        quarter = cleaned.split("Q")[-1][:1]
        if year.isdigit() and quarter.isdigit():
            return _quarter_end(int(year), int(quarter))
    if len(cleaned) == 4 and cleaned.isdigit():
        return date(int(cleaned), 12, 31)
    return None


def _quarter_end(year: int, quarter: int) -> date:
    month = quarter * 3
    return date(year, month, calendar.monthrange(year, month)[1])


def _quarter_number(value: str) -> int:
    digits = "".join(ch for ch in value if ch.isdigit())
    return int(digits or "0")


def _date_basis(binding) -> str:
    parts = [column.source_name for column in (binding.period_year, binding.period_quarter) if column is not None]
    return "/".join(parts) if parts else "not recorded"


def _currency_of(row: dict, binding) -> str:
    raw = row.get("currency_code")
    if raw is not None and str(raw).strip():
        return str(raw).strip().upper()
    if binding.fixed_currency:
        return binding.fixed_currency
    return "Not recorded"


def _period_of(row: dict) -> str:
    period = row.get("period")
    if period is not None and str(period).strip():
        return str(period).strip()
    year = row.get("period_year")
    quarter = row.get("period_quarter")
    if year is not None and quarter is not None:
        return f"{year} {quarter}".strip()
    if year is not None:
        return str(year)
    return ""


def _group_of(row: dict) -> str:
    parts = []
    for key in ("department", "vendor", "payment_status", "group"):
        value = row.get(key)
        if value is not None and str(value).strip():
            parts.append(str(value).strip())
            break
    return " ".join(parts)
