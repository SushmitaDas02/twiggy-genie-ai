import asyncio
import time
from collections.abc import AsyncIterator, Awaitable
from datetime import datetime
from typing import Any, Callable

from google.genai import types
from sqlalchemy.orm import Session

from app.agent.conversation import (
    ConversationStore,
    StreamingSecretRedactor,
    redact_sensitive_value,
    redact_secrets,
)
from app.agent.errors import (
    AgentError,
    ConfirmationEncryptionError,
    ConversationNotFoundError,
    GeminiAPIError,
    GeminiConfigurationError,
    GeminiMalformedResponseError,
    GeminiTimeoutError,
    MCPClientError,
    MCPToolError,
)
from app.agent.gemini import GeminiProvider, extract_response_parts
from app.agent.mcp_client import MCPClient
from app.agent.pending import PendingCheckoutStore, sanitize_preview
from app.agent.prompts import SYSTEM_INSTRUCTION
from app.services.dietary_rules import is_safe_dietary_rejection
from app.models.user import User
from app.schemas.chat import ChatResponse, ToolTrace
from app.services.confirmation_service import hash_confirmation_id


EXPLICIT_APPROVAL_MESSAGES = {
    "yes, place my order",
    "confirm order",
    "place my order",
}

EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


def is_explicit_confirmation(message: str) -> bool:
    normalized = " ".join(message.strip().casefold().split())
    return normalized in EXPLICIT_APPROVAL_MESSAGES


async def _emit(
    callback: EventCallback | None,
    event: str,
    data: dict[str, Any],
) -> None:
    if callback is not None:
        await callback(event, redact_sensitive_value(data))


def _trace_result_summary(result: Any) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {"result_type": type(result).__name__}

    summary: dict[str, Any] = {}
    for key in (
        "id",
        "status",
        "restaurant_id",
        "restaurant_name",
        "total",
        "subtotal",
        "item_subtotal",
        "delivery_fee",
        "final_total",
        "expires_at",
    ):
        value = result.get(key)
        if isinstance(value, (str, int, float, bool)):
            summary[key] = value
    for key in ("items", "restaurants"):
        value = result.get(key)
        if isinstance(value, list):
            summary[f"{key[:-1]}_count"] = len(value)
    if not summary:
        summary["result_type"] = "object"
        summary["field_count"] = len(result)
    return redact_sensitive_value(summary)


def _stream_error(exc: Exception) -> dict[str, str]:
    if isinstance(exc, ConversationNotFoundError):
        return {"code": "conversation_not_found", "message": "Conversation not found."}
    if isinstance(exc, GeminiTimeoutError):
        return {"code": "gemini_timeout", "message": "Genie timed out. Please retry."}
    if isinstance(exc, GeminiConfigurationError):
        return {"code": "gemini_unavailable", "message": "Genie is unavailable."}
    if isinstance(exc, (GeminiAPIError, GeminiMalformedResponseError)):
        return {"code": "gemini_failed", "message": "Genie could not complete the request."}
    if isinstance(exc, MCPClientError):
        return {"code": "mcp_unavailable", "message": "Checkout service unavailable."}
    if isinstance(exc, MCPToolError):
        return {"code": "mcp_tool_failed", "message": "The requested tool failed."}
    if isinstance(exc, ConfirmationEncryptionError):
        return {"code": "checkout_unavailable", "message": "Checkout is unavailable."}
    return {"code": "chat_failed", "message": "Genie could not complete the request."}


def _parse_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise MCPToolError("Preview expiry is missing")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise MCPToolError("Preview expiry is invalid") from exc


def _history_contents(messages) -> list[types.Content]:
    contents = []
    for message in messages:
        role = "model" if message.role == "assistant" else "user"
        contents.append(
            types.Content(
                role=role,
                parts=[types.Part(text=message.content)],
            )
        )
    return contents


def _function_declarations(tools) -> list[types.FunctionDeclaration]:
    declarations = []
    for tool in tools:
        declarations.append(
            types.FunctionDeclaration(
                name=tool.name,
                description=tool.description or "",
                parameters_json_schema=tool.inputSchema,
                response_json_schema=tool.outputSchema,
            )
        )
    return declarations


class AgentService:
    def __init__(
        self,
        *,
        gemini: GeminiProvider,
        mcp_client_factory: Callable[[str], MCPClient],
        pending_store: PendingCheckoutStore,
        conversation_store: ConversationStore | None = None,
        max_iterations: int = 8,
        max_tool_calls: int = 8,
    ) -> None:
        self._gemini = gemini
        self._mcp_client_factory = mcp_client_factory
        self._pending_store = pending_store
        self._conversation_store = conversation_store or ConversationStore()
        self._max_iterations = max_iterations
        self._max_tool_calls = max_tool_calls

    async def _call_tool_traced(
        self,
        mcp: MCPClient,
        *,
        name: str,
        arguments: dict[str, Any],
        traces: list[ToolTrace],
        event_callback: EventCallback | None,
    ) -> dict[str, Any]:
        sequence = len(traces) + 1
        safe_arguments = redact_sensitive_value(arguments)
        await _emit(
            event_callback,
            "tool_call",
            {
                "sequence": sequence,
                "tool_name": name,
                "arguments": safe_arguments,
            },
        )
        started = time.perf_counter()
        try:
            result = await mcp.call_tool(name, arguments)
        except MCPClientError:
            trace = ToolTrace(
                sequence=sequence,
                tool_name=name,
                arguments=safe_arguments,
                status="transport_error",
                error="MCP transport failed",
                duration_ms=max(0, round((time.perf_counter() - started) * 1000)),
            )
            traces.append(trace)
            await _emit(
                event_callback,
                "tool_result",
                {"trace": trace.model_dump(mode="json")},
            )
            raise
        except MCPToolError:
            trace = ToolTrace(
                sequence=sequence,
                tool_name=name,
                arguments=safe_arguments,
                status="tool_error",
                error="MCP tool request failed",
                duration_ms=max(0, round((time.perf_counter() - started) * 1000)),
            )
            traces.append(trace)
            await _emit(
                event_callback,
                "tool_result",
                {"trace": trace.model_dump(mode="json")},
            )
            raise

        trace = ToolTrace(
            sequence=sequence,
            tool_name=name,
            arguments=safe_arguments,
            status="success",
            result_summary=_trace_result_summary(result),
            duration_ms=max(0, round((time.perf_counter() - started) * 1000)),
        )
        traces.append(trace)
        await _emit(
            event_callback,
            "tool_result",
            {"trace": trace.model_dump(mode="json")},
        )
        return result

    async def stream_chat(
        self,
        db: Session,
        *,
        user: User,
        bearer_token: str,
        conversation_id: str | None,
        message: str,
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        events: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        async def publish(event: str, data: dict[str, Any]) -> None:
            await events.put((event, redact_sensitive_value(data)))

        async def run_chat() -> None:
            try:
                response = await self.chat(
                    db,
                    user=user,
                    bearer_token=bearer_token,
                    conversation_id=conversation_id,
                    message=message,
                    _streaming=True,
                    _event_callback=publish,
                )
                await publish(
                    "message_complete",
                    response.model_dump(mode="json"),
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await publish("error", _stream_error(exc))
            finally:
                events.put_nowait(None)

        task = asyncio.create_task(run_chat())
        try:
            while True:
                event = await events.get()
                if event is None:
                    break
                yield event
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def chat(
        self,
        db: Session,
        *,
        user: User,
        bearer_token: str,
        conversation_id: str | None,
        message: str,
        _streaming: bool = False,
        _event_callback: EventCallback | None = None,
    ) -> ChatResponse:
        try:
            conversation = self._conversation_store.get_or_create(
                db,
                user_id=user.id,
                conversation_id=conversation_id,
            )
        except ValueError as exc:
            raise ConversationNotFoundError("Conversation not found") from exc

        await _emit(
            _event_callback,
            "message_start",
            {"conversation_id": conversation.id},
        )
        self._conversation_store.append_message(
            db,
            conversation_id=conversation.id,
            role="user",
            content=message,
        )

        pending = self._pending_store.get_active(
            db,
            user_id=user.id,
            conversation_id=conversation.id,
            current_address=user.address,
        )
        confirmation_required = pending is not None
        pending_expires_at = pending.expires_at if pending is not None else None
        tool_traces: list[ToolTrace] = []
        tool_outputs: dict[str, Any] = {}
        if pending is not None:
            tool_outputs["order"] = pending.preview_json
        if pending is not None and pending.claim_state == "CLAIMED":
            claim_is_live = self._pending_store.claim_is_live(pending)
            if claim_is_live or not is_explicit_confirmation(message):
                if claim_is_live:
                    assistant_text = (
                        "This checkout is already being processed. "
                        "Please wait briefly before confirming again."
                    )
                else:
                    assistant_text = (
                        "A previous checkout attempt needs safe recovery. "
                        "Confirm this same preview to check whether the order "
                        "already exists."
                    )
                assistant_text = self._conversation_store.append_message(
                    db,
                    conversation_id=conversation.id,
                    role="assistant",
                    content=assistant_text,
                )
                return ChatResponse(
                    conversation_id=conversation.id,
                    response=assistant_text,
                    confirmation_required=True,
                    order=redact_sensitive_value(pending.preview_json),
                    pending_confirmation_expires_at=pending.expires_at,
                )
        if pending is not None and is_explicit_confirmation(message):
            return await self._place_confirmed(
                db,
                user=user,
                bearer_token=bearer_token,
                conversation_id=conversation.id,
                pending=pending,
                traces=tool_traces,
                event_callback=_event_callback,
            )

        history = self._conversation_store.history(
            db,
            conversation_id=conversation.id,
        )
        contents = _history_contents(history)
        tool_failed = False
        dietary_rejection_message: str | None = None
        view_cart_called = False
        tool_call_count = 0
        tool_limit_reached = False

        async with self._mcp_client_factory(bearer_token) as mcp:
            tools = await mcp.discover_tools()
            declarations = _function_declarations(tools)

            for _ in range(self._max_iterations):
                if _streaming:
                    stream_redactor = StreamingSecretRedactor()

                    async def on_text_delta(delta: str) -> None:
                        safe_delta = stream_redactor.push(delta)
                        if safe_delta:
                            await _emit(
                                _event_callback,
                                "assistant_delta",
                                {"text": safe_delta},
                            )

                    response = await self._gemini.generate_stream(
                        contents=contents,
                        declarations=declarations,
                        system_instruction=SYSTEM_INSTRUCTION,
                        on_text_delta=on_text_delta,
                    )
                    final_delta = stream_redactor.finish()
                    if final_delta:
                        await _emit(
                            _event_callback,
                            "assistant_delta",
                            {"text": final_delta},
                        )
                else:
                    response = await self._gemini.generate(
                        contents=contents,
                        declarations=declarations,
                        system_instruction=SYSTEM_INSTRUCTION,
                    )
                text, function_calls = extract_response_parts(response)
                if not function_calls:
                    assistant_text = text or "I couldn't produce a response."
                    break

                model_content = response.candidates[0].content
                contents.append(
                    types.Content.model_validate(
                        redact_sensitive_value(
                            model_content.model_dump(exclude_none=True)
                        )
                    )
                )
                function_response_parts = []
                for function_call in function_calls:
                    tool_call_count += 1
                    if tool_call_count > self._max_tool_calls:
                        tool_limit_reached = True
                        break
                    name = function_call.name or ""
                    arguments = function_call.args or {}
                    try:
                        if name == "place_order":
                            raise MCPToolError(
                                "Explicit confirmation is required before place_order"
                            )
                        if name == "preview_order" and not view_cart_called:
                            raise MCPToolError(
                                "view_cart must be called before preview_order"
                            )
                        result = await self._call_tool_traced(
                            mcp,
                            name=name,
                            arguments=arguments,
                            traces=tool_traces,
                            event_callback=_event_callback,
                        )

                        if name == "view_cart":
                            view_cart_called = True
                            tool_outputs["cart"] = result
                        elif name == "preview_order":
                            confirmation_id = result.get("confirmation_id")
                            if not confirmation_id:
                                raise MCPToolError(
                                    "preview_order returned no confirmation ID"
                                )
                            expires_at = _parse_datetime(result.get("expires_at"))
                            pending = self._pending_store.create(
                                db,
                                user_id=user.id,
                                conversation_id=conversation.id,
                                confirmation_id=confirmation_id,
                                preview=result,
                                expires_at=expires_at,
                            )
                            confirmation_required = True
                            pending_expires_at = pending.expires_at
                            await _emit(
                                _event_callback,
                                "checkout_preview",
                                {"preview": sanitize_preview(result)},
                            )
                            result = sanitize_preview(result)
                            tool_outputs["order"] = result
                        elif name in {"add_to_cart", "remove_from_cart"}:
                            self._pending_store.invalidate_for_conversation(
                                db,
                                user_id=user.id,
                                conversation_id=conversation.id,
                            )
                            confirmation_required = False
                            pending_expires_at = None
                            tool_outputs.pop("order", None)
                            tool_outputs["cart"] = result
                        elif name in {"track_order", "cancel_order"}:
                            tool_outputs["order"] = result

                        function_response = {
                            "output": result,
                        }
                    except AgentError as exc:
                        if (
                            isinstance(exc, MCPToolError)
                            and is_safe_dietary_rejection(str(exc))
                        ):
                            dietary_rejection_message = str(exc)
                        else:
                            tool_failed = True
                        function_response = {
                            "error": redact_secrets(str(exc)),
                        }

                    function_response_parts.append(
                        types.Part(
                            function_response=types.FunctionResponse(
                                id=function_call.id,
                                name=name,
                                response=redact_sensitive_value(
                                    function_response
                                ),
                            )
                        )
                    )

                contents.append(
                    types.Content(
                        role="user",
                        parts=function_response_parts,
                    )
                )
                if tool_limit_reached:
                    break
            else:
                assistant_text = (
                    "I reached the tool-call limit before completing the request."
                )
                tool_failed = True

        if tool_limit_reached:
            assistant_text = (
                "I reached the tool-call limit for this turn. "
                "Please send a shorter request."
            )
            tool_failed = True

        if dietary_rejection_message is not None and not tool_limit_reached:
            alternative = (
                "a vegetarian alternative"
                if user.diet == "veg"
                else "an alternative that fits your profile"
            )
            assistant_text = (
                f"{dietary_rejection_message} I did not add it. "
                f"I can search for {alternative}."
            )
        elif tool_failed and not tool_limit_reached:
            assistant_text = (
                "I couldn't complete that action because an MCP tool failed. "
                "No order was placed or cancelled."
            )

        assistant_text = self._conversation_store.append_message(
            db,
            conversation_id=conversation.id,
            role="assistant",
            content=assistant_text,
        )
        return ChatResponse(
            conversation_id=conversation.id,
            response=assistant_text,
            confirmation_required=confirmation_required,
            cart=redact_sensitive_value(tool_outputs.get("cart")),
            order=redact_sensitive_value(tool_outputs.get("order")),
            pending_confirmation_expires_at=pending_expires_at,
            tool_traces=tool_traces,
        )

    async def _place_confirmed(
        self,
        db: Session,
        *,
        user: User,
        bearer_token: str,
        conversation_id: str,
        pending,
        traces: list[ToolTrace],
        event_callback: EventCallback | None,
    ) -> ChatResponse:
        claim = None
        placement_started = False
        if self._pending_store.claim_is_live(pending):
            assistant_text = (
                "This checkout is already being processed. "
                "Please wait briefly before confirming again."
            )
            assistant_text = self._conversation_store.append_message(
                db,
                conversation_id=conversation_id,
                role="assistant",
                content=assistant_text,
            )
            return ChatResponse(
                conversation_id=conversation_id,
                response=assistant_text,
                confirmation_required=True,
                order=redact_sensitive_value(pending.preview_json),
                pending_confirmation_expires_at=pending.expires_at,
                tool_traces=traces,
            )
        try:
            confirmation_id = self._pending_store.decrypt(pending)
            if hash_confirmation_id(confirmation_id) != pending.confirmation_hash:
                raise MCPToolError("Pending confirmation hash mismatch")
            async with self._mcp_client_factory(bearer_token) as mcp:
                await mcp.discover_tools()
                claim = self._pending_store.claim_for_placement(
                    db,
                    pending=pending,
                    user_id=user.id,
                    conversation_id=conversation_id,
                )
                if not claim.recovered:
                    cart = await self._call_tool_traced(
                        mcp,
                        name="view_cart",
                        arguments={},
                        traces=traces,
                        event_callback=event_callback,
                    )
                    if not self._pending_store.matches_current_cart(
                        pending=pending,
                        cart=cart,
                        current_address=user.address,
                    ):
                        self._pending_store.invalidate(db, pending=pending)
                        raise MCPToolError(
                            "Pending preview no longer matches the current cart"
                        )
                placement_started = True
                order = await self._call_tool_traced(
                    mcp,
                    name="place_order",
                    arguments={
                        "confirmation_id": confirmation_id,
                        "confirmed": True,
                    },
                    traces=traces,
                    event_callback=event_callback,
                )
        except MCPClientError:
            if (
                claim is not None
                and not claim.recovered
                and not placement_started
            ):
                self._pending_store.release_claim(
                    db,
                    pending=pending,
                    claim_id=claim.claim_id,
                    invalidate=False,
                )
            if claim is None:
                assistant_text = (
                    "I couldn't connect to the checkout service. "
                    "Your preview is still available; please try again shortly."
                )
            else:
                assistant_text = (
                    "I couldn't verify the order result with the checkout service. "
                    "Please wait for this confirmation to become recoverable before "
                    "trying again."
                )
            assistant_text = self._conversation_store.append_message(
                db,
                conversation_id=conversation_id,
                role="assistant",
                content=assistant_text,
            )
            return ChatResponse(
                conversation_id=conversation_id,
                response=assistant_text,
                confirmation_required=True,
                order=redact_sensitive_value(pending.preview_json),
                pending_confirmation_expires_at=pending.expires_at,
                tool_traces=traces,
            )
        except (MCPToolError, ConfirmationEncryptionError) as exc:
            stale = (
                "expired" in str(exc).lower()
                or "consumed" in str(exc).lower()
                or "no longer valid" in str(exc).lower()
                or "no longer matches" in str(exc).lower()
                or "no longer available" in str(exc).lower()
                or "not found" in str(exc).lower()
            )
            if claim is not None:
                self._pending_store.release_claim(
                    db,
                    pending=pending,
                    claim_id=claim.claim_id,
                    invalidate=stale,
                )
            if stale:
                self._pending_store.invalidate(db, pending=pending)
            assistant_text = f"I couldn't place the order: {exc}"
            assistant_text = self._conversation_store.append_message(
                db,
                conversation_id=conversation_id,
                role="assistant",
                content=assistant_text,
            )
            return ChatResponse(
                conversation_id=conversation_id,
                response=assistant_text,
                confirmation_required=not stale,
                tool_traces=traces,
            )

        if claim is not None:
            self._pending_store.complete_claim(
                db,
                pending=pending,
                claim_id=claim.claim_id,
                user_id=user.id,
                conversation_id=conversation_id,
                order_id=order["id"],
            )
        assistant_text = (
            f"Order placed successfully. Status: {order['status']}. "
            f"Order ID: {order['id']}."
        )
        assistant_text = self._conversation_store.append_message(
            db,
            conversation_id=conversation_id,
            role="assistant",
            content=assistant_text,
        )
        return ChatResponse(
            conversation_id=conversation_id,
            response=assistant_text,
            order=redact_sensitive_value(order),
            tool_traces=traces,
        )
