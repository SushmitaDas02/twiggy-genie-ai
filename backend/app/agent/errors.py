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
    pass


class ConfirmationEncryptionError(AgentError):
    pass
