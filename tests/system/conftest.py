"""System tests: the whole app, running, used the way the page uses it. Run by `make test-system` (and CI's system job).

They need the stack up (make test-system starts it on the 50-painting fixture with fake lenses, so no key and no
cost), so they carry the `system` marker and are skipped unless APP_URL is set: the page's address, whose nginx
forwards /api/* to the API and /agent/* to the agents, exactly as in the browser.
"""

import os

import httpx
import pytest

APP_URL = os.environ.get("APP_URL", "").rstrip("/")


def pytest_configure(config):
    config.addinivalue_line("markers", "system: needs the running app (make test-system)")


def pytest_collection_modifyitems(items):
    for item in items:
        item.add_marker(pytest.mark.system)
        if not APP_URL:
            item.add_marker(pytest.mark.skip(reason="APP_URL not set: these tests need the running app"))


@pytest.fixture(scope="session")
def app():
    with httpx.Client(base_url=APP_URL, timeout=120) as client:
        yield client
