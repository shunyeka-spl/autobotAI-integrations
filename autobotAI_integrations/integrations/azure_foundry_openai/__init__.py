import importlib
import os
from typing import List, Optional, Dict, Any
from pathlib import Path

import requests
from pydantic import Field, field_validator

from autobotAI_integrations import (
    BaseSchema,
    SteampipeCreds,
    RestAPICreds,
    SDKCreds,
    CLICreds,
    AIBaseService,
    ConnectionInterfaces,
    PayloadTask,
    SDKClient,
    list_of_unique_elements,
)
from autobotAI_integrations.models import IntegrationCategory
from autobotAI_integrations.utils.llm_model_listing import (
    build_llm_model_report,
    id_looks_non_text,
    tested_models_from_details,
)
from autobotAI_integrations.utils.logging_config import logger

# Microsoft moved deployment listing to the management API, which needs an Entra
# token. These older versions are the ones reported to still answer an API key.
_DEPLOYMENT_LIST_API_VERSIONS = ("2023-03-15-preview", "2022-12-01")


class AzureFoundryOpenAIIntegration(BaseSchema):
    api_key: Optional[str] = Field(default=None, exclude=True)
    azure_endpoint: str
    azure_api_version: Optional[str] = "v1"
    test_model: Optional[str] = "gpt-4o-mini"

    name: Optional[str] = "Azure Foundry OpenAI"
    category: Optional[str] = IntegrationCategory.AI.value
    description: Optional[str] = (
        "Azure AI Foundry OpenAI integration."
    )

    @field_validator("azure_endpoint", mode='before')
    def validate_azure_endpoint(cls, value):
        if not value.startswith("https://"):
            raise ValueError("Host URL must start with 'https://'")
        return value.strip('/')



class AzureOpenAIService(AIBaseService):
    def __init__(self, ctx, integration: AzureFoundryOpenAIIntegration):
        if isinstance(integration, dict):
            integration = AzureFoundryOpenAIIntegration(**integration)

        super().__init__(ctx, integration)

    def get_openai_client(self):
        from openai import OpenAI

        return OpenAI(
            api_key=self.integration.api_key,
            base_url=f"{self.integration.azure_endpoint}/openai/{self.integration.azure_api_version}/",
        )

    def _test_integration(self):
        try:
            client = self.get_openai_client()

            response = client.chat.completions.create(
                model=self.integration.test_model,
                messages=[
                    {
                        "role": "user",
                        "content": "Say this is a test!",
                    }
                ],
            )

            if response:
                return {"success": True}

            return {
                "success": False,
                "error": "Unknown response",
            }

        except Exception as e:
            return {
                "success": False,
                "error": str(e),
            }

    def get_integration_specific_details(self) -> dict:
        try:
            # Hardcoded models first so canonical names win over a
            # case-variant test_model; then append test_model if unique.
            model_candidates = [
                "gpt-6-sol",
                "gpt-6-luna",
                "gpt-5.6-sol",
                "gpt-5.5",
                "gpt-5",
                "gpt-5-mini",
                "gpt-5-nano",
                "gpt-5.2",
                "gpt-5.4",
                "gpt-5.4-mini",
                "gpt-5.4-nano",
                self.integration.test_model,
            ]
            seen = set()
            available_models = []
            for model in model_candidates:
                if not model or not isinstance(model, str):
                    continue
                normalized = model.strip().lower()
                if not normalized or normalized in seen:
                    continue
                seen.add(normalized)
                available_models.append(model.strip())

            return {
                "integration_id": self.integration.accountId,
                "models": available_models,
                "embedding_models": [
                    "text-embedding-3-small",
                    "text-embedding-3-large",
                    "text-embedding-ada-002",
                ]
            }
        except Exception as e:
            return {"error": "Details can not be fetched"}

    def _list_azure_deployments(self) -> Optional[List[Dict[str, str]]]:
        """Text deployments as {"deployment", "model"}, or None when listing is unavailable."""
        for version in _DEPLOYMENT_LIST_API_VERSIONS:
            try:
                response = requests.get(
                    f"{self.integration.azure_endpoint}/openai/deployments",
                    params={"api-version": version},
                    headers={"api-key": self.integration.api_key or ""},
                    timeout=10,
                    # requests forwards a custom api-key header across redirects.
                    allow_redirects=False,
                )
                if response.status_code != 200:
                    logger.info(
                        "Azure Foundry deployment listing returned HTTP %s for api-version %s",
                        response.status_code,
                        version,
                    )
                    continue
                rows = response.json().get("data")
            except Exception as e:
                logger.warning(f"Azure Foundry deployment listing failed: {e}")
                continue
            if isinstance(rows, list):
                return self._text_deployments(rows)
        return None

    @staticmethod
    def _text_deployments(rows: list) -> List[Dict[str, str]]:
        deployments = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            if row.get("status") and row["status"] != "succeeded":
                continue
            name = str(row["id"])
            model = str(row.get("model") or name)
            if not id_looks_non_text(model):
                deployments.append({"deployment": name, "model": model})
        return deployments

    def list_llm_models(self) -> dict:
        tested = tested_models_from_details(self.get_integration_specific_details())
        configured = (self.integration.test_model or "").strip()
        extra: Dict[str, Any] = {"configured_deployment": configured} if configured else {}
        deployments = self._list_azure_deployments()
        if deployments is None:
            return build_llm_model_report(
                integration_id=self.integration.accountId,
                integration_type="azure_foundry_openai",
                tested_models=tested,
                live_supported=False,
                live_reason=(
                    "This Azure Foundry account did not return a deployment list "
                    "with the stored endpoint and API key. Use a deployment name "
                    "from the Azure portal."
                ),
                extra=extra,
            )
        # Calls use the deployment name, which the customer picks freely, while
        # the catalog holds model names. Compare on the model behind each name.
        model_by_deployment = {
            item["deployment"].lower(): item["model"].lower() for item in deployments
        }
        extra["deployments"] = deployments
        return build_llm_model_report(
            integration_id=self.integration.accountId,
            integration_type="azure_foundry_openai",
            tested_models=tested,
            available_models=[item["deployment"] for item in deployments],
            live_supported=True,
            live_source="azure.openai.deployments",
            extra=extra,
            match_key=lambda name: model_by_deployment.get(name.lower(), name.lower()),
        )

    @staticmethod
    def ai_prompt_python_template():
        current_directory = Path(__file__).resolve().parent

        with open(os.path.join(current_directory, "ai_evaluator_code.py")) as f:
            return {
                "integration_type": "azure_foundry_openai",
                "ai_client": "azure_openai",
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
                        "description": (
                            "Azure OpenAI deployment name"
                        ),
                        "required": True,
                    },
                    {
                        "name": "resources",
                        "type": "list",
                        "description": (
                            "The resources to use for the AI model"
                        ),
                        "required": True,
                    },
                ],
                "code": f.read(),
            }

    @staticmethod
    def get_forms():
        return {
            "label": "Azure OpenAI",
            "type": "form",
            "children": [
                {
                    "name": "api_key",
                    "type": "text/password",
                    "label": "Azure OpenAI API Key",
                    "placeholder": "Enter Azure OpenAI API Key",
                    "required": True,
                },
                {
                    "name": "azure_endpoint",
                    "type": "text",
                    "label": "Azure Endpoint",
                    "placeholder": (
                        "https://<resource>.openai.azure.com/"
                    ),
                    "required": True,
                },
                {
                    "name": "azure_api_version",
                    "type": "text",
                    "label": "Azure API Version",
                    "placeholder": "v1",
                    "required": False,
                },
                {
                    "name": "test_model",
                    "type": "text",
                    "label": "OpenAI Model to test the integration with (NOTE: ENABLE `text-embedding-3-small` BEFORE USING MEMORY SPACES)",
                    "placeholder": "gpt-4o-mini",
                    "required": True,
                }
            ],
        }

    @staticmethod
    def get_schema(ctx=None):
        return AzureFoundryOpenAIIntegration

    @classmethod
    def get_details(cls):
        return {
            "clients": list_of_unique_elements(cls.get_all_python_sdk_clients()),
            "supported_executor": "ecs",
            "compliance_supported": False,
            "supported_interfaces": cls.supported_connection_interfaces(),
            "python_code_sample": cls.get_code_sample(),
            "preview": True,
        }

    @staticmethod
    def supported_connection_interfaces():
        return [
            ConnectionInterfaces.CLI,
            ConnectionInterfaces.PYTHON_SDK,
            ConnectionInterfaces.STEAMPIPE,
        ]

    def build_python_exec_combinations_hook(
        self,
        payload_task: PayloadTask,
        client_definitions: List[SDKClient],
    ) -> list:
        openai = importlib.import_module(
            client_definitions[0].import_library_names[0],
            package=None,
        )

        client = openai.OpenAI(
            api_key=self.integration.api_key,
            base_url=f"{self.integration.azure_endpoint}/openai/{self.integration.azure_api_version}/",
        )

        return [
            {
                "clients": {
                    "azure_openai": client,
                },
                "params": self.prepare_params(
                    payload_task.params
                ),
                "context": payload_task.context,
            }
        ]

    def generate_steampipe_creds(self) -> SteampipeCreds:
        envs = {
            "OPENAI_API_KEY": self.integration.api_key,
            "AZURE_OPENAI_ENDPOINT": (
                self.integration.azure_endpoint
            ),
            "OPENAI_API_VERSION": (
                self.integration.azure_api_version
            ),
        }

        conf_path = "~/.steampipe/config/openai.spc"

        config_str = """connection "openai" {
  plugin = "openai"
}
"""

        return SteampipeCreds(
            envs=envs,
            plugin_name="openai",
            connection_name="openai",
            conf_path=conf_path,
            config=config_str,
        )

    def generate_rest_api_creds(self) -> RestAPICreds:
        headers = {
            "api-key": self.integration.api_key,
        }

        return RestAPICreds(
            api_key=self.integration.api_key,
            headers=headers,
        )

    def generate_python_sdk_creds(self) -> SDKCreds:
        envs = {
            "OPENAI_API_KEY": self.integration.api_key,
            "AZURE_OPENAI_ENDPOINT": (
                self.integration.azure_endpoint
            ),
            "OPENAI_API_VERSION": (
                self.integration.azure_api_version
            ),
        }

        return SDKCreds(envs=envs)

    def generate_cli_creds(self) -> CLICreds:
        pass

    def get_pydantic_agent(
        self,
        model: str,
        tools,
        system_prompt: str,
        options: dict = {},
    ):
        from pydantic_ai import Agent
        from autobotAI_integrations.utils.agent_settings import prepare_agent_options

        model_instance = self.get_pydantic_model(model)
        options = prepare_agent_options("azure_foundry_openai", model, options)

        return Agent(
            model_instance,
            system_prompt=system_prompt,
            tools=tools,
            **options,
        )

    def get_pydantic_model(self, model_name: str):
        from pydantic_ai.models.openai import OpenAIResponsesModel
        from pydantic_ai.providers.openai import OpenAIProvider
        from autobotAI_integrations.utils.model_helpers import openai_profile_overrides

        model = OpenAIResponsesModel(
            model_name=model_name,
            provider=OpenAIProvider(
                api_key=self.integration.api_key,
                base_url=f"{self.integration.azure_endpoint}/openai/{self.integration.azure_api_version}/"
            ),
            profile=openai_profile_overrides(model_name) or None,
        )
        return model

    @staticmethod
    def build_model_from_credentials(model_name: str, credentials: dict):
        from pydantic_ai.models.openai import OpenAIResponsesModel
        from pydantic_ai.providers.openai import OpenAIProvider
        from autobotAI_integrations.utils.model_helpers import openai_profile_overrides

        return OpenAIResponsesModel(
            model_name=model_name,
            provider=OpenAIProvider(
                api_key=credentials.get("api_key"),
                base_url=credentials.get("base_url"),
            ),
            profile=openai_profile_overrides(model_name) or None,
        )

    def load_llama_index_embedding_model(self, model_name: Optional[str] = None, **kwargs):
        """
        Returns Llama Index Embedding model object and model dimensions as tuple
        """
        if not model_name:
            model_name = "text-embedding-3-small"
        from llama_index.embeddings.openai import OpenAIEmbedding

        embed_model = OpenAIEmbedding(
            api_key=self.integration.api_key,
            model=model_name,
            api_base=f"{self.integration.azure_endpoint}/openai/{self.integration.azure_api_version}/",
            **kwargs
        )

        # embeddings = embed_model.get_text_embedding(
        #     "Open AI new Embeddings models is great."
        # )

        # dimensions = len(embeddings)

        # return embed_model, dimensions
        return embed_model

    def load_llama_index_llm(self, model, **kwargs):
        from autobotAI_integrations.utils.llama_index_helpers import (
            build_openai_compatible_llm,
            llama_index_knows_openai_model,
            openai_context_window,
        )
        from autobotAI_integrations.utils.model_helpers import model_rejects_temperature

        api_base = f"{self.integration.azure_endpoint}/openai/{self.integration.azure_api_version}/"

        # llama-index's OpenAI class raises "Unknown model" for anything outside
        # its built-in table (gpt-6-luna, renamed deployments) and always sends
        # temperature. Known models keep the class they have always used.
        if llama_index_knows_openai_model(model) and not model_rejects_temperature(model):
            from llama_index.llms.openai import OpenAI

            return OpenAI(
                api_key=self.integration.api_key,
                api_base=api_base,
                model=model,
                **kwargs)

        # Every Azure Foundry OpenAI deployment is a chat model with tool
        # calling; declare it rather than letting llama-index guess from the
        # name.
        kwargs.setdefault("context_window", openai_context_window(model))
        return build_openai_compatible_llm(
            model,
            api_key=self.integration.api_key,
            api_base=api_base,
            is_chat_model=True,
            is_function_calling_model=True,
            **kwargs,
        )

    def generate_llm_credentials(self):
        api_version = self.integration.azure_api_version or "v1"
        endpoint = self.integration.azure_endpoint.rstrip("/")
        return {
            "api_key": self.integration.api_key,
            "base_url": f"{endpoint}/openai/{api_version}/",
        }