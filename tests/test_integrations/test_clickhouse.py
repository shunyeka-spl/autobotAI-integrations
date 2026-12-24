import base64
import traceback

import pytest

from autobotAI_integrations.handlers.task_handler import handle_task
from autobotAI_integrations.integrations import integration_service_factory
from autobotAI_integrations.integrations.clickhouse import CLICKHOUSE_CLOUD_BASE_URL
from autobotAI_integrations.models import ConnectionInterfaces


def _tokens(get_keys, *, valid=True):
    key_id = get_keys.get("CLICKHOUSE_KEY_ID") or get_keys.get("key_id")
    key_secret = get_keys.get("CLICKHOUSE_KEY_SECRET") or get_keys.get("key_secret")
    if not key_id or not key_secret:
        pytest.skip("CLICKHOUSE_KEY_ID / CLICKHOUSE_KEY_SECRET or key_id / key_secret is not set in .env")
    if not valid:
        key_secret = key_secret[:-2]
    tokens = {
        "key_id": key_id,
        "key_secret": key_secret,
        "base_url": get_keys.get("CLICKHOUSE_BASE_URL") or CLICKHOUSE_CLOUD_BASE_URL,
    }
    ignore_ssl = get_keys.get("CLICKHOUSE_IGNORE_SSL")
    if ignore_ssl:
        tokens["ignore_ssl"] = ignore_ssl
    return tokens


class TestClassClickHouse:
    def test_integration_active(self, get_keys, sample_integration_dict):
        integration = sample_integration_dict("clickhouse", _tokens(get_keys))
        service = integration_service_factory.get_service(None, integration)
        res = service.is_active()
        assert res["success"]

        integration = sample_integration_dict("clickhouse", _tokens(get_keys, valid=False))
        service = integration_service_factory.get_service(None, integration)
        res = service.is_active()
        assert not res["success"]

    def test_actions_generation(self):
        service = integration_service_factory.get_service_cls("clickhouse")
        actions = service.get_all_rest_api_actions()
        for action in actions:
            assert action.name is not None
            assert action.name.strip() != ""
        assert len(actions) > 0
        assert ConnectionInterfaces.REST_API in service.supported_connection_interfaces()

    def test_rest_api_creds_generation(self, get_keys, sample_integration_dict):
        tokens = _tokens(get_keys)
        service = integration_service_factory.get_service(
            None, sample_integration_dict("clickhouse", tokens)
        )
        creds = service.generate_rest_api_creds()
        expected_auth = "Basic " + base64.b64encode(
            f"{tokens['key_id']}:{tokens['key_secret']}".encode()
        ).decode()
        assert creds.base_url == tokens["base_url"].rstrip("/")
        assert creds.headers["Authorization"] == expected_auth
        assert creds.headers["Accept"] == "application/json"

    def test_action_run(
        self, get_keys, sample_restapi_task, test_result_format, sample_integration_dict
    ):
        """Execute REST API action: Get list of available organizations (GET /v1/organizations)."""
        tokens = _tokens(get_keys)
        integration = sample_integration_dict("clickhouse", tokens)
        service = integration_service_factory.get_service(None, integration)
        actions = service.get_all_rest_api_actions()

        target_action = None
        for action in actions:
            if action.name == "Get list of available organizations":
                target_action = action
                break

        assert target_action is not None, (
            "Action 'Get list of available organizations' not found in ClickHouse REST API actions. "
            f"Available: {[a.name for a in actions]}"
        )

        try:
            task = sample_restapi_task(
                integration, target_action.code, target_action.parameters_definition
            )
            result = handle_task(task)
            test_result_format(result)
        except Exception:
            traceback.print_exc()
            raise
