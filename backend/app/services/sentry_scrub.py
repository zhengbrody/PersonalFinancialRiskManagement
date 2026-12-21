"""Sentry privacy boundary: never export URL query strings or fragments, nor a
provider key held in a stack frame's local variables."""

from __future__ import annotations

import re
from typing import Any

# A provider key inside a URL or query string: FRED's api_key, Massive's apiKey.
_KEY_PARAM = re.compile(r"(?i)\b(api_?key)=[^&\s'\"]+")
# A variable that holds a key by name.
_KEY_NAME = re.compile(r"(?i)api_?key|secret|token|password")


def _strip(value: str) -> str:
    return value.split("?", 1)[0].split("#", 1)[0]


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        return _KEY_PARAM.sub(r"\1=[Filtered]", value)
    if isinstance(value, dict):
        return {
            k: "[Filtered]" if _KEY_NAME.search(str(k)) else _redact(v) for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def _scrub_frames(event: dict[str, Any]) -> None:
    """Local variables can hold a request URL with its key (``query`` and
    ``url`` are not names the SDK filters by itself)."""
    holders = [
        *event.get("exception", {}).get("values", []),
        *event.get("threads", {}).get("values", []),
    ]
    for holder in holders:
        frames = (
            (holder.get("stacktrace") or {}).get("frames") if isinstance(holder, dict) else None
        )
        for frame in frames or []:
            if isinstance(frame, dict) and isinstance(frame.get("vars"), dict):
                frame["vars"] = _redact(frame["vars"])


def before_send(event: dict[str, Any], _hint: dict[str, Any]) -> dict[str, Any]:
    request = event.get("request")
    if isinstance(request, dict):
        if isinstance(request.get("url"), str):
            request["url"] = _strip(request["url"])
        request.pop("query_string", None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            for key, value in list(headers.items()):
                if str(key).lower() == "referer" and isinstance(value, str):
                    headers[key] = _strip(value)
    for crumb in event.get("breadcrumbs", {}).get("values", []):
        if isinstance(crumb, dict) and isinstance(crumb.get("message"), str):
            # A debug log of an outgoing request carries its URL in the text.
            crumb["message"] = _redact(crumb["message"])
        data = crumb.get("data") if isinstance(crumb, dict) else None
        if isinstance(data, dict):
            for key in ("url", "from", "to"):
                if isinstance(data.get(key), str):
                    data[key] = _strip(data[key])
            # The SDK's outgoing-HTTP breadcrumbs keep the query string in
            # separate fields; provider keys (FRED's api_key, Massive's
            # apiKey) travel there.
            data.pop("http.query", None)
            data.pop("http.fragment", None)
    _scrub_frames(event)
    return event
