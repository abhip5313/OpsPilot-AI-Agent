"""One read-only Kubernetes reader per registered cluster.

A cluster in the registry holds only a credentials_ref (a NAME). This server maps the name to a read-only
kubeconfig (KUBE_CONFIGS in backend/.env). A cluster without credentials_ref, or with the name "default", uses
the normal reader (KUBE_CONFIG_PATH). Readers are created on first use and kept; they connect lazily.
"""

import threading
from collections.abc import Callable, Mapping

from app.core.exceptions import ClusterNotConfiguredError
from app.integrations.k8s_reader import K8sReader
from app.registry.store import RegistryStore

DEFAULT_REF = "default"
ReaderFactory = Callable[[str], K8sReader]


class ClusterReaders:
    """Gives the read-only reader of a registered cluster."""

    def __init__(
        self,
        registry: RegistryStore,
        default_reader: K8sReader,
        kube_configs: Mapping[str, str],
        reader_factory: ReaderFactory,
    ) -> None:
        self._registry = registry
        self._default = default_reader
        self._kube_configs = dict(kube_configs)
        self._factory = reader_factory
        self._cache: dict[str, K8sReader] = {}
        self._lock = threading.Lock()

    def for_cluster(self, cluster_id: str) -> K8sReader:
        """The reader of a cluster.

        Raises:
            ClusterNotConfiguredError: the cluster is not registered or has no kubeconfig on this server.
            RegistryStoreError: the registry database failed.
        """
        cluster = self._registry.get_cluster(cluster_id)
        if cluster is None:
            raise ClusterNotConfiguredError(f"cluster '{cluster_id}' is not registered")
        ref = cluster.credentials_ref
        if ref is None or ref == DEFAULT_REF:
            return self._default
        path = self._kube_configs.get(ref, "").strip()
        if not path:
            raise ClusterNotConfiguredError(f"no kubeconfig is configured for credentials_ref '{ref}'")
        with self._lock:
            reader = self._cache.get(path)
            if reader is None:
                reader = self._factory(path)
                self._cache[path] = reader
            return reader