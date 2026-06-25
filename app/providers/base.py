from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import AsyncIterator


@dataclass
class ChatMessage:
    role: str  # "user" | "assistant" | "system"
    content: str


@dataclass
class GenerationConfig:
    temperature: float = 0.7
    max_tokens: int = 2048
    reasoning_effort: str | None = None  # "low" | "medium" | "high" | None
    system_prompt: str | None = None
    stream: bool = True


@dataclass
class StreamChunk:
    delta: str = ""
    finished: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None


class ProviderError(Exception):
    """Raised when a provider call fails. `retriable` signals whether fallback/rotation should be attempted."""

    def __init__(self, message: str, retriable: bool = True, status_code: int | None = None):
        super().__init__(message)
        self.retriable = retriable
        self.status_code = status_code


class BaseProviderAdapter(ABC):
    """
    Common interface every provider adapter must implement.
    Adapters are stateless w.r.t. API keys — the key is passed in per-call so the
    same adapter instance can be reused across key rotation.
    """

    name: str = "base"

    def __init__(self, api_key: str, base_url: str | None = None):
        self.api_key = api_key
        self.base_url = base_url

    @abstractmethod
    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        config: GenerationConfig,
    ) -> AsyncIterator[StreamChunk]:
        """Yield StreamChunk objects as the model generates a response."""
        ...

    @abstractmethod
    async def list_models(self) -> list[str]:
        """Return model IDs available from this provider (best-effort; used for admin convenience)."""
        ...

    @abstractmethod
    async def health_check(self) -> bool:
        """Lightweight check that the API key/endpoint is reachable and valid."""
        ...
