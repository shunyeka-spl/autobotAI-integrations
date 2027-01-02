from typing import List, Optional, Type, Union

import requests
from pydantic import Field, field_validator

from autobotAI_integrations import (
    BaseSchema,
    BaseService,
    ConnectionInterfaces,
    PayloadTask,
    RestAPICreds,
    SDKClient,
    SDKCreds,
)
from autobotAI_integrations.models import IntegrationCategory

ORCA_REGION_URLS = {
    "us": "https://api.orcasecurity.io",
    "eu": "https://api.eu.orcasecurity.io",
    "au": "https://api.au.orcasecurity.io",
    "in": "https://api.in.orcasecurity.io",
    "il": "https://api.il.orcasecurity.io",
}


class OrcaSecurityIntegration(BaseSchema):
    api_token: Optional[str] = Field(default=None, exclude=True)
    base_url: Optional[str] = Field(
        default="https://api.orcasecurity.io",
        description="Orca Security tenant URL — region-specific.",
    )

    name: str = "Orca Security"
    category: Optional[str] = IntegrationCategory.SECURITY_TOOLS.value
    description: Optional[str] = (
        "Orca Security is an agentless Cloud-Native Application Protection Platform (CNAPP) "
        "that provides full-stack visibility across AWS, Azure, GCP, Oracle Cloud, and Alibaba Cloud. "
        "It detects vulnerabilities, misconfigurations, malware, IAM risks, lateral movement risks, "
        "and sensitive data exposure — all without deploying agents."
    )

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, v: Optional[str]) -> Optional[str]:
        if not v or not v.strip():
            raise ValueError(
                "base_url is required. Enter your Orca Security tenant URL "
                "(e.g. https://api.orcasecurity.io for US)."
            )
        v = v.strip().rstrip("/")
        if not v.startswith(("http://", "https://")):
            v = f"https://{v}"
        return v


class OrcaSecurityService(BaseService):

    def __init__(self, ctx: dict, integration: Union[OrcaSecurityIntegration, dict]):
        if not isinstance(integration, OrcaSecurityIntegration):
            integration = OrcaSecurityIntegration(**integration)
        super().__init__(ctx, integration)

    def _test_integration(self) -> dict:
        if not self.integration.api_token or not self.integration.api_token.strip():
            return {"success": False, "error": "API Token is required."}
        try:
            response = requests.post(
                f"{self.integration.base_url}/api/serving-layer/query",
                headers={
                    "Authorization": f"Token {self.integration.api_token}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                json={
                    "query": {"models": ["Alert"], "type": "object_set"},
                    "limit": 1,
                },
                timeout=25,
            )
            if response.status_code == 200:
                return {"success": True}
            if response.status_code in (401, 403):
                return {
                    "success": False,
                    "error": (
                        "Invalid API token or insufficient permissions. "
                        "Ensure the token is generated from Settings → Integrations → API Tokens "
                        "and has at least the Viewer role."
                    ),
                }
            return {
                "success": False,
                "error": (
                    f"Request failed with status code: {response.status_code} — {response.text}"
                ),
            }
        except requests.exceptions.Timeout:
            return {
                "success": False,
                "error": (
                    "Timed out connecting to Orca Security. "
                    "Verify the selected Region / Base URL matches your Orca tenant."
                ),
            }
        except requests.exceptions.ConnectionError:
            return {
                "success": False,
                "error": (
                    "Unable to reach the Orca Security platform. "
                    "Please verify the Base URL is correct and matches your region."
                ),
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def get_forms():
        return {
            "label": "Orca Security",
            "type": "form",
            "children": [
                {
                    "name": "api_token",
                    "type": "text/password",
                    "label": "API Token",
                    "placeholder": "Enter your Orca Security API Token",
                    "description": (
                        "Generate your API token from the Orca dashboard: "
                        "Settings → Integrations → API Tokens → Add API Token. "
                        "Assign at least the Viewer role."
                    ),
                    "required": True,
                    "help_url": "https://app.orcasecurity.io/settings/users-permissions/api-tokens",
                    "help_url_text": "Get API Token ↗",
                },
                {
                    "name": "base_url",
                    "type": "text",
                    "label": "Base URL",
                    "placeholder": "https://api.orcasecurity.io",
                    "description": (
                        "Enter your Orca Security API base URL "
                        "(e.g. https://api.orcasecurity.io for US, "
                        "https://api.in.orcasecurity.io for India, "
                        "https://api.eu.orcasecurity.io for Europe, "
                        "https://api.au.orcasecurity.io for Australia, "
                        "https://api.il.orcasecurity.io for Israel)."
                    ),
                    "required": True,
                },
            ],
        }

    @staticmethod
    def get_schema(ctx=None) -> Type[OrcaSecurityIntegration]:
        return OrcaSecurityIntegration

    @classmethod
    def get_details(cls):
        details = super().get_details()
        details["supported_executor"] = "ecs"
        details["compliance_supported"] = False
        details["preview"] = True
        return details

    @staticmethod
    def supported_connection_interfaces():
        return [
            ConnectionInterfaces.REST_API,
            ConnectionInterfaces.PYTHON_SDK,
        ]

    def generate_rest_api_creds(self) -> RestAPICreds:
        return RestAPICreds(
            base_url=self.integration.base_url,
            headers={
                "Authorization": f"Token {self.integration.api_token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )

    def generate_python_sdk_creds(self) -> SDKCreds:
        return SDKCreds(
            envs={
                "ORCA_API_TOKEN": self.integration.api_token,
                "ORCA_BASE_URL": self.integration.base_url,
            }
        )

    def build_python_exec_combinations_hook(
        self, payload_task: PayloadTask, client_definitions: List[SDKClient]
    ) -> list:
        envs = payload_task.creds.envs or {}
        api_token = envs.get("ORCA_API_TOKEN", "")
        base_url = (envs.get("ORCA_BASE_URL") or "").rstrip("/")

        session = requests.Session()
        session.base_url = base_url
        session.headers.update(
            {
                "Authorization": f"Token {api_token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
        )

        return [
            {
                "clients": {"orca_security": session},
                "params": self.prepare_params(payload_task.params),
                "context": payload_task.context,
            }
        ]
