"""Shared test setup: the synthetic samples are generated again when samples/ is missing.

A copy of the source code without its data files has no samples/ and no tests/fixtures/. The samples come from
tools/synthlog.py with fixed seeds, so they are made again here, the same byte for byte. The fixtures are cuts of
real flights and cannot be made again: the tests that need them are skipped (see real_flight() in the test files).
"""
import config
from tools import synthlog


def pytest_sessionstart(session):
    synthlog.ensure_samples(config.SAMPLES_DIR)
