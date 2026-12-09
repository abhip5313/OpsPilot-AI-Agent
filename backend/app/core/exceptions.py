"""Custom exception types used across OpsPilot AI."""


class OpsPilotError(Exception):
    """Base class for all OpsPilot AI errors."""


class LLMConfigurationError(OpsPilotError):
    """Raised when the configured LLM provider cannot be created."""


class AgentExecutionError(OpsPilotError):
    """Raised when the agent fails while processing a request."""


class DockerUnavailableError(OpsPilotError):
    """Docker cannot be reached (not installed, not running, or no permission)."""


class ContainerNotFoundError(OpsPilotError):
    """The requested Docker container does not exist."""


class KubernetesError(OpsPilotError):
    """Base class for Kubernetes integration errors."""


class KubernetesUnavailableError(KubernetesError):
    """The cluster cannot be reached or the kubeconfig is unusable."""


class KubernetesNotFoundError(KubernetesError):
    """The requested Kubernetes object does not exist."""


class KubernetesForbiddenError(KubernetesError):
    """The cluster refused the request (the read-only account lacks permission)."""


class KubernetesRequestError(KubernetesError):
    """The request was invalid or the cluster rejected it."""


class PrometheusError(OpsPilotError):
    """Base class for Prometheus integration errors."""


class PrometheusUnavailableError(PrometheusError):
    """Prometheus cannot be reached (not running, port-forward closed, timeout, HTTP 5xx)."""


class PrometheusQueryError(PrometheusError):
    """Prometheus rejected a query or returned an answer OpsPilot cannot use."""


class LokiError(OpsPilotError):
    """Base class for Loki integration errors."""


class LokiUnavailableError(LokiError):
    """Loki cannot be reached (not running, port-forward closed, timeout, HTTP 5xx)."""


class LokiQueryError(LokiError):
    """Loki rejected a query or returned an answer OpsPilot cannot use."""


class GitHubError(OpsPilotError):
    """Base class for GitHub API integration errors."""


class GitHubUnavailableError(GitHubError):
    """GitHub cannot be reached (network, timeout, HTTP 5xx)."""


class GitHubNotFoundError(GitHubError):
    """Repository or run not found (a private repository needs GITHUB_TOKEN)."""


class GitHubAuthError(GitHubError):
    """GitHub rejected the token or it lacks the Actions read permission."""


class GitHubRateLimitError(GitHubError):
    """The GitHub API rate limit is used up (60 per hour without a token)."""


class GitHubRequestError(GitHubError):
    """GitHub rejected the request or returned an answer OpsPilot cannot use."""


class RagError(OpsPilotError):
    """Base class for knowledge base (RAG) errors."""


class EmbeddingError(RagError):
    """The embedding model could not be loaded or failed to embed text."""


class VectorStoreError(RagError):
    """The vector store (ChromaDB) failed or does not match the embedding model."""

class IncidentStoreError(OpsPilotError):
    """The incident database could not be opened or a database operation failed."""


class MemoryStoreError(OpsPilotError):
    """The notes database could not be opened or a notes operation failed."""


class RegistryStoreError(OpsPilotError):
    """The application registry database could not be opened or a registry operation failed."""


class ClusterNotConfiguredError(OpsPilotError):
    """A cluster is not registered, or this server has no kubeconfig for its credentials_ref."""


class AlertStoreError(OpsPilotError):
    """The alert database could not be opened or a database operation failed."""


class ApprovalStoreError(OpsPilotError):
    """The approval database could not be opened or a database operation failed."""


class AuditStoreError(OpsPilotError):
    """The audit database could not be opened or a database operation failed."""


class ExecutionStoreError(OpsPilotError):
    """The execution database could not be opened or a database operation failed."""


class VerificationStoreError(OpsPilotError):
    """The verification database could not be opened or a database operation failed."""


class AuthStoreError(OpsPilotError):
    """The user database could not be opened or a database operation failed."""


class SecurityReportError(OpsPilotError):
    """The folder with the Trivy reports cannot be read."""
