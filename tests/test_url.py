import pytest

from artex_cli.api import normalize_url
from artex_cli.errors import UsageError


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("http://artex.test:8787", "http://artex.test:8787"),
        ("https://artex.test", "https://artex.test"),
        ("  http://artex.test:8787 \n", "http://artex.test:8787"),
        ("HTTP://artex.test:8787", "http://artex.test:8787"),
        ("artex.test:8787", "http://artex.test:8787"),
        ("localhost:8787", "http://localhost:8787"),
        ("127.0.0.1:8787", "http://127.0.0.1:8787"),
        ("http://artex.test:8787/", "http://artex.test:8787"),
        ("http://artex.test:8787/login", "http://artex.test:8787"),
        ("http://artex.test:8787/tasks/7?tab=a#log", "http://artex.test:8787"),
        ("artex.test:8787/login", "http://artex.test:8787"),
        ("http://[::1]:8787/login", "http://[::1]:8787"),
        ("[::1]:8787", "http://[::1]:8787"),
    ],
)
def test_normalizes(raw, expected):
    assert normalize_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "ftp://artex.test",
        "file:///etc/hosts",
        "http://",
        "http://:8787",
        "http://artex.test:0",
        "http://artex.test:99999",
        "http://artex.test:port",
        "http://[::1",
        "http://ar tex.test:8787",
        "http://user@artex.test",
        "http://user:hunter2@artex.test",
        "user:hunter2@artex.test:8787",
    ],
)
def test_rejects(raw):
    with pytest.raises(UsageError) as caught:
        normalize_url(raw)
    assert "hunter2" not in str(caught.value)
