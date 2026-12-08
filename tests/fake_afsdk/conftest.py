from collections.abc import Iterator

import pytest
from afsdk_fake import reset_environment


@pytest.fixture(autouse=True)
def _reset_fake_environment() -> Iterator[None]:
    reset_environment()
    yield
    reset_environment()
