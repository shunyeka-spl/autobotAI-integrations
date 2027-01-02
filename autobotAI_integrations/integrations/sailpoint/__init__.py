import importlib
from typing import List, Optional, Union

from pydantic import Field, field_validator
import requests

from autobotAI_integrations import (
    BaseSchema,
    RestAPICreds,
    SDKCreds,
    BaseService,
    ConnectionInterfaces,
    PayloadTask,
    SDKClient,
)

from autobotAI_integrations.models import IntegrationCategory
from autobotAI_integrations.utils.host_validation import (
    normalize_dns_label,
    normalize_dns_name,
)

# The API host is https://{tenantname}.api.{tenantdomain}.com, so tenantdomain
# chooses the registrable domain. Only SailPoint-owned domains are accepted:
# identitynow.com, identitynow-demo.com, and sailpoint.com or
# sailpointfedramp.com with any subdomain.
SAILPOINT_TENANT_DOMAINS = ("identitynow", "identitynow-demo")
SAILPOINT_DOMAIN_SUFFIXES = ("sailpoint", "sailpointfedramp")


def normalize_tenant_name(value: Optional[str]) -> Optional[str]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return normalize_dns_label(value, "Tenant name")


def normalize_tenant_domain(value: Optional[str]) -> Optional[str]:
    """Return the tenant domain without its trailing .com, if SailPoint owns it.

    "identitynow.com" is accepted and stored as "identitynow", since the
    service appends ".com" itself.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    name = normalize_dns_name(value, "Tenant domain")
    if name.endswith(".com"):
        name = name[: -len(".com")]
    last_label = name.rsplit(".", 1)[-1]
    if name in SAILPOINT_TENANT_DOMAINS or last_label in SAILPOINT_DOMAIN_SUFFIXES:
        return name
    raise ValueError(
        "Tenant domain must be a SailPoint domain such as identitynow or identitynow-demo"
    )


def sailpoint_api_base(tenant_name: Optional[str], tenant_domain: Optional[str]) -> str:
    name = normalize_tenant_name(tenant_name)
    domain = normalize_tenant_domain(tenant_domain)
    if not name or not domain:
        raise ValueError("Tenant name and tenant domain are required")
    return f"https://{name}.api.{domain}.com"


class SailPointIndentityNowIntegration(BaseSchema):
    tenantname: Optional[str] = Field(default=None, description="Tenant Name")
    tenantdomain: Optional[str] = Field(default=None, description="Tenant Domain")
    username: Optional[str] = Field(default=None, exclude=False)
    password: Optional[str] = Field(default=None, exclude=True)
    name: Optional[str] = "Sailpoint"
    category: Optional[str] = IntegrationCategory.OTHERS.value
    description: Optional[str] = (
        "SailPoint is a leading identity security and identity governance and administration platform that helps organizations manage and secure user access to applications and data."
    )

    @field_validator("tenantname", mode="before")
    @classmethod
    def validate_tenantname(cls, value: Optional[str]) -> Optional[str]:
        return normalize_tenant_name(value)

    @field_validator("tenantdomain", mode="before")
    @classmethod
    def validate_tenantdomain(cls, value: Optional[str]) -> Optional[str]:
        return normalize_tenant_domain(value)


class SailPointIdentityNowService(BaseService):
    def __init__(
        self, ctx: dict, integration: Union[SailPointIndentityNowIntegration, dict]
    ):
        """
        Integration should have all the data regarding the integration
        """
        if not isinstance(integration, SailPointIndentityNowIntegration):
            integration = SailPointIndentityNowIntegration(**integration)
        super().__init__(ctx, integration)

    def _test_integration(self):
        if (
            self.integration.tenantname
            and self.integration.tenantdomain
            and self.integration.username
            and self.integration.password
        ):
            headers = {"Content-Type": "application/x-www-form-urlencoded"}

            try:
                user_endpoint = (
                    sailpoint_api_base(
                        self.integration.tenantname, self.integration.tenantdomain
                    )
                    + "/oauth/token"
                )
                response = requests.post(
                    user_endpoint,
                    headers=headers,
                    data={
                        "grant_type": "client_credentials",
                        "client_id": self.integration.username,
                        "client_secret": self.integration.password,
                    },
                )
                if response.status_code == 200:
                    return {"success": True}
                elif response.status_code == 401:
                    return {
                        "success": False,
                        "error": "Authentication failed. Please check your ClientId and Client Secret.",
                    }
                elif response.status_code == 404:
                    return {
                        "success": False,
                        "error": "Error: Not Found. Invalid Tenant Name or Tenant Url",
                    }
                else:
                    return {
                        "success": False,
                        "error": f"Authentication failed with status code: {response.status_code}",
                    }
            except (requests.exceptions.RequestException, ValueError) as e:
                return {"success": False, "error": str(e)}

        return {"success": False, "error": "No authentication credentials provided"}

    @staticmethod
    def get_forms():
        return {
            "label": "SailPoint",
            "type": "form",
            "children": [
                {
                    "label": "SailPoint Integration",
                    "type": "form",
                    "children": [
                        {
                            "name": "tenantname",
                            "type": "text",
                            "label": "SailPoint Tenant Name",
                            "placeholder": "https://<tenant>identitynow.com",
                            "description": "Enter the Tenant name",
                            "required": True,
                        },
                        {
                            "name": "tenantdomain",
                            "type": "text",
                            "label": "SailPoint Tenant Domain",
                            "placeholder": "identitynow or identitynow-demo",
                            "description": "Enter the Tenant Domain. Use identitynow-demo if this is a test environment.",
                            "required": True,
                        },
                        {
                            "name": "username",
                            "type": "text",
                            "label": "ClientId",
                            "placeholder": "Enter the SailPoint ClientId",
                            "required": True,
                        },
                        {
                            "name": "password",
                            "type": "text/password",
                            "label": "Client Secret",
                            "placeholder": "Enter the SailPoint Client Secret",
                            "required": True,
                        },
                    ],
                }
            ],
        }

    @staticmethod
    def get_schema(ctx=None):
        return SailPointIndentityNowIntegration

    @staticmethod
    def supported_connection_interfaces():
        return [ConnectionInterfaces.REST_API, ConnectionInterfaces.PYTHON_SDK]

    def build_python_exec_combinations_hook(
        self, payload_task: PayloadTask, client_definitions: List[SDKClient]
    ) -> List:
        sailpoint = importlib.import_module(
            client_definitions[0].import_library_names[0], package=None
        )
        client_id = payload_task.creds.envs.get("SAILPOINT_CLIENTID")
        client_secret = payload_task.creds.envs.get("SAILPOINT_CLIENT_SECRET")
        tenant_name = payload_task.creds.envs.get("SAILPOINT_TENANTNAME")
        tenant_domain = payload_task.creds.envs.get("SAILPOINT_TENANTDOMAIN")
        base_url = sailpoint_api_base(tenant_name, tenant_domain)
        token_url = f"{base_url}/oauth/token"

        config = sailpoint.Configuration()
        config.client_id = client_id
        config.client_secret = client_secret
        config.base_url = base_url
        config.experimental = True
        config.token_url = token_url

        token_response = requests.post(
            token_url,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            },
        )
        access_token = token_response.json().get("access_token")
        config.access_token = access_token

        sailpoint_client = sailpoint.ApiClient(config)

        return [
            {
                "clients": {
                    "sailpoint": sailpoint_client,
                },
                "params": self.prepare_params(payload_task.params),
                "context": payload_task.context,
            }
        ]

    def generate_rest_api_creds(self):
        headers = {"Content-Type": "application/x-www-form-urlencoded"}

        api_base = sailpoint_api_base(
            self.integration.tenantname, self.integration.tenantdomain
        )
        user_endpoint = f"{api_base}/oauth/token"
        response = requests.post(
            user_endpoint,
            headers=headers,
            data={
                "grant_type": "client_credentials",
                "client_id": self.integration.username,
                "client_secret": self.integration.password,
            },
        )
        data = response.json()
        token = data.get("access_token")
        return RestAPICreds(
            base_url=f"{api_base}/v2025",
            headers={
                "Authorization": f"Bearer {token}",
                "X-SailPoint-Experimental": "true"
            },
        )

    def generate_python_sdk_creds(self):
        envs = {
            "SAILPOINT_TENANTNAME": self.integration.tenantname,
            "SAILPOINT_TENANTDOMAIN": self.integration.tenantdomain,
            "SAILPOINT_CLIENTID": self.integration.username,
            "SAILPOINT_CLIENT_SECRET": self.integration.password,
        }
        return SDKCreds(envs=envs)
