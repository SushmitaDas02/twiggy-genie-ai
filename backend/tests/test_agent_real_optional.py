import asyncio
import os

import pytest
from google.genai import types

from app.agent.gemini import GeminiProvider, extract_response_parts


@pytest.mark.skipif(
    not os.getenv("GEMINI_API_KEY"),
    reason="GEMINI_API_KEY is not configured",
)
def test_real_gemini_optional():
    provider = GeminiProvider(
        api_key=os.environ["GEMINI_API_KEY"],
        model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        timeout_seconds=30,
    )

    async def run():
        try:
            response = await provider.generate(
                contents=[
                    types.Content(
                        role="user",
                        parts=[types.Part(text="Reply with one short sentence.")],
                    )
                ],
                declarations=[],
                system_instruction="Reply with one short sentence.",
            )
            return extract_response_parts(response)[0]
        finally:
            await provider.close()

    assert asyncio.run(run())
