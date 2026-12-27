"""Bi-directional Google Chat bot integration.

Unlike the outbound-only ``google_chat`` webhook integration,
``google_chat_bot`` is a Google Chat app: users talk to Optimus and Optimus
posts back as the app, using a service account of the app's Cloud project.

``service_account_json`` uses ``Field(exclude=True)`` so the crypto layer
encrypts it at rest.
"""

import json
import time
from typing import Dict, Optional

import requests
from pydantic import Field

from autobotAI_integrations import BaseSchema, BaseService, RestAPICreds, SDKCreds
from autobotAI_integrations.models import IntegrationCategory
from autobotAI_integrations.utils.logging_config import logger

# Fixed on purpose: the key file's own ``token_uri`` is user input.
TOKEN_URL = "https://oauth2.googleapis.com/token"
CHAT_API = "https://chat.googleapis.com/v1"
SCOPE_BOT = "https://www.googleapis.com/auth/chat.bot"


class GoogleChatBotIntegration(BaseSchema):
    service_account_json: Optional[str] = Field(default=None, exclude=True)

    # Google signs its requests for this project number (webhook listener).
    project_number: Optional[str] = None
    client_email: Optional[str] = None
    listener_id: Optional[str] = None
    webhook_url: Optional[str] = None
    # {"users/<id>" or Google email: autobotAI user email}
    user_overrides: Optional[Dict[str, str]] = None
    # Set the first time Google Chat delivers an event; the install wizard's
    # verify step polls it.
    connected_at: Optional[str] = None

    category: Optional[str] = IntegrationCategory.NOTIFICATIONS_AND_COMMUNICATIONS.value
    description: Optional[str] = (
        "Bi-directional Google Chat bot: chat with Optimus in a direct message, "
        "or @mention it in a space, and answer its approval cards in place."
    )


class GoogleChatBotService(BaseService):
    def __init__(self, ctx, integration: GoogleChatBotIntegration):
        if not isinstance(integration, GoogleChatBotIntegration):
            integration = GoogleChatBotIntegration(**integration)
        super().__init__(ctx, integration)

    def _test_integration(self) -> dict:
        """Get a token for the service account and call the Chat API with it."""
        try:
            if not str(self.integration.project_number or "").strip().isdigit():
                return {
                    "success": False,
                    "error": "project_number must be the numeric Google Cloud project number",
                }
            try:
                info = json.loads(self.integration.service_account_json or "")
            except ValueError:
                info = None
            if not isinstance(info, dict) or not (
                info.get("type") == "service_account"
                and info.get("client_email")
                and info.get("private_key")
            ):
                return {
                    "success": False,
                    "error": "service_account_json is not a service account key file",
                }
            resp = requests.post(
                TOKEN_URL,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": self._assertion(info),
                },
                timeout=15,
            )
            data = resp.json() if resp.content else {}
            if resp.status_code >= 400 or not data.get("access_token"):
                return {
                    "success": False,
                    "error": data.get("error_description")
                    or data.get("error")
                    or f"token request failed ({resp.status_code})",
                }
            # Fails when the Chat API is off or no Chat app is configured.
            resp = requests.get(
                f"{CHAT_API}/spaces",
                params={"pageSize": 1},
                headers={"Authorization": f"Bearer {data['access_token']}"},
                timeout=15,
            )
            if resp.status_code >= 400:
                body = resp.json() if resp.content else {}
                message = (body.get("error") or {}).get("message")
                return {
                    "success": False,
                    "error": message or f"Google Chat API call failed ({resp.status_code})",
                }
            return {"success": True}
        except Exception as e:
            logger.error(e)
            return {"success": False, "error": str(e)}

    @staticmethod
    def _assertion(info: dict) -> str:
        import jwt

        now = int(time.time())
        return jwt.encode(
            {
                "iss": info["client_email"], "scope": SCOPE_BOT, "aud": TOKEN_URL,
                "iat": now, "exp": now + 600,
            },
            info["private_key"],
            algorithm="RS256",
        )

    @classmethod
    def get_details(cls):
        return {
            "clients": [],
            "supported_executor": "lambda",
            "supported_interfaces": cls.supported_connection_interfaces(),
        }

    @staticmethod
    def get_schema(ctx=None):
        return GoogleChatBotIntegration

    @staticmethod
    def supported_connection_interfaces():
        return []

    @staticmethod
    def get_forms():
        return {
            "label": "Google Chat Bot (bi-directional)",
            "type": "form",
            "children": [
                {
                    "label": "Google Chat Bot",
                    "type": "form",
                    "formId": "google_chat_bot_integration",
                    "children": [
                        {
                            "name": "project_number",
                            "type": "text",
                            "label": "Google Cloud project number",
                            "placeholder": "123456789012",
                            "description": (
                                "The number (not the ID) of the project that "
                                "holds the Chat app. It can't be changed later."
                            ),
                            "required": True,
                        },
                        {
                            "name": "service_account_json",
                            "type": "textarea",
                            "label": "Service account key (JSON)",
                            "description": (
                                "Contents of a JSON key of a service account in "
                                "the same project. It needs no IAM roles."
                            ),
                            "required": True,
                        },
                        {
                            "name": "webhook_url",
                            "type": "text",
                            "label": "HTTP endpoint URL",
                            "description": (
                                "Paste this into Google Chat API > Configuration "
                                "> Connection settings. Populated after save."
                            ),
                            "readOnly": True,
                        },
                    ],
                }
            ],
        }

    def generate_rest_api_creds(self) -> RestAPICreds:
        # The key stays in core: actions get no way to post as the bot.
        return RestAPICreds(base_url=CHAT_API, token=None, headers={}, envs={})

    def generate_python_sdk_creds(self) -> SDKCreds:
        return SDKCreds(envs={})
