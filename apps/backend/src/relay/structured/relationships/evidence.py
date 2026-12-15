"""Deterministic relationship evidence. No model calls and no database access."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from relay.structured.semantics import normalize_header

KEY_FAMILIES: dict[str, frozenset[str]] = {
    "employee": frozenset({"employee_id", "employee_ref", "emp_id", "staff_id", "requesting_employee_ref"}),
    "vendor": frozenset({"vendor_id", "supplier_id"}),
    "project": frozenset({"project_id"}),
    "department_id": frozenset({"department_id", "dept_id"}),
    "department_name": frozenset({"department", "department_name", "dept", "dept_name"}),
    "invoice": frozenset({"invoice_reference", "invoice_number", "invoice_id", "invoice_no"}),
    "purchase_order": frozenset({"po_number", "purchase_order_id", "purchase_order_number", "po_id"}),
    "cost_center": frozenset({"cost_center"}),
}

IDENTIFIER_FAMILIES = frozenset(
    {"employee", "vendor", "project", "department_id", "invoice", "purchase_order", "cost_center"}
)

ENTITY_DOMAIN = {
    "employee": "employees",
    "vendor": "vendors",
    "project": "projects",
    "department_id": "departments",
    "department_name": "departments",
    "invoice": "invoices",
    "purchase_order": "purchase_orders",
    "cost_center": "departments",
}

_TEXT = frozenset({"string", "unknown"})
_WHOLE = frozenset({"integer", "string", "unknown"})
_TEMPORAL = frozenset({"date", "datetime"})


@dataclass(frozen=True)
class ColumnSignal:
    source_name: str
    inferred_type: str
    semantic_role: str | None
    suggested_domain: str | None


@dataclass(frozen=True)
class ProfileStats:
    source_rows: int
    target_rows: int
    source_non_null: int
    target_non_null: int
    source_distinct: int
    target_distinct: int
    overlap_count: int

    @property
    def source_unique(self) -> bool:
        return self.source_non_null > 0 and self.source_distinct == self.source_non_null

    @property
    def target_unique(self) -> bool:
        return self.target_non_null > 0 and self.target_distinct == self.target_non_null


@dataclass(frozen=True)
class RelationshipEvidence:
    family: str
    relationship_type: str
    cardinality: str
    discovery_method: str
    confidence: Decimal
    validation_status: str
    fan_out_risk: str
    types_compatible: bool
    referential_coverage: Decimal
    source_null_percentage: Decimal
    target_null_percentage: Decimal
    warnings: tuple[str, ...]
    explanation: str

    @property
    def executable_shape(self) -> bool:
        return (
            self.types_compatible
            and self.cardinality in {"one_to_one", "many_to_one"}
            and self.fan_out_risk != "unsafe"
            and self.validation_status in {"high_confidence_candidate", "needs_review", "approved"}
        )


def family_for(*, source_name: str, semantic_role: str | None) -> str | None:
    """Map a column onto one key family. Ambiguous names match nothing."""

    normalized = normalize_header(source_name)
    matches = [name for name, aliases in KEY_FAMILIES.items() if normalized in aliases]
    if semantic_role:
        role_name = normalize_header(semantic_role)
        role_matches = [name for name, aliases in KEY_FAMILIES.items() if role_name in aliases]
        if len(role_matches) == 1:
            if not matches or role_matches[0] in matches:
                return role_matches[0]
            return None
    if len(matches) == 1:
        return matches[0]
    return None


def types_compatible(left: str, right: str) -> bool:
    if left == "boolean" or right == "boolean":
        return False
    if left == "decimal" or right == "decimal":
        return False
    if left in _TEMPORAL or right in _TEMPORAL:
        return left in _TEMPORAL and right in _TEMPORAL
    if left in _TEXT and right in _TEXT:
        return True
    return left in _WHOLE and right in _WHOLE


def orient_cardinality(*, source_unique: bool, target_unique: bool) -> str:
    if source_unique and target_unique:
        return "one_to_one"
    if not source_unique and target_unique:
        return "many_to_one"
    if source_unique and not target_unique:
        return "one_to_many"
    return "many_to_many"


def _ratio(numerator: int, denominator: int) -> Decimal:
    if denominator <= 0:
        return Decimal("0")
    return (Decimal(numerator) / Decimal(denominator)).quantize(Decimal("0.0001"))


def _clamp(score: Decimal) -> Decimal:
    if score < 0:
        return Decimal("0.0000")
    if score > 1:
        return Decimal("1.0000")
    return score.quantize(Decimal("0.0001"))


def build_evidence(
    *,
    family: str,
    source: ColumnSignal,
    target: ColumnSignal,
    stats: ProfileStats,
    semantic_roles_match: bool,
) -> RelationshipEvidence:
    """Score one oriented pair. The source side is the prospective many side."""

    compatible = types_compatible(source.inferred_type, target.inferred_type)
    cardinality = orient_cardinality(source_unique=stats.source_unique, target_unique=stats.target_unique)
    coverage = _ratio(stats.overlap_count, stats.source_distinct)
    source_null = _ratio(stats.source_rows - stats.source_non_null, stats.source_rows)
    target_null = _ratio(stats.target_rows - stats.target_non_null, stats.target_rows)
    domain = ENTITY_DOMAIN.get(family)
    both_own = bool(domain) and source.suggested_domain == domain and target.suggested_domain == domain

    score = Decimal("0")
    if family:
        score += Decimal("0.35")
    if compatible:
        score += Decimal("0.15")
    else:
        score -= Decimal("0.50")
    if cardinality == "one_to_one":
        score += Decimal("0.20")
    elif cardinality == "many_to_one":
        score += Decimal("0.15")
    elif cardinality == "one_to_many":
        score += Decimal("0.05")
    else:
        score -= Decimal("0.30")
    if coverage >= Decimal("0.95"):
        score += Decimal("0.25")
    elif coverage >= Decimal("0.80"):
        score += Decimal("0.15")
    elif coverage >= Decimal("0.50"):
        score += Decimal("0.05")
    else:
        score -= Decimal("0.25")
    if both_own:
        score -= Decimal("0.15")
    confidence = _clamp(score)

    warnings: list[str] = []
    if not compatible:
        warnings.append(
            f"Types {source.inferred_type} and {target.inferred_type} are not compatible join-key types."
        )
        status, risk = "rejected", "unsafe"
    elif stats.overlap_count <= 0:
        warnings.append("The columns have no non-null values in common.")
        status, risk = "rejected", "unsafe"
    elif cardinality == "many_to_many":
        warnings.append(
            "Both columns repeat values. A many-to-many join can multiply financial amounts and is not executable."
        )
        status, risk = "rejected", "unsafe"
    elif coverage < Decimal("0.05"):
        warnings.append("Fewer than 5 percent of source keys appear on the target.")
        status, risk = "rejected", "unsafe"
    else:
        risk = "none" if cardinality == "one_to_one" else "controlled"
        if source_null > 0:
            warnings.append(
                f"Source null rate is {source_null:.2%}. Blank keys are excluded from the join and disclosed."
            )
        if target_null > 0:
            warnings.append(f"Target null rate is {target_null:.2%}.")
        if coverage < 1:
            warnings.append(
                f"Referential coverage is {coverage:.2%}. "
                f"{stats.source_distinct - stats.overlap_count} distinct source key(s) have no target row."
            )
        if not stats.target_unique:
            warnings.append("The target key is not unique, so this direction can fan out.")
        if both_own:
            warnings.append(
                "Both datasets look like the same kind of entity. Overlap alone does not prove they are the same record."
            )
        if (
            confidence >= Decimal("0.75")
            and coverage >= Decimal("0.80")
            and cardinality in {"one_to_one", "many_to_one"}
            and not both_own
        ):
            status = "high_confidence_candidate"
        else:
            status = "needs_review"

    if cardinality == "many_to_one":
        relationship_type = "primary_to_foreign"
    else:
        relationship_type = "business_key"
    if family not in IDENTIFIER_FAMILIES:
        relationship_type = "business_key"

    method = "semantic_role" if semantic_roles_match else "column_alias"
    explanation = (
        f"{source.source_name} to {target.source_name} ({family}) is {cardinality.replace('_', '-')} "
        f"with confidence {confidence} and referential coverage {coverage:.2%}. "
        + (" ".join(warnings) if warnings else "Key overlap and types support a reviewable candidate.")
        + " Discovery does not approve this relationship for execution."
    )
    return RelationshipEvidence(
        family=family,
        relationship_type=relationship_type,
        cardinality=cardinality,
        discovery_method=method,
        confidence=confidence,
        validation_status=status,
        fan_out_risk=risk,
        types_compatible=compatible,
        referential_coverage=coverage,
        source_null_percentage=source_null,
        target_null_percentage=target_null,
        warnings=tuple(warnings),
        explanation=explanation,
    )
