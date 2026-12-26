import json
import re
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.conversation import Conversation, ConversationMessage


_SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "passphrase",
        "secret",
        "clientsecret",
        "appsecret",
        "apikey",
        "accesskey",
        "authorization",
        "auth",
        "bearer",
        "token",
        "refreshtoken",
        "accesstoken",
        "privatekey",
        "credential",
        "credentials",
        "confirmationid",
    }
)


def _is_sensitive_key(key: str) -> bool:
    normalized = re.sub(r"[_\-\s]+", "", key).casefold()
    return normalized in _SENSITIVE_KEYS


def redact_sensitive_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        return {
            key: (
                "[REDACTED]"
                if isinstance(key, str) and _is_sensitive_key(key)
                else redact_sensitive_value(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_sensitive_value(item) for item in value]
    return value


def _redact_json_fragments(text: str) -> str:
    decoder = json.JSONDecoder()
    parts = []
    cursor = 0
    index = 0
    while index < len(text):
        if text[index] not in "[{":
            index += 1
            continue
        try:
            value, end = decoder.raw_decode(text, index)
        except json.JSONDecodeError:
            index += 1
            continue
        parts.append(text[cursor:index])
        parts.append(
            json.dumps(
                redact_sensitive_value(value),
                ensure_ascii=False,
            )
        )
        cursor = end
        index = end
    parts.append(text[cursor:])
    return "".join(parts)


_LABELLED_SECRET_PATTERN = re.compile(
    r"(?P<prefix>"
    r"(?<![A-Za-z0-9])['\"]?\s*"
    r"(?:"
    + "|".join(
        r"[_\-\s]*".join(re.escape(character) for character in key)
        for key in sorted(_SENSITIVE_KEYS, key=len, reverse=True)
    )
    + r")"
    r"\s*['\"]?\s*[:=]\s*"
    r")"
    r"(?P<value>"
    r"\"(?:\\.|[^\"\\])*\"?"
    r"|'(?:\\.|[^'\\])*'?"
    r"|[^\s,;}\]]+"
    r")",
    re.IGNORECASE | re.DOTALL,
)

_AUTHORIZATION_BEARER_PATTERN = re.compile(
    r"(authorization\s*:\s*bearer\s+)[^\s,;]+",
    re.IGNORECASE,
)
_BEARER_TOKEN_PATTERN = re.compile(
    r"\bbearer\s+[A-Za-z0-9\-._~+/]+=*",
    re.IGNORECASE,
)
_API_KEY_PATTERN = re.compile(
    r"\b(?:AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z_-]{20,})\b",
    re.IGNORECASE,
)
_JWT_PATTERN = re.compile(
    r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b",
    re.IGNORECASE,
)
_OPAQUE_TOKEN_PATTERN = re.compile(r"\b[A-Za-z0-9_-]{43}\b")


def _replace_labelled_secret(match: re.Match[str]) -> str:
    value = match.group("value")
    if value[:1] in {"'", '"'}:
        quote = value[0]
        closing_quote = quote if len(value) > 1 and value[-1] == quote else ""
        replacement = f"{quote}[REDACTED]{closing_quote}"
    else:
        replacement = "[REDACTED]"
    return f"{match.group('prefix')}{replacement}"


def redact_secrets(text: str) -> str:
    redacted = _redact_json_fragments(text)
    redacted = _AUTHORIZATION_BEARER_PATTERN.sub(
        r"\1[REDACTED]",
        redacted,
    )
    redacted = _BEARER_TOKEN_PATTERN.sub(
        "Bearer [REDACTED]",
        redacted,
    )
    redacted = _LABELLED_SECRET_PATTERN.sub(
        _replace_labelled_secret,
        redacted,
    )
    for pattern in (
        _API_KEY_PATTERN,
        _JWT_PATTERN,
        _OPAQUE_TOKEN_PATTERN,
    ):
        redacted = pattern.sub("[REDACTED]", redacted)
    return redacted


class StreamingSecretRedactor:
    def __init__(self, *, holdback: int = 128) -> None:
        self._holdback = holdback
        self._buffer = ""

    def push(self, text: str) -> str:
        self._buffer += text
        if len(self._buffer) <= self._holdback:
            return ""

        cutoff = len(self._buffer) - self._holdback
        boundary = max(
            self._buffer.rfind(separator, 0, cutoff)
            for separator in (" ", "\t", "\r", "\n", ",", ";")
        )
        if boundary < 0:
            return ""
        safe_end = boundary + 1

        for match in _LABELLED_SECRET_PATTERN.finditer(self._buffer):
            if match.start() >= safe_end:
                continue
            value = match.group("value")
            quoted = value[:1] in {"'", '"'}
            closed = quoted and len(value) > 1 and value[-1] == value[0]
            terminated = match.end() < len(self._buffer)
            if not (closed or (not quoted and terminated)):
                safe_end = min(safe_end, match.start())

        for pattern in (
            _AUTHORIZATION_BEARER_PATTERN,
            _BEARER_TOKEN_PATTERN,
            _API_KEY_PATTERN,
            _JWT_PATTERN,
            _OPAQUE_TOKEN_PATTERN,
        ):
            for match in pattern.finditer(self._buffer):
                if match.start() < safe_end and match.end() > safe_end:
                    safe_end = match.start()
                elif match.start() < safe_end and match.end() == len(self._buffer):
                    safe_end = match.start()

        if safe_end <= 0:
            return ""
        output = redact_secrets(self._buffer[:safe_end])
        self._buffer = self._buffer[safe_end:]
        return output

    def finish(self) -> str:
        output = redact_secrets(self._buffer)
        self._buffer = ""
        return output


class ConversationStore:
    def get_or_create(
        self,
        db: Session,
        *,
        user_id: str,
        conversation_id: str | None,
    ) -> Conversation:
        if conversation_id is not None:
            conversation = db.scalar(
                select(Conversation).where(
                    Conversation.id == conversation_id,
                    Conversation.user_id == user_id,
                )
            )
            if conversation is None:
                raise ValueError("Conversation not found")
            return conversation

        conversation = Conversation(id=str(uuid4()), user_id=user_id)
        db.add(conversation)
        db.commit()
        db.refresh(conversation)
        return conversation

    def append_message(
        self,
        db: Session,
        *,
        conversation_id: str,
        role: str,
        content: str,
    ) -> str:
        safe_content = redact_secrets(content)
        db.add(
            ConversationMessage(
                conversation_id=conversation_id,
                role=role,
                content=safe_content,
            )
        )
        db.commit()
        return safe_content

    def history(
        self,
        db: Session,
        *,
        conversation_id: str,
        limit: int = 20,
    ) -> list[ConversationMessage]:
        messages = db.scalars(
            select(ConversationMessage)
            .where(ConversationMessage.conversation_id == conversation_id)
            .order_by(ConversationMessage.created_at.desc())
            .limit(limit)
        ).all()
        for message in messages:
            safe_content = redact_secrets(message.content)
            if safe_content != message.content:
                message.content = safe_content
        db.commit()
        return list(reversed(messages))
