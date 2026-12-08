from typing import List, Optional, Type, Union

from pydantic import Field


from autobotAI_integrations import (
    list_of_unique_elements,
    PayloadTask,
    AIBaseService,
)
import requests

from autobotAI_integrations.models import (
    BaseSchema,
    CLICreds,
    ConnectionInterfaces,
    IntegrationCategory,
    RestAPICreds,
    SDKClient,
    SDKCreds,
)


class OllamaClient:
    """Talks to a customer-hosted Ollama server over its HTTP API.

    The image must not install the PyPI package named ollama. That package is
    the server project's client, and scanners apply Ollama server CVEs to it
    because the names match.
    """

    def __init__(self, host, timeout=None):
        self.host = str(host or "").rstrip("/")
        self.timeout = _timeout_seconds(timeout)

    def list(self):
        return self._request("get", "/api/tags")

    def chat(self, model, messages, stream=False, **options):
        body = {"model": model, "messages": messages, "stream": stream}
        body.update(options)
        return self._request("post", "/api/chat", body)

    def generate(self, model, prompt, stream=False, **options):
        body = {"model": model, "prompt": prompt, "stream": stream}
        body.update(options)
        return self._request("post", "/api/generate", body)

    def _request(self, method, path, body=None):
        response = requests.request(
            method,
            f"{self.host}{path}",
            json=body,
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()


def _timeout_seconds(value):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class OllamaIntegration(BaseSchema):
    base_url: str = Field(default="http://127.0.0.1:11434", exclude=None)
    timeout: Optional[str] = None

    category: Optional[str] = IntegrationCategory.AI.value
    description: Optional[str] = (
        "A platform for running and integrating large language models, including compatibility with OpenAI's API."
    )


class OllamaService(AIBaseService):
    def __init__(self, ctx: dict, integration: Union[OllamaIntegration, dict]):
        """
        Integration should have all the data regarding the integration
        """
        if not isinstance(integration, OllamaIntegration):
            integration = OllamaIntegration(**integration)
        super().__init__(ctx, integration)

    def _test_integration(self) -> dict:
        try:
            response = requests.get(self.integration.base_url + "/api/tags")
            if response.status_code == 200:
                return {"success": True}
            else:
                return {
                    "success": False,
                    "error": f"Request Failed: Cannot stablish connection, Status code {response.status_code}",
                }
        except Exception:
            return {"success": False, "error": "Request Failed with Connection Error"}

    def test_model(self, model: str) -> dict:
        """Lightweight live verification of a specific model on the Ollama host."""
        import time
        try:
            start_t = time.time()
            url = f"{self.integration.base_url.rstrip('/')}/api/generate"
            response = requests.post(
                url,
                json={
                    "model": model,
                    "prompt": "ping",
                    "stream": False,
                    "options": {"num_predict": 1},
                },
                timeout=30,
            )
            if response.status_code == 200:
                latency_ms = int((time.time() - start_t) * 1000)
                return {
                    "success": True,
                    "model": model,
                    "latency_ms": latency_ms,
                }
            else:
                try:
                    err_data = response.json()
                    err_msg = err_data.get("error", response.text)
                except Exception:
                    err_msg = response.text or f"HTTP {response.status_code}"
                return {
                    "success": False,
                    "model": model,
                    "error": f"Ollama Error ({response.status_code}): {err_msg}",
                }
        except requests.exceptions.ConnectionError:
            return {
                "success": False,
                "model": model,
                "error": f"Could not connect to Ollama host at {self.integration.base_url}",
            }
        except requests.exceptions.Timeout:
            return {
                "success": False,
                "model": model,
                "error": f"Connection to Ollama host at {self.integration.base_url} timed out",
            }
        except Exception as e:
            return {"success": False, "model": model, "error": str(e)}

    def get_integration_specific_details(self) -> dict:
        try:
            client = OllamaClient(self.integration.base_url, self.integration.timeout)
            models = [model.get("model") for model in client.list()["models"]]
            return {
                "integration_id": self.integration.accountId,
                "models": models,
            }
        except Exception:
            return {"error": "Details can not be fetched"}

    @classmethod
    def get_details(cls):
        return {
            "python_code_sample": cls.get_code_sample(),
            "supported_interfaces": cls.supported_connection_interfaces(),
            "clients": list_of_unique_elements(cls.get_all_python_sdk_clients()),
            "supported_executor": "ecs",
            "compliance_supported": False,
            "preview": True,
        }

    @staticmethod
    def get_forms():
        return {
            "label": "Ollama Integration",
            "type": "form",
            "children": [
                {
                    "name": "base_url",
                    "type": "text/url",
                    "label": "Host Url",
                    "placeholder": "Ollama Host Base Url",
                    "description": "Your Ollama Host Api Url",
                    "required": True,
                },
                {
                    "name": "timeout",
                    "type": "number",
                    "label": "Request Timeout",
                    "placeholder": "Request timeout (Optional)",
                    "required": False,
                },
            ],
        }

    @staticmethod
    def ai_prompt_python_template():
        return {
            "integration_type": "ollama",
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
            "code": """import json
def executor(context):
    ollama = context['clients']['ollama']
    prompt = context['params']['prompt']
    model = context['params']['model']
    resources = json.loads(json.dumps(context['params']['resources'], default=str))
    prompts = [{
        'role': 'user',
        'content': f"For each Input dict provided, return a dict with attributes such as, 'name': str name of the resource, 'action_required': boolean that shows is the action advisable or not, 'probability_score': integer that shows the probability of the result being correct, 'confidence_score': integrer that shows the confidence in judgement, 'reason': string that mentions the reason for the judgement, 'fields_evaluated': list of fields that were evaluted for the judgement, the evaluation criterion given is {prompt}. The output should be valid parseable json, do not use any markup language at all, the returned message content should be json parsable. Wait till all data is provided before starting",
    }]
    for resource in resources:
        prompts.append({
            'role': 'user',
            'content': json.dumps(resource, default=str),
        })
    prompts.append({
        'role': 'user',
        'content': "All resources are provided, return the result for each resource in the same order in a list. DO NOT SEND ANY TEXT OTHER THAN THE RESULT JSON. SEND FULL RESULT IN THE RESPONSE.",
    })
    response = ollama.chat(
        model=model,
        messages=prompts
    )
    print(response)
    for idx, res in enumerate(json.loads(response['message']['content'])):
        resources[idx]["decision"] = res
    return resources""",
        }

    @staticmethod
    def get_schema(ctx=None) -> Type[BaseSchema]:
        return OllamaIntegration

    def build_python_exec_combinations_hook(
        self, payload_task: PayloadTask, client_definitions: List[SDKClient]
    ) -> list:
        return [
            {
                "clients": {
                    "ollama": OllamaClient(
                        self.integration.base_url, self.integration.timeout
                    )
                },
                "params": self.prepare_params(payload_task.params),
                "context": payload_task.context,
            }
        ]

    def generate_python_sdk_creds(self, requested_clients=None) -> SDKCreds:
        creds = {}
        return SDKCreds(envs=creds)

    def generate_rest_api_creds(self) -> RestAPICreds:
        pass

    @staticmethod
    def supported_connection_interfaces():
        return [
            ConnectionInterfaces.PYTHON_SDK,
        ]

    def generate_cli_creds(self) -> CLICreds:
        raise NotImplementedError()

    def get_pydantic_agent(
        self, model: str, tools, system_prompt: str, options: dict = {}, credentials: Optional[dict] = None
    ):
        from pydantic_ai import Agent
        from autobotAI_integrations.utils.agent_settings import prepare_agent_options

        model_instance = self.get_pydantic_model(model, credentials)
        options = prepare_agent_options("ollama", model, options)
        return Agent(model_instance, system_prompt=system_prompt, tools=tools, **options)

    def get_pydantic_model(self, model_name: str, credentials: Optional[dict] = None):
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider
        base_url = f"{self.integration.base_url.rstrip('/')}/v1"
        return OpenAIChatModel(
            model_name=model_name,
            provider=OpenAIProvider(base_url=base_url, api_key="ollama"),
        )
