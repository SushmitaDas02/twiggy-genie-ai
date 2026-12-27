import json

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.agent.conversation import redact_sensitive_value
from app.agent.errors import (
    AgentError,
    ConversationNotFoundError,
    ConfirmationEncryptionError,
    GeminiAPIError,
    GeminiConfigurationError,
    GeminiMalformedResponseError,
    GeminiTimeoutError,
    MCPClientError,
    MCPToolError,
)
from app.agent.gemini import GeminiProvider
from app.agent.mcp_client import MCPClient
from app.agent.pending import PendingCheckoutEncryption, PendingCheckoutStore
from app.agent.service import AgentService
from app.config import get_settings
from app.core.security import get_bearer_token, get_current_user
from app.database import get_db
from app.models.user import User
from app.schemas.chat import ChatRequest, ChatResponse


router = APIRouter(prefix="/api", tags=["chat"])


def _create_agent_service(settings, provider: GeminiProvider) -> AgentService:
    return AgentService(
        gemini=provider,
        mcp_client_factory=lambda token: MCPClient(
            url=settings.mcp_server_url,
            bearer_token=token,
            timeout_seconds=settings.gemini_timeout_seconds,
        ),
        pending_store=PendingCheckoutStore(
            PendingCheckoutEncryption(
                settings.checkout_confirmation_encryption_key
            ),
            claim_lease_seconds=settings.agent_claim_lease_seconds,
        ),
        max_iterations=settings.gemini_max_tool_iterations,
        max_tool_calls=settings.gemini_max_tool_calls,
    )


def _event(event_name: str, data: dict) -> str:
    safe_data = redact_sensitive_value(data)
    encoded = json.dumps(safe_data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event_name}\ndata: {encoded}\n\n"


def _safe_stream_error(exc: Exception) -> dict[str, str]:
    if isinstance(exc, GeminiConfigurationError):
        return {"code": "gemini_unavailable", "message": "Genie is unavailable."}
    if isinstance(exc, ConfirmationEncryptionError):
        return {"code": "checkout_unavailable", "message": "Checkout is unavailable."}
    if isinstance(exc, MCPClientError):
        return {"code": "mcp_unavailable", "message": "Checkout service unavailable."}
    if isinstance(exc, MCPToolError):
        return {"code": "mcp_tool_failed", "message": "The requested tool failed."}
    return {"code": "chat_failed", "message": "Genie could not complete the request."}


@router.post("/chat", response_model=ChatResponse)
async def chat(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    bearer_token: str = Depends(get_bearer_token),
    eval_trace_header: str | None = Header(
        default=None,
        alias="X-Twiggy-Eval",
    ),
) -> ChatResponse:
    settings = get_settings()
    provider = None
    try:
        if settings.checkout_confirmation_encryption_key in {
            settings.jwt_secret_key,
            settings.gemini_api_key,
        }:
            raise ConfirmationEncryptionError(
                "CHECKOUT_CONFIRMATION_ENCRYPTION_KEY must be dedicated"
            )
        provider = GeminiProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
            timeout_seconds=settings.gemini_timeout_seconds,
        )
        service = _create_agent_service(settings, provider)
        return await service.chat(
            db,
            user=user,
            bearer_token=bearer_token,
            conversation_id=payload.conversation_id,
            message=payload.message,
            eval_trace_enabled=(
                eval_trace_header is not None
                and eval_trace_header.strip().casefold() == "true"
            ),
        )
    except GeminiConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except ConfirmationEncryptionError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except GeminiTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=str(exc),
        ) from exc
    except (
        GeminiAPIError,
        GeminiMalformedResponseError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
    except MCPClientError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="MCP upstream unavailable",
        ) from exc
    except MCPToolError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="MCP tool request failed",
        ) from exc
    except AgentError as exc:
        if isinstance(exc, ConversationNotFoundError):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    finally:
        if provider is not None:
            await provider.close()


@router.post("/chat/stream")
async def chat_stream(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    bearer_token: str = Depends(get_bearer_token),
) -> StreamingResponse:
    async def stream_events():
        settings = get_settings()
        provider = None
        try:
            if settings.checkout_confirmation_encryption_key in {
                settings.jwt_secret_key,
                settings.gemini_api_key,
            }:
                raise ConfirmationEncryptionError(
                    "CHECKOUT_CONFIRMATION_ENCRYPTION_KEY must be dedicated"
                )
            provider = GeminiProvider(
                api_key=settings.gemini_api_key,
                model=settings.gemini_model,
                timeout_seconds=settings.gemini_timeout_seconds,
            )
            service = _create_agent_service(settings, provider)
            async for event_name, data in service.stream_chat(
                db,
                user=user,
                bearer_token=bearer_token,
                conversation_id=payload.conversation_id,
                message=payload.message,
            ):
                yield _event(event_name, data)
        except Exception as exc:
            yield _event("error", _safe_stream_error(exc))
        finally:
            if provider is not None:
                await provider.close()

    return StreamingResponse(
        stream_events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
