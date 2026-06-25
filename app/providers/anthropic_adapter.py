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


class AnthropicAdapter(BaseProviderAdapter):
    name = "anthropic"
    DEFAULT_BASE_URL = "https://api.anthropic.com/v1"
    ANTHROPIC_VERSION = "2023-06-01"

    def _headers(self) -> dict:
        return {
            "x-api-key": self.api_key,
            "anthropic-version": self.ANTHROPIC_VERSION,
            "content-type": "application/json",
        }

    def _url(self, path: str) -> str:
        base = self.base_url or self.DEFAULT_BASE_URL
        return f"{base.rstrip('/')}{path}"

    def _build_payload(self, messages: list[ChatMessage], model: str, config: GenerationConfig) -> dict:
        api_messages = [{"role": m.role, "content": m.content} for m in messages if m.role != "system"]
        payload: dict = {
            "model": model,
            "messages": api_messages,
            "max_tokens": config.max_tokens,
            "temperature": config.temperature,
            "stream": config.stream,
        }
        if config.system_prompt:
            payload["system"] = config.system_prompt
        if config.reasoning_effort and config.reasoning_effort != "none":
            # Claude uses extended-thinking budgets rather than low/med/high; approximate via budget_tokens.
            budget_map = {"low": 2048, "medium": 8000, "high": 24000}
            budget = budget_map.get(config.reasoning_effort, 8000)
            payload["thinking"] = {"type": "enabled", "budget_tokens": budget}
            # Anthropic requires temperature=1 and max_tokens strictly greater than the
            # thinking budget; otherwise the request is rejected with a 400.
            payload["temperature"] = 1
            if payload["max_tokens"] <= budget:
                payload["max_tokens"] = budget + 4096
        return payload

    async def stream_chat(
        self, messages: list[ChatMessage], model: str, config: GenerationConfig
    ) -> AsyncIterator[StreamChunk]:
        payload = self._build_payload(messages, model, config)
        url = self._url("/messages")

        try:
            async with httpx.AsyncClient(timeout=120) as client:
                if not config.stream:
                    resp = await client.post(url, headers=self._headers(), json=payload)
                    self._raise_for_status(resp)
                    data = resp.json()
                    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
                    usage = data.get("usage", {})
                    yield StreamChunk(
                        delta=text,
                        finished=True,
                        input_tokens=usage.get("input_tokens", 0),
                        output_tokens=usage.get("output_tokens", 0),
                    )
                    return

                async with client.stream("POST", url, headers=self._headers(), json=payload) as resp:
                    self._raise_for_status(resp)
                    input_tokens = output_tokens = 0
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[len("data:"):].strip()
                        if not data_str:
                            continue
                        try:
                            event = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue

                        etype = event.get("type")
                        if etype == "content_block_delta":
                            delta = event.get("delta", {})
                            if delta.get("type") == "text_delta":
                                yield StreamChunk(delta=delta.get("text", ""))
                        elif etype == "message_start":
                            usage = event.get("message", {}).get("usage", {})
                            input_tokens = usage.get("input_tokens", input_tokens)
                        elif etype == "message_delta":
                            usage = event.get("usage", {})
                            output_tokens = usage.get("output_tokens", output_tokens)
                        elif etype == "message_stop":
                            yield StreamChunk(finished=True, input_tokens=input_tokens, output_tokens=output_tokens)
                            return
        except httpx.TimeoutException as exc:
            raise ProviderError("anthropic request timed out", retriable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"anthropic connection error: {exc}", retriable=True) from exc

    def _raise_for_status(self, resp: httpx.Response) -> None:
        if resp.status_code == 401:
            raise ProviderError("anthropic: invalid API key", retriable=False, status_code=401)
        if resp.status_code == 429:
            raise ProviderError("anthropic: rate limited", retriable=True, status_code=429)
        if resp.status_code >= 400:
            raise ProviderError(f"anthropic: HTTP {resp.status_code}", retriable=resp.status_code >= 500, status_code=resp.status_code)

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
