import importlib
import importlib.metadata
import re
import shutil
import os
import subprocess
import sys
import time
import inspect
import platform
import json
import asyncio
from contextlib import contextmanager
from copy import deepcopy
import traceback
from enum import Enum
from os import path
from pathlib import Path
from typing import Optional, Dict, Any, List, Callable, Union, Tuple
from urllib.parse import quote

import requests
import yaml
from pydantic import BaseModel
from autobotAI_integrations.integration_schema import (
    ConnectionTypes,
    IntegrationSchema,
    IntegrationStates,
)
from autobotAI_integrations.models import *
from autobotAI_integrations.open_api_schema import MCPServerAction, OpenAPIAction
from autobotAI_integrations.payload_schema import PayloadTask, Payload, Param
from autobotAI_integrations.utils.llm_model_listing import (
    build_llm_model_report,
    tested_models_from_details,
)
from autobotAI_integrations.utils.logging_config import logger
from autobotAI_integrations.utils import (
    list_of_unique_elements,
    load_actions_from_mcp_server_config,
    load_mod_from_string,
    run_mod_func,
    oscf_based_steampipe_json,
    transform_steampipe_compliance_resources,
    change_keys,
    transform_inventory_resources,
    open_api_parser,
    get_restapi_validated_params,
)
from autobotAI_integrations.utils.security_measures import SecurityError


# Headers that carry no credential and are kept on every redirect hop. Every
# other header (Authorization, X-Api-Key, x-token, Netskope-Api-Token, ...)
# is dropped when a redirect leaves the original origin. Cookie is kept
# because requests rebuilds it from the domain-scoped cookie jar, and
# Proxy-Authorization because it is meant for the proxy, not the target.
_REDIRECT_SAFE_HEADERS = frozenset(
    {
        "accept",
        "accept-encoding",
        "accept-language",
        "cache-control",
        "connection",
        "content-length",
        "content-type",
        "cookie",
        "proxy-authorization",
        "transfer-encoding",
        "user-agent",
    }
)
_LOG_SAFE_HEADERS = _REDIRECT_SAFE_HEADERS - {"cookie", "proxy-authorization"}
_SENSITIVE_NAME_RE = re.compile(
    r"auth|token|key|secret|passw|session|cookie|signature|credential|jwt",
    re.IGNORECASE,
)


class CredentialSafeRedirectSession(requests.Session):
    """A Session that drops credential headers when a redirect leaves the origin.

    requests strips only Authorization on a cross-host redirect. Integrations
    also send credentials in custom headers such as X-Api-Key, which requests
    would forward to whatever host the redirect names.
    """

    def rebuild_auth(self, prepared_request, response):
        if self.should_strip_auth(response.request.url, prepared_request.url):
            for name in list(prepared_request.headers):
                if name.lower() not in _REDIRECT_SAFE_HEADERS:
                    del prepared_request.headers[name]
        super().rebuild_auth(prepared_request, response)


def redact_headers(headers: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Copy of headers for logging, with every value that may be a credential masked."""
    if not headers:
        return headers
    return {
        name: value if str(name).lower() in _LOG_SAFE_HEADERS else "***"
        for name, value in headers.items()
    }


def redact_params(params: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Copy of query parameters for logging, with credential-like names masked."""
    if not params:
        return params
    return {
        name: "***" if _SENSITIVE_NAME_RE.search(str(name)) else value
        for name, value in params.items()
    }



def _reset_default_aws_session():
    """Drop boto3's module-level default session (it caches the credentials
    resolved from the environment the first time a bare boto3.client() runs)."""
    boto3_mod = sys.modules.get("boto3")
    if boto3_mod is not None:
        boto3_mod.DEFAULT_SESSION = None


@contextmanager
def task_environment(envs: Optional[Dict[str, Any]]):
    """Expose one task's credential env vars only while that task runs.

    Task code (python_sdk) reads its integration credentials from os.environ,
    and the same worker process (a warm Lambda) then runs the next task, which
    may belong to another tenant. Previously the variables were set and never
    removed, so the next tenant's code could read them. On exit the process
    environment is restored to exactly what it was on entry, which also drops
    anything the task code itself added or changed, and boto3's cached default
    session is discarded on the way in and out.
    """
    before = dict(os.environ)
    _reset_default_aws_session()
    try:
        for key, value in (envs or {}).items():
            if key and value:
                os.environ[key] = str(value)
        yield
    finally:
        for key in list(os.environ):
            if key not in before:
                del os.environ[key]
        for key, value in before.items():
            if os.environ.get(key) != value:
                os.environ[key] = value
        _reset_default_aws_session()

class BaseService:

    # Per-platform body-size budget for notification / approval messages.
    # Notification integrations (Slack, MS Teams, Google Chat, email â€¦) override
    # this with a dict of the shape:
    #     {"max_bytes": int, "format": "markdown" | "html" | "text"}
    # ``max_bytes`` is the hard ceiling the platform will accept for the
    # message body; consumers (autobotAI-core) apply a safety margin on top.
    # ``format`` selects how truncation footers are rendered.
    # ``None`` means this integration is not a notification target â€” consumers
    # should fall back to a default budget.
    notification_body_limit = None

    def __init__(self, ctx: dict, integration: BaseSchema):
        """
        Integration should have all the data regarding the integration
        """
        self.integration = integration
        self.ctx = ctx

    @staticmethod
    def supported_connection_interfaces():
        return [ConnectionInterfaces.PYTHON_SDK]

    @classmethod
    def _integration_folder(cls) -> str:
        return os.path.dirname(inspect.getfile(cls))

    @classmethod
    def _has_integration_file(cls, filename: str) -> bool:
        return os.path.isfile(os.path.join(cls._integration_folder(), filename))

    @classmethod
    def _is_method_implemented(cls, method_name: str) -> bool:
        for klass in cls.__mro__:
            if klass is BaseService:
                return False
            if method_name in klass.__dict__:
                return True
        return False

    @classmethod
    def _python_sdk_supported(cls) -> bool:
        client_built = cls._is_method_implemented("build_python_exec_combinations_hook")
        sdk_creds = cls._is_method_implemented("generate_python_sdk_creds")
        sdk_catalog = cls._has_integration_file("python_sdk_clients.yml")
        # The builtin Python integration executes user code without a vendor SDK catalog.
        if cls.get_integration_type() == "python":
            return client_built and sdk_creds
        return client_built and sdk_creds and sdk_catalog

    @classmethod
    def _rest_api_supported(cls) -> bool:
        return cls._has_integration_file("open_api.json") and cls._is_method_implemented(
            "generate_rest_api_creds"
        )

    @classmethod
    def _mcp_server_supported(cls) -> bool:
        # autobotAI MCP server details are provided by the internal backend,
        # so a local mcp_servers.json catalog is not required.
        if cls.get_integration_type() == "autobotai":
            return cls._is_method_implemented("generate_mcp_creds")
        return cls._has_integration_file("mcp_servers.json") and cls._is_method_implemented(
            "generate_mcp_creds"
        )

    @staticmethod
    def get_forms():
        """
        Returns a list of Forms Represented in JSON format for UI
        - success: bool
        - error: str
        """
        raise NotImplementedError()

    def _test_integration(self) -> dict:
        """
        Returns a dictionary with the following keys:
        - success: bool
        - error: str
        """
        raise NotImplementedError()

    def is_active(self):
        result = self._test_integration()
        if result["success"]:
            self.integration.integrationState = IntegrationStates.ACTIVE
        else:
            self.integration.integrationState = IntegrationStates.INACTIVE
            self.on_test_integration_failure()
        logger.info(
            f"Integration accountId: {self.integration.accountId} And State: {self.integration.integrationState}"
        )
        return result

    def on_test_integration_failure(self):
        pass

    def get_integration_specific_details(self) -> dict:
        return {}

    def list_llm_models(self) -> dict:
        """Tested catalog vs live models for this account.

        Default: report the extras catalog as tested, and say live listing is
        not available. LLM integrations override this when the provider can
        be asked with the credentials this integration stores.
        """
        category = getattr(self.integration, "category", None)
        if category and str(category) != IntegrationCategory.AI.value:
            return build_llm_model_report(
                integration_id=getattr(self.integration, "accountId", None),
                integration_type=getattr(self.integration, "cspName", "") or "",
                tested_models=[],
                live_supported=False,
                live_reason="This integration is not an AI model account.",
            )

        details = {}
        try:
            details = self.get_integration_specific_details() or {}
        except Exception:
            details = {}
        tested = tested_models_from_details(details if isinstance(details, dict) else {})
        integration_type = ""
        try:
            integration_type = self.get_integration_type()
        except Exception:
            integration_type = getattr(self.integration, "cspName", "") or ""
        return build_llm_model_report(
            integration_id=getattr(self.integration, "accountId", None),
            integration_type=integration_type,
            tested_models=tested,
            live_supported=False,
            live_reason=(
                "This integration cannot list live models from the provider."
                if not tested
                else (
                    "This integration cannot list live models from the provider. "
                    "tested_models is the catalog autobotAI lists."
                )
            ),
        )

    @classmethod
    def get_integration_type(cls):
        system_os = platform.system()
        if system_os == "Windows":
            sep = "\\"
        else:
            sep = "/"
        integration_type = os.path.dirname(inspect.getfile(cls)).split(sep)[-1]
        return integration_type

    @classmethod
    def get_code_sample(cls):
        base_path = os.path.dirname(inspect.getfile(cls))
        try:
            code_file = open(path.join(base_path, "code_sample.py"))
            code = code_file.read()
        except FileNotFoundError:
            code = """# import your modules here...
# Don't import client related modules

def executor(context):
    params = context["params"]    
    clients = context["clients"]
    
    # <> Your Code goes here.
    
    # Always return a list
    return []
"""
        return code

    @classmethod
    def load_compliance_data(cls):
        base_path = os.path.dirname(inspect.getfile(cls))
        try:
            clients_data = open(path.join(base_path, "compliance.json"))
            data = json.loads(clients_data.read())
            integration_type = cls.get_integration_type()
            return data[integration_type]["benchmarks"]
        except FileNotFoundError:
            return []

    @classmethod
    def get_compliance_meta(cls, compliance_data):
        benchmarks = cls.load_compliance_data()
        compliance_details = []
        for compliance in benchmarks:
            if compliance["name"] in compliance_data:
                compliance_details.append(compliance)
        return compliance_details

    @classmethod
    def get_compliance_meta_names(cls):
        benchmarks = cls.load_compliance_data()
        compliance_names = []
        for compliance in benchmarks:
            compliance_names.append(compliance["name"])
        return compliance_names

    @classmethod
    def get_steampipe_tables(cls) -> List[dict]:
        if ConnectionInterfaces.STEAMPIPE not in cls.supported_connection_interfaces():
            return []
        base_path = os.path.dirname(inspect.getfile(cls))
        integration_type = cls.get_integration_type()
        inv_path = path.join(base_path, "inventory.json")
        if not os.path.exists(inv_path):
            return []
        with open(inv_path, "r", encoding="utf-8-sig") as f:
            clients_data = f.read()
            if not clients_data.strip():
                return []
            data = json.loads(clients_data)
        return data.get(integration_type, [])

    @classmethod
    def get_all_python_sdk_clients(cls, integration_type=None):
        if ConnectionInterfaces.PYTHON_SDK not in cls.supported_connection_interfaces():
            return []
        base_path = os.path.dirname(inspect.getfile(cls))
        if integration_type is not None:
            base_path = base_path + f"/integrations/{integration_type}"
            logger.info("base path is %s", base_path)
        sdk_path = path.join(base_path, ".", "python_sdk_clients.yml")
        if not os.path.exists(sdk_path):
            return []
        with open(sdk_path, "r", encoding="utf-8-sig") as f:
            res = yaml.safe_load(f)
            return res if res else []

    @classmethod
    def get_all_rest_api_actions(cls) -> List[OpenAPIAction]:
        if ConnectionInterfaces.REST_API not in cls.supported_connection_interfaces():
            return []
        base_path = os.path.dirname(inspect.getfile(cls))
        parser = open_api_parser.OpenApiParser()
        open_api_actions = []
        if not os.path.exists(os.path.join(base_path, "open_api.json")):
            logger.info(
                f"File open_api.json not found for {cls.get_integration_type()}"
            )
            return open_api_actions
        try:
            parser.parse_file(os.path.join(base_path, "open_api.json"))
            open_api_actions = parser.get_actions(cls.get_integration_type())
            return open_api_actions
        except Exception as e:
            logger.exception(f"Error occurred while parsing open api file: {e}")
            return []


    @classmethod
    def get_all_mcp_server_actions(cls) -> List[MCPServerAction]:
        if ConnectionInterfaces.MCP_SERVER not in cls.supported_connection_interfaces():
            return []
        base_path = os.path.dirname(inspect.getfile(cls))
        if not os.path.exists(os.path.join(base_path, "mcp_servers.json")):
            return []
        with open(path.join(base_path, "mcp_servers.json"), "r", encoding="utf-8-sig") as f:
            content = f.read()
            if not content.strip():
                return []
            server_config = json.loads(content)
            mcp_server_action = load_actions_from_mcp_server_config(server_config)
            return mcp_server_action
        return []

    @staticmethod
    def get_schema(ctx=None) -> BaseSchema:
        raise NotImplementedError()

    @classmethod
    def get_rest_api_doc_url(cls):
        base_path = os.path.dirname(inspect.getfile(cls))
        open_api_path = os.path.join(base_path, "open_api.json")
        if not os.path.exists(open_api_path):
            return None
        try:
            with open(open_api_path, "r", encoding="utf-8-sig") as f:
                content = f.read()
                if not content.strip():
                    return None
                data = json.loads(content)
                doc_url = data.get("externalDocs", {}).get("url")
                if not doc_url:
                    servers = data.get("servers", [])
                    if servers and isinstance(servers, list):
                        doc_url = servers[0].get("url")
                return doc_url
        except Exception as e:
            logger.exception(f"Failed to read rest api doc url for {cls.__name__}: {e}")
            return None

    @classmethod
    def get_python_sdk_doc_urls(cls):
        try:
            clients = cls.get_all_python_sdk_clients()
            urls = []
            for c in clients:
                doc_url = c.get("doc_url")
                if doc_url:
                    pkg_names = c.get("pip_package_names") or c.get("import_library_names") or [c.get("name", "Python SDK")]
                    urls.append({"name": pkg_names[0], "url": doc_url})
            return urls
        except Exception as e:
            logger.exception(f"Failed to read python sdk doc urls for {cls.__name__}: {e}")
            return []

    @classmethod
    def get_details(cls):
        try:
            details = {
                "python_code_sample": cls.get_code_sample(),
                "fetcher_supported": ["code", "no_code"],
                "listener_supported": False,
                "supported_interfaces": cls.supported_connection_interfaces(),
                "supported_execution_types": cls.supported_connection_interfaces(),
                "clients": list_of_unique_elements(cls.get_all_python_sdk_clients()),
                "supported_executor": "ecs",
                "compliance_supported": False,
            }
            rest_api_doc_url = cls.get_rest_api_doc_url()
            if rest_api_doc_url:
                details["rest_api_doc_url"] = rest_api_doc_url
            python_sdk_doc_urls = cls.get_python_sdk_doc_urls()
            if python_sdk_doc_urls:
                details["python_sdk_doc_urls"] = python_sdk_doc_urls
            return details
        except Exception as e:
            logger.exception(
                f"Error occurred while fetching details for {cls.__name__}: {e}"
            )
            return {}

    def generate_steampipe_creds(self) -> SteampipeCreds:
        raise NotImplementedError()

    def generate_rest_api_creds(self) -> RestAPICreds:
        raise NotImplementedError()

    def generate_python_sdk_creds(self) -> SDKCreds:
        raise NotImplementedError()

    def generate_cli_creds(self) -> CLICreds:
        raise NotImplementedError()

    @classmethod
    def cli_spec(cls):
        """The integration's CLI (``autobotAI_integrations.cli.CLISpec``), or
        ``None`` when it has none. See ``autobotAI_integrations/cli.py``."""
        return None

    @classmethod
    def prepare_cli_session(
        cls,
        envs: Dict[str, str],
        integration: Any,
        home: str,
        region: Optional[str] = None,
        argv: Optional[List[str]] = None,
    ):
        """``CLISession`` for one command run with *envs* (from
        ``generate_cli_creds``). *home* is a private per-run directory the
        caller deletes afterwards; *argv* is the user's command."""
        raise NotImplementedError()

    def generate_mcp_creds(self) -> MCPCreds:
        raise NotImplementedError()

    def build_python_exec_combinations_hook(
        self, payload_task: PayloadTask, client_definitions: List[SDKClient]
    ) -> list:
        raise NotImplementedError()

    def build_python_exec_combinations(self, payload_task: PayloadTask):
        client_definitions = self.find_client_definitions(payload_task.clients)
        current_installation = set()

        # Check if running in a frozen state (e.g., bundled with PyInstaller for linux integration).
        if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
            # attempt to locate the system's Python executable.
            python_exec = shutil.which("python3") or shutil.which("python")
            exec_mode = "frozen"
            if not python_exec:
                raise RuntimeError("Python executable not found on the system.")
        else:
            python_exec = sys.executable
            exec_mode = "source"

        # Extract user packages for python integration
        user_packages = []
        integration = payload_task.context.integration

        if getattr(integration, "cspName", "").lower() == "python":
            user_packages_raw = getattr(integration, "packages", None)

            if isinstance(
                user_packages_raw, str
            ) and user_packages_raw.strip().lower() not in ("", "none", "null"):
                user_packages = [
                    line.strip()
                    for line in user_packages_raw.splitlines()
                    if line.strip() and not line.strip().startswith("#")
                ]
            else:
                logger.warning("User packages are not a valid string.")

        logger.debug(
            f"Integration: {integration.cspName}\nUser Packages: {user_packages}\nClient Defs: {client_definitions}"
        )

        # Collect all unique packages
        all_packages = set(user_packages)
        if client_definitions:
            for client in client_definitions:
                if client.pip_package_names:
                    all_packages.update(client.pip_package_names)

        logger.info(f"All packages to install: {list(all_packages)}")
        if not all_packages:
            logger.info("No python packages to install.")

        # Installation dir by 'idx' to prevent packages co-interference
        # install all collected python packages
        for idx, package in enumerate(all_packages):
            if package in current_installation:
                continue

            logger.info(f"Installing package '{package}' in /tmp/{idx}/")
            pkg_name = re.split(r"[<>=!~;\[]", package, maxsplit=1)[0].strip()
            try:
                # prevents the reinstallation of the same package for different tasks
                if exec_mode == "frozen":
                    # this might be replacable by simple 'importlib.metadata.version(pkg_name)' check
                    subprocess.check_call(
                        [python_exec, "-m", "pip", "show", pkg_name],
                        env={**os.environ, "PYTHONPATH": f"/tmp/{idx}/"},
                    )
                    # Not sure if this line should be here
                    sys.path.insert(1, f"/tmp/{idx}/")
                else:
                    # subprocess.check_call(["pip", "show", pkg_name])
                    # Efficient way to check package
                    importlib.metadata.version(pkg_name)
                logger.info(f"Python package '{package}' already installed.")

            except (
                subprocess.CalledProcessError,
                importlib.metadata.PackageNotFoundError,
            ):
                subprocess.check_call(
                    [
                        python_exec,
                        "-m",
                        "pip",
                        "install",
                        package,
                        "-t",
                        f"/tmp/{idx}/",
                        "--no-cache-dir",
                        "--upgrade",
                    ]
                )
                sys.path.insert(1, f"/tmp/{idx}/")
                current_installation.add(package)
            except Exception as e:
                logger.exception(
                    f"Error occurred while installing python package '{package}': {e}"
                )

        return self.build_python_exec_combinations_hook(
            payload_task, client_definitions
        )

    def find_client_definitions(
        self, client_name_list, integration_type=None
    ) -> List[SDKClient]:
        all_clients = self.get_all_python_sdk_clients(integration_type)
        client_details = []
        for client in client_name_list:
            client_def = next(item for item in all_clients if item["name"] == client)
            client_details.append(SDKClient(**client_def))
        return client_details

    def python_sdk_processor(self, payload_task: PayloadTask) -> (List[Dict[str, Any]], List[str]):  # type: ignore
        envs = (payload_task.creds.envs if payload_task.creds else None) or {}
        with task_environment(envs):
            return self._python_sdk_processor(payload_task)

    def _python_sdk_processor(self, payload_task: PayloadTask) -> (List[Dict[str, Any]], List[str]):  # type: ignore
        results = []
        errors = []
        combinations = self.build_python_exec_combinations(payload_task)
        for combo in combinations:
            try:
                result, error = self._execute_python_sdk_code(combo, payload_task)
                results.extend(result)
                if error:
                    errors.append(
                        {
                            "message": error,
                            "other_details": {
                                "execution_details": payload_task.context.execution_details
                            },
                        }
                    )
            except:
                errors.append(
                    {
                        "message": traceback.format_exc(chain=True, limit=1),
                        "other_details": {
                            "execution_details": payload_task.context.execution_details
                        },
                    }
                )

        return results, errors

    @classmethod
    def prepare_params(cls, params: List[Param]):
        flattened_params = {}
        for param in params:
            if not isinstance(param, Param) and isinstance(param, dict):
                flattened_params[param["name"]] = param["values"]
            else:
                flattened_params[param.name] = param.values
        return flattened_params

    @classmethod
    def _execute_python_sdk_code(cls, combination, payload_task: PayloadTask):
        mod = None
        try:
            mod = load_mod_from_string(
                payload_task.executable,
                payload_task.externalExecutable,
                connection_type=payload_task.context.integration.connection_type,
            )
        except SecurityError as e:
            return [], str(e)
        context = {**payload_task.context.model_dump(), **combination}
        result, error = run_mod_func(mod.executor, context=context)
        resources = []
        if result:
            exec_details = getattr(payload_task.context, "execution_details", None)
            caller = getattr(exec_details, "caller", None) if exec_details else None
            integration_user_id = getattr(payload_task.context.integration, "userId", None)

            default_data = {
                "user_id": getattr(caller, "user_id", None) or integration_user_id,
                "root_user_id": getattr(caller, "root_user_id", None) or integration_user_id,
            }
            if getattr(payload_task.context.integration, "category", None) not in [
                IntegrationCategory.AI.value
            ] and payload_task.context.integration.cspName not in ["python"]:
                default_data["integration_id"] = (
                    payload_task.context.integration.accountId
                )
                default_data["integration_type"] = (
                    payload_task.context.integration.cspName
                )
            if not isinstance(result, list):
                result = [result]
            for r in result:
                if isinstance(r, dict):
                    resources.append(
                        {**r, **combination.get("metadata", {}), **default_data}
                    )
                else:
                    resources.append(
                        {"result": r, **combination.get("metadata", {}), **default_data}
                    )
        resources = change_keys(resources)
        return resources, error

    def _get_steampipe_config_path(self, plugin_name):
        home_dir = Path.home()
        config_path = os.path.join(
            home_dir, ".steampipe/config/", "{}.spc".format(plugin_name.split("/")[-1])
        )
        return config_path

    def set_steampipe_spc_config(self, config_str, plugin_name):
        config_path = self._get_steampipe_config_path(plugin_name)
        # The config holds the tenant's credentials: never log its contents.
        logger.info(f"Setting {plugin_name}.spc file to PATH: {config_path}")
        with open(config_path, "w") as f:
            f.write(config_str)

    def clear_steampipe_spc_config(self, plugin_name):
        config_path = self._get_steampipe_config_path(plugin_name)
        try:
            os.remove(config_path)
            logger.info("file removed successfully!")
        except FileNotFoundError:
            logger.info("File Not Found on path {}".format(config_path))

    # `steampipe service start` returns once Postgres is up, while each
    # connection's schema is still loading in the background. powerpipe queries
    # the database directly and does not wait, so a benchmark started too early
    # fails every control with 'relation "<table>" does not exist (SQLSTATE 42P01)'.
    STEAMPIPE_CONNECTION_WAIT_SECONDS = 300
    STEAMPIPE_CONNECTION_POLL_SECONDS = 5
    STEAMPIPE_MISSING_TABLE_RETRY_DELAY_SECONDS = 30

    @staticmethod
    def _steampipe_connection_names(payload_task: PayloadTask) -> List[str]:
        config = getattr(payload_task.creds, "config", None) or ""
        names = re.findall(r'^\s*connection\s+"([^"]+)"', config, flags=re.MULTILINE)
        if not names and getattr(payload_task.creds, "connection_name", None):
            names = [payload_task.creds.connection_name]
        # The names are put into SQL below, so keep only plain identifiers.
        return [n for n in dict.fromkeys(names) if re.fullmatch(r"[A-Za-z0-9_-]+", n)]

    @staticmethod
    def _steampipe_query_rows(sql: str, env: dict) -> Optional[List[dict]]:
        """Rows from a query on the running Steampipe service, or None if it failed."""
        try:
            process = subprocess.run(
                ["steampipe", "query", sql, "--output", "json"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                timeout=60,
            )
        except subprocess.TimeoutExpired:
            return None
        if process.returncode != 0:
            return None
        try:
            output = json.loads(process.stdout.decode("utf-8") or "null")
        except ValueError:
            return None
        if isinstance(output, dict):
            output = output.get("rows")
        return output if isinstance(output, list) else None

    def _wait_for_steampipe_connections(self, connection_names: List[str], env: dict) -> bool:
        if not connection_names:
            return True
        names = ", ".join(f"'{name}'" for name in connection_names)
        state_sql = (
            "select name, state from steampipe_internal.steampipe_connection "
            f"where name in ({names})"
        )
        schema_sql = (
            "select table_schema as name, 'ready' as state from information_schema.tables "
            f"where table_schema in ({names}) group by table_schema"
        )
        pending = set(connection_names)
        started = time.monotonic()
        while True:
            rows = self._steampipe_query_rows(state_sql, env)
            if rows is None:
                # Steampipe without the connection-state table: wait for the schema's tables.
                rows = self._steampipe_query_rows(schema_sql, env) or []
            for row in rows:
                state = row.get("state")
                if state == "ready":
                    pending.discard(row.get("name"))
                elif state in ("error", "disabled"):
                    logger.error(f"Steampipe connection '{row.get('name')}' is in state '{state}'")
                    pending.discard(row.get("name"))
            elapsed = time.monotonic() - started
            if not pending:
                logger.info(
                    f"Steampipe connections ready after {elapsed:.0f}s: {', '.join(connection_names)}"
                )
                return True
            if elapsed >= self.STEAMPIPE_CONNECTION_WAIT_SECONDS:
                logger.error(
                    f"Steampipe connections not ready after {self.STEAMPIPE_CONNECTION_WAIT_SECONDS}s: "
                    f"{', '.join(sorted(pending))}. Running the benchmark anyway."
                )
                return False
            time.sleep(self.STEAMPIPE_CONNECTION_POLL_SECONDS)

    @staticmethod
    def _benchmark_status(output) -> Optional[Dict[str, int]]:
        if not isinstance(output, dict):
            return None
        status = (output.get("summary") or {}).get("status") or {}
        return {key: int(status.get(key) or 0) for key in ("alarm", "ok", "info", "skip", "error")}

    @classmethod
    def _benchmark_failed_every_control(cls, output) -> bool:
        status = cls._benchmark_status(output)
        if not status:
            return False
        return status["error"] > 0 and not any(
            status[key] for key in ("alarm", "ok", "info", "skip")
        )

    @staticmethod
    def _first_benchmark_run_error(output) -> Optional[str]:
        pending = [output]
        while pending:
            node = pending.pop(0)
            if not isinstance(node, dict):
                continue
            if node.get("run_error"):
                return node["run_error"]
            pending.extend(node.get("groups") or [])
            pending.extend(node.get("controls") or [])
        return None

    @classmethod
    def _benchmark_failed_on_missing_tables(cls, raw_stdout: bytes) -> bool:
        try:
            output = json.loads(raw_stdout.decode("utf-8"))
        except ValueError:
            return False
        first_error = cls._first_benchmark_run_error(output) or ""
        return cls._benchmark_failed_every_control(output) and "SQLSTATE 42P01" in first_error

    @staticmethod
    def _run_powerpipe_benchmark(payload_task: PayloadTask, mod_path: str, env: dict):
        logger.info("Running Benchmark...")
        return subprocess.run(
            [
                "powerpipe",
                "benchmark",
                "run",
                "{}".format(payload_task.executable),
                "--output",
                "json",
            ],
            cwd=mod_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )

    # Handle Compliance Executions
    def _execute_steampipe_compliance(self, payload_task: PayloadTask):
        mods_dir = "/tmp/mods/compliances"
        if not os.path.exists(mods_dir):
            os.makedirs(mods_dir)

        path = os.path.join(
            mods_dir,
            "steampipe-mod-{}-compliance".format(payload_task.creds.plugin_name),
        )
        if os.path.exists(path):
            logger.info("Mod already exists, Trying to fetch latest version.")
            subprocess.run(["git", "pull"], cwd=path)
        else:
            subprocess.run(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    f"https://github.com/turbot/steampipe-mod-{payload_task.creds.plugin_name}-compliance.git",
                ],
                cwd=mods_dir,
            )

        # Set Env Variables for creds.
        env = os.environ.copy()
        if payload_task.creds and payload_task.creds.envs:
            for key, value in payload_task.creds.envs.items():
                if key and value:
                    env[key] = value

        logger.info("Starting Steampipe Service...")
        subprocess.run(
            ["steampipe", "service", "start"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        try:
            connection_names = self._steampipe_connection_names(payload_task)
            self._wait_for_steampipe_connections(connection_names, env)
            process = self._run_powerpipe_benchmark(payload_task, path, env)
            if self._benchmark_failed_on_missing_tables(process.stdout):
                logger.warning(
                    "Every control failed on a missing table; waiting for the "
                    "Steampipe schema and running the benchmark once more."
                )
                time.sleep(self.STEAMPIPE_MISSING_TABLE_RETRY_DELAY_SECONDS)
                self._wait_for_steampipe_connections(connection_names, env)
                process = self._run_powerpipe_benchmark(payload_task, path, env)
        finally:
            logger.info("Stopping Steampipe Service...")
            subprocess.run(
                ["steampipe", "service", "stop"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
            )

        return process

    @staticmethod
    def _steampipe_plugin_installed(plugin_name: str) -> bool:
        """True when the plugin binary is already on disk (e.g. baked into the image)."""
        install_dir = os.environ.get("STEAMPIPE_INSTALL_DIR") or os.path.join(
            os.path.expanduser("~"), ".steampipe"
        )
        name = plugin_name.split("@")[0].split(":")[0].strip("/")
        if "/" not in name:
            name = f"turbot/{name}"
        org, short = name.split("/")[-2:]
        return any(
            Path(install_dir, "plugins").glob(f"*/plugins/{org}/{short}@*/*.plugin")
        )

    def _ensure_steampipe_plugin(self, plugin_name: str):
        """Install the plugin only when it is missing.

        Executor containers are short-lived, so a per-task ``plugin update``
        re-downloads the plugin (hundreds of MB through the NAT gateway) every
        time a newer version exists than the one baked into the image. Plugins
        are refreshed by rebuilding the image instead. Set
        STEAMPIPE_PLUGIN_UPDATE_ON_RUN=true to restore the old behaviour.
        """
        if not self._steampipe_plugin_installed(plugin_name):
            logger.info(f"Installing the plugin {plugin_name}")
            subprocess.run(["steampipe", "plugin", "install", plugin_name])
        else:
            logger.info(f"Plugin {plugin_name} already installed, skipping install")

        if os.environ.get("STEAMPIPE_PLUGIN_UPDATE_ON_RUN", "").lower() == "true":
            logger.info(f"Updating the plugin {plugin_name}")
            subprocess.run(["steampipe", "plugin", "update", plugin_name])

    def execute_steampipe_task(self, payload_task: PayloadTask):
        logger.info("Running Steampipe Task")

        self._ensure_steampipe_plugin(payload_task.creds.plugin_name)
        self.set_steampipe_spc_config(
            config_str=payload_task.creds.config,
            plugin_name=payload_task.creds.plugin_name,
        )
        # Removed even when the run fails, so the next task in this worker
        # (possibly another tenant) never finds these credentials on disk.
        try:
            execution_mode = None

            logger.debug("Checking for Query type")
            if payload_task.executable.startswith(
                f"{payload_task.creds.plugin_name}_compliance"
            ):
                execution_mode = "compliance"
            elif payload_task.executable.lower().startswith("select"):
                execution_mode = "query"
            else:
                raise ValueError("Execution mode is not supported.")

            if execution_mode == "compliance":
                logger.info(f"Running compliance benchmark: '{payload_task.executable}'")
                process = self._execute_steampipe_compliance(payload_task)

            else:
                logger.info(f"Running query: '{payload_task.executable}'")
                process = subprocess.run(
                    [
                        "/usr/local/bin/steampipe",
                        "query",
                        "{}".format(payload_task.executable),
                        "--output",
                        "json",
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env={**os.environ, **payload_task.creds.envs},
                )

        finally:
            self.clear_steampipe_spc_config(plugin_name=payload_task.creds.plugin_name)

        stdout = process.stdout.decode("utf-8")
        error_str = process.stderr.decode("utf-8")
        stderr = []
        # Get the Error if query fails
        if error_str:
            logger.error(f"Possible error running the steampipe query: {error_str}")
            try:
                stderr.append(
                    {
                        "message": str(error_str),
                        "other_details": {
                            "execution_details": payload_task.context.execution_details
                        },
                    }
                )
            except BaseException as e:
                logger.exception(e)

        try:
            stdout = json.loads(stdout)
        except json.decoder.JSONDecodeError:
            if stdout == "None" or not stdout or stdout == "null":
                stdout = []
        except BaseException as e:
            stderr = [
                {
                    "message": traceback.format_exc(),
                    "other_details": {"non_json_output": stdout, "stderr": error_str},
                }
            ]

        # A benchmark whose every control errored still exits cleanly; report it
        # so the run is not recorded as a silent success with no results.
        if execution_mode == "compliance" and self._benchmark_failed_every_control(stdout):
            status = self._benchmark_status(stdout)
            message = (
                f"Benchmark {payload_task.executable} returned no results: all "
                f"{status['error']} controls failed. First error: "
                f"{self._first_benchmark_run_error(stdout)}"
            )
            logger.error(message)
            stderr.append(
                {
                    "message": message,
                    "other_details": {
                        "execution_details": getattr(
                            payload_task.context, "execution_details", None
                        )
                    },
                }
            )

        logger.info(f"Transforming Output for {execution_mode}")
        logger.debug(f"Stdout: {stdout}")
        if execution_mode == "compliance":
            stdout = transform_steampipe_compliance_resources(stdout)
            stdout = change_keys(stdout)
            stdout = oscf_based_steampipe_json(
                stdout,
                integration_type=payload_task.creds.connection_name,
                integration_id=payload_task.context.integration.accountId,
                query=payload_task.executable,
            )
        # Transforming the output
        elif isinstance(stdout, dict) and "rows" in stdout:
            stdout = transform_inventory_resources(stdout, payload_task)

        # Covering Edge Cases
        if not isinstance(stdout, list):
            logger.error(f"Failed Output as List: {stdout}")
            stdout = list(stdout)

        logger.debug(f"Transformed Output: {stdout}")
        return stdout, stderr

    def rest_api_processor(
        self,
        url: str,
        method: str = "GET",
        headers: Optional[Dict[str, str]] = None,
        params: Optional[Dict[str, Any]] = None,
        json_data: Optional[Dict[str, Any]] = None,
        form_data: Optional[Dict[str, Any]] = None,
        auth: Optional[Tuple[str, str]] = None,
        timeout: int = 30,
        verify_ssl: bool = True,
    ) -> Union[Dict[str, Any], List[Dict[str, Any]]]:
        logger.info(f"Making {method} request to {url}")
        logger.debug(
            f"Headers: {redact_headers(headers)}, Params: {redact_params(params)}, "
            f"JSON: {json_data}, Form Data: {form_data}"
        )

        response = None
        try:
            # Ensure we don't send both json and form data in same request
            if json_data and form_data:
                logger.info("Both JSON and form data provided - using JSON data only")
                form_data = None

            # Redirects are still followed, but credential headers are dropped
            # on any hop that leaves the original origin.
            with CredentialSafeRedirectSession() as session:
                response = session.request(
                    method=method,
                    url=url,
                    headers=headers if headers else None,
                    params=params if params else None,
                    json=json_data if json_data else None,
                    data=form_data if form_data else None,
                    timeout=timeout,
                    verify=verify_ssl,
                    auth=auth if auth else None,
                )

            logger.info(f"Response Status Code: {response.status_code}")
            logger.debug(f"Response Text: {response.text}")

            # Check for HTTP errors
            response.raise_for_status()

            # Handle no content responses (204)
            if response.status_code == 204:
                return {}

            # If response is empty but successful
            if not response.content:
                return {}

            content_type = response.headers.get("Content-Type", "").lower()

            # Check if the response content is JSON (more flexible check)
            if "application/json" in content_type:
                try:
                    return response.json()
                except json.decoder.JSONDecodeError:
                    logger.error("Failed to decode JSON response")
                    return {
                        "abAI-client-error": "Invalid JSON response",
                        "text": response.text,
                    }
                except ValueError:
                    logger.error("Unexpected JSON structure")
                    return {
                        "abAI-client-error": "Unexpected JSON structure",
                        "text": response.text,
                    }
            else:
                # Handle non-JSON responses
                try:
                    # Try to parse as JSON even if content-type is not JSON
                    # (some APIs might send incorrect content-type)
                    if response.text and response.text.strip():
                        try:
                            return response.json()
                        except json.decoder.JSONDecodeError:
                            pass

                    # Handle empty or null responses
                    if not response.text or response.text.strip() in ["None", "null"]:
                        return {}

                    # If it's not JSON and not empty, return as text
                    return {"content": response.text, "content_type": content_type}

                except Exception as e:
                    logger.error(f"Error processing response: {str(e)}")
                    return {
                        "abAI-client-error": "Error processing response",
                        "text": response.text,
                    }

        except requests.exceptions.Timeout:
            logger.error("Request timed out")
            return {"abAI-client-error": "Request timed out"}

        except requests.exceptions.ConnectionError:
            logger.error("Connection error occurred")
            return {"abAI-client-error": "Connection error"}

        except requests.exceptions.TooManyRedirects:
            logger.error("Too many redirects")
            return {"abAI-client-error": "Too many redirects"}

        except requests.exceptions.RequestException as e:
            logger.error(f"Request failed: {e}")
            return {
                "abAI-client-error": f"Request failed: {e}",
                "text": response.text if response else "",
            }

    def execute_rest_api_task(self, payload_task: PayloadTask):
        from urllib.parse import urlparse
        logger.info("Running Rest API Task")
        results = []
        errors = []
        try:
            logger.info("Validating Rest API parameters...")
            params = get_restapi_validated_params(payload_task.params)

            logger.info("Creating request url..")
            encoded_path_params = {
                k: quote(str(v), safe=":/") if isinstance(v, (str, int, float)) else v
                for k, v in params.get("path_parameters", {}).items()
            }
            parsed_base_url = urlparse(payload_task.creds.base_url)
            request_url = payload_task.executable.format(
                base_url=payload_task.creds.base_url.strip("/"),
                protocol=parsed_base_url.scheme or "https",
                host=parsed_base_url.netloc or payload_task.creds.base_url.strip("/"),
                # Filling path params,
                **encoded_path_params,
            )
            logger.info(f"Request URL: {request_url}")

            logger.info("Making request..")

            if (
                payload_task.creds.request_body_type
                == RestAPIRequestBodyType.FORM_DATA.value
            ):  # noqa: F405
                params["form_data"] = params.get("json_data", None)
                params["json_data"] = None
            response = self.rest_api_processor(
                url=request_url,
                method=params.get("method") or "GET",
                headers={
                    **(params.get("headers") or {}),
                    "Content-Type": "application/json",
                    **(payload_task.creds.headers or {}),
                },
                params={
                    **(payload_task.creds.query_params or {}),
                    **(params.get("query_parameters") or {}),
                },
                json_data=params.get("json_data", None),
                form_data=params.get("form_data", None),
                timeout=params.get("timeout") or 30,
                verify_ssl=payload_task.creds.verify_ssl,
                auth=payload_task.creds.auth,
            )
            logger.debug(f"Response: {response}")

            # In the response handling section:
            if isinstance(response, dict) and not response:
                response = {
                    "status": "success",
                    "message": "Operation completed successfully",
                }

            exec_details = getattr(payload_task.context, "execution_details", None)
            caller = getattr(exec_details, "caller", None) if exec_details else None
            integration_user_id = getattr(payload_task.context.integration, "userId", None)

            if isinstance(response, dict) and response.get("abAI-client-error"):
                errors.append(
                    {
                        "message": str(response["abAI-client-error"])
                        + " "
                        + str(response.get("text", "")),
                        "other_details": {
                            "execution_details": exec_details
                        },
                    }
                )
                return results, errors

            # Transforming results
            if not isinstance(response, list):
                response = [response]

            response = change_keys(response)

            for row in response:
                if not isinstance(row, dict):
                    row = {"result": row}
                results.append(
                    {
                        **row,
                        "integration_id": payload_task.context.integration.accountId,
                        "integration_type": payload_task.context.integration.cspName,
                        "user_id": getattr(caller, "user_id", None) or integration_user_id,
                        "root_user_id": getattr(caller, "root_user_id", None) or integration_user_id,
                    }
                )
        except Exception as e:
            logger.exception(str(e))
            errors.append(
                {
                    "message": traceback.format_exc(chain=True, limit=1),
                    "other_details": {
                        "execution_details": getattr(payload_task.context, "execution_details", None)
                    },
                }
            )
        return results, errors


class AIBaseService(BaseService):
    @staticmethod
    def ai_prompt_python_template():
        raise NotImplementedError()

    @staticmethod
    def _format_agent_output(output) -> str:
        if isinstance(output, str):
            return output
        return json.dumps(output)

    async def prompt_executor_async(
        self,
        model=None,
        prompt=None,
        params=None,
        options: dict = {},
        messages: List[Dict[str, Any]] = [],
    ):
        """Run a single-shot prompt via the provider pydantic-ai Agent (async)."""
        from pydantic_ai.settings import ModelSettings
        from autobotAI_integrations.utils.model_helpers import (
            bedrock_model_rejects_temperature,
            format_prompt_for_model,
            is_meta_llama_model,
        )

        if not model:
            raise Exception("Model is Required")
        if not prompt:
            raise Exception("Model and prompt are required")

        prompt = format_prompt_for_model(prompt, model)

        logger.info("Executing prompt via pydantic-ai Agent for model %s", model)

        _param_default_max_tokens = {
            "get_code": 8192,
            "action": 8192,
            "approval": 4096,
            "chat": 8192,
        }
        if is_meta_llama_model(model):
            max_tokens = int(options.get("max_tokens", 2028))
        elif "max_tokens" not in options and params in _param_default_max_tokens:
            max_tokens = _param_default_max_tokens[params]
        elif "max_tokens" not in options:
            max_tokens = 8192
        else:
            max_tokens = int(options["max_tokens"])
        temperature = float(options.get("temperature", 0.1))
        model_settings_kwargs = {"max_tokens": max_tokens}
        if not bedrock_model_rejects_temperature(model):
            model_settings_kwargs["temperature"] = temperature

        agent = self.get_pydantic_agent(
            model=model,
            tools=[],
            system_prompt="",
            options={
                "model_settings": ModelSettings(**model_settings_kwargs),
            },
        )

        last_error = None
        for attempt in range(5):
            try:
                result = await agent.run(prompt)
                if result.output is not None and result.output != "":
                    text = self._format_agent_output(result.output)
                    logger.info("model response is %s", text)
                    return text
            except Exception as e:
                last_error = e
                logger.error(
                    "Can't invoke '%s' (attempt %s/5). Reason: %s",
                    model,
                    attempt + 1,
                    e,
                )

        error_msg = f"Can't invoke '{model}'. Reason: {last_error}"
        logger.error(error_msg)
        return json.dumps({"error": error_msg})

    def prompt_executor(
        self,
        model=None,
        prompt=None,
        params=None,
        options: dict = {},
        messages: List[Dict[str, Any]] = [],
    ):
        """Sync wrapper for prompt_executor_async (use from non-async code only)."""
        return asyncio.run(
            self.prompt_executor_async(
                model=model,
                prompt=prompt,
                params=params,
                options=options,
                messages=messages,
            )
        )

    def get_pydantic_agent(
        self, model: str, tools, system_prompt: str, options: dict = {}
    ):
        raise NotImplementedError()
    
    def get_pydantic_model(self, model_name: str):
        raise NotImplementedError()

    @staticmethod
    def build_model_from_credentials(model_name: str, credentials: dict):
        """Build a pydantic-ai model from a generate_llm_credentials()-shaped dict.

        Unlike get_pydantic_model(), this needs no live integration/service
        instance â€” callers like llm_utils.quick_llm_call that only have an
        LLMConfig (not a DB-backed Integration) use this instead.
        """
        raise NotImplementedError()

    def load_llama_index_embedding_model(
        self, model_name: Optional[str] = None, **kwargs
    ):
        """
        Returns Langchaain Embedding model object and model dimensions as tuple
        """
        raise NotImplementedError()

    def load_llama_index_llm(self, model: str, **kwargs):
        """
        Returns Langchaain LLM model object
        """
        raise NotImplementedError()
    
    def generate_llm_credentials(self):
        raise NotImplementedError()

    def check_context_length(self, data: str, model_name: str) -> dict:
        try:
            llm = self.load_llama_index_llm(model_name)
            context_window = llm.metadata.context_window

            # Estimate token count (rough approximation: 4 chars â‰ˆ 1 token)
            estimated_tokens = len(data)  # To be safe

            return {
                "text_length": len(data),
                "estimated_tokens": estimated_tokens,
                "model_context_window": context_window,
                "is_within_limit": estimated_tokens < context_window,
            }
        except Exception as e:
            logger.exception(e)
            return {
                "text_length": len(data),
                "estimated_tokens": len(data),
                "model_context_window": 15000,
                "is_within_limit": estimated_tokens < 15000,
            }

    # Enough room for a reasoning model to think briefly and still return.
    _TEST_MODEL_MAX_TOKENS = 64

    def test_model(self, model: str) -> dict:
        """Lightweight live verification of a specific model for this AI integration.

        Sends one raw model request and passes on any response. The reply text
        is not required: reasoning models (DeepSeek, gpt-5.x, Sarvam, ...) can
        spend a small token budget thinking and return no content, which is
        still a working model. Errors (auth, unknown model, quota) still fail.
        """
        import time

        from pydantic_ai.direct import model_request
        from pydantic_ai.messages import ModelRequest
        from pydantic_ai.settings import ModelSettings

        try:
            pydantic_model = self.get_pydantic_model(model)
        except NotImplementedError:
            return self._test_model_via_prompt(model)
        except Exception as e:
            return {"success": False, "model": model, "error": str(e)}

        try:
            start_t = time.time()
            asyncio.run(
                model_request(
                    pydantic_model,
                    [ModelRequest.user_text_prompt("ping")],
                    model_settings=ModelSettings(max_tokens=self._TEST_MODEL_MAX_TOKENS),
                )
            )
            latency_ms = int((time.time() - start_t) * 1000)
            return {"success": True, "model": model, "latency_ms": latency_ms}
        except Exception as e:
            return {"success": False, "model": model, "error": str(e)}

    def _test_model_via_prompt(self, model: str) -> dict:
        """Fallback for providers without get_pydantic_model."""
        import time
        try:
            start_t = time.time()
            res = self.prompt_executor(
                model=model,
                prompt="ping",
                params="chat",
                options={"max_tokens": self._TEST_MODEL_MAX_TOKENS},
            )
            if isinstance(res, str):
                try:
                    parsed = json.loads(res)
                    if isinstance(parsed, dict) and "error" in parsed:
                        return {"success": False, "model": model, "error": parsed["error"]}
                except Exception:
                    pass
            latency_ms = int((time.time() - start_t) * 1000)
            return {"success": True, "model": model, "latency_ms": latency_ms}
        except Exception as e:
            return {"success": False, "model": model, "error": str(e)}
