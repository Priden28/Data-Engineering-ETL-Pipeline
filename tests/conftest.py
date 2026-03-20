# tests/conftest.py
# Shared pytest configuration.
# Suppresses transform module logging during tests to keep output clean.

import logging
import pytest


@pytest.fixture(autouse=True)
def suppress_transform_logs():
    """Silence INFO/WARNING logs from transform.py during tests."""
    logging.getLogger("transform").setLevel(logging.CRITICAL)
    yield
    logging.getLogger("transform").setLevel(logging.DEBUG)
