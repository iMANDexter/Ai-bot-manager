from __future__ import annotations

from app.providers.base import BaseProviderAdapter
from app.providers.openai_adapter import OpenAIAdapter, CodexAdapter, DeepSeekAdapter
from app.providers.anthropic_adapter import AnthropicAdapter
from app.providers.gemini_adapter import GeminiAdapter

ADAPTER_REGISTRY: dict[str, type[BaseProviderAdapter]] = {
    "openai": OpenAIAdapter,
    "anthropic": AnthropicAdapter,
    "codex": CodexAdapter,
    "gemini": GeminiAdapter,
    "deepseek": DeepSeekAdapter,
}


def get_adapter_class(provider_name: str) -> type[BaseProviderAdapter]:
    try:
        return ADAPTER_REGISTRY[provider_name]
    except KeyError as exc:
        raise ValueError(f"Unknown provider: {provider_name}") from exc
