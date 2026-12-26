import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi.responses import StreamingResponse
from google.genai import types
from mcp.types import Tool
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agent import history_cleanup
from app.agent.conversation import (
    ConversationStore,
    StreamingSecretRedactor,
    redact_secrets,
)
from app.agent.gemini import GeminiProvider, extract_response_parts
from app.agent.pending import PendingCheckoutEncryption, PendingCheckoutStore
from app.agent.service import AgentService
from app.database import Base
import app.models  # noqa: F401
from app.models.conversation import Conversation, ConversationMessage
from app.models.user import User


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    with session_factory() as db:
        yield db
    engine.dispose()


def create_owner(db):
    user = User(
        id=str(uuid4()),
        name="Stream User",
        email=f"{uuid4()}@example.com",
        password_hash="hash",
        address="12 Stream Street",
        city="Bengaluru",
        diet="veg",
        allergens=[],
        default_budget=500,
    )
    db.add(user)
    db.commit()
    return user


def text_response(text):
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text=text)],
                )
            )
        ]
    )


def function_response(calls):
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            function_call=types.FunctionCall(
                                id=f"call-{index}",
                                name=name,
                                args=arguments,
                            )
                        )
                        for index, (name, arguments) in enumerate(calls)
                    ],
                )
            )
        ]
    )


class StreamingGemini:
    def __init__(self, responses):
        self.responses = list(responses)
        self.contents = []

    async def generate_stream(
        self,
        *,
        contents,
        declarations,
        system_instruction,
        on_text_delta,
    ):
        self.contents.append(contents)
        response = self.responses.pop(0)
        content = response.candidates[0].content
        if content is not None:
            for part in content.parts or []:
                if part.text:
                    for word in part.text.split(" "):
                        await on_text_delta(word + " ")
        return response

    async def generate(self, **kwargs):
        raise AssertionError("streaming request used non-streaming generation")

    async def close(self):
        return None


class StreamMCP:
    tool_names = (
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    )

    def __init__(self, *, failure=None):
        self.failure = failure
        self.calls = []
        self.closed = False
        self.cart = {
            "restaurant_id": None,
            "restaurant_name": None,
            "items": [],
            "subtotal": 0,
        }

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        self.closed = True

    async def discover_tools(self):
        return [
            Tool(
                name=name,
                description=name,
                inputSchema={"type": "object", "properties": {}},
            )
            for name in self.tool_names
        ]

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if self.failure == "transport":
            from app.agent.errors import MCPClientError

            raise MCPClientError("transport secret")
        if self.failure == name:
            from app.agent.errors import MCPToolError

            raise MCPToolError("tool secret")
        if name == "view_cart":
            return self.cart
        if name == "preview_order":
            return {
                "restaurant_id": "R001",
                "restaurant_name": "Restaurant",
                "delivery_address": "12 Stream Street",
                "items": [],
                "item_subtotal": 0,
                "delivery_fee": 0,
                "final_total": 0,
                "confirmation_id": "raw-preview-confirmation-secret",
                "expires_at": (
                    datetime.now(UTC) + timedelta(minutes=5)
                ).isoformat(),
            }
        return {"restaurants": [{"id": "R001", "name": "Restaurant"}]}


class MCPFactory:
    def __init__(self, mcp):
        self.mcp = mcp
        self.tokens = []

    def __call__(self, token):
        self.tokens.append(token)
        return self.mcp


def make_service(gemini, mcp, *, max_tool_calls=8):
    return AgentService(
        gemini=gemini,
        mcp_client_factory=MCPFactory(mcp),
        pending_store=PendingCheckoutStore(
            PendingCheckoutEncryption(Fernet.generate_key().decode("ascii"))
        ),
        max_tool_calls=max_tool_calls,
    )


def run_async(awaitable):
    return asyncio.run(awaitable)


def test_gemini_provider_streams_incremental_sdk_chunks(monkeypatch):
    chunks = [
        types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part(text="First "),
                            types.Part(
                                function_call=types.FunctionCall(
                                    id="stream-call",
                                    name="search_restaurants",
                                    args={"filters": {"city": "Bengaluru"}},
                                ),
                                thought_signature=b"preserve-this-signature",
                            ),
                        ],
                    )
                )
            ]
        ),
        types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part(text="second."),
                            types.Part(
                                function_call=types.FunctionCall(
                                    id="stream-call",
                                    name="search_restaurants",
                                    args={"filters": {"vegetarian": True}},
                                )
                            ),
                        ],
                    )
                )
            ]
        ),
    ]

    class Models:
        async def generate_content_stream(self, **kwargs):
            async def stream():
                for chunk in chunks:
                    yield chunk

            return stream()

    class Aio:
        models = Models()

        async def aclose(self):
            return None

    class Client:
        aio = Aio()

    provider = GeminiProvider(
        api_key="test-key",
        model="test-model",
        timeout_seconds=2,
    )
    provider._client = Client()
    deltas = []
    response = run_async(
        provider.generate_stream(
            contents=[],
            declarations=[],
            system_instruction="test",
            on_text_delta=lambda value: _append(deltas, value),
        )
    )
    assert deltas == ["First ", "second."]
    text, calls = extract_response_parts(response)
    assert text == "First second."
    assert calls[0].args == {
        "filters": {"city": "Bengaluru", "vegetarian": True}
    }
    assert response.candidates[0].content.parts[1].thought_signature == (
        b"preserve-this-signature"
    )


async def _append(values, value):
    values.append(value)


def test_stream_emits_sequential_calls_traces_and_incremental_text(db_session):
    user = create_owner(db_session)
    mcp = StreamMCP()
    service = make_service(
        StreamingGemini(
            [
                function_response(
                    [
                        (
                            "search_restaurants",
                            {
                                "search": "dosa",
                                "api_key": "trace-api-secret-91827",
                            },
                        ),
                        ("get_menu", {"restaurant_id": "R001"}),
                    ]
                ),
                text_response(
                    "First result. Second result. " + ("More streaming text. " * 8)
                ),
            ]
        ),
        mcp,
    )

    async def collect():
        return [
            event
            async for event in service.stream_chat(
                db_session,
                user=user,
                bearer_token="opaque-bearer-secret",
                conversation_id=None,
                message="Find dosa",
            )
        ]

    events = run_async(collect())
    names = [name for name, _ in events]
    assert names.count("assistant_delta") >= 2
    assert names.index("tool_call") < names.index("tool_result")
    assert [name for name, _ in mcp.calls] == [
        "search_restaurants",
        "get_menu",
    ]
    assert names.count("tool_call") == names.count("tool_result") == 2
    completed = events[-1][1]
    assert completed["tool_traces"][0]["sequence"] == 1
    assert completed["tool_traces"][1]["sequence"] == 2
    assert completed["tool_traces"][0]["status"] == "success"
    result_traces = [
        data["trace"] for name, data in events if name == "tool_result"
    ]
    assert result_traces == completed["tool_traces"]
    serialized = json.dumps(events)
    assert completed["tool_traces"][0]["arguments"]["api_key"] == "[REDACTED]"
    assert "opaque-bearer-secret" not in serialized
    assert "trace-api-secret-91827" not in serialized


def test_tool_call_event_precedes_execution_and_result_follows_it(db_session):
    user = create_owner(db_session)
    mcp = StreamMCP()
    mcp.started = asyncio.Event()
    mcp.release = asyncio.Event()
    original_discover = mcp.discover_tools
    original_call_tool = mcp.call_tool

    async def checked_discover_tools():
        assert not db_session.in_transaction()
        return await original_discover()

    async def gated_call_tool(name, arguments):
        assert not db_session.in_transaction()
        mcp.started.set()
        await mcp.release.wait()
        return await original_call_tool(name, arguments)

    mcp.discover_tools = checked_discover_tools
    mcp.call_tool = gated_call_tool

    class TransactionCheckingGemini(StreamingGemini):
        async def generate_stream(self, **kwargs):
            assert not db_session.in_transaction()
            return await super().generate_stream(**kwargs)

    service = make_service(
        TransactionCheckingGemini(
            [
                function_response([("search_restaurants", {})]),
                text_response("Done."),
            ]
        ),
        mcp,
    )

    async def run():
        stream = service.stream_chat(
            db_session,
            user=user,
            bearer_token="test-token",
            conversation_id=None,
            message="Search",
        )
        events = [await anext(stream)]
        next_event = asyncio.create_task(anext(stream))
        call_event = await asyncio.wait_for(next_event, timeout=1)
        events.append(call_event)
        assert call_event[0] == "tool_call"
        assert mcp.started.is_set()
        assert not mcp.release.is_set()
        mcp.release.set()
        events.extend([event async for event in stream])
        return events

    events = run_async(run())
    names = [name for name, _ in events]
    assert names.index("tool_call") < names.index("tool_result")
    assert mcp.calls


def test_stream_tool_limit_and_tool_failure_traces(db_session):
    user = create_owner(db_session)
    mcp = StreamMCP()
    service = make_service(
        StreamingGemini(
            [
                function_response(
                    [
                        ("search_restaurants", {}),
                        ("get_menu", {}),
                    ]
                )
            ]
        ),
        mcp,
        max_tool_calls=1,
    )

    async def collect():
        return [
            event
            async for event in service.stream_chat(
                db_session,
                user=user,
                bearer_token="test-token",
                conversation_id=None,
                message="Search",
            )
        ]

    events = run_async(collect())
    assert [name for name, _ in mcp.calls] == ["search_restaurants"]
    assert events[-1][1]["tool_traces"][0]["status"] == "success"
    assert "tool-call limit" in events[-1][1]["response"]

    failed_mcp = StreamMCP(failure="search_restaurants")
    failed_service = make_service(
        StreamingGemini(
            [
                function_response([("search_restaurants", {})]),
                text_response("Search failed."),
            ]
        ),
        failed_mcp,
    )

    async def collect_failure():
        return [
            event
            async for event in failed_service.stream_chat(
                db_session,
                user=user,
                bearer_token="test-token",
                conversation_id=None,
                message="Search again",
            )
        ]

    failed_events = run_async(collect_failure())
    trace = failed_events[-1][1]["tool_traces"][0]
    assert trace["status"] == "tool_error"
    assert "tool secret" not in json.dumps(failed_events)

    transport_mcp = StreamMCP(failure="transport")
    transport_service = make_service(
        StreamingGemini(
            [
                function_response([("search_restaurants", {})]),
                text_response("Transport failed."),
            ]
        ),
        transport_mcp,
    )

    async def collect_transport_failure():
        return [
            event
            async for event in transport_service.stream_chat(
                db_session,
                user=user,
                bearer_token="test-token",
                conversation_id=None,
                message="Search despite transport failure",
            )
        ]

    transport_events = run_async(collect_transport_failure())
    assert (
        transport_events[-1][1]["tool_traces"][0]["status"]
        == "transport_error"
    )
    assert "transport secret" not in json.dumps(transport_events)


def test_stream_preview_does_not_place_order_from_model_approval(db_session):
    user = create_owner(db_session)
    mcp = StreamMCP()
    service = make_service(
        StreamingGemini(
            [
                function_response(
                    [("view_cart", {}), ("preview_order", {})]
                ),
                text_response("Confirm order"),
            ]
        ),
        mcp,
    )

    async def collect():
        return [
            event
            async for event in service.stream_chat(
                db_session,
                user=user,
                bearer_token="test-token",
                conversation_id=None,
                message="Show checkout preview",
            )
        ]

    events = run_async(collect())
    assert "checkout_preview" in [name for name, _ in events]
    assert "place_order" not in [name for name, _ in mcp.calls]
    serialized = json.dumps(events)
    assert "raw-preview-confirmation-secret" not in serialized
    assert "confirmation_id" not in serialized


def test_stream_redactor_holds_secrets_split_across_sdk_chunks():
    redactor = StreamingSecretRedactor()
    first = redactor.push('Safe text. {"password":"distinctive-')
    second = redactor.push('stream-secret-9281","note":"fine"} More safe words. ')
    final = redactor.finish()
    output = first + second + final

    assert "distinctive-stream-secret-9281" not in output
    assert "[REDACTED]" in output
    assert "More safe words." in output
    assert redact_secrets("Bearer eyJabc.def.ghi") == "Bearer [REDACTED]"


def test_stream_route_exposes_sse_contract(db_session, monkeypatch):
    from types import SimpleNamespace

    from app.api import chat as chat_api
    from app.schemas.chat import ChatRequest

    user = create_owner(db_session)
    mcp = StreamMCP()
    service = make_service(
        StreamingGemini([text_response("Hello from Genie.")]),
        mcp,
    )
    provider = service._gemini
    settings = SimpleNamespace(
        checkout_confirmation_encryption_key="encryption-key",
        jwt_secret_key="jwt-key",
        gemini_api_key="gemini-key",
        gemini_model="test-model",
        gemini_timeout_seconds=2,
        mcp_server_url="http://unused",
        agent_claim_lease_seconds=120,
        gemini_max_tool_iterations=8,
        gemini_max_tool_calls=8,
    )
    monkeypatch.setattr(chat_api, "get_settings", lambda: settings)
    monkeypatch.setattr(chat_api, "GeminiProvider", lambda **kwargs: provider)
    monkeypatch.setattr(
        chat_api,
        "_create_agent_service",
        lambda settings, provider: service,
    )

    response = run_async(
        chat_api.chat_stream(
            ChatRequest(message="Hello"),
            db=db_session,
            user=user,
            bearer_token="test-token",
        )
    )
    assert isinstance(response, StreamingResponse)
    assert response.media_type == "text/event-stream"

    async def collect_body():
        return [chunk async for chunk in response.body_iterator]

    body = "".join(run_async(collect_body()))
    assert "event: message_start" in body
    assert "event: assistant_delta" in body
    assert "event: message_complete" in body


def test_stream_disconnect_cancels_worker_and_closes_mcp(db_session):
    user = create_owner(db_session)
    started = asyncio.Event()
    cancelled = asyncio.Event()
    mcp = StreamMCP()

    class BlockingGemini(StreamingGemini):
        async def generate_stream(self, **kwargs):
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise

    service = make_service(BlockingGemini([]), mcp)

    async def run():
        stream = service.stream_chat(
            db_session,
            user=user,
            bearer_token="test-token",
            conversation_id=None,
            message="Wait",
        )
        await anext(stream)
        next_event = asyncio.create_task(anext(stream))
        await asyncio.wait_for(started.wait(), timeout=1)
        next_event.cancel()
        await asyncio.gather(next_event, return_exceptions=True)
        await stream.aclose()

    run_async(run())
    assert cancelled.is_set()
    assert mcp.closed


def test_stream_error_event_is_generic_and_closes_mcp(db_session):
    user = create_owner(db_session)
    mcp = StreamMCP()

    class BrokenGemini(StreamingGemini):
        async def generate_stream(self, **kwargs):
            raise RuntimeError("distinctive-internal-secret-771")

    service = make_service(BrokenGemini([]), mcp)

    async def collect():
        return [
            event
            async for event in service.stream_chat(
                db_session,
                user=user,
                bearer_token="test-token",
                conversation_id=None,
                message="Please respond",
            )
        ]

    events = run_async(collect())
    assert events[-1][0] == "error"
    serialized = json.dumps(events)
    assert "distinctive-internal-secret-771" not in serialized
    assert "RuntimeError" not in serialized
    assert mcp.closed


def test_stream_traces_cannot_be_read_through_another_users_conversation(
    db_session,
):
    owner = create_owner(db_session)
    other_user = create_owner(db_session)
    conversation = Conversation(id=str(uuid4()), user_id=owner.id)
    db_session.add(conversation)
    db_session.commit()
    mcp = StreamMCP()
    service = make_service(
        StreamingGemini([text_response("This response must not be reached.")]),
        mcp,
    )

    async def collect():
        return [
            event
            async for event in service.stream_chat(
                db_session,
                user=other_user,
                bearer_token="other-token",
                conversation_id=conversation.id,
                message="Read the other user's traces",
            )
        ]

    events = run_async(collect())
    assert events == [
        (
            "error",
            {"code": "conversation_not_found", "message": "Conversation not found."},
        )
    ]
    assert not mcp.calls


def test_streamed_secrets_are_redacted_before_persistence_and_followup(
    db_session,
):
    user = create_owner(db_session)
    mcp = StreamMCP()
    secret = "stream-persist-secret-113"
    first_text = (
        "Safe preface. "
        + ("Ordinary words remain useful. " * 8)
        + f'{{"password":"{secret}","note":"keep this"}}'
    )
    gemini = StreamingGemini(
        [
            text_response(first_text),
            text_response("Follow-up is safe."),
        ]
    )
    service = make_service(gemini, mcp)

    async def collect(conversation_id, message):
        return [
            event
            async for event in service.stream_chat(
                db_session,
                user=user,
                bearer_token="test-token",
                conversation_id=conversation_id,
                message=message,
            )
        ]

    first_events = run_async(collect(None, "Summarize safely"))
    conversation_id = first_events[-1][1]["conversation_id"]
    assert secret not in json.dumps(first_events)
    db_session.expire_all()
    stored_messages = list(
        db_session.scalars(
            select(ConversationMessage)
            .where(ConversationMessage.conversation_id == conversation_id)
            .order_by(ConversationMessage.id)
        ).all()
    )
    assert secret not in "\n".join(message.content for message in stored_messages)
    assert "keep this" in stored_messages[-1].content

    run_async(collect(conversation_id, "Continue"))
    followup_input = "\n".join(
        part.text or ""
        for content in gemini.contents[1]
        for part in content.parts or []
    )
    assert secret not in followup_input
    assert "[REDACTED]" in followup_input


def test_history_cleanup_scrubs_old_messages_and_is_idempotent(db_session):
    user = create_owner(db_session)
    conversation = Conversation(id=str(uuid4()), user_id=user.id)
    db_session.add(conversation)
    db_session.flush()
    original_timestamp = datetime(2023, 1, 2, tzinfo=UTC)
    contents = [
        f"ordinary message {index}" for index in range(25)
    ]
    contents[0] = '{"password":"older-distinct-secret-00881","body":"hello"}'
    contents[1] = (
        '{"nested":{"credentials":{"api_key":"nested-distinct-secret-762"}}}'
    )
    for content in contents:
        db_session.add(
            ConversationMessage(
                conversation_id=conversation.id,
                role="user",
                content=content,
                created_at=original_timestamp,
            )
        )
    db_session.commit()
    factory = sessionmaker(
        bind=db_session.get_bind(),
        expire_on_commit=False,
    )

    processed, updated = history_cleanup.scrub_historical_messages(
        factory,
        batch_size=6,
    )
    assert (processed, updated) == (25, 2)

    db_session.expire_all()
    stored = list(
        db_session.scalars(
            select(ConversationMessage)
            .where(ConversationMessage.conversation_id == conversation.id)
            .order_by(ConversationMessage.id)
        ).all()
    )
    assert "older-distinct-secret-00881" not in stored[0].content
    assert "nested-distinct-secret-762" not in stored[1].content
    assert "[REDACTED]" in stored[0].content
    assert stored[2].content == "ordinary message 2"
    assert all(
        item.created_at.replace(tzinfo=UTC) == original_timestamp
        for item in stored
    )
    assert all(item.conversation_id == conversation.id for item in stored)

    assert history_cleanup.scrub_historical_messages(
        factory,
        batch_size=6,
    ) == (25, 0)


def test_history_cleanup_failed_batch_rolls_back_and_can_retry(
    db_session,
    monkeypatch,
):
    user = create_owner(db_session)
    conversation = Conversation(id=str(uuid4()), user_id=user.id)
    db_session.add(conversation)
    db_session.flush()
    for index in range(3):
        db_session.add(
            ConversationMessage(
                conversation_id=conversation.id,
                role="user",
                content=f'{{"password":"retry-secret-{index}"}}',
            )
        )
    db_session.commit()
    factory = sessionmaker(
        bind=db_session.get_bind(),
        expire_on_commit=False,
    )
    original_redactor = history_cleanup.redact_secrets
    call_count = 0

    def fail_during_batch(content):
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise RuntimeError("simulated batch failure")
        return original_redactor(content)

    monkeypatch.setattr(history_cleanup, "redact_secrets", fail_during_batch)
    with pytest.raises(RuntimeError, match="simulated batch failure"):
        history_cleanup.scrub_historical_messages(factory, batch_size=3)

    stored_before_retry = list(
        db_session.scalars(
            select(ConversationMessage).order_by(ConversationMessage.id)
        ).all()
    )
    assert all("retry-secret-" in message.content for message in stored_before_retry)

    monkeypatch.setattr(history_cleanup, "redact_secrets", original_redactor)
    assert history_cleanup.scrub_historical_messages(
        factory,
        batch_size=3,
    ) == (3, 3)
    db_session.expire_all()
    stored_after_retry = list(
        db_session.scalars(
            select(ConversationMessage).order_by(ConversationMessage.id)
        ).all()
    )
    assert all("retry-secret-" not in message.content for message in stored_after_retry)


def test_new_message_persistence_redacts_secrets(db_session):
    user = create_owner(db_session)
    conversation = Conversation(id=str(uuid4()), user_id=user.id)
    db_session.add(conversation)
    db_session.commit()

    ConversationStore().append_message(
        db_session,
        conversation_id=conversation.id,
        role="user",
        content='{"password":"new-message-secret-6491","question":"hello"}',
    )
    stored = db_session.scalar(
        select(ConversationMessage).where(
            ConversationMessage.conversation_id == conversation.id
        )
    )
    assert stored is not None
    assert "new-message-secret-6491" not in stored.content
    assert "hello" in stored.content
