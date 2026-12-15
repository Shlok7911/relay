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


class AssistRunStatus(str, Enum):
    COMPLETED = "completed"
    FALLBACK = "fallback"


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


class LinkStatus(str, Enum):
    RESOLVED = "resolved"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    EMPTY = "empty"
    TARGET_ABSENT = "target_absent"


class ResolutionScope(str, Enum):
    DATASET = "dataset"


class IssueOrigin(str, Enum):
    RELATIONSHIP_RESOLUTION = "relationship_resolution"
    INGESTION = "ingestion"


class RelationshipDefinitionRole(str, Enum):
    DIRECT = "direct"
    MANY_TO_MANY = "many_to_many"
    JUNCTION_FK = "junction_fk"


class RelationshipCardinality(str, Enum):
    ONE_TO_ONE = "one_to_one"
    MANY_TO_ONE = "many_to_one"
    ONE_TO_MANY = "one_to_many"
    MANY_TO_MANY = "many_to_many"


class RelationshipDefinitionStatus(str, Enum):
    SUGGESTED = "suggested"
    TRUSTED = "trusted"
    APPROVED = "approved"
    REJECTED = "rejected"


class RelationshipDefinitionOrigin(str, Enum):
    REGISTRY = "registry"
    PROFILE = "profile"
    USER = "user"


class RelationshipConfirmation(str, Enum):
    SYSTEM = "system"
    USER = "user"


class RelationshipDangling(str, Enum):
    ERROR = "error"
    WARNING = "warning"


class DocumentStatus(str, Enum):
    """Knowledge-document lifecycle. Processing finishes before the upload response."""

    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class StructuredDatasetStatus(str, Enum):
    """Structured-dataset version lifecycle. The upload response returns the final state."""

    PROCESSING = "processing"
    PROFILING = "profiling"
    VALIDATING = "validating"
    READY = "ready"
    FAILED = "failed"


class StructuredFileType(str, Enum):
    CSV = "csv"
    XLSX = "xlsx"


class InferredDataType(str, Enum):
    STRING = "string"
    INTEGER = "integer"
    DECIMAL = "decimal"
    BOOLEAN = "boolean"
    DATE = "date"
    DATETIME = "datetime"
    UNKNOWN = "unknown"


class SemanticOrigin(str, Enum):
    SYSTEM = "system"
    USER = "user"
    UNRESOLVED = "unresolved"


class CurrencyProvenance(str, Enum):
    SOURCE_COLUMN = "source_column"
    MANUAL_ADMIN = "manual_admin"
    INTEGRATION = "integration"


class ColumnValidationStatus(str, Enum):
    INFERRED = "inferred"
    CONFIRMED = "confirmed"
    UNRESOLVED = "unresolved"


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
