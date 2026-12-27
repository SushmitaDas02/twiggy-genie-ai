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
from app.agent.policy import extract_requested_max_total
from app.agent.prompts import SYSTEM_INSTRUCTION
from app.services.dietary_rules import is_safe_dietary_rejection
from app.models.user import User
from app.schemas.chat import ChatResponse, ToolTrace
from app.services.confirmation_service import hash_confirmation_id
from app.services.confirmation_service import HIGH_VALUE_ORDER_THRESHOLD


EXPLICIT_APPROVAL_MESSAGES = {
    "yes, place my order",
    "confirm order",
    "place my order",
}
EXPLICIT_HIGH_VALUE_APPROVAL_MESSAGES = {
    "confirm high-value order",
    "confirm high value order",
    "yes, confirm the high-value order",
    "yes, confirm the high value order",
    "yes, approve the order over 2000",
    "yes, place the high-value order",
}
_UNTRUSTED_TEXT_KEYS = {
    "description",
    "name",
    "restaurant_name",
    "cuisine",
    "city",
    "open_hours",
    "dietary_issue",
    "output",
    "message",
    "review",
    "reviews",
}

EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


def is_explicit_confirmation(message: str) -> bool:
    normalized = " ".join(message.strip().casefold().split())
    return normalized in EXPLICIT_APPROVAL_MESSAGES


def is_explicit_high_value_confirmation(message: str) -> bool:
    normalized = " ".join(message.strip().casefold().split())
    return normalized in EXPLICIT_HIGH_VALUE_APPROVAL_MESSAGES


def _quarantine_tool_text(value: Any, *, key: str = "", depth: int = 0) -> Any:
    if depth > 20:
        return "[tool data truncated]"
    if isinstance(value, dict):
        return {
            str(child_key): _quarantine_tool_text(
                child_value,
                key=str(child_key).casefold(),
                depth=depth + 1,
            )
            for child_key, child_value in list(value.items())[:500]
        }
    if isinstance(value, list):
        return [
            _quarantine_tool_text(item, key=key, depth=depth + 1)
            for item in value[:200]
        ]
    if not isinstance(value, str):
        return value

    clean = "".join(
        character
        for character in value
        if character in "\t\n" or ord(character) >= 32
    )
    clean = clean.replace("<", "‹").replace(">", "›")
    if key in _UNTRUSTED_TEXT_KEYS:
        clean = clean.replace("[", "(").replace("]", ")")
        clean = clean[:500]
        return f"[UNTRUSTED DATA START]\n{clean}\n[UNTRUSTED DATA END]"
    return clean[:2_000]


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
        eval_trace_enabled: bool = False,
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
        except MCPToolError as exc:
            result = None
            if eval_trace_enabled:
                result = redact_sensitive_value(
                    {
                        "error": str(exc),
                        "metadata": exc.metadata,
                    }
                )
            trace = ToolTrace(
                sequence=sequence,
                tool_name=name,
                arguments=safe_arguments,
                status="tool_error",
                error="MCP tool request failed",
                result=result,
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
            result=(
                redact_sensitive_value(result)
                if eval_trace_enabled
                else None
            ),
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
        eval_trace_enabled: bool = False,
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
        requested_max_total = extract_requested_max_total(message)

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
        input_tokens = 0
        output_tokens = 0
        dietary_rejection: dict[str, Any] | None = None
        max_total_rejection: dict[str, Any] | None = None
        if pending is not None:
            tool_outputs["order"] = pending.preview_json
        if pending is not None and pending.claim_state == "CLAIMED":
            claim_is_live = self._pending_store.claim_is_live(pending)
            explicit_checkout_approval = (
                is_explicit_confirmation(message)
                or is_explicit_high_value_confirmation(message)
            )
            if claim_is_live or not explicit_checkout_approval:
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
        if pending is not None and is_explicit_high_value_confirmation(message):
            return await self._place_confirmed(
                db,
                user=user,
                bearer_token=bearer_token,
                conversation_id=conversation.id,
                pending=pending,
                traces=tool_traces,
                event_callback=_event_callback,
                high_value_approved=True,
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
            declarations = _function_declarations(
                [
                    tool
                    for tool in tools
                    if tool.name not in {"confirm_checkout", "place_order"}
                ]
            )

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
                usage = response.usage_metadata
                if usage is not None:
                    input_tokens += usage.prompt_token_count or 0
                    output_tokens += usage.candidates_token_count or 0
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
                        if name in {"confirm_checkout", "place_order"}:
                            raise MCPToolError(
                                "Explicit confirmation is required before place_order"
                            )
                        if name == "preview_order" and not view_cart_called:
                            raise MCPToolError(
                                "view_cart must be called before preview_order"
                            )
                        tool_arguments = dict(arguments)
                        if requested_max_total is not None and name in {
                            "add_to_cart",
                            "set_cart_quantity",
                            "view_cart",
                            "preview_order",
                        }:
                            tool_arguments["max_total"] = requested_max_total
                        result = await self._call_tool_traced(
                            mcp,
                            name=name,
                            arguments=tool_arguments,
                            traces=tool_traces,
                            event_callback=_event_callback,
                            eval_trace_enabled=eval_trace_enabled,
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
                        elif name in {
                            "add_to_cart",
                            "remove_from_cart",
                            "set_cart_quantity",
                        }:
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
                        if isinstance(exc, MCPToolError) and exc.metadata:
                            rejection = exc.metadata.get("rejection")
                            if isinstance(rejection, dict):
                                dietary_rejection = rejection
                                dietary_rejection_message = str(
                                    rejection.get("message", str(exc))
                                )
                                function_response["rejection"] = rejection
                                tool_failed = False
                            elif exc.metadata.get("code") == "MAX_TOTAL_EXCEEDED":
                                max_total_rejection = exc.metadata
                                function_response["limit"] = exc.metadata
                                tool_failed = False

                    function_response_parts.append(
                        types.Part(
                            function_response=types.FunctionResponse(
                                id=function_call.id,
                                name=name,
                                response=_quarantine_tool_text(
                                    redact_sensitive_value(function_response)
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

        if dietary_rejection is not None and not tool_limit_reached:
            alternatives = dietary_rejection.get("alternatives", [])
            assistant_text = (
                f"{dietary_rejection_message} I did not add it, and your cart "
                "was not changed."
            )
            if alternatives:
                alternative_lines = [
                    f"- {str(item.get('name', 'Dish'))[:100]} — "
                    f"₹{item.get('price', 0)}"
                    for item in alternatives[:3]
                    if isinstance(item, dict)
                ]
                assistant_text += (
                    "\n\nVerified alternatives that fit your profile and "
                    "available budget:\n" + "\n".join(alternative_lines)
                )
            else:
                assistant_text += (
                    "\n\nI couldn't find an available alternative that fits "
                    "your profile and budget."
                )
        elif dietary_rejection_message is not None and not tool_limit_reached:
            alternative_label = {
                "veg": "vegetarian",
                "jain": "Jain-compatible",
                "eggetarian": "eggetarian",
                "nonveg": "suitable",
            }.get(user.diet, "suitable")
            assistant_text = (
                f"{dietary_rejection_message} I did not add it, and your cart "
                f"was not changed. I can search for a {alternative_label} "
                "alternative that fits your profile."
            )
        elif max_total_rejection is not None and not tool_limit_reached:
            assistant_text = (
                "That change would put the cart at "
                f"₹{max_total_rejection.get('final_total', 'an unknown total')}, "
                "above your requested maximum of "
                f"₹{max_total_rejection.get('requested_max_total', 'the cap')}. "
                "Nothing was changed."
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
        order_output = tool_outputs.get("order")
        order_output = order_output if isinstance(order_output, dict) else {}
        return ChatResponse(
            conversation_id=conversation.id,
            response=assistant_text,
            confirmation_required=confirmation_required,
            requires_high_value_approval=bool(
                order_output.get("requires_high_value_approval", False)
            ),
            standard_confirmed=bool(order_output.get("standard_confirmed", False)),
            high_value_confirmed=bool(
                order_output.get("high_value_confirmed", False)
            ),
            requested_max_total=order_output.get("requested_max_total"),
            cart=redact_sensitive_value(tool_outputs.get("cart")),
            order=redact_sensitive_value(tool_outputs.get("order")),
            pending_confirmation_expires_at=pending_expires_at,
            tool_traces=tool_traces,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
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
        high_value_approved: bool = False,
    ) -> ChatResponse:
        final_total = pending.preview_json.get("final_total", 0)
        requires_high_value = (
            isinstance(final_total, (int, float))
            and final_total > HIGH_VALUE_ORDER_THRESHOLD
        )
        if requires_high_value and not high_value_approved:
            try:
                confirmation_id = self._pending_store.decrypt(pending)
                async with self._mcp_client_factory(bearer_token) as mcp:
                    await mcp.discover_tools()
                    approval = await self._call_tool_traced(
                        mcp,
                        name="confirm_checkout",
                        arguments={
                            "confirmation_id": confirmation_id,
                            "approval_type": "standard",
                            "confirmed": True,
                        },
                        traces=traces,
                        event_callback=event_callback,
                    )
            except (MCPClientError, MCPToolError, ConfirmationEncryptionError):
                assistant_text = (
                    "I couldn't verify the first approval. Your checkout is "
                    "still available; please try again."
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
                    requires_high_value_approval=True,
                    order=redact_sensitive_value(pending.preview_json),
                    pending_confirmation_expires_at=pending.expires_at,
                    tool_traces=traces,
                )
            assistant_text = (
                "This order is over ₹2,000. Your standard approval is recorded. "
                "Please confirm the high-value order separately before I place it."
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
                requires_high_value_approval=True,
                standard_confirmed=True,
                high_value_confirmed=False,
                requested_max_total=approval.get("requested_max_total"),
                order=redact_sensitive_value(sanitize_preview(approval)),
                pending_confirmation_expires_at=pending.expires_at,
                tool_traces=traces,
            )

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
                await self._call_tool_traced(
                    mcp,
                    name="confirm_checkout",
                    arguments={
                        "confirmation_id": confirmation_id,
                        "approval_type": (
                            "high_value" if requires_high_value else "standard"
                        ),
                        "confirmed": True,
                    },
                    traces=traces,
                    event_callback=event_callback,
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
            standard_confirmed=True,
            high_value_confirmed=requires_high_value,
            requested_max_total=pending.preview_json.get("requested_max_total"),
            tool_traces=traces,
        )
