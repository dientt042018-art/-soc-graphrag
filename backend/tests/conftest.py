import os
from pathlib import Path

import pytest


def _artifact(variable: str) -> Path:
    value = os.environ.get(variable)
    if not value:
        pytest.skip(f"Set {variable} to run the optional archive fixture")
    path = Path(value)
    if not path.is_absolute() or not path.is_file():
        pytest.fail(f"{variable} must point to an existing absolute file")
    return path


@pytest.fixture
def russell_sample() -> Path:
    return _artifact("SOC_TEST_RUSSELL_SAMPLE")


@pytest.fixture
def russell_archive() -> Path:
    return _artifact("SOC_TEST_RUSSELL_ARCHIVE")
