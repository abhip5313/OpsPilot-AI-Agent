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