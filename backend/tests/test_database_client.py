"""One database client per request, without reading the CA certificates each time.

Reading them took 96% of the time to build a client, and seven requests at once
(one visit to Today) slowed each other down from 25 ms to 850 ms."""

from __future__ import annotations

import json
import ssl
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from libs.auth import client as auth_client


class _Echo(BaseHTTPRequestHandler):
    """Answers every read with the identity it was sent."""

    def do_GET(self):  # noqa: N802 - http.server's name
        body = json.dumps(
            [{"seen": self.headers.get("Authorization"), "path": self.path.split("?")[0]}]
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class _Server(ThreadingHTTPServer):
    request_queue_size = 64  # the default of 5 refuses some of the parallel calls


@pytest.fixture
def database(monkeypatch):
    server = _Server(("127.0.0.1", 0), _Echo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("SUPABASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon-key")
    yield server
    server.shutdown()
    server.server_close()


def test_the_certificates_are_read_once(database, monkeypatch):
    auth_client.get_supabase(access_token="warm-up")
    reads = []
    real = ssl.SSLContext.load_verify_locations
    monkeypatch.setattr(
        ssl.SSLContext,
        "load_verify_locations",
        lambda self, *a, **k: reads.append(1) or real(self, *a, **k),
    )
    for n in range(5):
        auth_client.get_supabase(access_token=f"user-{n}").table("portfolios")
    assert reads == []


def test_requests_at_the_same_time_never_carry_another_users_identity(database):
    def read(n: int):
        client = auth_client.get_supabase(access_token=f"user-{n}")
        return [client.table("portfolios").select("*").execute().data[0] for _ in range(3)]

    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(read, range(24)))
    for n, rows in enumerate(answers):
        assert rows == [{"seen": f"Bearer user-{n}", "path": "/rest/v1/portfolios"}] * 3


def test_certificates_are_still_checked():
    context = auth_client._tls()
    assert context.verify_mode is ssl.CERT_REQUIRED and context.check_hostname
    assert context.cert_store_stats()["x509_ca"] > 50
