"""Tests always use mocks: real keys set in the shell never reach a test."""

import os

from app.config import Settings
from tests.conftest import REAL_KEYS


def test_real_keys_are_removed_for_tests() -> None:
    assert not any(os.environ.get(k) for k in REAL_KEYS)
    settings = Settings()
    assert not settings.sarvam_api_key
    assert not settings.wispr_api_key
