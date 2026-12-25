from backend.app.services.sentry_scrub import before_send


def test_sentry_scrub_removes_query_fragment_and_referer():
    event = {
        "request": {
            "url": "https://mindmarket.app/share/risk-card?token=secret#x",
            "query_string": "token=secret",
            "headers": {"Referer": "https://mindmarket.app/share?token=secret"},
        },
        "breadcrumbs": {"values": [{"data": {"url": "/share?token=secret#x"}}]},
    }
    out = before_send(event, {})
    assert out["request"]["url"] == "https://mindmarket.app/share/risk-card"
    assert "query_string" not in out["request"]
    assert out["request"]["headers"]["Referer"] == "https://mindmarket.app/share"
    assert out["breadcrumbs"]["values"][0]["data"]["url"] == "/share"


def test_sentry_scrub_drops_outgoing_request_query_from_breadcrumbs():
    """sentry-sdk's httplib integration records an outgoing request's query in
    ``http.query`` beside ``url`` — where upstream API keys travel."""
    crumb = {
        "type": "http",
        "category": "httplib",
        "data": {
            "url": "https://api.stlouisfed.org/fred/series/observations",
            "http.query": "series_id=DFF&api_key=secret-key&file_type=json",
            "http.fragment": "",
            "http.method": "GET",
        },
    }
    out = before_send({"breadcrumbs": {"values": [crumb]}}, {})
    data = out["breadcrumbs"]["values"][0]["data"]
    assert "secret-key" not in repr(out)
    assert "http.query" not in data and "http.fragment" not in data
    assert data["http.method"] == "GET"


def test_a_failed_fred_request_never_carries_its_key_in_frame_variables(monkeypatch):
    """Built the way the SDK builds an event, with local variables: the request
    URL and query sit in frames under names the SDK does not filter."""
    import sys

    from sentry_sdk.utils import event_from_exception

    from backend.app.services import macro_data

    def fail(url):
        raise RuntimeError("upstream down")

    monkeypatch.setattr(macro_data, "_http_get", fail)
    try:
        macro_data._fred_api_points("DFF", "2026-01-01", "secret-key-123")
    except macro_data.FredUnavailable:
        exc_info = sys.exc_info()
    else:  # pragma: no cover - the request was made to fail
        raise AssertionError("expected FredUnavailable")
    # Default options: local variables included, as in production.
    event, hint = event_from_exception(exc_info)

    def carried(e):
        # Frame variables and the error text; the source lines quote this test.
        values = e["exception"]["values"]
        frames = [f for v in values for f in v["stacktrace"]["frames"]]
        return repr([f.get("vars") for f in frames] + [v.get("value") for v in values])

    assert "secret-key-123" in carried(event)  # the SDK alone keeps it
    assert "secret-key-123" not in carried(before_send(event, hint))


def test_a_debug_log_of_a_request_has_its_key_removed():
    crumb = {
        "category": "urllib3.connectionpool",
        "message": 'https://api.example "GET /fred/series/observations?series_id=DFF&apiKey=k9 HTTP/1.1" 200',
    }
    out = before_send({"breadcrumbs": {"values": [crumb]}}, {})
    message = out["breadcrumbs"]["values"][0]["message"]
    assert "k9" not in message and "apiKey=[Filtered]" in message
