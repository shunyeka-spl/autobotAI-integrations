import importlib
import os
from typing import List, Optional, Dict, Any
from pydantic import Field
import requests
from pathlib import Path

from autobotAI_integrations import (
    BaseSchema,
    RestAPICreds,
    SDKCreds,
    CLICreds,
    AIBaseService,
    ConnectionInterfaces,
    PayloadTask,
    SDKClient,
)
from autobotAI_integrations.models import IntegrationCategory
from autobotAI_integrations.utils.logging_config import logger


OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

# OpenRouter app attribution: shown as the calling application on the
# OpenRouter activity/usage pages. LiteLLM reads the OR_* env vars (it
# otherwise reports every call as "liteLLM").
OPENROUTER_APP_NAME = "autobotAI"
OPENROUTER_SITE_URL = "https://autobot.live"
OPENROUTER_ATTRIBUTION_HEADERS = {
    "HTTP-Referer": OPENROUTER_SITE_URL,
    "X-Title": OPENROUTER_APP_NAME,
}
OPENROUTER_ATTRIBUTION_ENVS = {
    "OR_SITE_URL": OPENROUTER_SITE_URL,
    "OR_APP_NAME": OPENROUTER_APP_NAME,
}


def is_openrouter_url(base_url: Optional[str]) -> bool:
    """True when ``base_url`` points at OpenRouter (any path or subdomain)."""
    from urllib.parse import urlparse

    if not base_url:
        return False
    host = (urlparse(base_url).hostname or "").lower()
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


def _openrouter_pydantic_provider(api_key, base_url=None):
    """pydantic-ai ``OpenAIProvider`` that sends the attribution headers.

    Subclassing (instead of passing ``openai_client=``) keeps the provider the
    owner of its HTTP client, so pydantic-ai closes it when the agent run
    exits; a client handed in from outside is never closed and leaks its
    connection pool on every model build.
    """
    from pydantic_ai.providers.openai import OpenAIProvider

    class _AttributedOpenAIProvider(OpenAIProvider):
        def _create_openai_client(self, *, default_headers=None, **kwargs):
            return super()._create_openai_client(
                default_headers={
                    **OPENROUTER_ATTRIBUTION_HEADERS,
                    **(default_headers or {}),
                },
                **kwargs,
            )

    return _AttributedOpenAIProvider(
        api_key=api_key, base_url=base_url or OPENROUTER_BASE_URL
    )

# Embedding models exposed for Memory Spaces. OpenRouter requires
# provider-namespaced ids. The first entry is the default (see
# load_llama_index_embedding_model and MemorySpaceModel defaults in core).
OPENROUTER_EMBEDDING_MODELS = [
    "openai/text-embedding-3-small",
    "qwen/qwen3-embedding-8b",
    "qwen/qwen3-embedding-4b",
    "google/gemini-embedding-2",
    "nvidia/llama-nemotron-embed-vl-1b-v2:free",
]


class OpenRouterIntegration(BaseSchema):
    api_key: Optional[str] = Field(default=None, exclude=True)
    skip_test: Optional[bool] = Field(default=None, exclude=False)

    name: Optional[str] = "OpenRouter"
    category: Optional[str] = IntegrationCategory.AI.value
    description: Optional[str] = (
        "A unified API gateway that provides access to hundreds of large language models from multiple providers through a single OpenAI-compatible interface."
    )


class OpenRouterService(AIBaseService):
    def __init__(self, ctx, integration: OpenRouterIntegration):
        if isinstance(integration, dict):
            integration = OpenRouterIntegration(**integration)
        super().__init__(ctx, integration)

    def _test_integration(self):
        try:
            if self.integration.skip_test:
                return {"success": True}
            response = requests.get(
                f"{OPENROUTER_BASE_URL}/auth/key",
                headers={"Authorization": f"Bearer {self.integration.api_key}"},
            )
            if response.status_code == 200:
                return {"success": True}
            if response.status_code == 401:
                return {"success": False, "error": "API key is invalid."}
            return {
                "success": False,
                "error": f"An error occurred: {response.status_code} - {response.text}",
            }
        except BaseException as e:
            return {"success": False, "error": str(e)}

    def get_integration_specific_details(self) -> dict:
        try:
            available_models = [
                "openai/gpt-6-sol",
                "openai/gpt-5.6-sol",
                "openai/gpt-5.5",
                "anthropic/claude-opus-5.5",
                "anthropic/claude-sonnet-5",
                "anthropic/claude-fable-5",
                "openai/gpt-5",
                "openai/gpt-5-mini",
                "openai/gpt-4o",
                "openai/gpt-4o-mini",
                "anthropic/claude-opus-4-7",
                "anthropic/claude-sonnet-4-6",
                "anthropic/claude-haiku-4-5",
                "google/gemini-2.5-pro",
                "google/gemini-2.5-flash",
                "meta-llama/llama-3.3-70b-instruct",
                "mistralai/mistral-large",
                "deepseek/deepseek-r1",
                "deepseek/deepseek-v4-flash",
                "openrouter/owl-alpha",
                "qwen/qwen3.7-max",
                "moonshotai/kimi-k2.6",
                "minimax/minimax-m3",
                "tencent/hy3-preview",
                "deepseek/deepseek-v4-pro",
                "xiaomi/mimo-v2.5",
                "anthropic/claude-sonnet-4.6",
                "anthropic/claude-opus-4.7",
                "anthropic/claude-opus-4.8",
                "stepfun/step-3.7-flash",
                "nvidia/nemotron-3-ultra-550b-a55b:free",
                "google/gemini-3.5-flash",
                "nvidia/nemotron-3-super-120b-a12b:free",
                "openai/gpt-oss-120b",
                "z-ai/glm-5.1",
                "moonshotai/kimi-k3"
            ]
            return {
                "integration_id": self.integration.accountId,
                "models": available_models,
                "embedding_models": OPENROUTER_EMBEDDING_MODELS,
            }
        except Exception:
            return {"error": "Details can not be fetched"}

    def list_llm_models(self) -> dict:
        from autobotAI_integrations.utils.llm_model_listing import (
            build_llm_model_report,
            openrouter_model_is_text,
            tested_models_from_details,
            unique_ids,
        )

        tested = tested_models_from_details(self.get_integration_specific_details())
        try:
            response = requests.get(
                f"{OPENROUTER_BASE_URL}/models",
                headers={"Authorization": f"Bearer {self.integration.api_key}"},
                timeout=20,
            )
            response.raise_for_status()
            payload = response.json() if response.content else {}
            available = unique_ids(
                item.get("id")
                for item in (payload.get("data") or [])
                if isinstance(item, dict) and openrouter_model_is_text(item)
            )
            return build_llm_model_report(
                integration_id=self.integration.accountId,
                integration_type="openrouter",
                tested_models=tested,
                available_models=available,
                live_supported=True,
                live_source="openrouter.v1.models",
            )
        except Exception as e:
            logger.warn(f"OpenRouter live model listing failed: {e}")
            return build_llm_model_report(
                integration_id=self.integration.accountId,
                integration_type="openrouter",
                tested_models=tested,
                live_supported=True,
                live_source="openrouter.v1.models",
                live_error=str(e),
            )

    @staticmethod
    def ai_prompt_python_template():
        current_directory = Path(__file__).resolve().parent
        with open(os.path.join(current_directory, "ai_evaluator_code.py")) as f:
            return {
                "integration_type": "openrouter",
                "ai_client": "openai",
                "param_definitions": [
                    {
                        "name": "prompt",
                        "type": "handlebars-text",
                        "description": "The prompt to use for the AI model",
                        "required": True,
                    },
                    {
                        "name": "model",
                        "type": "str",
                        "description": "The model to use for the AI model",
                        "required": True,
                    },
                    {
                        "name": "resources",
                        "type": "list",
                        "description": "The resources to use for the AI model",
                        "required": True,
                    },
                ],
                "code": f.read(),
            }

    @staticmethod
    def get_forms():
        return {
            "label": "OpenRouter",
            "type": "form",
            "children": [
                {
                    "name": "api_key",
                    "type": "text/password",
                    "label": "OpenRouter API Key",
                    "placeholder": "Enter the OpenRouter API Key",
                    "required": True,
                    "help_url": "https://openrouter.ai/settings/keys",
                    "help_url_text": "Get API Key ↗",
                },
                {
                    "name": "skip_test",
                    "type": "select",
                    "label": "Skip Test Integration",
                    "placeholder": "Skip the integration test",
                    "description": "If enabled, skips the integration test (useful when API is not accessible)",
                    "required": True,
                    "options": [
                        {"label": "No", "value": False},
                        {"label": "Yes", "value": True},
                    ],
                    "default": False,
                },
            ],
        }

    @staticmethod
    def get_schema(ctx=None):
        return OpenRouterIntegration

    @staticmethod
    def supported_connection_interfaces():
        return [
            ConnectionInterfaces.REST_API,
            ConnectionInterfaces.PYTHON_SDK,
        ]

    def build_python_exec_combinations_hook(
        self, payload_task: PayloadTask, client_definitions: List[SDKClient]
    ) -> list:
        openai = importlib.import_module(
            client_definitions[0].import_library_names[0], package=None
        )

        return [
            {
                "clients": {
                    "openai": openai.OpenAI(
                        api_key=payload_task.creds.envs.get("OPENROUTER_API_KEY"),
                        base_url=OPENROUTER_BASE_URL,
                        default_headers=dict(OPENROUTER_ATTRIBUTION_HEADERS),
                    )
                },
                "params": self.prepare_params(payload_task.params),
                "context": payload_task.context,
            }
        ]

    def generate_rest_api_creds(self) -> RestAPICreds:
        headers = {
            "Authorization": f"Bearer {self.integration.api_key}",
            **OPENROUTER_ATTRIBUTION_HEADERS,
        }
        return RestAPICreds(
            base_url=OPENROUTER_BASE_URL,
            api_key=self.integration.api_key,
            headers=headers,
        )

    def generate_python_sdk_creds(self) -> SDKCreds:
        envs = {
            "OPENROUTER_API_KEY": self.integration.api_key,
            "OPENROUTER_BASE_URL": OPENROUTER_BASE_URL,
            **OPENROUTER_ATTRIBUTION_ENVS,
        }
        return SDKCreds(envs=envs)

    def generate_cli_creds(self) -> CLICreds:
        pass

    def generate_llm_credentials(self):
        # OpenRouter is an OpenAI-compatible gateway, so the deep-agent runtime
        # talks to it through an OpenAI client pointed at OPENROUTER_BASE_URL.
        # NOTE: the consuming runtime (agent_core) must map provider="openrouter"
        # onto that OpenAI-compatible client using base_url for this to work end
        # to end; returning the creds here is necessary but not sufficient.
        return {
            "api_key": self.integration.api_key,
            "base_url": OPENROUTER_BASE_URL,
        }

    def get_pydantic_agent(
        self, model: str, tools, system_prompt: str, options: dict = {}
    ):
        from pydantic_ai import Agent
        from autobotAI_integrations.utils.agent_settings import prepare_agent_options

        model_instance = self.get_pydantic_model(model)
        options = prepare_agent_options("openrouter", model, options)
        return Agent(model_instance, system_prompt=system_prompt, tools=tools, **options)

    def get_pydantic_model(self, model_name: str):
        from pydantic_ai.models.openai import OpenAIChatModel
        from autobotAI_integrations.utils.model_helpers import openai_profile_overrides

        model = OpenAIChatModel(
            model_name=model_name,
            provider=_openrouter_pydantic_provider(self.integration.api_key),
            # OpenRouter ids are vendor/model, so pydantic-ai's OpenAIProvider
            # cannot apply Anthropic's constraints by itself (e.g.
            # anthropic/claude-opus-5.5 rejects temperature and forced tool
            # choice).
            profile=openai_profile_overrides(model_name) or None,
        )
        return model

    @staticmethod
    def build_model_from_credentials(model_name: str, credentials: dict):
        from pydantic_ai.models.openai import OpenAIChatModel
        from autobotAI_integrations.utils.model_helpers import openai_profile_overrides

        return OpenAIChatModel(
            model_name=model_name,
            provider=_openrouter_pydantic_provider(
                credentials.get("api_key"), credentials.get("base_url")
            ),
            profile=openai_profile_overrides(model_name) or None,
        )

    def load_llama_index_llm(self, model, **kwargs):
        from autobotAI_integrations.utils.llama_index_helpers import (
            build_openai_compatible_llm,
            openai_context_window,
        )

        # Declare the window explicitly: without it llama-index falls back to
        # 3900, and core's agent pre-flight (get_model_context_window) then
        # rejects any system/user prompt over 3900 chars.
        kwargs.setdefault("context_window", openai_context_window(model))
        kwargs.setdefault("default_headers", dict(OPENROUTER_ATTRIBUTION_HEADERS))
        # OpenAILike that drops temperature for models that reject it.
        return build_openai_compatible_llm(
            model,
            api_key=self.integration.api_key,
            api_base=OPENROUTER_BASE_URL,
            is_chat_model=True,
            **kwargs,
        )

    def load_llama_index_embedding_model(
        self, model_name: Optional[str] = None, **kwargs
    ):
        """
        Returns a Llama Index embedding model pointed at OpenRouter's
        OpenAI-compatible ``/embeddings`` endpoint.

        OpenRouter requires provider-namespaced model ids (e.g.
        ``openai/text-embedding-3-small``). Per the LlamaIndex maintainer's
        recommendation for OpenAI-compatible endpoints, we pass the id via
        ``model_name`` (not ``model``): ``model`` validates against a fixed
        enum and would raise on a prefixed id, while ``model_name`` sets the
        engine actually sent on the wire and ``model`` falls back to a valid
        default that only satisfies that internal validation.
        See https://github.com/run-llama/llama_index/discussions/11809
        """
        if not model_name:
            model_name = OPENROUTER_EMBEDDING_MODELS[0]
        from llama_index.embeddings.openai import OpenAIEmbedding

        embed_model = OpenAIEmbedding(
            api_key=self.integration.api_key,
            api_base=OPENROUTER_BASE_URL,
            model_name=model_name,
            default_headers=kwargs.pop(
                "default_headers", dict(OPENROUTER_ATTRIBUTION_HEADERS)
            ),
            **kwargs,
        )
        return embed_model
