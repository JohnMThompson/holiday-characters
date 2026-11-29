from unittest.mock import patch

import httpx

from holiday_characters.ollama import OllamaClient


def test_chat_payload():
    with patch("holiday_characters.ollama.httpx.post") as post:
        post.return_value = httpx.Response(
            200,
            json={"message": {"content": "Hello"}},
            request=httpx.Request("POST", "http://localhost:11434/api/chat"),
        )
        client = OllamaClient("http://localhost:11434/", "test-model")
        messages = [{"role": "user", "content": "Hi"}]
        assert client.chat(messages, {"num_predict": 128}) == "Hello"
        assert post.call_args.kwargs["json"] == {
            "model": "test-model",
            "messages": messages,
            "stream": False,
            "options": {"num_predict": 128},
        }
