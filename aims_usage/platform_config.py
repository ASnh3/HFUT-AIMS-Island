"""School AIMS entry point shared by the widget and WebView2 worker."""

from __future__ import annotations

import os
from urllib.parse import urlsplit, urlunsplit


DEFAULT_PLATFORM_URL = "http://172.31.243.207/"


def platform_url() -> str:
    override = os.environ.get("AIMS_PLATFORM_URL", "").strip()
    return override if override and valid_platform_url(override) else DEFAULT_PLATFORM_URL


def openai_base_url(raw_url: str | None = None) -> str:
    """Return the OpenAI-compatible ``.../v1`` Base URL for the platform entry."""
    target = (raw_url or "").strip()
    if not target or not valid_platform_url(target):
        target = platform_url()
    parsed = urlsplit(target)
    path = parsed.path.rstrip("/")
    if path.lower().endswith("/v1"):
        path = path[:-3].rstrip("/")
    v1_path = f"{path}/v1" if path else "/v1"
    return urlunsplit((parsed.scheme, parsed.netloc, v1_path, "", ""))


def valid_platform_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme in ("https", "http")
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.port != 0
            and not any(ch.isspace() or ch == "\\" for ch in value)
        )
    except ValueError:
        return False
