from unittest.mock import MagicMock, patch

from autobotAI_integrations.integrations.ollama import OllamaClient


def _response(payload):
    response = MagicMock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def test_list_reads_tags():
    with patch(
        "autobotAI_integrations.integrations.ollama.requests.request",
        return_value=_response({"models": [{"model": "llama3.1"}]}),
    ) as req:
        result = OllamaClient("http://host:11434/").list()

    assert result["models"][0]["model"] == "llama3.1"
    assert req.call_args.args == ("get", "http://host:11434/api/tags")
    assert req.call_args.kwargs["json"] is None
    assert req.call_args.kwargs["timeout"] is None


def test_chat_posts_messages_and_returns_json():
    payload = {"message": {"content": "{\"ok\": true}"}}
    with patch(
        "autobotAI_integrations.integrations.ollama.requests.request",
        return_value=_response(payload),
    ) as req:
        result = OllamaClient("http://127.0.0.1:11434", timeout="30").chat(
            model="llama3.1",
            messages=[{"role": "user", "content": "hi"}],
        )

    assert result["message"]["content"] == "{\"ok\": true}"
    assert req.call_args.args == ("post", "http://127.0.0.1:11434/api/chat")
    assert req.call_args.kwargs["json"]["model"] == "llama3.1"
    assert req.call_args.kwargs["json"]["stream"] is False
    assert req.call_args.kwargs["timeout"] == 30.0
