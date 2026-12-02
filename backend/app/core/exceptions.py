"""Custom exception types used across OpsPilot AI."""


class OpsPilotError(Exception):
    """Base class for all OpsPilot AI errors."""


class LLMConfigurationError(OpsPilotError):
    """Raised when the configured LLM provider cannot be created."""


class AgentExecutionError(OpsPilotError):
    """Raised when the agent fails while processing a request."""