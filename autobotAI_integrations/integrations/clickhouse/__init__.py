import base64
from typing import Optional, Type, Union
from urllib.parse import urlparse

import requests
from pydantic import Field, field_validator

from autobotAI_integrations import (
    BaseSchema,
    BaseService,
    ConnectionInterfaces,
    RestAPICreds,
)
from autobotAI_integrations.models import IntegrationCategory

CLICKHOUSE_CLOUD_BASE_URL = "https://api.clickhouse.cloud"
CLICKHOUSE_API_KEYS_DOC_URL = "https://clickhouse.com/docs/cloud/manage/openapi"


def _basic_auth_header(key_id: str, key_secret: str) -> str:
    token = base64.b64encode(f"{key_id}:{key_secret}".encode()).decode()
    return f"Basic {token}"


def _normalize_base_url(value: Optional[str]) -> str:
    if not value or not str(value).strip():
        return CLICKHOUSE_CLOUD_BASE_URL
    url = str(value).strip().rstrip("/")
    if url.endswith("/v1"):
        url = url[: -len("/v1")]
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        raise ValueError("Enter a valid ClickHouse base URL, including host and optional port")
    return url.rstrip("/")


class ClickHouseIntegration(BaseSchema):
    key_id: Optional[str] = Field(default=None, exclude=True)
    key_secret: Optional[str] = Field(default=None, exclude=True)
    base_url: Optional[str] = Field(
        default=CLICKHOUSE_CLOUD_BASE_URL,
        description="ClickHouse Cloud API or self-hosted base URL.",
    )
    ignore_ssl: bool = False

    name: str = "ClickHouse"
    category: Optional[str] = IntegrationCategory.MONITORING_TOOLS.value
    description: Optional[str] = (
        "ClickHouse is a columnar database for real-time analytics. "
        "Connect to ClickHouse Cloud or a self-hosted ClickHouse deployment "
        "with a Key ID, Key secret, and base URL."
    )

    @field_validator("ignore_ssl", mode="before")
    @classmethod
    def validate_ignore_ssl(cls, ignore_ssl) -> bool:
        if isinstance(ignore_ssl, bool):
            return ignore_ssl
        if isinstance(ignore_ssl, str):
            if ignore_ssl.lower() == "true":
                return True
            if ignore_ssl.lower() == "false":
                return False
        if ignore_ssl in (None, ""):
            return False
        raise ValueError("Invalid ignore_ssl passed !")

    @field_validator("key_id", "key_secret")
    @classmethod
    def validate_credential(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("ClickHouse credentials must be strings")
        if any(char in value for char in "\r\n"):
            raise ValueError("ClickHouse credentials cannot contain line breaks")
        stripped = value.strip()
        return stripped or None

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: Optional[str]) -> str:
        return _normalize_base_url(value)


class ClickHouseService(BaseService):
    def __init__(self, ctx: dict, integration: Union[ClickHouseIntegration, dict]):
        if not isinstance(integration, ClickHouseIntegration):
            integration = ClickHouseIntegration(**integration)
        super().__init__(ctx, integration)

    def _auth_headers(self) -> dict:
        return {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": _basic_auth_header(
                self.integration.key_id or "",
                self.integration.key_secret or "",
            ),
        }

    def _verify_ssl(self) -> bool:
        return not self.integration.ignore_ssl

    def _test_integration(self) -> dict:
        if not self.integration.key_id or not self.integration.key_secret:
            return {
                "success": False,
                "error": "ClickHouse Key ID and Key secret are required.",
            }
        try:
            response = requests.get(
                f"{self.integration.base_url}/v1/organizations",
                headers=self._auth_headers(),
                timeout=15,
                verify=self._verify_ssl(),
            )
            if response.status_code == 200:
                return {"success": True}
            if response.status_code in (401, 403):
                return {
                    "success": False,
                    "error": (
                        "Invalid ClickHouse credentials or insufficient permissions. "
                        "Use the Key ID as the username and the Key secret as the password."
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
                "error": "Timed out connecting to ClickHouse.",
            }
        except requests.exceptions.ConnectionError:
            return {
                "success": False,
                "error": (
                    "Unable to reach ClickHouse. "
                    "Verify the Base URL is correct and reachable."
                ),
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def get_forms():
        return {
            "label": "ClickHouse",
            "type": "form",
            "children": [
                {
                    "name": "key_id",
                    "type": "text",
                    "label": "API Key ID",
                    "placeholder": "Enter the ClickHouse Key ID",
                    "description": (
                        "Used as the HTTP Basic username. "
                        "For ClickHouse Cloud this is the API Key ID."
                    ),
                    "required": True,
                    "help_url": CLICKHOUSE_API_KEYS_DOC_URL,
                    "help_url_text": "Managing API keys ↗",
                },
                {
                    "name": "key_secret",
                    "type": "text/password",
                    "label": "API Key Secret",
                    "placeholder": "Enter the ClickHouse Key secret",
                    "description": (
                        "Used as the HTTP Basic password. "
                        "For ClickHouse Cloud this is the API Key secret."
                    ),
                    "required": True,
                    "help_url": CLICKHOUSE_API_KEYS_DOC_URL,
                    "help_url_text": "Managing API keys ↗",
                },
                {
                    "name": "base_url",
                    "type": "text",
                    "label": "Base URL",
                    "placeholder": CLICKHOUSE_CLOUD_BASE_URL,
                    "description": (
                        "ClickHouse Cloud or self-hosted base URL. "
                        f"Default: {CLICKHOUSE_CLOUD_BASE_URL}. "
                        "For a self-hosted deployment, replace this with your host URL."
                    ),
                    "required": False,
                },
                {
                    "name": "ignore_ssl",
                    "type": "select",
                    "label": "Ignore SSL",
                    "placeholder": "default: 'False'",
                    "description": "Select whether to ignore SSL certificate validation.",
                    "options": [
                        {"label": "True", "value": True},
                        {"label": "False", "value": False},
                    ],
                    "required": False,
                },
            ],
        }

    @staticmethod
    def get_schema(ctx=None) -> Type[ClickHouseIntegration]:
        return ClickHouseIntegration

    @classmethod
    def get_details(cls):
        details = super().get_details()
        details["preview"] = True
        return details

    @staticmethod
    def supported_connection_interfaces():
        return [ConnectionInterfaces.REST_API]

    def generate_rest_api_creds(self) -> RestAPICreds:
        if not self.integration.key_id or not self.integration.key_secret:
            raise ValueError("ClickHouse requires a Key ID and Key secret")
        return RestAPICreds(
            base_url=self.integration.base_url,
            headers=self._auth_headers(),
            verify_ssl=self._verify_ssl(),
        )
