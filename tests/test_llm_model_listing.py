from unittest.mock import MagicMock

from autobotAI_integrations.integrations.aws_bedrock import (
    AWSBedrockIntegration,
    AWSBedrockService,
)
from autobotAI_integrations.integrations.azure_foundry_openai import (
    AzureFoundryOpenAIIntegration,
    AzureOpenAIService,
)
from autobotAI_integrations.integrations.ollama import OllamaIntegration, OllamaService
from autobotAI_integrations.integrations.openai import OpenAIIntegration, OpenAIService
from autobotAI_integrations.integrations.openai_compatible import (
    OpenAICompatibleIntegration,
    OpenAICompatibleService,
)
from autobotAI_integrations.integrations.openrouter import (
    OpenRouterIntegration,
    OpenRouterService,
)
from autobotAI_integrations.integrations.perplexity import (
    PerplexityIntegration,
    PerplexityService,
)
from autobotAI_integrations.utils.llm_model_listing import (
    bedrock_foundation_is_text,
    filter_text_to_text,
    openrouter_model_is_text,
)


def test_filter_text_to_text_drops_embeddings_and_audio():
    assert filter_text_to_text(
        ["gpt-5.4", "text-embedding-3-small", "whisper-1", "gpt-5.4", "dall-e-3"]
    ) == ["gpt-5.4"]


def test_bedrock_foundation_text_filter():
    assert bedrock_foundation_is_text(
        {
            "modelId": "anthropic.claude-sonnet-4-6",
            "inputModalities": ["TEXT"],
            "outputModalities": ["TEXT"],
        }
    )
    assert not bedrock_foundation_is_text(
        {
            "modelId": "amazon.titan-embed-text-v2:0",
            "inputModalities": ["TEXT"],
            "outputModalities": ["EMBEDDING"],
        }
    )


def test_openrouter_text_filter():
    assert openrouter_model_is_text(
        {"id": "openai/gpt-5.4", "architecture": {"modality": "text->text"}}
    )
    assert not openrouter_model_is_text(
        {"id": "openai/dall-e-3", "architecture": {"modality": "text->image"}}
    )


def test_openai_lists_live_text_models(monkeypatch):
    integration = OpenAIIntegration(
        userId="u",
        cspName="openai",
        alias="openai",
        api_key="sk-test",
        accountId="acct-openai",
    )
    service = OpenAIService(ctx={}, integration=integration)

    class _Resp:
        content = b"{}"

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "data": [
                    {"id": "gpt-5.4"},
                    {"id": "text-embedding-3-small"},
                    {"id": "gpt-4.1"},
                ]
            }

    monkeypatch.setattr(
        "requests.get",
        lambda *args, **kwargs: _Resp(),
    )
    report = service.list_llm_models()
    assert "gpt-5.4" in report["tested_models"]
    assert report["available_models"] == ["gpt-5.4", "gpt-4.1"]
    assert "gpt-4.1" in report["available_not_tested"]
    assert report["live_listing"]["supported"] is True
    extras = service.get_integration_specific_details()
    assert extras["models"] == report["tested_models"]


class _JsonResponse:
    content = b"{}"

    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _azure_service():
    return AzureOpenAIService(
        ctx={},
        integration=AzureFoundryOpenAIIntegration(
            userId="u",
            cspName="azure_foundry_openai",
            alias="azure",
            api_key="k",
            azure_endpoint="https://example.openai.azure.com/",
            test_model="chat-prod",
            accountId="acct-azure",
        ),
    )


def test_azure_foundry_matches_deployments_on_the_model_behind_them(monkeypatch):
    rows = [
        {"id": "chat-prod", "model": "gpt-5.4", "status": "succeeded"},
        {"id": "embed-prod", "model": "text-embedding-3-small", "status": "succeeded"},
        {"id": "broken", "model": "gpt-5", "status": "failed"},
    ]
    monkeypatch.setattr("requests.get", lambda *a, **k: _JsonResponse({"data": rows}))
    report = _azure_service().list_llm_models()
    assert report["live_listing"]["supported"] is True
    assert report["available_models"] == ["chat-prod"]
    assert report["deployments"] == [{"deployment": "chat-prod", "model": "gpt-5.4"}]
    assert "gpt-5.4" not in report["tested_not_available"]
    assert report["tested_available_under_other_ids"] == {"gpt-5.4": ["chat-prod"]}
    assert "gpt-5" in report["tested_not_available"]
    assert report["available_not_tested"] == []
    assert report["configured_deployment"] == "chat-prod"


def test_azure_foundry_tries_the_next_api_version_and_never_follows_redirects(monkeypatch):
    calls = []

    def _get(url, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return _JsonResponse({}, status_code=302)
        return _JsonResponse({"data": [{"id": "chat-prod", "model": "gpt-5.4"}]})

    monkeypatch.setattr("requests.get", _get)
    report = _azure_service().list_llm_models()
    assert report["available_models"] == ["chat-prod"]
    assert len(calls) == 2
    assert all(call["allow_redirects"] is False for call in calls)


def test_azure_foundry_reports_when_deployments_cannot_be_listed(monkeypatch):
    integration = AzureFoundryOpenAIIntegration(
        userId="u",
        cspName="azure_foundry_openai",
        alias="azure",
        api_key="k",
        azure_endpoint="https://example.openai.azure.com/",
        test_model="gpt-4o-mini",
        accountId="acct-azure",
    )
    service = AzureOpenAIService(ctx={}, integration=integration)
    class _Resp:
        status_code = 404
        content = b""

        def json(self):
            return {}

    monkeypatch.setattr("requests.get", lambda *args, **kwargs: _Resp())
    report = service.list_llm_models()
    assert report["live_listing"]["supported"] is False
    assert "deployment list" in report["live_listing"]["reason"]
    assert report["available_models"] == []
    assert "gpt-5.4" in report["tested_models"]
    assert report["configured_deployment"] == "gpt-4o-mini"


def test_bedrock_lists_live_text_models_without_changing_tested_catalog(monkeypatch):
    integration = AWSBedrockIntegration(
        userId="u",
        cspName="aws_bedrock",
        alias="bedrock",
        access_key="ak",
        secret_key="sk",
        region="us-east-1",
        accountId="acct-bedrock",
    )
    service = AWSBedrockService(ctx={}, integration=integration)
    mock_bedrock = MagicMock()
    mock_bedrock.list_inference_profiles.return_value = {
        "inferenceProfileSummaries": [
            {"inferenceProfileId": "us.anthropic.claude-sonnet-4-6"},
            {"inferenceProfileId": "us.amazon.titan-embed-text-v2:0"},
        ]
    }
    mock_bedrock.list_foundation_models.return_value = {
        "modelSummaries": [
            {
                "modelId": "anthropic.claude-sonnet-4-6",
                "inputModalities": ["TEXT"],
                "outputModalities": ["TEXT"],
                "inferenceTypesSupported": ["INFERENCE_PROFILE"],
            },
            {
                "modelId": "amazon.titan-embed-text-v2:0",
                "inputModalities": ["TEXT"],
                "outputModalities": ["EMBEDDING"],
            },
        ]
    }
    monkeypatch.setattr(service, "_get_aws_client", lambda *args, **kwargs: mock_bedrock)

    extras = service.get_integration_specific_details()
    report = service.list_llm_models()
    assert extras["models"] == report["tested_models"]
    assert "global.anthropic.claude-sonnet-4-6" in report["tested_models"]
    assert report["available_models"] == ["us.anthropic.claude-sonnet-4-6"]
    assert "global.anthropic.claude-sonnet-4-6" not in report["tested_not_available"]
    assert report["tested_available_under_other_ids"] == {
        "global.anthropic.claude-sonnet-4-6": ["us.anthropic.claude-sonnet-4-6"]
    }
    assert report["live_listing"]["supported"] is True


def test_openrouter_lists_live_text_models(monkeypatch):
    integration = OpenRouterIntegration(
        userId="u",
        cspName="openrouter",
        alias="or",
        api_key="sk-or",
        accountId="acct-or",
    )
    service = OpenRouterService(ctx={}, integration=integration)

    class _Resp:
        content = b"{}"

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "data": [
                    {"id": "openai/gpt-5.4", "architecture": {"modality": "text->text"}},
                    {"id": "black-forest/flux", "architecture": {"modality": "text->image"}},
                ]
            }

    monkeypatch.setattr(
        "requests.get",
        lambda *args, **kwargs: _Resp(),
    )
    report = service.list_llm_models()
    assert "openai/gpt-6-sol" in report["tested_models"]
    assert report["available_models"] == ["openai/gpt-5.4"]


def test_live_error_does_not_include_provider_exception_text(monkeypatch):
    integration = OpenAIIntegration(
        userId="u",
        cspName="openai",
        alias="openai",
        api_key="sk-test",
        accountId="acct-openai",
    )
    service = OpenAIService(ctx={}, integration=integration)

    def _boom(*args, **kwargs):
        raise RuntimeError("401 from https://gateway.internal:8443 key=sk-secret")

    monkeypatch.setattr(
        "requests.get",
        _boom,
    )
    report = service.list_llm_models()
    assert report["live_listing"]["error"] == "Live model listing failed."
    assert "sk-secret" not in str(report)
    assert "gateway.internal" not in str(report)


def test_bedrock_matches_every_geo_prefix_and_shows_untested_text_models(monkeypatch):
    service = AWSBedrockService(
        ctx={},
        integration=AWSBedrockIntegration(
            userId="u",
            cspName="aws_bedrock",
            alias="bedrock",
            access_key="ak",
            secret_key="sk",
            region="ap-northeast-1",
            accountId="acct-bedrock",
        ),
    )
    bedrock = MagicMock()
    bedrock.list_inference_profiles.return_value = {
        "inferenceProfileSummaries": [
            {"inferenceProfileId": "jp.anthropic.claude-sonnet-4-6"},
            {"inferenceProfileId": "global.anthropic.claude-sonnet-4-6"},
            {"inferenceProfileId": "au.anthropic.claude-haiku-5-5"},
        ]
    }
    bedrock.list_foundation_models.return_value = {
        "modelSummaries": [
            {
                "modelId": "amazon.nova-pro-v1:0",
                "inputModalities": ["TEXT"],
                "outputModalities": ["TEXT"],
            }
        ]
    }
    monkeypatch.setattr(service, "_get_aws_client", lambda *a, **k: bedrock)
    report = service.list_llm_models()
    assert report["available_models"] == [
        "jp.anthropic.claude-sonnet-4-6",
        "global.anthropic.claude-sonnet-4-6",
        "au.anthropic.claude-haiku-5-5",
        "amazon.nova-pro-v1:0",
    ]
    other_ids = report["tested_available_under_other_ids"]
    assert "global.anthropic.claude-sonnet-4-6" not in other_ids
    assert other_ids["global.anthropic.claude-haiku-5-5"] == ["au.anthropic.claude-haiku-5-5"]
    assert "global.anthropic.claude-haiku-5-5" not in report["tested_not_available"]
    assert report["available_not_tested"] == ["amazon.nova-pro-v1:0"]


def test_perplexity_reports_only_the_tested_catalog(monkeypatch):
    def _get(*args, **kwargs):
        raise AssertionError("the Agent API model list must not be used")

    monkeypatch.setattr("requests.get", _get)
    service = PerplexityService(
        ctx={},
        integration=PerplexityIntegration(
            userId="u",
            cspName="perplexity",
            alias="pplx",
            api_key="pplx-test",
            accountId="acct-pplx",
        ),
    )
    report = service.list_llm_models()
    assert "sonar-pro" in report["tested_models"]
    assert report["available_models"] == []
    assert "tested_not_available" not in report
    assert report["live_listing"]["supported"] is False
    assert "chat API" in report["live_listing"]["reason"]


def _ollama_report(monkeypatch, details):
    service = OllamaService(
        ctx={},
        integration=OllamaIntegration(
            userId="u",
            cspName="ollama",
            alias="ollama",
            base_url="http://ollama.example:11434",
            accountId="acct-ollama",
        ),
    )
    monkeypatch.setattr(service, "get_integration_specific_details", lambda: details)
    return service.list_llm_models()


def test_ollama_lists_host_models(monkeypatch):
    report = _ollama_report(monkeypatch, {"models": ["llama3:8b", "nomic-embed-text"]})
    assert report["available_models"] == ["llama3:8b"]
    assert report["tested_not_available"] == []


def test_ollama_reports_an_unreachable_host(monkeypatch):
    report = _ollama_report(monkeypatch, {"error": "Details can not be fetched"})
    assert report["live_listing"]["error"] == "Live model listing failed."
    assert report["available_models"] == []


def _gateway_report(monkeypatch, models, fetch):
    service = OpenAICompatibleService(
        ctx={},
        integration=OpenAICompatibleIntegration(
            userId="u",
            cspName="openai_compatible",
            alias="gateway",
            base_url="https://gateway.example/v1",
            api_key="k",
            models=models,
            accountId="acct-gw",
        ),
    )
    monkeypatch.setattr(service, "_fetch_gateway_models", fetch)
    return service.list_llm_models()


def test_openai_compatible_lists_gateway_models(monkeypatch):
    report = _gateway_report(monkeypatch, "my-model", lambda: ["my-model", "text-embedding-x"])
    assert report["live_listing"]["supported"] is True
    assert report["available_models"] == ["my-model"]


def test_openai_compatible_falls_back_to_the_configured_models(monkeypatch):
    def _boom():
        raise RuntimeError("no route to gateway.internal")

    report = _gateway_report(monkeypatch, "my-model", _boom)
    assert report["live_listing"]["supported"] is False
    assert report["available_models"] == ["my-model"]
    assert "gateway.internal" not in str(report)


def test_non_ai_default_listing_skips_extras():
    from autobotAI_integrations.base import BaseService

    class _Slack(BaseService):
        def get_integration_specific_details(self):
            raise AssertionError("extras should not be fetched")

    integration = type(
        "Integration",
        (),
        {"category": "notifications_and_communications", "accountId": "acct-slack", "cspName": "slack"},
    )()
    service = _Slack.__new__(_Slack)
    service.integration = integration
    report = service.list_llm_models()
    assert report["live_listing"]["supported"] is False
    assert report["tested_models"] == []
