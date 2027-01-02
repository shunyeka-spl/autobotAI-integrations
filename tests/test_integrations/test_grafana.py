import pytest

from autobotAI_integrations.handlers.task_handler import handle_task
from autobotAI_integrations.integrations import integration_service_factory


class TestClassGrafana:
    def test_grafana_steampipe_task(
        self,
        get_keys,
        sample_integration_dict,
        sample_steampipe_task,
        test_result_format,
    ):
        tokens = {
            "host_url": get_keys["GRAFANA_URL"],
            "auth_key": get_keys["GRAFANA_AUTH"],
        }
        integration = sample_integration_dict("grafana", tokens)
        grafana_query = "select * from grafana_org"
        task = sample_steampipe_task(integration, query=grafana_query)
        result = handle_task(task)
        test_result_format(result)
        print(result.model_dump_json(indent=2))

    def test_integration_active(self, get_keys, sample_integration_dict):
        tokens = {
            "host_url": get_keys["GRAFANA_URL"],
            "auth_key": get_keys["GRAFANA_AUTH"],
        }
        integration = sample_integration_dict("grafana", tokens)
        service = integration_service_factory.get_service(None, integration)
        res = service.is_active()
        assert res["success"]
        tokens = {
            "host_url": get_keys["GRAFANA_URL"],
            "auth_key": get_keys["GRAFANA_AUTH"][:-3],
        }
        integration = sample_integration_dict("grafana", tokens)
        service = integration_service_factory.get_service(None, integration)
        res = service.is_active()
        assert not res["success"]

    def test_grafana_rest_api_actions(self):
        from autobotAI_integrations.integrations.grafana import GrafanaService
        actions = GrafanaService.get_all_rest_api_actions()
        assert len(actions) == 250, f"Expected 250 actions, got {len(actions)}"
        for action in actions:
            assert action.name, "Action name should not be empty"
            assert action.code.startswith("{base_url}/api/"), f"Unexpected code: {action.code}"
            assert action.integration_type == "grafana"
            # Verify parameters contain method
            methods = [p.values for p in action.parameters_definition if p.in_ == "method"]
            assert len(methods) == 1
            assert methods[0].upper() in ["GET", "POST", "PUT", "DELETE", "PATCH"]

    def test_grafana_mcp_server_actions(self):
        from autobotAI_integrations.integrations.grafana import GrafanaService
        mcp_actions = GrafanaService.get_all_mcp_server_actions()
        assert [(a.name, a.code) for a in mcp_actions] == [("Grafana All", "{base_url}")]
        for action in mcp_actions:
            assert action.integration_type == "grafana"
            assert action.transport == "streamable_http"

    def test_grafana_credentials_generation(self, sample_integration_dict):
        # Bearer token test
        integration = sample_integration_dict("grafana", {
            "host_url": "https://mygrafana.company.com:3000",
            "auth_key": "glsa_my_service_account_token",
            "mcp_url": "https://mcp.company.com/mcp",
        })
        service = integration_service_factory.get_service(None, integration)
        rest_creds = service.generate_rest_api_creds()
        assert rest_creds.base_url == "https://mygrafana.company.com:3000"
        assert rest_creds.headers.get("Authorization") == "Bearer glsa_my_service_account_token"

        mcp_creds = service.generate_mcp_creds()
        assert mcp_creds.url == "https://mcp.company.com/mcp"
        assert mcp_creds.headers == {
            "X-Grafana-Service-Account-Token": "glsa_my_service_account_token"
        }

        # Basic auth test
        integration_basic = sample_integration_dict("grafana", {
            "host_url": "http://localhost:3000/",
            "auth_key": "admin:secret123",
            "mcp_url": "https://mcp.company.com/mcp",
        })
        service_basic = integration_service_factory.get_service(None, integration_basic)
        rest_creds_basic = service_basic.generate_rest_api_creds()
        assert rest_creds_basic.base_url == "http://localhost:3000"
        assert rest_creds_basic.headers.get("Authorization").startswith("Basic ")
        mcp_creds_basic = service_basic.generate_mcp_creds()
        assert mcp_creds_basic.headers.get("Authorization").startswith("Basic ")

        # Test stripping /api from host_url
        integration_api_suffix = sample_integration_dict("grafana", {
            "host_url": "http://localhost:3000/api",
            "auth_key": "admin:secret123",
        })
        service_api_suffix = integration_service_factory.get_service(None, integration_api_suffix)
        rest_creds_api_suffix = service_api_suffix.generate_rest_api_creds()
        assert rest_creds_api_suffix.base_url == "http://localhost:3000"

    @pytest.mark.parametrize(
        "extra, expected",
        [
            ({}, True),
            ({"verify_ssl": None}, True),
            ({"verify_ssl": ""}, True),
            ({"verify_ssl": True}, True),
            ({"verify_ssl": False}, False),
            ({"verify_ssl": "false"}, False),
        ],
    )
    def test_verify_ssl_reaches_every_connection(
        self, sample_integration_dict, monkeypatch, extra, expected
    ):
        integration = sample_integration_dict(
            "grafana",
            {"host_url": "https://grafana.internal", "auth_key": "glsa_token", "mcp_url": "https://mcp.internal/mcp", **extra},
        )
        service = integration_service_factory.get_service(None, integration)

        assert service.generate_rest_api_creds().verify_ssl is expected
        assert service.generate_mcp_creds().ignore_ssl is (not expected)
        envs = service.generate_steampipe_creds().envs
        assert envs.get("GRAFANA_INSECURE_SKIP_VERIFY") == (None if expected else "true")

        captured = {}

        def fake_get(url, **kwargs):
            captured.update(kwargs)
            return type("Response", (), {"status_code": 200})()

        monkeypatch.setattr("requests.get", fake_get)
        assert service._test_integration() == {"success": True}
        assert captured["verify"] is expected

    def test_ssl_failure_names_the_certificate(self, sample_integration_dict, monkeypatch):
        import requests

        def fail(*args, **kwargs):
            raise requests.exceptions.SSLError("self-signed certificate")

        monkeypatch.setattr("requests.get", fail)
        integration = sample_integration_dict(
            "grafana", {"host_url": "https://grafana.internal", "auth_key": "glsa_token"}
        )
        result = integration_service_factory.get_service(None, integration)._test_integration()
        assert result["success"] is False
        assert "Verify SSL" in result["error"]

    @pytest.mark.parametrize("mcp_url", [None, "", "  "])
    def test_mcp_without_url_explains_what_to_add(self, sample_integration_dict, mcp_url):
        integration = sample_integration_dict(
            "grafana",
            {"host_url": "https://grafana.internal", "auth_key": "glsa_token", "mcp_url": mcp_url},
        )
        service = integration_service_factory.get_service(None, integration)
        with pytest.raises(Exception, match="MCP Server URL"):
            service.generate_mcp_creds()

    @pytest.mark.parametrize("mcp_url", ["mcp.internal/mcp", "file:///etc/passwd", "https://"])
    def test_invalid_mcp_url_is_rejected(self, mcp_url):
        from autobotAI_integrations.integrations.grafana import GrafanaIntegrations

        with pytest.raises(ValueError, match="MCP Server URL"):
            GrafanaIntegrations.validate_mcp_url(mcp_url)
