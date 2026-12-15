"""Explicit FX failures. Callers must surface these; they are never silent."""


class FxError(Exception):
    def __init__(self, code: str, message: str, *, decision=None) -> None:
        self.code = code
        self.message = message
        self.decision = decision
        super().__init__(message)
