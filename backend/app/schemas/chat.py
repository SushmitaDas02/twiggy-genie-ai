from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    conversation_id: str | None = Field(default=None, min_length=1, max_length=36)
    message: str = Field(min_length=1, max_length=4000)


class ChatResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    conversation_id: str
    response: str
    confirmation_required: bool = False
    preview: dict | None = None
    cart: dict | None = None
    cart_action: str | None = None
    order: dict | None = None
    orders: dict | None = None
    tool_trace: list[dict] | None = None
    usage_metadata: dict[str, int | str] | None = None
