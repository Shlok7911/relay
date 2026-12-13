"""Failures from the knowledge pipeline.

Messages are safe to show to a user. They do not include document text,
prompts, or provider payloads.
"""


class KnowledgeError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


class KnowledgeConfigError(KnowledgeError):
    """The deployment is missing a provider setting. This is not a bad upload."""
