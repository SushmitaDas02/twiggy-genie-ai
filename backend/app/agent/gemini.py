import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from google import genai
from google.genai import types

from app.agent.errors import (
    GeminiAPIError,
    GeminiConfigurationError,
    GeminiMalformedResponseError,
    GeminiTimeoutError,
)


def _merge_stream_args(target: dict[str, Any], update: dict[str, Any]) -> None:
    for key, value in update.items():
        existing = target.get(key)
        if isinstance(existing, dict) and isinstance(value, dict):
            _merge_stream_args(existing, value)
        else:
            target[key] = value


class GeminiProvider:
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_seconds: float,
    ) -> None:
        if not api_key.strip():
            raise GeminiConfigurationError("GEMINI_API_KEY is required")
        self._model = model
        self._timeout_seconds = timeout_seconds
        self._client = genai.Client(api_key=api_key)

    async def generate(
        self,
        *,
        contents: list[types.Content],
        declarations: list[types.FunctionDeclaration],
        system_instruction: str,
    ) -> types.GenerateContentResponse:
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=[types.Tool(function_declarations=declarations)],
            temperature=0.2,
        )
        try:
            return await asyncio.wait_for(
                self._client.aio.models.generate_content(
                    model=self._model,
                    contents=contents,
                    config=config,
                ),
                timeout=self._timeout_seconds,
            )
        except asyncio.TimeoutError as exc:
            raise GeminiTimeoutError("Gemini request timed out") from exc
        except GeminiConfigurationError:
            raise
        except Exception as exc:
            raise GeminiAPIError("Gemini request failed") from exc

    async def generate_stream(
        self,
        *,
        contents: list[types.Content],
        declarations: list[types.FunctionDeclaration],
        system_instruction: str,
        on_text_delta: Callable[[str], Awaitable[None]],
    ) -> types.GenerateContentResponse:
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=[types.Tool(function_declarations=declarations)],
            temperature=0.2,
        )

        async def collect_stream() -> types.GenerateContentResponse:
            stream = await self._client.aio.models.generate_content_stream(
                model=self._model,
                contents=contents,
                config=config,
            )
            text_parts: list[str] = []
            function_calls: dict[tuple[int, int, str], dict[str, Any]] = {}
            usage_metadata = None
            async for chunk in stream:
                if chunk.usage_metadata is not None:
                    usage_metadata = chunk.usage_metadata
                for candidate_index, candidate in enumerate(
                    chunk.candidates or []
                ):
                    content = candidate.content
                    if content is None:
                        continue
                    for part_index, part in enumerate(content.parts or []):
                        if part.text:
                            text_parts.append(part.text)
                            await on_text_delta(part.text)
                        function_call = part.function_call
                        if function_call is None:
                            continue
                        key = (
                            candidate_index,
                            part_index,
                            function_call.id or function_call.name or "",
                        )
                        current = function_calls.setdefault(
                            key,
                            {
                                "id": function_call.id,
                                "name": function_call.name,
                                "args": {},
                                "thought_signature": part.thought_signature,
                            },
                        )
                        _merge_stream_args(
                            current["args"],
                            function_call.args or {},
                        )
                        if part.thought_signature is not None:
                            current["thought_signature"] = part.thought_signature
            parts: list[types.Part] = []
            if text_parts:
                parts.append(types.Part(text="".join(text_parts)))
            for function_call in function_calls.values():
                parts.append(
                    types.Part(
                        function_call=types.FunctionCall(
                            id=function_call["id"],
                            name=function_call["name"],
                            args=function_call["args"],
                        ),
                        thought_signature=function_call["thought_signature"],
                    )
                )
            return types.GenerateContentResponse(
                candidates=[
                    types.Candidate(
                        content=types.Content(
                            role="model",
                            parts=parts,
                        )
                    )
                ],
                usage_metadata=usage_metadata,
            )

        try:
            return await asyncio.wait_for(
                collect_stream(),
                timeout=self._timeout_seconds,
            )
        except asyncio.TimeoutError as exc:
            raise GeminiTimeoutError("Gemini request timed out") from exc
        except Exception as exc:
            raise GeminiAPIError("Gemini request failed") from exc

    async def close(self) -> None:
        await self._client.aio.aclose()


def extract_response_parts(
    response: types.GenerateContentResponse,
) -> tuple[str, list[types.FunctionCall]]:
    if not response.candidates:
        raise GeminiMalformedResponseError("Gemini returned no candidates")
    content = response.candidates[0].content
    if content is None or not content.parts:
        raise GeminiMalformedResponseError("Gemini returned no response parts")

    text_parts: list[str] = []
    function_calls: list[types.FunctionCall] = []
    for part in content.parts:
        if part.text:
            text_parts.append(part.text)
        if part.function_call is not None:
            function_calls.append(part.function_call)

    if not text_parts and not function_calls:
        raise GeminiMalformedResponseError(
            "Gemini response contained neither text nor function calls"
        )
    return "\n".join(text_parts).strip(), function_calls
