"""Values stored on ingestion metadata rows."""

from enum import Enum

from sqlalchemy import Enum as SqlEnum


class ImportJobStatus(str, Enum):
    """Job lifecycle. ``committing`` is the workspace write lock."""

    RECEIVED = "received"
    NEEDS_REVIEW = "needs_review"
    CONFIRMED = "confirmed"
    COMMITTING = "committing"
    COMMITTED = "committed"
    FAILED = "failed"


class MappingProfileStatus(str, Enum):
    DRAFT = "draft"
    ACTIVE = "active"


class FieldDisposition(str, Enum):
    MAP = "map"
    CUSTOM = "custom"
    IGNORE = "ignore"


class MappingOrigin(str, Enum):
    SYNONYM = "synonym"
    PROFILE = "profile"
    LLM = "llm"
    HUMAN = "human"


class PreviewAction(str, Enum):
    INSERT = "insert"
    UPDATE = "update"
    UNCHANGED = "unchanged"
    REJECT = "reject"


class RowOutcome(str, Enum):
    VALID = "valid"
    WARNING = "warning"
    ERROR = "error"


class IssueSeverity(str, Enum):
    ERROR = "error"
    WARNING = "warning"


class ProvenanceAction(str, Enum):
    INSERT = "insert"
    UPDATE = "update"
    UNCHANGED = "unchanged"


class CandidateKind(str, Enum):
    IDENTIFIER_REFERENCE = "identifier_reference"


def value_enum(enum_cls: type[Enum], name: str) -> SqlEnum:
    """Persist enum values in a varchar check constraint, not a native PG type."""

    return SqlEnum(
        enum_cls,
        name=name,
        native_enum=False,
        validate_strings=True,
        length=32,
        values_callable=lambda members: [member.value for member in members],
    )
