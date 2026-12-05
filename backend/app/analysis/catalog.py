"""What each recognised problem means and how to approach it.

These are plans only: nothing here is ever executed by OpsPilot. A step of kind "check" is read-only and may
carry a command hint (only read-only commands are allowed, see ALLOWED_COMMAND_PREFIXES). A step of kind
"change" alters something, never carries a command, and always needs human approval.
The ids are the ids of the log analysis rules (signatures.py), so a cause, a rule and a past incident share one name.
"""

from dataclasses import dataclass
from typing import Literal

StepKind = Literal["check", "change"]

ALLOWED_COMMAND_PREFIXES = (
    "kubectl get ",
    "kubectl describe ",
    "kubectl logs ",
    "kubectl top ",
    "docker ps",
    "docker inspect ",
    "docker logs ",
    "terraform validate",
    "terraform fmt",
    "terraform plan",
    "terraform show",
)


@dataclass(frozen=True)
class Step:
    """One step of a plan. {ns} and {pod} in a command are filled in from the evidence."""

    kind: StepKind
    text: str
    command: str | None = None


@dataclass(frozen=True)
class CauseInfo:
    """Explanation and plan of one cause. A symptom (crash loop, HTTP 500) usually hides a deeper cause."""

    explanation: str
    steps: tuple[Step, ...]
    symptom: bool = False


def check(text: str, command: str | None = None) -> Step:
    return Step("check", text, command)


def change(text: str) -> Step:
    return Step("change", text, None)


DESCRIBE_POD = "kubectl describe pod {pod} -n {ns}"
LOGS_PREVIOUS = "kubectl logs {pod} -n {ns} --previous"
LOGS_TAIL = "kubectl logs {pod} -n {ns} --tail=100"
GET_PODS = "kubectl get pods -n {ns} -o wide"
GET_SERVICES = "kubectl get svc -n {ns}"
GET_ENDPOINTS = "kubectl get endpoints -n {ns}"
TOP_PODS = "kubectl top pod -n {ns}"

CATALOG: dict[str, CauseInfo] = {
    "oom_killed": CauseInfo(
        "The container used more memory than its limit and was killed (exit code 137).",
        (
            check("Read the last termination reason and the memory limit of the container.", DESCRIBE_POD),
            check("Compare the memory limit with the real memory use of the pods.", TOP_PODS),
            change("Raise the memory limit and request of the Deployment to fit the measured peak, or fix the memory leak."),
        ),
    ),
    "crash_loop": CauseInfo(
        "The container starts, exits and is restarted again and again. This is a symptom: the cause is in the exit code and the logs.",
        (
            check("Read the exit code and last state of the container.", DESCRIBE_POD),
            check("Read the logs of the previous (crashed) container.", LOGS_PREVIOUS),
            change("Fix the cause shown in the previous logs, then roll out the corrected Deployment."),
        ),
        symptom=True,
    ),
    "image_pull": CauseInfo(
        "Kubernetes cannot download the container image: wrong name or tag, missing registry credentials, or a rate limit.",
        (
            check("Read the exact pull error in the events of the pod.", DESCRIBE_POD),
            check("Check that the image name and tag exist in the registry (and, in kind, that the image was loaded into the cluster).", None),
            change("Correct the image name or tag, or add imagePullSecrets for a private registry."),
        ),
    ),
    "probe_failed": CauseInfo(
        "A liveness, readiness or startup probe fails: the pod is restarted or receives no traffic.",
        (
            check("Read the probe definition and the failure reason.", DESCRIBE_POD),
            check("Check whether the Service has ready endpoints.", GET_ENDPOINTS),
            change("Fix the probe path or port, raise its timeout, or add a startupProbe for a slow start."),
        ),
        symptom=True,
    ),
    "scheduling_failed": CauseInfo(
        "The scheduler cannot place the pod on any node: not enough cpu or memory, a taint, or a volume that is not ready.",
        (
            check("Read the FailedScheduling message: it counts the nodes for each reason.", DESCRIBE_POD),
            check("Compare the requests of the pod with the free capacity of the nodes.", "kubectl get nodes"),
            change("Lower the resource requests, free capacity, or add node capacity."),
        ),
    ),
    "eviction_disk": CauseInfo(
        "The node is short of disk or memory and the kubelet evicts pods.",
        (
            check("Find the evicted pods and the node they ran on.", GET_PODS),
            check("Read the resource use of the nodes.", "kubectl top node"),
            change("Set realistic requests and limits (including ephemeral-storage) and free disk space on the node."),
        ),
    ),
    "segfault": CauseInfo(
        "The process crashed with a segmentation fault (exit code 139), usually in native code.",
        (
            check("Read the logs of the crashed container.", LOGS_PREVIOUS),
            change("Rebuild or upgrade the application image or its native libraries, and report the crash to the application owners."),
        ),
    ),
    "command_not_found": CauseInfo(
        "The command or entrypoint of the container does not exist or is not executable (exit code 126 or 127).",
        (
            check("Read the command, args and image of the container.", DESCRIBE_POD),
            change("Fix the command, args or ENTRYPOINT, and make sure the binary exists in the image."),
        ),
    ),
    "permission_denied": CauseInfo(
        "The process is not allowed to read, write or execute something.",
        (
            check("Find the path or operation in the logs.", LOGS_TAIL),
            change("Fix the file permissions or the user in the securityContext of the container."),
        ),
    ),
    "port_in_use": CauseInfo(
        "The application cannot start because its port is already used by another process.",
        (
            check("Read the startup error in the logs.", LOGS_PREVIOUS),
            change("Use a free port, or stop the other process in the same pod."),
        ),
    ),
    "missing_config": CauseInfo(
        "A required environment variable, ConfigMap key or Secret key is missing, so the application cannot start.",
        (
            check("Read the container state and the name of the missing setting.", DESCRIBE_POD),
            check("List the ConfigMaps of the namespace.", "kubectl get configmap -n {ns}"),
            change("Add the missing setting and redeploy. Do not copy secrets into chat or logs."),
        ),
    ),
    "connection_refused": CauseInfo(
        "The application cannot connect to something it depends on: nothing listens at that address and port.",
        (
            check("Check that the dependency is running.", GET_PODS),
            check("Check that the Service of the dependency has endpoints.", GET_ENDPOINTS),
            change("Start or repair the dependency, or correct its host and port in the configuration."),
        ),
    ),
    "dns_failure": CauseInfo(
        "A host name cannot be resolved: wrong name, missing Service, or a cluster DNS problem.",
        (
            check("List the Services of the namespace and compare the names.", GET_SERVICES),
            change("Correct the host or Service name, and check the cluster DNS."),
        ),
    ),
    "timeout": CauseInfo(
        "A call to a dependency took too long: the dependency is slow or overloaded, or the timeout is too short.",
        (
            check("Look for the slow call in the logs.", LOGS_TAIL),
            check("Check cpu and memory use of the pods.", TOP_PODS),
            change("Fix the slow dependency, or raise the timeout and resources if that is justified."),
        ),
    ),
    "database_error": CauseInfo(
        "The application has a database problem: it cannot connect, the credentials are wrong, or the connections are used up.",
        (
            check("Read the database error in the logs.", LOGS_TAIL),
            check("Check that the database pod or service is running.", GET_PODS),
            change("Restore the database, fix the credentials, or raise the connection pool and server limits."),
        ),
    ),
    "http_5xx": CauseInfo(
        "The application answers with server errors (HTTP 5xx). This is a symptom: look for the exception or the failing dependency.",
        (
            check("Find the first error at the time of the first 5xx.", LOGS_TAIL),
            check("Compare the time of the first error with the last deployment.", "kubectl get pods -n {ns}"),
            change("Fix the code or the dependency. If the errors started with a deployment, roll back to the last good version."),
        ),
        symptom=True,
    ),
    "unhandled_exception": CauseInfo(
        "The application raised an exception that nothing handled.",
        (
            check("Read the stack trace in the logs.", LOGS_TAIL),
            change("Fix the bug shown in the stack trace. If it started with a deployment, roll back to the last good version."),
        ),
    ),
    "auth_failure": CauseInfo(
        "An authentication or permission check failed: wrong, expired or missing credentials.",
        (
            check("Find which call is refused in the logs.", LOGS_TAIL),
            change("Check the token, its expiry and its permissions, then update the Secret. Never paste secrets into chat."),
        ),
    ),
    "unhealthy_container": CauseInfo(
        "A Docker container reports unhealthy: its HEALTHCHECK fails.",
        (
            check("List the containers and their health.", "docker ps"),
            check("Read the last health check results of the container.", "docker inspect <container>"),
            check("Read the container logs.", "docker logs --tail 100 <container>"),
            change("Fix the HEALTHCHECK command, port or start period, or fix the application."),
        ),
        symptom=True,
    ),
    "terraform_lock": CauseInfo(
        "Terraform cannot lock the state: another run is active, or an earlier run left a stale lock.",
        (
            check("Read the Lock Info (who, when) and confirm that no run is active.", None),
            change("Wait for the other run. Only if you are sure that no run is active, release the lock with terraform force-unlock."),
        ),
    ),
    "terraform_error": CauseInfo(
        "Terraform stops at init, validate or plan because of a configuration, version or credential error.",
        (
            check("Validate the configuration (it needs no credentials).", "terraform validate"),
            check("Read the first error of the plan.", "terraform plan"),
            change("Fix the first error, then plan again and review the plan before any apply."),
        ),
    ),
    "ci_step_failed": CauseInfo(
        "A CI/CD step failed. Later errors are often only consequences of the first failed step.",
        (
            check("Open the failed run and read the first failed step.", None),
            change("Fix the code, test or workflow file. Re-running a deployment job needs approval."),
        ),
    ),
}