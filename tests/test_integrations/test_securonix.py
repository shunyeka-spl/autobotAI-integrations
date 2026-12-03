from types import SimpleNamespace

from autobotAI_integrations.integrations import integration_service_factory
from autobotAI_integrations.integrations.securonix import (
    SecuronixIntegration,
    SecuronixService,
)
from autobotAI_integrations.models import ConnectionInterfaces


class TestSecuronixOffline:
    def test_factory_registration(self):
        cls = integration_service_factory.get_service_cls("securonix")
        assert cls is SecuronixService

    def test_schema_token_excluded(self, sample_integration_dict):
        d = sample_integration_dict(
            "securonix",
            {"base_url": "https://company.securonix.net", "token": "secret-tok"},
        )
        integration = SecuronixIntegration(**d)
        assert "token" not in integration.model_dump()

    def test_supported_interfaces(self):
        interfaces = SecuronixService.supported_connection_interfaces()
        assert interfaces == [
            ConnectionInterfaces.REST_API,
            ConnectionInterfaces.PYTHON_SDK,
        ]

    def test_get_details_registers_client(self):
        details = SecuronixService.get_details()
        assert any(c.get("name") == "securonix" for c in details["clients"])

    def test_generate_rest_api_creds(self, sample_integration_dict):
        d = sample_integration_dict(
            "securonix",
            {"base_url": "https://company.securonix.net", "token": "my-tok"},
        )
        service = integration_service_factory.get_service(None, d)
        creds = service.generate_rest_api_creds()
        assert creds.base_url == "https://company.securonix.net"
        assert creds.headers["token"] == "my-tok"

    def test_generate_python_sdk_creds_and_client(self, sample_integration_dict):
        d = sample_integration_dict(
            "securonix",
            {"base_url": "https://company.securonix.net/", "token": "sdk-tok"},
        )
        service = integration_service_factory.get_service(None, d)
        sdk_creds = service.generate_python_sdk_creds()
        assert sdk_creds.envs["SECURONIX_BASE_URL"] == "https://company.securonix.net"
        assert sdk_creds.envs["SECURONIX_TOKEN"] == "sdk-tok"

        task = SimpleNamespace(creds=sdk_creds, params=[], context={})
        combos = service.build_python_exec_combinations_hook(task, [])
        assert len(combos) == 1
        client = combos[0]["clients"]["securonix"]
        assert client.base_url == "https://company.securonix.net"
        assert client.headers["token"] == "sdk-tok"
        assert client.headers.get("Accept") != "application/json"

