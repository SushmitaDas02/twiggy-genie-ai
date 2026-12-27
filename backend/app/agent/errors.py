from typing import Any


class AgentError(Exception):
    pass


class ConversationNotFoundError(AgentError):
    pass


class GeminiConfigurationError(AgentError):
    pass


class GeminiAPIError(AgentError):
    pass


class GeminiTimeoutError(AgentError):
    pass


class GeminiMalformedResponseError(AgentError):
    pass


class MCPClientError(AgentError):
    pass


class MCPToolError(AgentError):
    def __init__(
        self,
        message: str,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.metadata = metadata or {}


class ConfirmationEncryptionError(AgentError):
    pass
