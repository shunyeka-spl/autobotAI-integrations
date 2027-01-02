import importlib
import ipaddress
import re
from typing import List, Optional, Tuple, Type, Union

from pydantic import Field, field_validator
from autobotAI_integrations import (
    BaseSchema,
    BaseService,
    ConnectionInterfaces,
)
import requests

from autobotAI_integrations.models import IntegrationCategory, SDKClient, SDKCreds, SteampipeCreds
from autobotAI_integrations.payload_schema import PayloadTask
from autobotAI_integrations.utils import list_of_unique_elements
import urllib.parse
import ssl
from xml.etree import ElementTree
import http.client
from autobotAI_integrations.utils.logging_config import logger

DEFAULT_MANAGEMENT_PORT = 8089
_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9])?(?:\.[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9])?)*$"
)


def parse_splunk_host_url(host_url: Optional[str]) -> Tuple[str, int]:
    """Return (host, port) of the Splunk management URL, defaulting the port to 8089.

    Accepts http(s)://host[:port][/]; a bare host[:port] is read as https.
    Rejects credentials, paths, queries and fragments, which the old
    split(":") parser could be tricked into reading as part of the host.
    """
    if not isinstance(host_url, str) or not host_url.strip():
        raise ValueError("Splunk host URL is required")
    raw = host_url.strip()
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("Splunk host URL must use https:// (or http://)")
    if "@" in parsed.netloc or parsed.username or parsed.password:
        raise ValueError("Splunk host URL must not include credentials")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("Splunk host URL must be scheme://host:port with no path")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Splunk host URL has an invalid port") from exc
    host = (parsed.hostname or "").rstrip(".")
    if not host:
        raise ValueError("Splunk host URL must include a host")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not _HOSTNAME_RE.fullmatch(host):
            raise ValueError("Splunk host URL has an invalid host name")
    return host, port or DEFAULT_MANAGEMENT_PORT


def _coerce_optional_bool(value):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "yes", "1"):
            return True
        if lowered in ("false", "no", "0"):
            return False
        if lowered in ("", "none", "null"):
            return None
    raise ValueError("verify_ssl must be true or false")


class SplunkIntegration(BaseSchema):
    username: Optional[str] = Field(default=None, exclude=True)
    password: Optional[str] = Field(default=None, exclude=True)

    host_url: Optional[str] = None
    # None means a record saved before this option existed: it keeps the old
    # unverified TLS behaviour, with a warning. The form defaults new
    # integrations to True.
    verify_ssl: Optional[bool] = None
    # Optional PEM CA certificate(s) for a self-signed or private-CA Splunk.
    ca_cert: Optional[str] = None

    category: Optional[str] = IntegrationCategory.SECURITY_TOOLS.value
    description: Optional[str] = (
        "Splunk software is used for searching, monitoring and analyzing log data."
    )

    @field_validator("host_url")
    @classmethod
    def validate_host_url(cls, value: Optional[str]) -> Optional[str]:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        parse_splunk_host_url(value)
        return value.strip()

    @field_validator("verify_ssl", mode="before")
    @classmethod
    def validate_verify_ssl(cls, value):
        return _coerce_optional_bool(value)

    @field_validator("ca_cert")
    @classmethod
    def validate_ca_cert(cls, value: Optional[str]) -> Optional[str]:
        if value is None or not value.strip():
            return None
        cleaned = value.strip()
        if "-----BEGIN CERTIFICATE-----" not in cleaned:
            raise ValueError("CA certificate must be PEM encoded")
        try:
            ssl.create_default_context(cadata=cleaned)
        except (ssl.SSLError, ValueError) as exc:
            raise ValueError("CA certificate could not be loaded") from exc
        return cleaned


class SplunkService(BaseService):

    def __init__(self, ctx: dict, integration: Union[SplunkIntegration, dict]):
        """
        Integration should have all the data regarding the integration
        """
        if not isinstance(integration, SplunkIntegration):
            integration = SplunkIntegration(**integration)
        super().__init__(ctx, integration)

    def _verify_tls(self) -> bool:
        return self.integration.verify_ssl is True

    def _ssl_context(self) -> ssl.SSLContext:
        """TLS context for the management port.

        verify_ssl True verifies the certificate and host name, against ca_cert
        when given. False skips verification. None (records saved before the
        option existed) keeps the old unverified behaviour and logs a warning.
        """
        if self.integration.verify_ssl is None:
            logger.warning(
                "Splunk integration has no verify_ssl setting; TLS certificate "
                "verification is skipped for compatibility. Edit the integration "
                "and turn on Verify SSL."
            )
            return ssl._create_unverified_context()
        if self.integration.verify_ssl is False:
            return ssl._create_unverified_context()
        return ssl.create_default_context(cadata=self.integration.ca_cert or None)

    def _login(self) -> http.client.HTTPResponse:
        """POST the username and password to /services/auth/login."""
        host, port = self._get_host_and_port()
        connection = http.client.HTTPSConnection(host, port, context=self._ssl_context(), timeout=30)
        body = urllib.parse.urlencode({'username': self.integration.username, 'password': self.integration.password})
        headers = {
            'Content-Type': "application/x-www-form-urlencoded",
            'Content-Length': str(len(body)),
            'User-Agent': "apicalls_httplib.py/1.0",
            'Accept': "*/*"
        }
        connection.request("POST", "/services/auth/login", body, headers)
        return connection.getresponse()

    def _test_integration(self) -> dict:
        try:
            try:
                response = self._login()
            except ConnectionRefusedError:
                return {"success": False, "error": "Connection failed"}
            except ssl.SSLCertVerificationError as e:
                return {
                    "success": False,
                    "error": (
                        f"TLS certificate verification failed: {e.verify_message}. "
                        "Provide the CA certificate, or set Verify SSL to No for a self-signed certificate."
                    ),
                }
            if response.status == 200:
                return {"success": True}
            else:
                return {"success": False, "error": response.reason}
        except requests.exceptions.ConnectionError:
            return {"success": False, "error": "Connection is unreachable"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def get_forms():
        return {
            "label": "Splunk",
            "type": "form",
            "children": [
                {
                    "name": "host_url",
                    "type": "text/url",
                    "label": "TCP Management HOST URL",
                    "placeholder": "https://example.com:8089",
                    "required": True,
                    "help_url": "https://docs.splunk.com/Documentation/Splunk/latest/RESTREF/RESTprolog",
                    "help_url_text": "Splunk REST API Docs ↗",
                },
                {
                    "name": "username",
                    "type": "text",
                    "label": "Username",
                    "placeholder": "Enter your Splunk Username",
                    "required": True,
                },
                {
                    "name": "password",
                    "type": "text/password",
                    "label": "Password",
                    "placeholder": "Enter your Splunk Password",
                    "required": True,
                },
                {
                    "name": "verify_ssl",
                    "type": "select",
                    "label": "Verify SSL",
                    "description": (
                        "Verify the TLS certificate of the management port. Choose No "
                        "only for a self-signed certificate you cannot supply below."
                    ),
                    "options": [
                        {"label": "Yes", "value": True},
                        {"label": "No", "value": False},
                    ],
                    "default": True,
                    "required": True,
                },
                {
                    "name": "ca_cert",
                    "type": "textarea",
                    "label": "CA Certificate (Optional)",
                    "placeholder": "-----BEGIN CERTIFICATE-----",
                    "description": (
                        "PEM CA certificate that signed the Splunk management certificate. "
                        "Use this for a self-signed or private-CA certificate with Verify SSL on."
                    ),
                    "required": False,
                },
            ],
        }

    @staticmethod
    def get_schema(ctx=None) -> Type[BaseSchema]:
        return SplunkIntegration

    @classmethod
    def get_details(cls):
        return {
            "clients": list_of_unique_elements(cls.get_all_python_sdk_clients()),
            "supported_executor": "ecs",
            "compliance_supported": False,
            "supported_interfaces": cls.supported_connection_interfaces(),
            "python_code_sample": cls.get_code_sample(),
        }

    @staticmethod
    def supported_connection_interfaces():
        return [
            ConnectionInterfaces.STEAMPIPE,
            ConnectionInterfaces.PYTHON_SDK
        ]

    def generate_steampipe_creds(self) -> SteampipeCreds:
        creds = self._temp_credentials()
        conf_path = "~/.steampipe/config/splunk.spc"
        config = """connection "splunk" {
  plugin = "splunk"
}
"""
        return SteampipeCreds(
            envs=creds,
            plugin_name="splunk",
            connection_name="splunk",
            conf_path=conf_path,
            config=config,
        )

    def build_python_exec_combinations_hook(
        self, payload_task: PayloadTask, client_definitions: List[SDKClient]
    ) -> list:
        client = importlib.import_module(
            client_definitions[0].import_library_names[0], package=None
        )
        HOST, PORT = self._get_host_and_port()
        tls = {"verify": self._verify_tls()}
        if tls["verify"]:
            tls["context"] = self._ssl_context()
        try:
            splunk = client.connect(
                host=HOST,
                port=PORT,
                token=payload_task.creds.envs.get("SPLUNK_AUTH_TOKEN"),
                autologin=True,
                **tls,
            )
        except Exception as e:
            logger.exception(f"Failed to connect to Splunk with error {str(e)}")
            splunk = None
        return [
            {
                "clients": {
                    "splunk": splunk
                },
                "params": self.prepare_params(payload_task.params),
                "context": payload_task.context,
            }
        ]

    def generate_python_sdk_creds(self, requested_clients=None) -> SDKCreds:
        creds = self._temp_credentials()
        return SDKCreds(envs=creds)

    def _temp_credentials(self):
        try:
            sessionKey = None
            response = self._login()
            if response.status != 200:
                response.close()
                logger.error(f"Splunk login failed: {response.status} ({response.reason})")
            else:
                body = response.read()
                sessionKey = ElementTree.XML(body).findtext("./sessionKey")
        except BaseException as e:
            logger.error(f"Cannot Generate credentials for this task, Failed with error {str(e)}")
            return {}
        return {
            "SPLUNK_URL": self.integration.host_url,
            "SPLUNK_AUTH_TOKEN": sessionKey
        }

    def _get_host_and_port(self):
        return parse_splunk_host_url(self.integration.host_url)
