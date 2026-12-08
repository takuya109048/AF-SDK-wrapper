import re

import afsdk_wrapper


def test_version_is_semantic_version() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", afsdk_wrapper.__version__)
