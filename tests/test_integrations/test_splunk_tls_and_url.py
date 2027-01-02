"""Splunk management URL parsing and TLS verification. No network calls."""

import logging
import ssl
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import certifi
import pytest
from pydantic import ValidationError

from autobotAI_integrations.integrations.splunk import (
    SplunkIntegration,
    SplunkService,
    parse_splunk_host_url,
)

BASE = {"userId": "test@pytest.com", "alias": "test", "cspName": "splunk"}


def _first_ca_pem() -> str:
    with open(certifi.where()) as fh:
        bundle = fh.read()
    start = bundle.index("-----BEGIN CERTIFICATE-----")
    end = bundle.index("-----END CERTIFICATE-----", start) + len("-----END CERTIFICATE-----")
    return bundle[start:end]


def _service(**fields) -> SplunkService:
    payload = {
        **BASE,
        "host_url": "https://splunk.example.com:8089",
        "username": "admin",
        "password": "pw",
        **fields,
    }
    return SplunkService(None, payload)


def _login_response(status=200, body=b"<response><sessionKey>KEY</sessionKey></response>"):
    response = MagicMock()
    response.status = status
    response.reason = "OK" if status == 200 else "Unauthorized"
    response.read.return_value = body
    return response


class TestParseHostUrl:
    @pytest.mark.parametrize(
        "url,expected",
        [
            ("https://splunk.example.com:8089", ("splunk.example.com", 8089)),
            ("https://splunk.example.com:8089/", ("splunk.example.com", 8089)),
            ("https://splunk.example.com", ("splunk.example.com", 8089)),
            ("http://10.0.0.5:8089", ("10.0.0.5", 8089)),
            ("splunk.internal:9089", ("splunk.internal", 9089)),
            ("https://[::1]:8089", ("::1", 8089)),
            ("  https://Splunk.Example.com:8089  ", ("splunk.example.com", 8089)),
            ("https://splunk_idx01.corp:8089", ("splunk_idx01.corp", 8089)),
        ],
    )
    def test_accepts(self, url, expected):
        assert parse_splunk_host_url(url) == expected

    @pytest.mark.parametrize(
        "url",
        [
            "https://attacker.com@splunk.example.com:8089",
            "https://splunk.example.com:8089@attacker.com",
            "https://user:pw@splunk.example.com:8089",
            "ftp://splunk.example.com:8089",
            "file:///etc/passwd",
            "https://splunk.example.com:8089/services",
            "https://splunk.example.com:8089?x=1",
            "https://splunk.example.com#@attacker.com",
            "https://splunk.example.com:notaport",
            "https://splunk.example.com:99999",
            "https://",
            "https://bad host:8089",
            "",
        ],
    )
    def test_rejects(self, url):
        with pytest.raises(ValueError):
            parse_splunk_host_url(url)

    def test_schema_rejects_bad_url(self):
        with pytest.raises(ValidationError):
            SplunkIntegration(**BASE, host_url="https://splunk.example.com:8089@attacker.com")


class TestTlsSettings:
    def test_form_defaults_new_integrations_to_verify(self):
        children = {c["name"]: c for c in SplunkService.get_forms()["children"]}
        assert children["verify_ssl"]["default"] is True
        assert children["ca_cert"]["required"] is False

    def test_legacy_record_keeps_unverified_tls_with_warning(self, caplog):
        service = _service()
        assert service.integration.verify_ssl is None
        with caplog.at_level(logging.WARNING):
            context = service._ssl_context()
        assert context.verify_mode == ssl.CERT_NONE
        assert any("verify_ssl" in record.getMessage() for record in caplog.records)

    def test_verify_true_requires_valid_certificate(self):
        context = _service(verify_ssl=True)._ssl_context()
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is True

    def test_verify_false_is_explicitly_unverified(self):
        context = _service(verify_ssl=False)._ssl_context()
        assert context.verify_mode == ssl.CERT_NONE

    @pytest.mark.parametrize("raw,expected", [("true", True), ("False", False), ("", None), (None, None)])
    def test_verify_ssl_coerces_form_strings(self, raw, expected):
        assert _service(verify_ssl=raw).integration.verify_ssl is expected

    def test_ca_cert_is_loaded_into_context(self):
        pem = _first_ca_pem()
        service = _service(verify_ssl=True, ca_cert=pem)
        with patch("ssl.create_default_context", wraps=ssl.create_default_context) as create:
            context = service._ssl_context()
        assert create.call_args.kwargs["cadata"] == pem
        assert context.verify_mode == ssl.CERT_REQUIRED

    @pytest.mark.parametrize("bad", ["not a cert", "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"])
    def test_invalid_ca_cert_rejected(self, bad):
        with pytest.raises(ValidationError):
            _service(verify_ssl=True, ca_cert=bad)


class TestPathsUseTlsSetting:
    @pytest.mark.parametrize("verify,expected_mode", [(None, ssl.CERT_NONE), (True, ssl.CERT_REQUIRED)])
    def test_health_check(self, verify, expected_mode):
        service = _service(verify_ssl=verify)
        with patch("http.client.HTTPSConnection") as conn_cls:
            conn_cls.return_value.getresponse.return_value = _login_response()
            result = service._test_integration()
        assert result == {"success": True}
        args, kwargs = conn_cls.call_args
        assert args[:2] == ("splunk.example.com", 8089)
        assert kwargs["context"].verify_mode == expected_mode

    def test_health_check_reports_certificate_failure(self):
        service = _service(verify_ssl=True)
        error = ssl.SSLCertVerificationError(1, "certificate verify failed")
        error.verify_message = "self-signed certificate"
        with patch("http.client.HTTPSConnection") as conn_cls:
            conn_cls.return_value.request.side_effect = error
            result = service._test_integration()
        assert result["success"] is False
        assert "self-signed certificate" in result["error"]
        assert "Verify SSL" in result["error"]

    @pytest.mark.parametrize("verify,expected_mode", [(None, ssl.CERT_NONE), (True, ssl.CERT_REQUIRED)])
    def test_session_key_login(self, verify, expected_mode):
        service = _service(verify_ssl=verify)
        with patch("http.client.HTTPSConnection") as conn_cls:
            conn_cls.return_value.getresponse.return_value = _login_response()
            creds = service.generate_python_sdk_creds()
        assert creds.envs == {
            "SPLUNK_URL": "https://splunk.example.com:8089",
            "SPLUNK_AUTH_TOKEN": "KEY",
        }
        assert conn_cls.call_args.kwargs["context"].verify_mode == expected_mode

    def test_steampipe_creds_use_same_login(self):
        service = _service(verify_ssl=True)
        with patch("http.client.HTTPSConnection") as conn_cls:
            conn_cls.return_value.getresponse.return_value = _login_response()
            creds = service.generate_steampipe_creds()
        assert creds.envs["SPLUNK_AUTH_TOKEN"] == "KEY"
        assert conn_cls.call_args.kwargs["context"].verify_mode == ssl.CERT_REQUIRED

    @pytest.mark.parametrize("verify", [None, False, True])
    def test_sdk_client_gets_tls_setting(self, verify):
        service = _service(verify_ssl=verify)
        fake_client = SimpleNamespace(connect=MagicMock(return_value="client"))
        task = SimpleNamespace(
            creds=SimpleNamespace(envs={"SPLUNK_AUTH_TOKEN": "KEY"}), params=[], context=None
        )
        definitions = [SimpleNamespace(import_library_names=["splunklib.client"])]
        with patch("importlib.import_module", return_value=fake_client):
            combos = service.build_python_exec_combinations_hook(task, definitions)
        assert combos[0]["clients"]["splunk"] == "client"
        kwargs = fake_client.connect.call_args.kwargs
        assert kwargs["host"] == "splunk.example.com"
        assert kwargs["port"] == 8089
        assert kwargs["verify"] is (verify is True)
        if verify is True:
            assert kwargs["context"].verify_mode == ssl.CERT_REQUIRED
        else:
            assert "context" not in kwargs
