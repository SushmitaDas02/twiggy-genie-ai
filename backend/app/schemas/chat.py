from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    conversation_id: str | None = Field(default=None, min_length=1, max_length=36)
    message: str = Field(min_length=1, max_length=4_000)


class ToolTrace(BaseModel):
    sequence: int = Field(ge=1)
    tool_name: str
    arguments: dict[str, Any]
    status: Literal["success", "tool_error", "transport_error"]
    result_summary: dict[str, Any] | None = None
    result: Any | None = None
    error: str | None = None
    duration_ms: int = Field(ge=0)


class ChatResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    conversation_id: str
    response: str
    confirmation_required: bool = False
    requires_high_value_approval: bool = False
    standard_confirmed: bool = False
    high_value_confirmed: bool = False
    requested_max_total: int | None = None
    cart: dict[str, Any] | None = None
    order: dict[str, Any] | None = None
    pending_confirmation_expires_at: datetime | None = None
    tool_traces: list[ToolTrace] = Field(default_factory=list)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
