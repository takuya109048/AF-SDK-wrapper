from collections.abc import Iterator

import pytest
from afsdk_fake import reset_environment
from afsdk_fake.assets import reset_pi_systems
from afsdk_fake.server import reset_servers


@pytest.fixture(autouse=True)
def _reset_fake_state() -> Iterator[None]:
    reset_environment()
    reset_servers()
    reset_pi_systems()
    yield
    reset_environment()
    reset_servers()
    reset_pi_systems()
