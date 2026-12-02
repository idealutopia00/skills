from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal

ErrorCode = Literal[
    "read_only_blocked",
    "cua_unavailable",
    "phone_unreachable",
    "auth_required",
    "background_unavailable",
    "app_not_found",
    "reply_timeout",
    "ui_navigation_failed",
    "invalid_arguments",
]

ExtractionMethod = Literal["clipboard", "ocr_fallback"]
OutputFormat = Literal["markdown", "json"]


@dataclass(frozen=True)
class QuerySpec:
    label: str
    prompt: str
    input_ascii: str | None = None


@dataclass(frozen=True)
class QueryResult:
    label: str
    prompt: str
    reply: str
    extraction_method: ExtractionMethod
    retrieved_at: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


class SkillError(Exception):
    def __init__(self, code: ErrorCode, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.code: ErrorCode = code
        self.message: str = message
        self.hint: str | None = hint

    def to_dict(self) -> dict[str, str]:
        payload: dict[str, str] = {"code": self.code, "message": self.message}
        if self.hint:
            payload["hint"] = self.hint
        return payload
