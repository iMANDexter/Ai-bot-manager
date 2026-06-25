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


class GeminiAdapter(BaseProviderAdapter):
    name = "gemini"
    DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

    def _url(self, model: str, method: str) -> str:
        base = self.base_url or self.DEFAULT_BASE_URL
        return f"{base.rstrip('/')}/models/{model}:{method}?key={self.api_key}"

    def _build_payload(self, messages: list[ChatMessage], config: GenerationConfig) -> dict:
        contents = []
        for m in messages:
            role = "model" if m.role == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": m.content}]})

        payload: dict = {
            "contents": contents,
            "generationConfig": {
                "temperature": config.temperature,
                "maxOutputTokens": config.max_tokens,
            },
        }
        if config.system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": config.system_prompt}]}
        if config.reasoning_effort and config.reasoning_effort != "none":
            budget_map = {"low": 1024, "medium": 8192, "high": 24576}
            payload["generationConfig"]["thinkingConfig"] = {
                "thinkingBudget": budget_map.get(config.reasoning_effort, 8192)
            }
        return payload

    async def stream_chat(
        self, messages: list[ChatMessage], model: str, config: GenerationConfig
    ) -> AsyncIterator[StreamChunk]:
        payload = self._build_payload(messages, config)
        method = "streamGenerateContent" if config.stream else "generateContent"
        url = self._url(model, method)
        if config.stream:
            url += "&alt=sse"

        try:
            async with httpx.AsyncClient(timeout=120) as client:
                if not config.stream:
                    resp = await client.post(url, json=payload)
                    self._raise_for_status(resp)
                    data = resp.json()
                    text = self._extract_text(data)
                    usage = data.get("usageMetadata", {})
                    yield StreamChunk(
                        delta=text,
                        finished=True,
                        input_tokens=usage.get("promptTokenCount", 0),
                        output_tokens=usage.get("candidatesTokenCount", 0),
                    )
                    return

                async with client.stream("POST", url, json=payload) as resp:
                    self._raise_for_status(resp)
                    input_tokens = output_tokens = 0
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[len("data:"):].strip()
                        if not data_str:
                            continue
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        usage = chunk.get("usageMetadata", {})
                        if usage:
                            input_tokens = usage.get("promptTokenCount", input_tokens)
                            output_tokens = usage.get("candidatesTokenCount", output_tokens)
                        text = self._extract_text(chunk)
                        if text:
                            yield StreamChunk(delta=text)
                    yield StreamChunk(finished=True, input_tokens=input_tokens, output_tokens=output_tokens)
        except httpx.TimeoutException as exc:
            raise ProviderError("gemini request timed out", retriable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"gemini connection error: {exc}", retriable=True) from exc

    @staticmethod
    def _extract_text(data: dict) -> str:
        try:
            candidates = data.get("candidates", [])
            if not candidates:
                return ""
            parts = candidates[0].get("content", {}).get("parts", [])
            return "".join(p.get("text", "") for p in parts)
        except Exception:
            return ""

    def _raise_for_status(self, resp: httpx.Response) -> None:
        if resp.status_code in (401, 403):
            raise ProviderError("gemini: invalid API key", retriable=False, status_code=resp.status_code)
        if resp.status_code == 429:
            raise ProviderError("gemini: rate limited", retriable=True, status_code=429)
        if resp.status_code >= 400:
            raise ProviderError(f"gemini: HTTP {resp.status_code}", retriable=resp.status_code >= 500, status_code=resp.status_code)

    async def list_models(self) -> list[str]:
        try:
            base = self.base_url or self.DEFAULT_BASE_URL
            url = f"{base.rstrip('/')}/models?key={self.api_key}"
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(url)
                self._raise_for_status(resp)
                data = resp.json()
                return [m["name"].split("/")[-1] for m in data.get("models", [])]
        except Exception:
            return []

    async def health_check(self) -> bool:
        try:
            base = self.base_url or self.DEFAULT_BASE_URL
            url = f"{base.rstrip('/')}/models?key={self.api_key}"
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(url)
                return resp.status_code == 200
        except Exception:
            return False
