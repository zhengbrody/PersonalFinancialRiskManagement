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
