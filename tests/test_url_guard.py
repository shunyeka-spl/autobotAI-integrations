"""REST calls and the HTTP node refuse internal addresses unless agent-based."""
import http.server
import os
import threading
import unittest
from unittest import mock

import urllib3

from autobotAI_integrations.base import BaseService
from autobotAI_integrations.integration_schema import ConnectionTypes
from autobotAI_integrations.utils import url_guard


class _Handler(http.server.BaseHTTPRequestHandler):
    redirect_to = None

    def do_GET(self):
        if self.redirect_to:
            self.send_response(302)
            self.send_header("Location", self.redirect_to)
            self.end_headers()
            return
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _serve(host="127.0.0.1", redirect_to=None):
    handler = type("H", (_Handler,), {"redirect_to": redirect_to})
    server = http.server.ThreadingHTTPServer((host, 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://{host}:{server.server_address[1]}/"


class TestIsPublicAddress(unittest.TestCase):
    def test_internal_addresses(self):
        for address in (
            "127.0.0.1", "127.9.9.9", "10.0.0.5", "172.16.0.1", "192.168.1.1",
            "169.254.169.254", "169.254.170.2", "100.64.0.1", "0.0.0.0",
            "::1", "fe80::1%eth0", "fc00::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1",
            "2002:7f00:0001::1", "224.0.0.1", "not-an-ip",
        ):
            self.assertFalse(url_guard.is_public_address(address), address)

    def test_public_addresses(self):
        for address in ("8.8.8.8", "1.1.1.1", "2606:4700:4700::1111", "::ffff:8.8.8.8"):
            self.assertTrue(url_guard.is_public_address(address), address)


class TestInternalUrlsAllowed(unittest.TestCase):
    def test_blocked_unless_the_process_opts_out(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(url_guard.ALLOW_ENV, None)
            self.assertFalse(url_guard.internal_urls_allowed())
        for value in ("false", "", "yes", "1"):
            with mock.patch.dict(os.environ, {url_guard.ALLOW_ENV: value}):
                self.assertFalse(url_guard.internal_urls_allowed(), value)

    def test_agent_or_self_hosted_opt_out(self):
        for value in ("true", "TRUE", " true "):
            with mock.patch.dict(os.environ, {url_guard.ALLOW_ENV: value}):
                self.assertTrue(url_guard.internal_urls_allowed(), value)


class TestPublicSession(unittest.TestCase):
    def setUp(self):
        self.server, self.url = _serve()
        self.addCleanup(self.server.shutdown)

    def test_loopback_is_refused(self):
        with self.assertRaises(url_guard.InternalURLError):
            url_guard.public_session().get(self.url, timeout=5)

    def test_hostname_is_checked_after_resolving(self):
        with self.assertRaises(url_guard.InternalURLError):
            url_guard.public_session().get(self.url.replace("127.0.0.1", "localhost"), timeout=5)

    def test_a_redirect_to_an_internal_address_is_refused(self):
        inner, inner_url = _serve("127.0.0.2")
        self.addCleanup(inner.shutdown)
        outer, outer_url = _serve(redirect_to=inner_url)
        self.addCleanup(outer.shutdown)
        # Pretend 127.0.0.1 is public: only the redirect target is internal.
        with mock.patch.object(url_guard, "is_public_address", side_effect=lambda a: a == "127.0.0.1"):
            with self.assertRaises(url_guard.InternalURLError):
                url_guard.public_session().get(outer_url, timeout=5)

    def test_proxies_from_the_environment_are_ignored(self):
        with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9", "NO_PROXY": ""}), \
                mock.patch.object(url_guard, "is_public_address", return_value=True):
            response = url_guard.public_session().get(self.url, timeout=5)
        self.assertEqual(response.json(), {"ok": True})

    def test_pool_manager_refuses_loopback(self):
        with self.assertRaises(url_guard.InternalURLError):
            url_guard.public_pool_manager().request("GET", self.url, retries=False)

    def test_pool_manager_allows_public_peers(self):
        with mock.patch.object(url_guard, "is_public_address", return_value=True):
            response = url_guard.public_pool_manager().request("GET", self.url)
        self.assertEqual(response.status, 200)


class TestRestApiProcessor(unittest.TestCase):
    def setUp(self):
        self.server, self.url = _serve()
        self.addCleanup(self.server.shutdown)

    def test_direct_request_to_internal_address_returns_a_client_error(self):
        result = BaseService.rest_api_processor(None, url=self.url, block_internal=True)
        self.assertIn("internal or local address", result["abAI-client-error"])

    def test_without_blocking_the_request_goes_through(self):
        self.assertEqual(BaseService.rest_api_processor(None, url=self.url), {"ok": True})

    def test_a_malformed_url_still_returns_a_client_error(self):
        # requests' URL errors subclass ValueError; they must keep reaching the
        # RequestException handler, blocked or not.
        for block in (False, True):
            result = BaseService.rest_api_processor(None, url="no-scheme.example/x", block_internal=block)
            self.assertIn("Request failed", result["abAI-client-error"], block)

    def test_the_guarded_session_is_closed(self):
        with mock.patch.object(url_guard.requests.Session, "close") as close,                 mock.patch.object(url_guard, "is_public_address", return_value=True):
            result = BaseService.rest_api_processor(None, url=self.url, block_internal=True)
        self.assertEqual(result, {"ok": True})
        close.assert_called_once()


class TestExecuteRestApiTask(unittest.TestCase):
    """The process decides, never the task: an AGENT task that core routed to
    autobotAI's cloud (behind a DIRECT first integration) is still blocked."""

    def _run(self, connection_type, allow_env=None):
        task = mock.MagicMock()
        task.creds.base_url = "http://10.0.0.5"
        task.creds.request_body_type = "json"
        task.creds.headers = {}
        task.creds.query_params = {}
        task.executable = "{base_url}/items"
        task.context.integration.connection_type = connection_type
        service = mock.MagicMock()
        service.rest_api_processor.return_value = {"ok": True}
        with mock.patch("autobotAI_integrations.base.get_restapi_validated_params", return_value={}),                 mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(url_guard.ALLOW_ENV, None)
            if allow_env is not None:
                os.environ[url_guard.ALLOW_ENV] = allow_env
            BaseService.execute_rest_api_task(service, task)
        return service.rest_api_processor.call_args.kwargs["block_internal"]

    def test_direct_tasks_block_internal_urls(self):
        self.assertTrue(self._run(ConnectionTypes.DIRECT.value))

    def test_agent_tasks_in_autobotai_cloud_are_blocked_too(self):
        self.assertTrue(self._run(ConnectionTypes.AGENT.value))

    def test_on_the_customers_agent_nothing_is_blocked(self):
        for connection_type in (ConnectionTypes.AGENT.value, ConnectionTypes.DIRECT.value):
            self.assertFalse(self._run(connection_type, allow_env="true"), connection_type)


if __name__ == "__main__":
    unittest.main()
