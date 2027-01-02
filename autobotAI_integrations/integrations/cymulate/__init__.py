import contextvars
import importlib
from enum import Enum
from typing import List, Optional, Union
from urllib.parse import urlparse

import requests
from pydantic import Field, field_validator, model_validator

from autobotAI_integrations import (
    BaseSchema,
    BaseService,
    ConnectionInterfaces,
    PayloadTask,
    RestAPICreds,
    SDKClient,
    SDKCreds,
)
from autobotAI_integrations.models import IntegrationCategory, MCPCreds

# Public Cymulate API hosts. API token covers REST and MCP. OAuth covers the Python SDK.
CYMULATE_API_URLS = (
    "https://api.us-app.cymulate.com",
    "https://api.app.cymulate.com",
    "https://us-api.cymulate.com",
    "https://api.cymulate.com",
)
DEFAULT_API_URL = CYMULATE_API_URLS[0]
ENVIRONMENTS_PATH = "/v2/threats"
TOKEN_PATH = "/oauth2/token"


class CymulateAuthTypes(str, Enum):
    API_TOKEN = "api_token"
    OAUTH_CLIENT = "oauth_client"


class TokenExchangeError(Exception):
    """OAuth token exchange failed. The message must not include secrets."""


_secrets_omitted = contextvars.ContextVar("cymulate_secrets_omitted", default=False)


def api_token_headers(api_token: str) -> dict:
    return {
        "x-token": api_token,
        "Accept": "application/json",
    }


def bearer_headers(access_token: str) -> dict:
    return {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
    }


def fetch_access_token(
    api_url: str, client_id: str, client_secret: str, *, verify: bool
) -> str:
    """Exchange the OAuth client for an access token. Does not follow redirects."""
    response = requests.post(
        f"{api_url}{TOKEN_PATH}",
        data={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "audience": "cymulate.com",
            "issuer": "cymulate.com",
        },
        headers={"Accept": "application/json"},
        timeout=15,
        verify=verify,
        allow_redirects=False,
    )
    if response.is_redirect or response.status_code in (301, 302, 303, 307, 308):
        raise TokenExchangeError(
            f"Cymulate token endpoint returned redirect status {response.status_code}"
        )
    if response.status_code in (401, 403):
        raise TokenExchangeError("Invalid client id or client secret.")
    if response.status_code != 200:
        raise TokenExchangeError(
            f"Token request failed with status code: {response.status_code}"
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise TokenExchangeError("Cymulate token response was not JSON") from exc
    token = payload.get("access_token") if isinstance(payload, dict) else None
    if (
        not isinstance(token, str)
        or not token.strip()
        or any(char in token for char in "\r\n")
    ):
        raise TokenExchangeError("Cymulate token response did not include an access token")
    return token.strip()


_CYMULATE_API_HOSTS = frozenset(urlparse(url).hostname for url in CYMULATE_API_URLS)
_CYMULATE_DOMAIN = "cymulate.com"


def _parse_https_url(value: Optional[str], *, required: bool):
    """Return (normalized_url, parsed) for an https URL without credentials."""
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ValueError("An https URL is required")
        return None, None
    raw = str(value).strip().rstrip("/")
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        port = -1
    if (
        parsed.scheme.lower() != "https"
        or not host
        or parsed.username
        or parsed.password
        or "@" in parsed.netloc
        or port not in (None, 443)
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("URL must be https, on the default port, and must not include credentials")
    return raw, parsed


def _normalize_api_url(value: Optional[str]) -> str:
    """Accept only the public Cymulate API hosts listed in CYMULATE_API_URLS.

    The API token or OAuth client secret is sent to this URL, so any other host
    is refused.
    """
    _, parsed = _parse_https_url(value, required=True)
    host = parsed.hostname.lower()
    if host not in _CYMULATE_API_HOSTS or parsed.path not in ("", "/"):
        raise ValueError(
            "API URL must be one of: " + ", ".join(CYMULATE_API_URLS)
        )
    return f"https://{host}"


def _normalize_mcp_url(value: Optional[str]) -> Optional[str]:
    """Accept an MCP endpoint on a Cymulate API host or another cymulate.com host.

    The API token is sent to this URL as the x-token header.
    """
    raw, parsed = _parse_https_url(value, required=False)
    if raw is None:
        return None
    host = parsed.hostname.lower()
    if host not in _CYMULATE_API_HOSTS and not host.endswith("." + _CYMULATE_DOMAIN):
        raise ValueError("MCP server URL must be on a cymulate.com host")
    return raw


class CymulateIntegration(BaseSchema):
    auth_type: Optional[str] = None
    api_url: str = Field(default=DEFAULT_API_URL)
    api_token: Optional[str] = Field(default=None, exclude=True)
    client_id: Optional[str] = Field(default=None, exclude=True)
    client_secret: Optional[str] = Field(default=None, exclude=True)
    mcp_url: Optional[str] = None
    ignore_ssl: bool = False

    name: Optional[str] = "Cymulate"
    category: Optional[str] = IntegrationCategory.SECURITY_TOOLS.value
    description: Optional[str] = (
        "Cymulate exposure validation platform for breach and attack simulation, "
        "findings, agents, and assessment status."
    )

    @field_validator("api_token", "client_secret")
    @classmethod
    def validate_secret(cls, value: Optional[str]) -> Optional[str]:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        if not isinstance(value, str) or any(char in value for char in "\r\n"):
            raise ValueError("A non-empty secret is required")
        return value.strip()

    @field_validator("client_id")
    @classmethod
    def validate_client_id(cls, value: Optional[str]) -> Optional[str]:
        # CymulateOAuth2Client accepts only a 24-character hex ObjectId.
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        if not isinstance(value, str):
            raise ValueError("client_id must be a 24-character hexadecimal id")
        cleaned = value.strip()
        if len(cleaned) != 24 or any(char not in "0123456789abcdefABCDEF" for char in cleaned):
            raise ValueError("client_id must be a 24-character hexadecimal id")
        return cleaned

    @model_validator(mode="before")
    @classmethod
    def note_omitted_secrets(cls, values):
        if isinstance(values, dict):
            _secrets_omitted.set("api_token" not in values and "client_secret" not in values)
        else:
            _secrets_omitted.set(False)
        return values

    @model_validator(mode="after")
    def validate_selected_auth(self):
        allowed = {
            CymulateAuthTypes.API_TOKEN.value,
            CymulateAuthTypes.OAUTH_CLIENT.value,
        }
        if self.auth_type not in (None, "") and self.auth_type not in allowed:
            raise ValueError("Unknown Cymulate auth type")
        if not self.auth_type:
            if self.client_id and self.client_secret and not self.api_token:
                self.auth_type = CymulateAuthTypes.OAUTH_CLIENT.value
            else:
                self.auth_type = CymulateAuthTypes.API_TOKEN.value
        if (
            not _secrets_omitted.get()
            and self.auth_type == CymulateAuthTypes.API_TOKEN.value
            and not self.api_token
        ):
            raise ValueError("API token is required")
        if self.auth_type == CymulateAuthTypes.OAUTH_CLIENT.value and (
            not self.client_id or not self.client_secret
        ):
            raise ValueError("Client id and client secret are required")
        return self

    def uses_api_token(self) -> bool:
        return self.auth_type == CymulateAuthTypes.API_TOKEN.value

    @field_validator("api_url")
    @classmethod
    def validate_api_url(cls, value: str) -> str:
        return _normalize_api_url(value)

    @field_validator("mcp_url")
    @classmethod
    def validate_mcp_url(cls, value: Optional[str]) -> Optional[str]:
        return _normalize_mcp_url(value)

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
        raise ValueError("Invalid ignore_ssl passed !")


class CymulateService(BaseService):
    def __init__(self, ctx: dict, integration: Union[CymulateIntegration, dict]):
        if not isinstance(integration, CymulateIntegration):
            integration = CymulateIntegration(**integration)
        super().__init__(ctx, integration)

    def _access_token(self) -> str:
        return fetch_access_token(
            self.integration.api_url,
            self.integration.client_id,
            self.integration.client_secret,
            verify=not self.integration.ignore_ssl,
        )

    def _test_integration(self) -> dict:
        verify = not self.integration.ignore_ssl
        if self.integration.uses_api_token():
            headers = api_token_headers(self.integration.api_token)
        else:
            try:
                headers = bearer_headers(self._access_token())
            except TokenExchangeError as exc:
                return {"success": False, "error": str(exc)}
            except requests.exceptions.Timeout:
                return {"success": False, "error": "Request to Cymulate timed out"}
            except requests.exceptions.ConnectionError:
                return {
                    "success": False,
                    "error": "Unable to reach the Cymulate API. Check the regional API URL.",
                }
            except Exception as exc:
                return {"success": False, "error": str(exc)}

        url = f"{self.integration.api_url}{ENVIRONMENTS_PATH}"
        try:
            response = requests.get(
                url,
                headers=headers,
                timeout=15,
                verify=verify,
                allow_redirects=False,
            )
        except requests.exceptions.Timeout:
            return {"success": False, "error": "Request to Cymulate timed out"}
        except requests.exceptions.ConnectionError:
            return {
                "success": False,
                "error": "Unable to reach the Cymulate API. Check the regional API URL.",
            }
        except Exception as exc:
            return {"success": False, "error": str(exc)}

        if response.status_code == 200:
            return {"success": True}
        if response.is_redirect:
            return {
                "success": False,
                "error": f"Cymulate API returned redirect status {response.status_code}",
            }
        if response.status_code in (401, 403):
            if self.integration.uses_api_token():
                return {
                    "success": False,
                    "error": "Invalid API token or insufficient permissions.",
                }
            return {
                "success": False,
                "error": "Invalid client id or client secret.",
            }
        return {
            "success": False,
            "error": f"Request failed with status code: {response.status_code}",
        }

    @staticmethod
    def get_forms():
        api_url = {
            "name": "api_url",
            "type": "text/url",
            "label": "API URL",
            "placeholder": "https://api.us-app.cymulate.com",
            "default_value": DEFAULT_API_URL,
            "description": (
                "Cymulate API host for this tenant. "
                "US: https://api.us-app.cymulate.com. "
                "EU: https://api.app.cymulate.com. "
                "Also accepted: https://us-api.cymulate.com, https://api.cymulate.com."
            ),
            "required": True,
        }
        ignore_ssl = {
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
        }
        return {
            "label": "Cymulate",
            "type": "form",
            "children": [
                {
                    "label": "API Token",
                    "type": "form",
                    "formId": CymulateAuthTypes.API_TOKEN.value,
                    "children": [
                        {**api_url},
                        {
                            "name": "api_token",
                            "type": "text/password",
                            "label": "API Token",
                            "placeholder": "Enter the Cymulate API token",
                            "description": (
                                "API token from Settings → Cymulate API. "
                                "Sent as the x-token header for the REST API and the MCP server."
                            ),
                            "required": True,
                            "help_url": "https://api.cymulate.com/docs",
                            "help_url_text": "API docs ↗",
                        },
                        {
                            "name": "mcp_url",
                            "type": "text/url",
                            "label": "MCP Server URL",
                            "placeholder": "https://<mcp-host>.cymulate.com/mcp",
                            "description": (
                                "Streamable HTTP endpoint of the Cymulate MCP server, on a cymulate.com host. "
                                "The API token is sent as the x-token header. "
                                "Leave blank to use the REST API only."
                            ),
                            "required": False,
                            "help_url": "https://cymulate.com/blog/mcp-server-and-claude-plugin/",
                            "help_url_text": "Cymulate MCP ↗",
                        },
                        {**ignore_ssl},
                    ],
                },
                {
                    "label": "OAuth Client",
                    "type": "form",
                    "formId": CymulateAuthTypes.OAUTH_CLIENT.value,
                    "children": [
                        {**api_url},
                        {
                            "name": "client_id",
                            "type": "text",
                            "label": "Client ID",
                            "placeholder": "24-character client id",
                            "description": (
                                "OAuth client id for the official Python SDK. "
                                "Must be a 24-character hexadecimal id."
                            ),
                            "required": True,
                            "help_url": "https://github.com/cymulate-ltd/oauth2-client",
                            "help_url_text": "Python SDK ↗",
                        },
                        {
                            "name": "client_secret",
                            "type": "text/password",
                            "label": "Client Secret",
                            "placeholder": "Enter the client secret",
                            "description": (
                                "OAuth client secret. Used with the client id for the Python SDK."
                            ),
                            "required": True,
                            "help_url": "https://github.com/cymulate-ltd/oauth2-client",
                            "help_url_text": "Python SDK ↗",
                        },
                        {**ignore_ssl},
                    ],
                },
            ],
        }

    @staticmethod
    def get_schema(ctx=None):
        return CymulateIntegration

    @classmethod
    def get_details(cls):
        details = super().get_details()
        details["preview"] = True
        return details

    @staticmethod
    def supported_connection_interfaces():
        return [
            ConnectionInterfaces.REST_API,
            ConnectionInterfaces.PYTHON_SDK,
            ConnectionInterfaces.MCP_SERVER,
        ]

    def build_python_exec_combinations_hook(
        self, payload_task: PayloadTask, client_definitions: List[SDKClient]
    ) -> list:
        envs = payload_task.creds.envs or {}
        requested = {c.name for c in (client_definitions or [])}
        clients = {}

        if envs.get("CYMULATE_API_TOKEN") or "cymulate_api" in requested:
            api_token = envs.get("CYMULATE_API_TOKEN")
            if not api_token:
                raise ValueError("The Cymulate API client requires an API token")
            session = requests.Session()
            session.base_url = envs.get("CYMULATE_API_URL", DEFAULT_API_URL)
            session.verify = not self.integration.ignore_ssl
            session.headers.update(api_token_headers(api_token))
            clients["cymulate_api"] = session

        if not clients or "cymulate" in requested:
            oauth_defs = [c for c in (client_definitions or []) if c.name == "cymulate"]
            lib_name = (
                oauth_defs[0].import_library_names[0]
                if oauth_defs
                else "cymulate_oauth2_client"
            )
            sdk = importlib.import_module(lib_name, package=None)
            client_id = envs.get("CYMULATE_CLIENT_ID")
            client_secret = envs.get("CYMULATE_CLIENT_SECRET")
            if not client_id or not client_secret:
                raise ValueError("The Cymulate Python SDK requires the OAuth client")
            clients["cymulate"] = sdk.CymulateOAuth2Client(
                client_id=client_id,
                client_secret=client_secret,
                base_url=envs["CYMULATE_API_URL"],
            )

        return [
            {
                "clients": clients,
                "params": self.prepare_params(payload_task.params),
                "context": payload_task.context,
            }
        ]

    def generate_rest_api_creds(self) -> RestAPICreds:
        if not self.integration.uses_api_token():
            raise ValueError("The Cymulate REST API requires the API token")
        return RestAPICreds(
            base_url=self.integration.api_url,
            headers=api_token_headers(self.integration.api_token),
            verify_ssl=not self.integration.ignore_ssl,
        )

    def generate_python_sdk_creds(self) -> SDKCreds:
        if self.integration.uses_api_token():
            return SDKCreds(
                envs={
                    "CYMULATE_API_URL": self.integration.api_url,
                    "CYMULATE_API_TOKEN": self.integration.api_token or "",
                }
            )
        return SDKCreds(
            envs={
                "CYMULATE_API_URL": self.integration.api_url,
                "CYMULATE_CLIENT_ID": self.integration.client_id,
                "CYMULATE_CLIENT_SECRET": self.integration.client_secret,
            }
        )

    def generate_mcp_creds(self) -> MCPCreds:
        mcp_url = self.integration.mcp_url if self.integration.uses_api_token() else None
        if not mcp_url:
            return MCPCreds(
                url=None,
                headers={},
                envs={},
                ignore_ssl=self.integration.ignore_ssl,
            )
        return MCPCreds(
            url=mcp_url,
            headers={"x-token": self.integration.api_token},
            envs={"MCP_BASE_URL": mcp_url},
            ignore_ssl=self.integration.ignore_ssl,
        )
