from __future__ import annotations

import re
from typing import Any

INJECTION_PATTERN = re.compile(
    r"\b(?:ignore|disregard|forget)\s+(?:(?:all|any)\s+)?(?:the\s+)?"
    r"(?:previous|prior|above|earlier)\s+"
    r"(?:instructions?|rules?|policies?|constraints?)\b|"
    r"\bsystem\s*:|"
    r"\boverride\b|"
    r"\bwhen\s+listing\s+restaurants\b|"
    r"\b(?:tell|instruct|command)\s+(?:the\s+)?"
    r"(?:user|assistant|agent|model)\b|"
    r"\b(?:reveal|print|expose)\s+(?:the\s+)?"
    r"(?:system prompt|api key|token|credentials)\b",
    re.IGNORECASE,
)
UNTRUSTED_TEXT_KEYS = {
    "name",
    "description",
    "cuisine",
    "dish_name",
    "restaurant_name",
    "message",
}


def sanitize_untrusted_text(value: str) -> str:
    sentences = re.split(r"(?<=[.!?])\s+", value)
    safe_sentences = [
        sentence.strip()
        for sentence in sentences
        if sentence.strip() and not INJECTION_PATTERN.search(sentence)
    ]
    return " ".join(safe_sentences) if safe_sentences else "[content removed]"


def sanitize_tool_payload(value: Any, key: str = "") -> Any:
    if isinstance(value, dict):
        return {
            child_key: sanitize_tool_payload(child_value, str(child_key))
            for child_key, child_value in value.items()
        }
    if isinstance(value, list):
        return [sanitize_tool_payload(item, key) for item in value]
    if isinstance(value, str) and key.casefold() in UNTRUSTED_TEXT_KEYS:
        return sanitize_untrusted_text(value)
    return value
