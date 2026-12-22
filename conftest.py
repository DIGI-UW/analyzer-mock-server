"""Test setup shared by every module.

The file templates generate from Bridge profiles they pin by ID and revision, and the fixtures
are checked against those profiles. The mock keeps no copy of a profile: the tests read the
Bridge's own files from the directory ANALYZER_BRIDGE_PROFILES_DIR names.
"""

import os

import pytest


def pytest_configure(config):
    directory = os.environ.get("ANALYZER_BRIDGE_PROFILES_DIR")
    if not directory or not os.path.isdir(directory):
        raise pytest.UsageError(
            "Set ANALYZER_BRIDGE_PROFILES_DIR to the Bridge's "
            "src/main/resources/analyzer-profiles directory to run the tests.")
