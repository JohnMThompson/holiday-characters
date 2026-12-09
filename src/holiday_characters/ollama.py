from dataclasses import dataclass
from time import perf_counter

import httpx


@dataclass
class InferenceResult:
    text: str
    telemetry: dict


class OllamaClient:
    def __init__(self, base_url: str, model: str, timeout: float = 120):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def chat(
        self, messages: list[dict[str, str]], options: dict, response_format=None
    ) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": options,
        }
        if response_format is not None:
            payload["format"] = response_format
        response = httpx.post(
            f"{self.base_url}/api/chat",
            json=payload,
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()["message"]["content"]

    def chat_with_metadata(
        self, messages: list[dict[str, str]], options: dict, response_format=None
    ) -> InferenceResult:
        started = perf_counter()
        request_payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": options,
        }
        if response_format is not None:
            request_payload["format"] = response_format
        response = httpx.post(
            f"{self.base_url}/api/chat",
            json=request_payload,
            timeout=self.timeout,
        )
        elapsed = perf_counter() - started
        response.raise_for_status()
        payload = response.json()
        details = {
            key: payload.get(key)
            for key in (
                "model",
                "created_at",
                "total_duration",
                "load_duration",
                "prompt_eval_duration",
                "eval_duration",
                "prompt_eval_count",
                "eval_count",
                "done_reason",
            )
            if payload.get(key) is not None
        }
        details["elapsed_seconds"] = elapsed
        details["model_identifier"] = payload.get("model") or self.model
        return InferenceResult(payload["message"]["content"], details)

    def version(self):
        response = httpx.get(f"{self.base_url}/api/version", timeout=self.timeout)
        response.raise_for_status()
        return response.json().get("version")
