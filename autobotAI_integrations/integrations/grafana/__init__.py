import base64
from typing import List, Optional, Type, Union
from urllib.parse import urlparse

from pydantic import Field, field_validator
from autobotAI_integrations import (
    BaseSchema,
    BaseService,
    ConnectionInterfaces,
)
import requests

from autobotAI_integrations.models import (
    IntegrationCategory,
    SteampipeCreds,
    RestAPICreds,
    MCPCreds,
)


class GrafanaIntegrations(BaseSchema):
    host_url: Optional[str] = None
    auth_key: Optional[str] = Field(default=None, exclude=True)
    # Turn off only for self-hosted Grafana with a self-signed or private CA certificate.
    verify_ssl: bool = True
    # Streamable HTTP endpoint of the customer's own mcp-grafana server.
    mcp_url: Optional[str] = None

    category: Optional[str] = IntegrationCategory.MONITORING_TOOLS.value
    description: Optional[str] = (
        "Grafana is an open-source observability platform for querying, visualizing, and alerting on metrics, logs, and traces."
    )

    @field_validator("verify_ssl", mode="before")
    @classmethod
    def default_verify_ssl(cls, value):
        # An untouched form field arrives as None or "": keep verification on.
        return True if value is None or value == "" else value

    @field_validator("mcp_url")
    @classmethod
    def validate_mcp_url(cls, value: Optional[str]) -> Optional[str]:
        value = (value or "").strip()
        if not value:
            return None
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("MCP Server URL must be a full http(s) URL")
        return value

    @property
    def base_url(self) -> str:
        return self.host_url


class GrafanaService(BaseService):

    def __init__(self, ctx: dict, integration: Union[GrafanaIntegrations, dict]):
        """
        Integration should have all the data regarding the integration
        """
        if not isinstance(integration, GrafanaIntegrations):
            integration = GrafanaIntegrations(**integration)
        super().__init__(ctx, integration)

    def _test_integration(self) -> dict:
        try:
            url = (self.integration.host_url or "").rstrip("/")
            if url.endswith("/api"):
                url = url[:-4].rstrip("/")
            test_url = f"{url}/api/user"

            headers = {}
            auth = None
            if self.integration.auth_key:
                if ":" in self.integration.auth_key:
                    parts = self.integration.auth_key.split(":", 1)
                    auth = (parts[0], parts[1])
                else:
                    headers["Authorization"] = f"Bearer {self.integration.auth_key}"

            response = requests.get(
                test_url,
                headers=headers,
                auth=auth,
                timeout=15,
                verify=self.integration.verify_ssl,
            )
            if response.status_code == 200:
                return {"success": True}
            else:
                return {
                    "success": False,
                    "error": f"Request failed with status code: {response.status_code}",
                }
        except requests.exceptions.SSLError:
            # SSLError subclasses ConnectionError, so it must be caught first.
            return {
                "success": False,
                "error": (
                    "SSL certificate verification failed. If this Grafana uses a "
                    "self-signed or private certificate, set Verify SSL to False."
                ),
            }
        except requests.exceptions.ConnectionError:
            return {"success": False, "error": "Connection is unreachable"}
        except Exception as e:
            return {"success": False, "error": f"Request failed with error: {str(e)}"}

    @staticmethod
    def get_forms():
        return {
            "label": "Grafana",
            "type": "form",
            "children": [
                {
                    "name": "host_url",
                    "label": "Host URL",
                    "type": "text",
                    "placeholder": "grafana host url",
                    "required": True,
                },
                {
                    "name": "auth_key",
                    "label": "Auth Key",
                    "type": "text/password",
                    "placeholder": "Service account token or username:password",
                    "required": True,
                    "help_url": "https://grafana.com/docs/grafana/latest/administration/service-accounts/",
                    "help_url_text": "Create Service Account ↗",
                },
                {
                    "name": "verify_ssl",
                    "type": "select",
                    "label": "Verify SSL",
                    "placeholder": "default: 'True'",
                    "description": "Set to False only for self-hosted Grafana with a self-signed or private certificate.",
                    "options": [
                        {"label": "True", "value": True},
                        {"label": "False", "value": False},
                    ],
                    "required": False,
                },
                {
                    "name": "mcp_url",
                    "type": "text/url",
                    "label": "MCP Server URL",
                    "placeholder": "https://<mcp-grafana-host>/mcp",
                    "description": (
                        "Streamable HTTP endpoint of your own Grafana MCP server (mcp-grafana). "
                        "The Auth Key is sent to this server. Leave blank if you do not use MCP."
                    ),
                    "required": False,
                    "help_url": "https://github.com/grafana/mcp-grafana",
                    "help_url_text": "Run the Grafana MCP server ↗",
                },
            ],
        }

    @staticmethod
    def get_schema(ctx=None) -> Type[BaseSchema]:
        return GrafanaIntegrations

    @classmethod
    def get_details(cls):
        return {
            "clients": [],
            "supported_executor": "ecs",
            "compliance_supported": False,
            "supported_interfaces": cls.supported_connection_interfaces(),
        }

    @staticmethod
    def supported_connection_interfaces():
        return [
            ConnectionInterfaces.STEAMPIPE,
            ConnectionInterfaces.REST_API,
            ConnectionInterfaces.CLI,
            ConnectionInterfaces.MCP_SERVER,
        ]

    def generate_steampipe_creds(self) -> SteampipeCreds:
        creds = {
            "GRAFANA_URL": self.integration.host_url,
            "GRAFANA_AUTH": self.integration.auth_key,
        }
        if not self.integration.verify_ssl:
            creds["GRAFANA_INSECURE_SKIP_VERIFY"] = "true"
        conf_path = "~/.steampipe/config/grafana.spc"
        config = """connection "grafana" {
  plugin = "grafana"
}
"""
        return SteampipeCreds(
            envs=creds,
            plugin_name="grafana",
            connection_name="grafana",
            conf_path=conf_path,
            config=config,
        )

    def generate_rest_api_creds(self) -> RestAPICreds:
        headers = {}
        if self.integration.auth_key:
            if ":" in self.integration.auth_key:
                token = base64.b64encode(self.integration.auth_key.encode()).decode()
                headers["Authorization"] = f"Basic {token}"
            else:
                headers["Authorization"] = f"Bearer {self.integration.auth_key}"
        base_url = (self.integration.host_url or "").rstrip("/")
        if base_url.endswith("/api"):
            base_url = base_url[:-4].rstrip("/")
        return RestAPICreds(
            base_url=base_url,
            headers=headers,
            verify_ssl=self.integration.verify_ssl,
        )

    def generate_mcp_creds(self) -> MCPCreds:
        # Grafana Cloud's hosted MCP server (mcp.grafana.com) only accepts a browser
        # OAuth login, so a stored token works only with a self-run mcp-grafana server.
        if not self.integration.mcp_url:
            raise Exception(
                "Grafana MCP needs the MCP Server URL of your mcp-grafana server. "
                "Add it to the Grafana integration."
            )
        auth_key = self.integration.auth_key or ""
        if ":" in auth_key:
            token = base64.b64encode(auth_key.encode()).decode()
            headers = {"Authorization": f"Basic {token}"}
        else:
            headers = {"X-Grafana-Service-Account-Token": auth_key}
        return MCPCreds(
            url=self.integration.mcp_url,
            headers=headers,
            ignore_ssl=not self.integration.verify_ssl,
        )
