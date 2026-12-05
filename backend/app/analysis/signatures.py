"""Rules that recognise known problems in log lines (fixed regular expressions, no LLM).

Each rule has a severity and a short question for the knowledge base (the guides of
Step 28), so that a recognised problem can be linked to the guide that explains it.
Every pattern is simple (no nested repeats) and is only run on lines of at most 1000 characters.
"""

import re
from dataclasses import dataclass
from typing import Literal

Severity = Literal["critical", "high", "medium", "low"]
SEVERITY_RANK: dict[str, int] = {"critical": 0, "high": 1, "medium": 2, "low": 3}


@dataclass(frozen=True)
class Signature:
    """One known problem. query and category are used to look up the matching guide."""

    id: str
    title: str
    severity: Severity
    pattern: re.Pattern[str]
    query: str
    category: str | None = None


def _rule(
    rule_id: str, title: str, severity: Severity, pattern: str, query: str, category: str | None = None
) -> Signature:
    return Signature(rule_id, title, severity, re.compile(pattern), query, category)


SIGNATURES: tuple[Signature, ...] = (
    _rule(
        "oom_killed", "Out of memory", "critical",
        r"(?i)out of memory|OutOfMemoryError|cannot allocate memory|MemoryError|heap out of memory"
        r"|oom[- ]?kill|\bOOMKilled\b|Killed process \d+",
        "OOMKilled the container used more memory than its limit and was killed",
    ),
    _rule(
        "crash_loop", "Container crash loop", "high",
        r"CrashLoopBackOff|Back-off restarting failed container",
        "pod CrashLoopBackOff restarting again and again", "kubernetes",
    ),
    _rule(
        "image_pull", "Image cannot be pulled", "high",
        r"ErrImagePull|ImagePullBackOff|manifest unknown|pull access denied|toomanyrequests"
        r"|repository does not exist|Failed to pull image",
        "ImagePullBackOff cannot pull image registry", "kubernetes",
    ),
    _rule(
        "probe_failed", "Health probe failed", "medium",
        r"(?i)\b(?:liveness|readiness|startup) probe failed",
        "liveness readiness startup probe failed", "kubernetes",
    ),
    _rule(
        "scheduling_failed", "Pod cannot be scheduled", "high",
        r"FailedScheduling|Insufficient (?:cpu|memory)|untolerated taint|nodes are available",
        "pod Pending FailedScheduling insufficient cpu memory", "kubernetes",
    ),
    _rule(
        "eviction_disk", "Disk or node pressure", "high",
        r"(?i)no space left on device|low on resource|\bEvicted\b|DiskPressure|MemoryPressure|ephemeral-storage",
        "pod evicted node pressure disk memory", "kubernetes",
    ),
    _rule(
        "segfault", "Segmentation fault", "high",
        r"(?i)segmentation fault|SIGSEGV",
        "exit code 139 segmentation fault", "docker",
    ),
    _rule(
        "command_not_found", "Command or executable not found", "high",
        r"(?i)command not found|executable file not found|exec format error|OCI runtime (?:create|exec) failed",
        "exit code 127 command not found entrypoint", "docker",
    ),
    _rule(
        "permission_denied", "Permission denied", "medium",
        r"(?i)permission denied|\bEACCES\b|operation not permitted",
        "exit code 126 permission denied cannot execute", "docker",
    ),
    _rule(
        "port_in_use", "Port already in use", "high",
        r"(?i)address already in use|\bEADDRINUSE\b|port \d+ is already in use",
        "application crash at startup port already in use CrashLoopBackOff", "kubernetes",
    ),
    _rule(
        "missing_config", "Missing configuration", "high",
        r"(?i)could not resolve placeholder|missing required (?:config|propert|environment)"
        r"|environment variable [\w.-]+ (?:is )?(?:not set|missing|required)"
        r"|KeyError: '[A-Z][A-Z0-9_]+'|configuration property .{1,60} not found",
        "missing environment variable configuration crash at startup after deployment",
    ),
    _rule(
        "connection_refused", "Connection refused", "high",
        r"(?i)connection refused|\bECONNREFUSED\b",
        "connection refused dependency database down http 500",
    ),
    _rule(
        "dns_failure", "Host name cannot be resolved", "medium",
        r"(?i)no such host|name or service not known|temporary failure in name resolution"
        r"|\bENOTFOUND\b|UnknownHostException|getaddrinfo",
        "cannot resolve host name dns failure dependency",
    ),
    _rule(
        "timeout", "Timeout", "medium",
        r"(?i)(?:request|read|connect|connection|socket|operation|query|gateway)\s+time(?:d)?[- ]?out"
        r"|\bETIMEDOUT\b|deadline exceeded|\btimed out\b",
        "timeout calling dependency gateway timeout http 504 http 500",
    ),
    _rule(
        "database_error", "Database connection problem", "high",
        r"(?i)too many connections|remaining connection slots|could not connect to server"
        r"|password authentication failed|access denied for user|communications link failure"
        r"|cannotgetjdbcconnection|hikaripool-\d+ - (?:connection is not available|exception)"
        r"|connection pool exhausted|\bsqlstate\b|psqlexception|operationalerror",
        "database connection error pool exhausted http 500 dependency down",
    ),
    _rule(
        "http_5xx", "HTTP 5xx server errors", "high",
        r'(?i)internal server error|bad gateway|service unavailable|gateway time-?out'
        r'|\bstatus[=: ]+5\d\d\b|HTTP/\d(?:\.\d)?"? 5\d\d\b',
        "application returns HTTP 500 internal server error", "http",
    ),
    _rule(
        "unhandled_exception", "Unhandled exception", "high",
        r"Traceback \(most recent call last\)|Exception in thread|Unhandled(?:Promise)?Rejection"
        r"|\bNullPointerException\b|\bpanic:|Uncaught (?:\w+)?(?:Error|Exception)|\bCaused by: ",
        "unhandled exception stack trace application bug http 500", "http",
    ),
    _rule(
        "auth_failure", "Authentication or permission failure", "medium",
        r"(?i)authentication failed|invalid (?:api[ _-]?key|token|credentials)|\b401 unauthorized"
        r"|\b403 forbidden|\bunauthorized\b",
        "authentication failed invalid credentials secret wrong after deployment",
    ),
    _rule(
        "unhealthy_container", "Container unhealthy", "medium",
        r"(?i)\bunhealthy\b|health ?check failed",
        "docker container unhealthy healthcheck failing", "docker",
    ),
    _rule(
        "terraform_lock", "Terraform state lock", "high",
        r"Error acquiring the state lock",
        "terraform state lock error", "terraform",
    ),
    _rule(
        "terraform_error", "Terraform plan or init error", "high",
        r"Error: (?:Reference to undeclared|Unsupported argument|Unsupported block type|Missing required argument"
        r"|Invalid for_each|Provider configuration not present|Inconsistent dependency lock file"
        r"|No valid credential sources|Unsupported Terraform Core version|Cycle)",
        "terraform plan validate init error", "terraform",
    ),
    _rule(
        "ci_step_failed", "CI/CD step failed", "high",
        r"##\[error\]|Process completed with exit code [1-9]\d*|npm ERR!|Resource not accessible by integration"
        r"|has exceeded the maximum execution time",
        "github actions workflow step failed", "cicd",
    ),
)