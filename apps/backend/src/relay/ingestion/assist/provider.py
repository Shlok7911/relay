"""Provider port for mapping assistance.

A provider proposes mappings. It does not confirm them, write them, or open
a database session. Tests supply a fake. The OpenAI adapter is loaded only
when a caller asks for it.
"""

from dataclasses import dataclass
from typing import Protocol

from relay.ingestion.assist.context import AssistContext
from relay.ingestion.assist.schema import LlmMappingResponse


class ProviderError(Exception):
    """A typed provider failure. The message never includes prompt or completion text."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class MappingCompletion:
    """Parsed proposal plus provider metadata.

    Token counts stay null when the provider omits them. The completion body
    is not retained; only its SHA-256 is.
    """

    response: LlmMappingResponse
    completion_id: str | None
    response_model: str | None
    system_fingerprint: str | None
    service_tier: str | None
    finish_reason: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    completion_sha256: str


class MappingModel(Protocol):
    """One explicit assist call. Importing a provider must not perform it."""

    def complete(self, context: AssistContext) -> MappingCompletion:
        """Return a parsed proposal for this context."""
