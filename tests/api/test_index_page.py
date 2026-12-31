import os

import pytest

if not os.environ.get("TFACTORY_TARGET_URL"):
    pytest.skip(
        "needs the running app: set TFACTORY_TARGET_URL", allow_module_level=True
    )

# Criterion (AC#12): GET / returns a web page (HTML) without external resources.
import re
import urllib.request


def _get(path):
    base_url = os.environ["TFACTORY_TARGET_URL"]
    with urllib.request.urlopen(f"{base_url}{path}", timeout=10) as resp:
        return resp.status, resp.headers, resp.read().decode("utf-8", errors="replace")


def test_index_page_returns_200_html():
    status, headers, body = _get("/")
    assert status == 200
    assert "text/html" in headers.get("Content-Type", "")
    assert "<html" in body.lower()


def test_index_page_has_no_external_resources():
    _, _, body = _get("/")
    external = re.findall(
        r"""(?:src|href)\s*=\s*["'](?:https?:)?//[^"']+["']""",
        body,
        flags=re.IGNORECASE,
    )
    assert external == []
