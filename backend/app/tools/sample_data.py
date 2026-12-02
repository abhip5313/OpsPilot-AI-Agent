"""Sample data used by the read-only tools until real integrations exist (Module 2)."""

SAMPLE_APPLICATIONS: dict[str, dict[str, str]] = {
    "demo-api": {
        "name": "Demo API",
        "environment": "staging",
        "cluster": "kind-local",
        "namespace": "demo",
        "repository": "example/demo-api",
        "runtime": "Java 21 / Spring Boot",
    },
    "demo-web": {
        "name": "Demo Web",
        "environment": "staging",
        "cluster": "kind-local",
        "namespace": "demo",
        "repository": "example/demo-web",
        "runtime": "React / nginx",
    },
}

SAMPLE_POD_STATUS: dict[str, dict[str, object]] = {
    "demo-api": {
        "pod": "demo-api-7c9f8b6d5-x2k4q",
        "phase": "Running",
        "waiting_reason": "CrashLoopBackOff",
        "restart_count": 7,
        "last_termination_reason": "OOMKilled",
        "last_exit_code": 137,
        "memory_limit": "512Mi",
    },
    "demo-web": {
        "pod": "demo-web-5d7c4f9b8-m8p2z",
        "phase": "Running",
        "waiting_reason": None,
        "restart_count": 0,
        "last_termination_reason": None,
        "last_exit_code": None,
        "memory_limit": "128Mi",
    },
}

SAMPLE_LOGS: dict[str, list[str]] = {
    "demo-api": [
        "2026-12-02T09:58:01Z INFO  Starting DemoApiApplication on demo-api-7c9f8b6d5-x2k4q",
        "2026-12-02T09:58:04Z INFO  Tomcat started on port 8080",
        "2026-12-02T09:58:09Z INFO  Loading property listings cache",
        "2026-12-02T09:58:15Z WARN  Cache size 480MB approaching heap limit",
        "2026-12-02T09:58:18Z WARN  GC overhead high: 92% time spent in garbage collection",
        "2026-12-02T09:58:21Z ERROR java.lang.OutOfMemoryError: Java heap space",
        "2026-12-02T09:58:21Z ERROR   at com.demo.cache.ListingCache.load(ListingCache.java:88)",
        "2026-12-02T09:58:22Z INFO  Shutting down due to fatal error",
    ],
    "demo-web": [
        "2026-12-02T09:50:01Z INFO  nginx started",
        "2026-12-02T09:50:05Z INFO  GET /health 200",
        "2026-12-02T09:51:10Z INFO  GET / 200",
        "2026-12-02T09:52:44Z INFO  GET /listings 200",
    ],
}
