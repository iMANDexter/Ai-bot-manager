from __future__ import annotations

import datetime as dt

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey, Provider
from app.providers.base import BaseProviderAdapter
from app.providers.registry import get_adapter_class
from app.utils.crypto import decrypt_secret


class NoHealthyKeyError(Exception):
    pass


class KeyVaultService:
    """
    Picks a usable API key for a provider (skipping rate-limited/disabled ones),
    builds the right adapter, and records success/failure for rotation health.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_provider(self, provider_name: str) -> Provider | None:
        result = await self.session.execute(select(Provider).where(Provider.name == provider_name))
        return result.scalar_one_or_none()

    async def get_usable_keys(self, provider_name: str) -> list[ApiKey]:
        provider = await self.get_provider(provider_name)
        if not provider or not provider.is_enabled:
            return []
        now = dt.datetime.now(dt.timezone.utc)
        # Query ApiKey rows explicitly (async-safe) rather than touching the lazy
        # `provider.api_keys` relationship outside of an active load context.
        result = await self.session.execute(select(ApiKey).where(ApiKey.provider_id == provider.id))
        all_keys = list(result.scalars().all())
        usable = [
            k
            for k in all_keys
            if k.is_active and (k.is_rate_limited_until is None or k.is_rate_limited_until < now)
        ]
        # Least-recently-used first → simple load balancing across multiple keys
        usable.sort(key=lambda k: k.last_used_at or dt.datetime.min.replace(tzinfo=dt.timezone.utc))
        return usable

    async def build_adapter(self, provider_name: str, api_key_row: ApiKey, base_url: str | None) -> BaseProviderAdapter:
        adapter_cls = get_adapter_class(provider_name)
        plaintext = decrypt_secret(api_key_row.encrypted_key)
        return adapter_cls(api_key=plaintext, base_url=base_url)

    async def mark_success(self, api_key_row: ApiKey) -> None:
        api_key_row.last_used_at = dt.datetime.now(dt.timezone.utc)
        api_key_row.failure_count = 0
        await self.session.commit()

    async def mark_failure(self, api_key_row: ApiKey, rate_limited: bool = False) -> None:
        api_key_row.failure_count += 1
        if rate_limited:
            api_key_row.is_rate_limited_until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)
        if api_key_row.failure_count >= 5 and not rate_limited:
            # Repeated hard failures (e.g. invalid key) → auto-disable so admin can investigate
            api_key_row.is_active = False
        await self.session.commit()
