from fastapi import APIRouter, Depends, Header
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.agent.conversation_service import AgentConversationService
from app.agent.gemini_service import GeminiService
from app.agent.mcp_client import MCPToolClient
from app.config import get_settings
from app.core.security import get_current_user
from app.database import get_db
from app.models.user import User
from app.schemas.chat import ChatRequest, ChatResponse
import json


router = APIRouter(prefix="/api", tags=["chat"])
bearer_scheme = HTTPBearer(auto_error=True)


@router.post("/chat", response_model=ChatResponse)
async def chat(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    eval_trace: bool = Header(default=False, alias="X-Eval-Trace"),
) -> ChatResponse:
    settings = get_settings()
    gemini = GeminiService(
        api_key=settings.gemini_api_key,
        api_keys=settings.resolved_gemini_api_keys,
        model=settings.gemini_model,
    )
    mcp = MCPToolClient(settings.resolved_mcp_url)
    service = AgentConversationService(
        db=db,
        user=user,
        bearer_token=credentials.credentials,
        gemini=gemini,
        mcp=mcp,
        eval_trace_enabled=eval_trace,
    )
    response = await service.process(payload.message, payload.conversation_id)
    if eval_trace:
        response.tool_trace = service.tool_trace
        response.usage_metadata = gemini.usage_snapshot()
    return response


@router.post("/chat/stream")
async def chat_stream(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    eval_trace: bool = Header(default=False, alias="X-Eval-Trace"),
):
    settings = get_settings()
    gemini = GeminiService(
        api_key=settings.gemini_api_key,
        api_keys=settings.resolved_gemini_api_keys,
        model=settings.gemini_model,
    )
    mcp = MCPToolClient(settings.resolved_mcp_url)
    service = AgentConversationService(
        db=db,
        user=user,
        bearer_token=credentials.credentials,
        gemini=gemini,
        mcp=mcp,
        eval_trace_enabled=eval_trace,
    )

    async def event_stream():
        async for event in service.process_stream(
            payload.message,
            payload.conversation_id,
        ):
            event_type = event.pop("type", "meta")
            if eval_trace and event_type == "meta":
                event["tool_trace"] = service.tool_trace
                event["usage_metadata"] = gemini.usage_snapshot()
            yield f"event: {event_type}\n"
            yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
        yield "event: done\ndata: {}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
