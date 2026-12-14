"""The provider contract the pipeline depends on (FR-PRV-01, spec 0002 AC-5)."""

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

DETAIL_MAX_CHARACTERS = 500

ProviderFailureReason = Literal[
    "confidential_refused",
    "unknown_provider",
    "provider_disabled",
    "api_key_missing",
    "bad_request",
    "auth_failed",
    "no_credits",
    "refused",
    "model_not_found",
    "bad_response",
    "truncated",
    "unavailable",
]


class ProviderError(Exception):
    """One error type with a reason code. `detail` never holds the key, transcript or reply text (R7, NFR-08)."""

    def __init__(self, reason: ProviderFailureReason, detail: str, status_code: int | None = None) -> None:
        self.reason = reason
        self.detail = detail[:DETAIL_MAX_CHARACTERS]
        self.status_code = status_code
        super().__init__(f"{reason}: {self.detail}")


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # No "system" role: spec 0002 AC-7 sends the whole prompt as one user message.
    role: Literal["user", "assistant"]
    content: str


class Completion(BaseModel):
    """One provider reply plus the run facts that go into `Summary` (R8)."""

    model_config = ConfigDict(extra="forbid")

    text: str
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: float | None


class Provider(Protocol):
    name: str
    is_local: bool
    context_tokens: int
    max_output_tokens: int

    def complete(self, messages: list[Message], *, json_schema: dict, max_tokens: int) -> Completion: ...
