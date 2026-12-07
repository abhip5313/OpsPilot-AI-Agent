"""The demo cluster and applications that exist after the first start.

They are the same values as the old sample registry, so everything that worked before keeps working.
They are only added when missing: a change made later (a new name, an application set inactive) is
never overwritten when the server starts again.
"""

from app.registry.models import ApplicationCreate, ClusterCreate

DEMO_CLUSTER = ClusterCreate(
    id="kind-local",
    name="Local kind cluster",
    kind="kind",
    description="Development cluster on this computer.",
)

DEMO_APPLICATIONS: tuple[ApplicationCreate, ...] = (
    ApplicationCreate(
        id="demo-api",
        name="Demo API",
        environment="staging",
        cluster_id="kind-local",
        namespace="demo",
        repository="example/demo-api",
        runtime="Java 21 / Spring Boot",
    ),
    ApplicationCreate(
        id="demo-web",
        name="Demo Web",
        environment="staging",
        cluster_id="kind-local",
        namespace="demo",
        repository="example/demo-web",
        runtime="React / nginx",
    ),
)