from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AIModel, Provider

# (provider_name, display_name, base_url_or_None)
DEFAULT_PROVIDERS = [
    ("openai", "OpenAI", None),
    ("anthropic", "Claude (Anthropic)", None),
    ("codex", "Codex (OpenAI)", "https://api.openai.com/v1"),
    ("gemini", "Google Gemini", None),
    ("deepseek", "DeepSeek", None),
]

# (provider_name, model_id, display_name, supports_reasoning, supports_vision, max_ctx, in_cost, out_cost)
DEFAULT_MODELS = [
    ("openai", "gpt-4.1", "GPT-4.1", False, True, 1_000_000, 0.002, 0.008),
    ("openai", "o4-mini", "o4-mini (reasoning)", True, True, 200_000, 0.0011, 0.0044),
    ("anthropic", "claude-sonnet-4-6", "Claude Sonnet 4.6", True, True, 200_000, 0.003, 0.015),
    ("anthropic", "claude-haiku-4-5-20251001", "Claude Haiku 4.5", True, True, 200_000, 0.001, 0.005),
    ("codex", "code-davinci-002", "Codex (legacy code model)", False, False, 8_000, 0.002, 0.002),
    ("gemini", "gemini-2.5-pro", "Gemini 2.5 Pro", True, True, 1_000_000, 0.00125, 0.005),
    ("gemini", "gemini-2.5-flash", "Gemini 2.5 Flash", True, True, 1_000_000, 0.00015, 0.0006),
    ("deepseek", "deepseek-chat", "DeepSeek Chat", False, False, 64_000, 0.00014, 0.00028),
    ("deepseek", "deepseek-reasoner", "DeepSeek Reasoner", True, False, 64_000, 0.00055, 0.00219),
]


async def seed_defaults(session: AsyncSession) -> None:
    result = await session.execute(select(Provider))
    existing = {p.name: p for p in result.scalars().all()}

    provider_map: dict[str, Provider] = {}
    for name, display, base_url in DEFAULT_PROVIDERS:
        if name in existing:
            provider_map[name] = existing[name]
            continue
        p = Provider(name=name, display_name=display, base_url=base_url, is_enabled=True)
        session.add(p)
        provider_map[name] = p
    await session.commit()

    result = await session.execute(select(AIModel))
    existing_models = {(m.provider_id, m.model_id) for m in result.scalars().all()}

    for provider_name, model_id, display, reasoning, vision, ctx, in_cost, out_cost in DEFAULT_MODELS:
        provider = provider_map[provider_name]
        if (provider.id, model_id) in existing_models:
            continue
        session.add(
            AIModel(
                provider_id=provider.id,
                model_id=model_id,
                display_name=display,
                is_enabled=True,
                supports_reasoning_effort=reasoning,
                supports_vision=vision,
                max_context_tokens=ctx,
                input_cost_per_1k=in_cost,
                output_cost_per_1k=out_cost,
            )
        )
    await session.commit()

    # Set first model of openai as global default if nothing is marked yet
    result = await session.execute(select(AIModel).where(AIModel.is_default == True))  # noqa: E712
    if not result.scalar_one_or_none():
        result = await session.execute(
            select(AIModel).join(Provider).where(Provider.name == "openai").limit(1)
        )
        default_model = result.scalar_one_or_none()
        if default_model:
            default_model.is_default = True
            await session.commit()
