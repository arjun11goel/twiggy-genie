from typing import Any


class CommerceError(Exception):
    """A rule was broken. The code is stable, so clients and tests can rely on it."""

    def __init__(self, code: str, message: str, status: int = 409, **details: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}
