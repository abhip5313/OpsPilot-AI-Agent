"""Live tests that need a running Docker engine and the opspilot-redis container."""

import pytest

from app.core.exceptions import DockerUnavailableError
from app.integrations.docker_reader import DockerSdkReader

pytestmark = pytest.mark.integration


@pytest.fixture
def reader() -> DockerSdkReader:
    docker_reader = DockerSdkReader()
    try:
        docker_reader.list_containers()
    except DockerUnavailableError:
        pytest.skip("Docker is not running")
    return docker_reader


def test_lists_real_containers(reader: DockerSdkReader) -> None:
    names = [c.name for c in reader.list_containers()]
    assert "opspilot-redis" in names


def test_reads_logs_and_stats_of_redis(reader: DockerSdkReader) -> None:
    assert reader.get_logs("opspilot-redis", tail=5).tail == 5
    assert reader.get_stats("opspilot-redis").memory_usage_mb > 0