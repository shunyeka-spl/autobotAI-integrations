from unittest.mock import MagicMock

from autobotAI_integrations.integrations.aws_bedrock import (
    AWSBedrockIntegration,
    AWSBedrockService,
)
from autobotAI_integrations.integrations.azure_foundry_openai import (
    AzureFoundryOpenAIIntegration,
    AzureOpenAIService,
)
from autobotAI_integrations.integrations.openai import OpenAIIntegration, OpenAIService
from autobotAI_integrations.integrations.openrouter import (
    OpenRouterIntegration,
    OpenRouterService,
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
        "autobotAI_integrations.integrations.openai.requests.get",
        lambda *args, **kwargs: _Resp(),
    )
    report = service.list_llm_models()
    assert "gpt-5.4" in report["tested_models"]
    assert report["available_models"] == ["gpt-5.4", "gpt-4.1"]
    assert "gpt-4.1" in report["available_not_tested"]
    assert report["live_listing"]["supported"] is True
    extras = service.get_integration_specific_details()
    assert extras["models"] == report["tested_models"]


def test_azure_foundry_lists_deployments_when_the_data_plane_allows_it(monkeypatch):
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
        status_code = 200
        content = b"{}"

        def json(self):
            return {
                "data": [
                    {"id": "chat-prod", "model": "gpt-4o-mini", "status": "succeeded"},
                    {"id": "embed-prod", "model": "text-embedding-3-small", "status": "succeeded"},
                ]
            }

    monkeypatch.setattr(
        "requests.get",
        lambda *args, **kwargs: _Resp(),
    )
    report = service.list_llm_models()
    assert report["live_listing"]["supported"] is True
    assert report["available_models"] == ["chat-prod"]
    assert report["configured_deployment"] == "gpt-4o-mini"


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
        "autobotAI_integrations.integrations.openrouter.requests.get",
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
        "autobotAI_integrations.integrations.openai.requests.get",
        _boom,
    )
    report = service.list_llm_models()
    assert report["live_listing"]["error"] == "Live model listing failed."
    assert "sk-secret" not in str(report)
    assert "gateway.internal" not in str(report)


def test_perplexity_lists_v1_models_and_matches_chat_ids(monkeypatch):
    from autobotAI_integrations.integrations.perplexity import (
        PerplexityIntegration,
        PerplexityService,
    )

    integration = PerplexityIntegration(
        userId="u",
        cspName="perplexity",
        alias="pplx",
        api_key="pplx-test",
        accountId="acct-pplx",
    )
    service = PerplexityService(ctx={}, integration=integration)
    seen = {}

    class _Resp:
        content = b"{}"
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"data": [{"id": "perplexity/sonar"}, {"id": "openai/gpt-5.4"}]}

    def _get(url, *args, **kwargs):
        seen["url"] = url
        return _Resp()

    monkeypatch.setattr(
        "autobotAI_integrations.integrations.perplexity.requests.get",
        _get,
    )
    report = service.list_llm_models()
    assert seen["url"] == "https://api.perplexity.ai/v1/models"
    assert "sonar" in report["available_models"]
    assert "sonar" not in report["tested_not_available"]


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
