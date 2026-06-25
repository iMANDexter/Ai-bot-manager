from __future__ import annotations

import time
from typing import AsyncIterator

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AIModel, Provider, UsageLog, User
from app.providers.base import ChatMessage, GenerationConfig, ProviderError, StreamChunk
from app.services.key_vault import KeyVaultService


class ChatService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.vault = KeyVaultService(session)

    async def get_model_row(self, provider_name: str, model_id: str) -> AIModel | None:
        result = await self.session.execute(
            select(AIModel)
            .join(Provider)
            .where(Provider.name == provider_name, AIModel.model_id == model_id)
        )
        return result.scalar_one_or_none()

    async def generate(
        self,
        user: User,
        messages: list[ChatMessage],
        provider_name: str,
        model_id: str,
        config: GenerationConfig,
        allow_fallback: bool = True,
    ) -> AsyncIterator[StreamChunk]:
        """
        Streams a response, trying multiple API keys for the provider before
        giving up. Logs usage/cost regardless of success or failure.
        """
        model_row = await self.get_model_row(provider_name, model_id)
        provider_row = await self.vault.get_provider(provider_name)
        base_url = provider_row.base_url if provider_row else None

        keys = await self.vault.get_usable_keys(provider_name)
        if not keys:
            yield StreamChunk(error=f"No active API key configured for {provider_name}.", finished=True)
            return

        last_error: str | None = None
        for key_row in keys:
            adapter = await self.vault.build_adapter(provider_name, key_row, base_url)
            start = time.monotonic()
            total_in = total_out = 0
            try:
                async for chunk in adapter.stream_chat(messages, model_id, config):
                    if chunk.input_tokens:
                        total_in = chunk.input_tokens
                    if chunk.output_tokens:
                        total_out = chunk.output_tokens
                    yield chunk
                    if chunk.finished:
                        await self.vault.mark_success(key_row)
                        await self._log_usage(
                            user, provider_name, model_id, model_row, total_in, total_out,
                            latency_ms=int((time.monotonic() - start) * 1000), success=True,
                        )
                        return
            except ProviderError as exc:
                last_error = str(exc)
                await self.vault.mark_failure(key_row, rate_limited=(exc.status_code == 429))
                await self._log_usage(
                    user, provider_name, model_id, model_row, total_in, total_out,
                    latency_ms=int((time.monotonic() - start) * 1000), success=False, error=str(exc),
                )
                if not exc.retriable:
                    break  # invalid key etc — no point retrying same provider with other keys of same type repeatedly
                continue  # try next key

        yield StreamChunk(error=last_error or f"{provider_name} is currently unavailable.", finished=True)

    async def _log_usage(
        self,
        user: User,
        provider_name: str,
        model_id: str,
        model_row: AIModel | None,
        input_tokens: int,
        output_tokens: int,
        latency_ms: int,
        success: bool,
        error: str | None = None,
    ) -> None:
        cost = 0.0
        if model_row:
            cost = (input_tokens / 1000) * model_row.input_cost_per_1k + (output_tokens / 1000) * model_row.output_cost_per_1k
        log = UsageLog(
            user_id=user.id,
            provider_name=provider_name,
            model_id=model_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost_usd=cost,
            latency_ms=latency_ms,
            success=success,
            error_message=error,
        )
        self.session.add(log)
        await self.session.commit()
