from __future__ import annotations

import json
from typing import AsyncIterator

import httpx

from app.providers.base import (
    BaseProviderAdapter,
    ChatMessage,
    GenerationConfig,
    ProviderError,
    StreamChunk,
)


class OpenAIAdapter(BaseProviderAdapter):
    """
    Works for OpenAI's Chat Completions API. Also used for Codex, which is exposed
    through an OpenAI-compatible endpoint with its own model namespace (e.g. "code-*" models),
    and for DeepSeek, which is OpenAI-compatible too (see DeepSeekAdapter subclass below).
    """

    name = "openai"
    DEFAULT_BASE_URL = "https://api.openai.com/v1"

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def _url(self, path: str) -> str:
        base = self.base_url or self.DEFAULT_BASE_URL
        return f"{base.rstrip('/')}{path}"

    def _build_payload(self, messages: list[ChatMessage], model: str, config: GenerationConfig) -> dict:
        api_messages = []
        if config.system_prompt:
            api_messages.append({"role": "system", "content": config.system_prompt})
        for m in messages:
            api_messages.append({"role": m.role, "content": m.content})

        payload: dict = {
            "model": model,
            "messages": api_messages,
            "temperature": config.temperature,
            "max_tokens": config.max_tokens,
            "stream": config.stream,
        }
        # Streaming responses omit token usage unless explicitly requested; without this
        # the quota tracker would always see 0 input/output tokens for OpenAI-compatible APIs.
        if config.stream:
            payload["stream_options"] = {"include_usage": True}
        # Reasoning-capable models (o-series / gpt-5 reasoning family) use `reasoning_effort`
        if config.reasoning_effort and config.reasoning_effort != "none":
            payload["reasoning_effort"] = config.reasoning_effort
            # Reasoning models typically reject "temperature"
            payload.pop("temperature", None)
        return payload

    async def stream_chat(
        self, messages: list[ChatMessage], model: str, config: GenerationConfig
    ) -> AsyncIterator[StreamChunk]:
        payload = self._build_payload(messages, model, config)
        url = self._url("/chat/completions")

        try:
            async with httpx.AsyncClient(timeout=120) as client:
                if not config.stream:
                    resp = await client.post(url, headers=self._headers(), json=payload)
                    self._raise_for_status(resp)
                    data = resp.json()
                    text = data["choices"][0]["message"]["content"]
                    usage = data.get("usage", {})
                    yield StreamChunk(
                        delta=text,
                        finished=True,
                        input_tokens=usage.get("prompt_tokens", 0),
                        output_tokens=usage.get("completion_tokens", 0),
                    )
                    return

                async with client.stream("POST", url, headers=self._headers(), json=payload) as resp:
                    self._raise_for_status(resp)
                    input_tokens = output_tokens = 0
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[len("data:"):].strip()
                        if data_str == "[DONE]":
                            yield StreamChunk(finished=True, input_tokens=input_tokens, output_tokens=output_tokens)
                            return
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        usage = chunk.get("usage")
                        if usage:
                            input_tokens = usage.get("prompt_tokens", input_tokens)
                            output_tokens = usage.get("completion_tokens", output_tokens)
                        choices = chunk.get("choices", [])
                        if choices:
                            delta = choices[0].get("delta", {}).get("content", "")
                            if delta:
                                yield StreamChunk(delta=delta)
        except httpx.TimeoutException as exc:
            raise ProviderError(f"{self.name} request timed out", retriable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"{self.name} connection error: {exc}", retriable=True) from exc

    def _raise_for_status(self, resp: httpx.Response) -> None:
        if resp.status_code == 401:
            raise ProviderError(f"{self.name}: invalid API key", retriable=False, status_code=401)
        if resp.status_code == 429:
            raise ProviderError(f"{self.name}: rate limited", retriable=True, status_code=429)
        if resp.status_code >= 400:
            raise ProviderError(f"{self.name}: HTTP {resp.status_code}", retriable=resp.status_code >= 500, status_code=resp.status_code)

    async def list_models(self) -> list[str]:
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(self._url("/models"), headers=self._headers())
                self._raise_for_status(resp)
                data = resp.json()
                return [m["id"] for m in data.get("data", [])]
        except Exception:
            return []

    async def health_check(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(self._url("/models"), headers=self._headers())
                return resp.status_code == 200
        except Exception:
            return False


class CodexAdapter(OpenAIAdapter):
    """Codex models served via the OpenAI-compatible API; kept as a distinct provider for separate keys/quotas."""

    name = "codex"


class DeepSeekAdapter(OpenAIAdapter):
    """DeepSeek's API is OpenAI-compatible."""

    name = "deepseek"
    DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
