from __future__ import annotations

import asyncio
import threading
import time
from typing import Any, Awaitable, Callable

from google import genai
from google.genai import types

_request_spacing_lock = threading.Lock()
_next_model_request_at = 0.0
_api_key_rotation_lock = threading.Lock()
_next_api_key_index = 0
GEMINI_RETRY_DELAYS_SECONDS = (5, 10, 20)


def _is_retryable_gemini_error(error: Exception) -> bool:
    code = getattr(error, "code", None)
    status_code = getattr(error, "status_code", None)
    status = str(getattr(error, "status", "")).upper()
    message = str(error).upper()
    return (
        code in {429, 503}
        or status_code in {429, 503}
        or status in {"RESOURCE_EXHAUSTED", "UNAVAILABLE"}
        or any(
            marker in message
            for marker in (
                "RESOURCE_EXHAUSTED",
                "UNAVAILABLE",
                "429",
                "503",
            )
        )
    )


def _wait_for_model_slot(min_interval_seconds: float) -> None:
    global _next_model_request_at
    with _request_spacing_lock:
        wait_seconds = _next_model_request_at - time.monotonic()
        if wait_seconds > 0:
            time.sleep(wait_seconds)
        _next_model_request_at = time.monotonic() + min_interval_seconds


def _next_starting_key_index(key_count: int) -> int:
    global _next_api_key_index
    with _api_key_rotation_lock:
        key_index = _next_api_key_index % key_count
        _next_api_key_index = (key_index + 1) % key_count
        return key_index


class GeminiService:
    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        api_keys: list[str] | None = None,
        timeout_seconds: float = 30,
        request_spacing_seconds: float = 6,
    ):
        self.api_keys = []
        seen_keys = set()
        for key in [*(api_keys or []), api_key]:
            normalized = key.strip()
            if normalized and normalized not in seen_keys:
                self.api_keys.append(normalized)
                seen_keys.add(normalized)
        self.api_key = self.api_keys[0] if self.api_keys else ""
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.request_spacing_seconds = request_spacing_seconds
        self._clients_lock = threading.Lock()
        self._clients = {}
        self.usage_metadata = {
            "prompt_token_count": 0,
            "candidates_token_count": 0,
            "total_token_count": 0,
        }
        self.client = (
            genai.Client(api_key=self.api_key) if self.api_key else None
        )
        if self.client is not None:
            self._clients[self.api_key] = self.client

    def _client_for_key(self, key_index: int):
        api_key = self.api_keys[key_index]
        with self._clients_lock:
            client = self._clients.get(api_key)
            if client is None:
                client = genai.Client(api_key=api_key)
                self._clients[api_key] = client
            return client

    async def _with_key_rotation(
        self,
        operation: Callable[[Any], Awaitable[Any]],
    ) -> Any:
        if not self.api_keys:
            raise RuntimeError(
                "GEMINI_API_KEYS or GEMINI_API_KEY is not configured"
            )

        starting_key_index = _next_starting_key_index(len(self.api_keys))
        key_index = starting_key_index
        attempts_in_cycle = 0
        backoff_index = 0
        while True:
            try:
                return await operation(self._client_for_key(key_index))
            except Exception as error:
                if not _is_retryable_gemini_error(error):
                    raise

                attempts_in_cycle += 1
                if attempts_in_cycle < len(self.api_keys):
                    key_index = (key_index + 1) % len(self.api_keys)
                    continue
                if backoff_index >= len(GEMINI_RETRY_DELAYS_SECONDS):
                    raise

                await asyncio.sleep(GEMINI_RETRY_DELAYS_SECONDS[backoff_index])
                backoff_index += 1
                attempts_in_cycle = 0
                key_index = starting_key_index

    def _record_usage(self, metadata: Any) -> None:
        if metadata is None:
            return
        prompt_tokens = int(getattr(metadata, "prompt_token_count", 0) or 0)
        candidate_tokens = int(getattr(metadata, "candidates_token_count", 0) or 0)
        total_tokens = int(
            getattr(metadata, "total_token_count", prompt_tokens + candidate_tokens)
            or prompt_tokens + candidate_tokens
        )
        self.usage_metadata["prompt_token_count"] += prompt_tokens
        self.usage_metadata["candidates_token_count"] += candidate_tokens
        self.usage_metadata["total_token_count"] += total_tokens

    def usage_snapshot(self) -> dict[str, int | str]:
        return {
            **self.usage_metadata,
            "model": self.model,
        }

    async def generate(
        self,
        *,
        system_instruction: str,
        contents: list[dict[str, Any]],
        declarations: list[types.FunctionDeclaration],
    ):
        tools = types.Tool(functionDeclarations=declarations) if declarations else None
        config = types.GenerateContentConfig(
            systemInstruction=system_instruction,
            temperature=0.2,
            tools=[tools] if tools is not None else None,
        )

        has_attempted = False

        def call_model(client):
            nonlocal has_attempted
            if not has_attempted:
                _wait_for_model_slot(self.request_spacing_seconds)
                has_attempted = True
            response = client.models.generate_content(
                model=self.model,
                contents=contents,
                config=config,
            )
            self._record_usage(getattr(response, "usage_metadata", None))
            return response

        return await asyncio.wait_for(
            self._with_key_rotation(
                lambda client: asyncio.to_thread(call_model, client)
            ),
            timeout=self.timeout_seconds
            * (len(GEMINI_RETRY_DELAYS_SECONDS) + 1),
        )

    async def generate_stream(
        self,
        *,
        system_instruction: str,
        contents: list[dict[str, Any]],
        declarations: list[types.FunctionDeclaration],
    ):
        tools = types.Tool(functionDeclarations=declarations) if declarations else None
        config = types.GenerateContentConfig(
            systemInstruction=system_instruction,
            temperature=0.2,
            tools=[tools] if tools is not None else None,
        )

        has_attempted = False

        async def open_stream(client):
            nonlocal has_attempted
            if not has_attempted:
                await asyncio.wait_for(
                    asyncio.to_thread(
                        _wait_for_model_slot,
                        self.request_spacing_seconds,
                    ),
                    timeout=self.timeout_seconds,
                )
                has_attempted = True
            stream = await asyncio.wait_for(
                client.aio.models.generate_content_stream(
                    model=self.model,
                    contents=contents,
                    config=config,
                ),
                timeout=self.timeout_seconds,
            )
            iterator = stream.__aiter__()
            try:
                first_chunk = await asyncio.wait_for(
                    iterator.__anext__(),
                    timeout=self.timeout_seconds,
                )
            except StopAsyncIteration:
                return iterator, None
            return iterator, first_chunk

        stream_iterator, first_chunk = await asyncio.wait_for(
            self._with_key_rotation(open_stream),
            timeout=self.timeout_seconds * (len(GEMINI_RETRY_DELAYS_SECONDS) + 1),
        )

        async def iterator():
            latest_usage = None
            try:
                if first_chunk is not None:
                    chunk_usage = getattr(first_chunk, "usage_metadata", None)
                    if chunk_usage is not None:
                        latest_usage = chunk_usage
                    yield first_chunk
                async for chunk in stream_iterator:
                    chunk_usage = getattr(chunk, "usage_metadata", None)
                    if chunk_usage is not None:
                        latest_usage = chunk_usage
                    yield chunk
            finally:
                self._record_usage(latest_usage)

        return iterator()
