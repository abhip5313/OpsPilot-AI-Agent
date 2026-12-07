"""One write access per cluster, from the executor's own list of kubeconfigs.

The key is the CLUSTER ID of the registry (EXECUTOR_KUBECONFIGS in backend/.env). There is NO fallback: a cluster that is
not in the list has no write access at all, never the default kubeconfig and never the read-only one.
"""

import threading
from collections.abc import Callable, Mapping

from app.core.exceptions import ClusterNotConfiguredError
from app.remediation.k8s_writer import K8sWriter

WriterFactory = Callable[[str], K8sWriter]


class ClusterWriters:
    """Gives the writer of a cluster, created on first use."""

    def __init__(self, kubeconfigs: Mapping[str, str], writer_factory: WriterFactory) -> None:
        self._kubeconfigs = dict(kubeconfigs)
        self._factory = writer_factory
        self._cache: dict[str, K8sWriter] = {}
        self._lock = threading.Lock()

    def for_cluster(self, cluster_id: str) -> K8sWriter:
        """Raises ClusterNotConfiguredError if no executor kubeconfig is configured for the cluster."""
        path = self._kubeconfigs.get(cluster_id, "").strip()
        if not path:
            raise ClusterNotConfiguredError(f"no executor kubeconfig is configured for cluster '{cluster_id}'")
        with self._lock:
            writer = self._cache.get(path)
            if writer is None:
                writer = self._factory(path)
                self._cache[path] = writer
            return writer