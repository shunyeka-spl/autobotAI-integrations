"""The REST executor must not forward credential headers across a redirect.

Uses two local HTTP stub servers (different ports, so different origins).
No external network calls.
"""

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock

import pytest
import requests

from autobotAI_integrations.base import (
    BaseService,
    CredentialSafeRedirectSession,
    redact_headers,
    redact_params,
)

CREDENTIAL_HEADERS = {
    "Authorization": "Bearer secret-bearer",
    "X-Api-Key": "secret-api-key",
    "x-token": "secret-x-token",
    "Netskope-Api-Token": "secret-netskope",
}


class _Recorder(BaseHTTPRequestHandler):
    redirect_to = None
    seen = None

    def _handle(self):
        type(self).seen.append({"path": self.path, "headers": dict(self.headers)})
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        target = type(self).redirect_to
        if target and self.path.startswith("/start"):
            self.send_response(int(self.path.rsplit("/", 1)[-1]) if self.path.count("/") > 1 else 302)
            self.send_header("Location", target() if callable(target) else target)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = _handle
    do_POST = _handle

    def log_message(self, *args):
        pass


def _start(handler_cls):
    server = HTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


@pytest.fixture
def servers(monkeypatch):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NO_PROXY", "*")

    origin_cls = type("Origin", (_Recorder,), {"seen": [], "redirect_to": None})
    other_cls = type("Other", (_Recorder,), {"seen": [], "redirect_to": None})
    origin = _start(origin_cls)
    other = _start(other_cls)
    origin_url = f"http://127.0.0.1:{origin.server_port}"
    other_url = f"http://127.0.0.1:{other.server_port}"
    yield origin_cls, origin_url, other_cls, other_url
    origin.shutdown()
    other.shutdown()


def _service():
    service = BaseService.__new__(BaseService)
    return service


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_cross_origin_redirect_drops_credential_headers(servers, status):
    origin_cls, origin_url, other_cls, other_url = servers
    origin_cls.redirect_to = f"{other_url}/landing"

    result = _service().rest_api_processor(
        url=f"{origin_url}/start/{status}",
        method="POST",
        headers={**CREDENTIAL_HEADERS, "Content-Type": "application/json", "Accept": "application/json"},
        json_data={"a": 1},
    )

    assert result == {"ok": True}
    first = {k.lower(): v for k, v in origin_cls.seen[0]["headers"].items()}
    assert first["x-api-key"] == "secret-api-key"
    assert first["authorization"] == "Bearer secret-bearer"

    landed = {k.lower(): v for k, v in other_cls.seen[0]["headers"].items()}
    for name in CREDENTIAL_HEADERS:
        assert name.lower() not in landed, f"{name} leaked to the redirect target"
    assert landed["accept"] == "application/json"


def test_same_origin_redirect_keeps_credential_headers(servers):
    origin_cls, origin_url, _other_cls, _other_url = servers
    origin_cls.redirect_to = f"{origin_url}/landing"

    result = _service().rest_api_processor(
        url=f"{origin_url}/start/302", method="GET", headers=dict(CREDENTIAL_HEADERS)
    )

    assert result == {"ok": True}
    landed = {k.lower(): v for k, v in origin_cls.seen[1]["headers"].items()}
    assert origin_cls.seen[1]["path"] == "/landing"
    assert landed["x-api-key"] == "secret-api-key"
    assert landed["authorization"] == "Bearer secret-bearer"


def test_basic_auth_dropped_on_cross_origin_redirect(servers):
    origin_cls, origin_url, other_cls, other_url = servers
    origin_cls.redirect_to = f"{other_url}/landing"

    _service().rest_api_processor(url=f"{origin_url}/start/302", auth=("user", "pw"))

    landed = {k.lower() for k in other_cls.seen[0]["headers"]}
    assert "authorization" not in landed


def test_rebuild_auth_strips_custom_headers_on_host_change():
    session = CredentialSafeRedirectSession()
    session.trust_env = False
    prepared = requests.Request(
        "GET", "https://attacker.example/x", headers={**CREDENTIAL_HEADERS, "Accept": "*/*"}
    ).prepare()
    response = MagicMock()
    response.request.url = "https://api.vendor.example/start"

    session.rebuild_auth(prepared, response)

    assert dict(prepared.headers) == {"Accept": "*/*"}


def test_rebuild_auth_keeps_headers_on_https_upgrade_same_host():
    session = CredentialSafeRedirectSession()
    session.trust_env = False
    prepared = requests.Request(
        "GET", "https://api.vendor.example/x", headers=dict(CREDENTIAL_HEADERS)
    ).prepare()
    response = MagicMock()
    response.request.url = "http://api.vendor.example/x"

    session.rebuild_auth(prepared, response)

    assert prepared.headers["X-Api-Key"] == "secret-api-key"


def test_debug_log_redacts_credentials(servers, caplog):
    _origin_cls, origin_url, _other_cls, _other_url = servers
    logger = logging.getLogger("AutobotAI-Integrations")
    previous = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        with caplog.at_level(logging.DEBUG, logger="AutobotAI-Integrations"):
            _service().rest_api_processor(
                url=f"{origin_url}/landing",
                headers={**CREDENTIAL_HEADERS, "Content-Type": "application/json"},
                params={"access_key": "secret-query-key", "limit": 5},
            )
    finally:
        logger.setLevel(previous)
    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "Headers:" in text
    for secret in ("secret-bearer", "secret-api-key", "secret-x-token", "secret-netskope", "secret-query-key"):
        assert secret not in text
    assert "application/json" in text
    assert "'limit': 5" in text


def test_redaction_helpers():
    assert redact_headers({"Accept": "a", "X-Custom-Auth": "s"}) == {"Accept": "a", "X-Custom-Auth": "***"}
    assert redact_params({"api_key": "s", "page": 2}) == {"api_key": "***", "page": 2}
    assert redact_headers(None) is None
    assert redact_params({}) == {}
