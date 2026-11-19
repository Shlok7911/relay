"""Assign a discovered sheet to a canonical entity.

The rank is a review signal. A weak or tied score leaves the sheet
unassigned instead of guessing an entity.
"""

from relay.registry.catalog import get_registry
from relay.registry.names import normalize_name
from relay.registry.types import CanonicalEntity, CanonicalField, Registry
from relay.schemas.mapping import SheetProfile

CLASSIFICATION_MIN_RANK = 0.55
CLASSIFICATION_MIN_MARGIN = 0.08

_SHEET_ALIASES: dict[str, tuple[str, ...]] = {
    "employee": ("employee", "employees", "staff", "personnel"),
    "hr_request": ("hr request", "hr requests"),
    "vendor": ("vendor", "vendors", "supplier", "suppliers"),
    "vendor_ticket": ("vendor ticket", "vendor tickets"),
    "expense_claim": ("expense", "expenses", "expense claim", "expense claims"),
    "approval": ("approval", "approvals"),
    "client": ("client", "clients", "customer", "customers"),
    "client_ticket": ("client ticket", "client tickets"),
    "meeting": ("meeting", "meetings"),
    "feedback": ("feedback",),
    "invoice": ("invoice", "invoices"),
    "payment": ("payment", "payments"),
}


def classify_profile(
    profile: SheetProfile,
    registry: Registry | None = None,
) -> tuple[SheetProfile, float, tuple[str, ...]]:
    active = registry or get_registry()
    headers = tuple(column.source_name for column in profile.columns)
    ranked = [
        (entity, *_score(headers, profile.sheet_name, entity))
        for entity in active.entities
    ]
    ranked.sort(key=lambda item: item[1], reverse=True)
    best_entity, best_rank, best_reasons = ranked[0]
    second_rank = ranked[1][1] if len(ranked) > 1 else 0.0
    primary_matched = _primary_matched(headers, best_entity)
    field_hits = sum(1 for reason in best_reasons if reason.startswith("header matches"))
    confident = (
        best_rank >= CLASSIFICATION_MIN_RANK
        and best_rank - second_rank >= CLASSIFICATION_MIN_MARGIN
        and (primary_matched or field_hits >= 2)
    )
    if not confident:
        explanation = (
            f"left unassigned; best rank {best_rank:.2f} for {best_entity.key}",
            *best_reasons,
        )
        return profile.model_copy(update={"classified_entity": None}), best_rank, explanation
    explanation = (f"classified as {best_entity.key} at rank {best_rank:.2f}", *best_reasons)
    classified = profile.model_copy(update={"classified_entity": best_entity.key})
    return classified, best_rank, explanation


def _score(
    headers: tuple[str, ...],
    sheet_name: str,
    entity: CanonicalEntity,
) -> tuple[float, tuple[str, ...]]:
    header_keys = {normalize_name(header) for header in headers if header.strip()}
    hits: list[CanonicalField] = []
    reasons: list[str] = []
    for field in entity.fields:
        labels = {normalize_name(field.name), *(normalize_name(label) for label in field.synonyms)}
        if header_keys & labels:
            hits.append(field)
            reasons.append(f"header matches {entity.key}.{field.name}")
    name_hit = _sheet_name_matches(sheet_name, entity)
    if name_hit:
        reasons.append(f"sheet name matches {entity.key}")
    if not hits:
        return (0.2 if name_hit else 0.0), tuple(reasons)
    coverage = len(hits) / len(entity.fields)
    required = [field for field in entity.fields if field.required]
    required_hits = sum(1 for field in required if field in hits)
    required_ratio = required_hits / len(required) if required else 1.0
    primary_hit = entity.primary_field() in hits
    rank = 0.35 * coverage + 0.45 * required_ratio
    if primary_hit:
        rank += 0.2
        reasons.append(f"primary identifier {entity.key}.{entity.primary_field().name} matched")
    if name_hit:
        rank += 0.1
    if not primary_hit and not name_hit:
        rank *= 0.5
        reasons.append("primary identifier was not found")
    return min(0.99, rank), tuple(reasons)


def _sheet_name_matches(sheet_name: str, entity: CanonicalEntity) -> bool:
    normalized = normalize_name(sheet_name)
    aliases = _SHEET_ALIASES.get(entity.key, (entity.key,))
    return normalized in {normalize_name(alias) for alias in aliases}


def _primary_matched(headers: tuple[str, ...], entity: CanonicalEntity) -> bool:
    header_keys = {normalize_name(header) for header in headers}
    primary = entity.primary_field()
    labels = {normalize_name(primary.name), *(normalize_name(label) for label in primary.synonyms)}
    return bool(header_keys & labels)
