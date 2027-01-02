import json
from unittest import mock

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from autobotAI_integrations.integrations import google_chat_bot as mod

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
SA = {
    "type": "service_account",
    "client_email": "bot@p.iam.gserviceaccount.com",
    "private_key": KEY.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode(),
    "token_uri": "https://evil.example/token",
}


def _integration(**over):
    return mod.GoogleChatBotIntegration(**{
        "accountId": "a", "userId": "u", "cspName": "google_chat_bot", "alias": "x",
        "project_number": "123456789012", "service_account_json": json.dumps(SA), **over,
    })


def _service(**over):
    return mod.GoogleChatBotService({}, _integration(**over))


def _resp(status, body):
    r = mock.MagicMock(status_code=status, content=b"x")
    r.json.return_value = body
    return r


def test_key_is_never_serialised():
    assert "service_account_json" not in _integration().model_dump()


def test_connects_with_a_google_only_token_request():
    with mock.patch.object(mod.requests, "post", return_value=_resp(200, {"access_token": "t"})) as post, \
            mock.patch.object(mod.requests, "get", return_value=_resp(200, {})) as get:
        assert _service()._test_integration() == {"success": True}
    assert post.call_args[0][0] == mod.TOKEN_URL
    claims = jwt.decode(
        post.call_args[1]["data"]["assertion"], KEY.public_key(),
        algorithms=["RS256"], audience=mod.TOKEN_URL,
    )
    assert claims["scope"] == mod.SCOPE_BOT
    assert get.call_args[1]["headers"] == {"Authorization": "Bearer t"}


def test_google_errors_are_reported():
    with mock.patch.object(mod.requests, "post", return_value=_resp(400, {"error_description": "bad key"})):
        assert _service()._test_integration() == {"success": False, "error": "bad key"}
    with mock.patch.object(mod.requests, "post", return_value=_resp(200, {"access_token": "t"})), \
            mock.patch.object(mod.requests, "get", return_value=_resp(403, {"error": {"message": "API off"}})):
        assert _service()._test_integration() == {"success": False, "error": "API off"}


@pytest.mark.parametrize("over", [
    {"project_number": "my-project"},
    {"service_account_json": "{"},
    {"service_account_json": json.dumps({"type": "authorized_user"})},
])
def test_bad_input_never_reaches_google(over):
    with mock.patch.object(mod.requests, "post") as post:
        assert _service(**over)._test_integration()["success"] is False
    post.assert_not_called()


def test_actions_get_no_credentials():
    dumped = str(_service().generate_rest_api_creds()) + str(_service().generate_python_sdk_creds())
    assert "PRIVATE KEY" not in dumped
