"""Shared test setup.

Windows: tests that cannot pass on Windows yet are skipped there one by one, by
name, with the reason, so the Windows job stays required and blocks every other
test (never the whole job). Fix the cause, then delete the line.
"""

from __future__ import annotations

import sys

import pytest

WINDOWS_KNOWN_FAILURES: dict[str, str] = {}


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if sys.platform != "win32":
        return
    for item in items:
        reason = WINDOWS_KNOWN_FAILURES.get(item.nodeid.split("[", 1)[0].replace("\\", "/"))
        if reason:
            item.add_marker(pytest.mark.skip(reason=f"Windows: {reason}"))
