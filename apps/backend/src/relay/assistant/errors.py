"""Failures from unified-assistant routing and orchestration.

Messages are safe to show to a user. They do not include document text,
prompts, dataset rows, or provider payloads.
"""


class AssistantError(Exception):
    def __init__(self, code: str, message: str, *, status_code: int | None = None) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)
