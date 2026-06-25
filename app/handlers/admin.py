from __future__ import annotations

import datetime as dt
import functools
import json
import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import (
    ApiKey,
    AuditLog,
    ErrorLog,
    Provider,
    AIModel,
    UsageLog,
    User,
)
from app.handlers.states import AdminStates
from app.services.key_vault import KeyVaultService
from app.utils.crypto import encrypt_secret

logger = logging.getLogger(__name__)
router = Router(name="admin")


def admin_only(handler):
    # functools.wraps sets __wrapped__, which aiogram's CallableObject follows via
    # inspect.unwrap() to read the *real* handler signature. Without it, aiogram sees
    # wrapper's (*args, **kwargs) and injects every context value (bot, state, …) into
    # handlers that don't accept them → TypeError on every admin command.
    @functools.wraps(handler)
    async def wrapper(event, *args, **kwargs):
        user_id = event.from_user.id
        if user_id not in settings.admin_id_list:
            if isinstance(event, Message):
                await event.answer("⛔ Admin access only.")
            else:
                await event.answer("⛔ Admin access only.", show_alert=True)
            return
        return await handler(event, *args, **kwargs)

    return wrapper


async def _audit(session: AsyncSession, admin_id: int, action: str, details: str = ""):
    session.add(AuditLog(admin_telegram_id=admin_id, action=action, details=details))
    await session.commit()


# ---------------------------------------------------------------------------
# /admin — main menu
# ---------------------------------------------------------------------------
@router.message(Command("admin"))
@admin_only
async def cmd_admin(message: Message):
    await message.answer(
        "🛠 <b>Admin Panel</b>\n\n"
        "<b>Providers &amp; keys</b>\n"
        "/providers — list providers, enable/disable\n"
        "/addkey &lt;provider&gt; — add an API key (you'll be prompted privately)\n"
        "/listkeys &lt;provider&gt; — list keys (masked)\n"
        "/revokekey &lt;key_id&gt; — deactivate a key\n\n"
        "<b>Models</b>\n"
        "/models &lt;provider&gt; — list/manage models\n"
        "/addmodel &lt;provider&gt; &lt;model_id&gt; &lt;display_name&gt; — add a model\n"
        "/setdefault &lt;provider&gt; &lt;model_id&gt; — set as global default\n\n"
        "<b>Users</b>\n"
        "/users — recent users\n"
        "/ban &lt;telegram_id&gt; [reason] — ban a user\n"
        "/unban &lt;telegram_id&gt; — unban a user\n"
        "/setquota &lt;telegram_id&gt; &lt;tokens&gt; — set daily quota\n\n"
        "<b>Monitoring</b>\n"
        "/stats — usage &amp; cost overview\n"
        "/errors — recent error logs\n"
        "/audit — recent admin actions\n"
        "/health — provider health check\n\n"
        "<b>System</b>\n"
        "/maintenance on|off — toggle maintenance mode\n"
        "/backup — export config as JSON\n",
        parse_mode="HTML",
    )


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------
@router.message(Command("providers"))
@admin_only
async def cmd_providers(message: Message, session: AsyncSession):
    result = await session.execute(select(Provider))
    providers = list(result.scalars().all())
    lines = []
    for p in providers:
        status = "✅ enabled" if p.is_enabled else "❌ disabled"
        lines.append(f"<b>{p.name}</b> — {status} ({len(p.api_keys)} key(s))")
    lines.append("\nToggle with /toggleprovider <name>")
    await message.answer("\n".join(lines) or "No providers configured.", parse_mode="HTML")


@router.message(Command("toggleprovider"))
@admin_only
async def cmd_toggle_provider(message: Message, session: AsyncSession):
    parts = message.text.split()
    if len(parts) != 2:
        await message.answer("Usage: /toggleprovider <provider_name>")
        return
    name = parts[1]
    result = await session.execute(select(Provider).where(Provider.name == name))
    provider = result.scalar_one_or_none()
    if not provider:
        await message.answer("Provider not found.")
        return
    provider.is_enabled = not provider.is_enabled
    await session.commit()
    await _audit(session, message.from_user.id, "toggle_provider", f"{name} -> {provider.is_enabled}")
    await message.answer(f"{'✅ Enabled' if provider.is_enabled else '❌ Disabled'} {name}.")


# ---------------------------------------------------------------------------
# API keys
# ---------------------------------------------------------------------------
@router.message(Command("addkey"))
@admin_only
async def cmd_addkey(message: Message, session: AsyncSession, state: FSMContext):
    parts = message.text.split()
    if len(parts) != 2:
        await message.answer("Usage: /addkey <provider>\n(e.g. /addkey openai)")
        return
    provider_name = parts[1]
    result = await session.execute(select(Provider).where(Provider.name == provider_name))
    if not result.scalar_one_or_none():
        await message.answer("Unknown provider. Check /providers.")
        return
    await state.set_state(AdminStates.awaiting_api_key)
    await state.update_data(target_provider=provider_name)
    await message.answer(
        f"🔑 Send the API key for <b>{provider_name}</b> now. "
        f"For your security, consider deleting your message after I confirm.\n\n"
        f"⚠️ If this is a group chat, do this in a private DM with the bot instead.",
        parse_mode="HTML",
    )


@router.message(AdminStates.awaiting_api_key)
async def msg_addkey_value(message: Message, session: AsyncSession, state: FSMContext):
    if message.from_user.id not in settings.admin_id_list:
        return
    data = await state.get_data()
    provider_name = data["target_provider"]
    raw_key = message.text.strip()

    result = await session.execute(select(Provider).where(Provider.name == provider_name))
    provider = result.scalar_one_or_none()
    encrypted = encrypt_secret(raw_key)
    label = f"key-{len(provider.api_keys) + 1}"
    session.add(ApiKey(provider_id=provider.id, label=label, encrypted_key=encrypted))
    await session.commit()
    await state.clear()
    await _audit(session, message.from_user.id, "add_api_key", f"{provider_name}:{label}")

    try:
        await message.delete()
    except Exception:
        pass
    await message.answer(f"✅ Added key '{label}' for {provider_name}. Your message with the raw key was deleted.")


@router.message(Command("listkeys"))
@admin_only
async def cmd_listkeys(message: Message, session: AsyncSession):
    parts = message.text.split()
    if len(parts) != 2:
        await message.answer("Usage: /listkeys <provider>")
        return
    result = await session.execute(select(Provider).where(Provider.name == parts[1]))
    provider = result.scalar_one_or_none()
    if not provider:
        await message.answer("Provider not found.")
        return
    if not provider.api_keys:
        await message.answer("No keys configured for this provider.")
        return
    lines = []
    for k in provider.api_keys:
        status = "active" if k.is_active else "disabled"
        rl = f", rate-limited until {k.is_rate_limited_until}" if k.is_rate_limited_until else ""
        lines.append(f"#{k.id} [{k.label}] {status}, failures={k.failure_count}{rl}")
    await message.answer("\n".join(lines))


@router.message(Command("revokekey"))
@admin_only
async def cmd_revokekey(message: Message, session: AsyncSession):
    parts = message.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Usage: /revokekey <key_id>")
        return
    key_id = int(parts[1])
    result = await session.execute(select(ApiKey).where(ApiKey.id == key_id))
    key = result.scalar_one_or_none()
    if not key:
        await message.answer("Key not found.")
        return
    key.is_active = False
    await session.commit()
    await _audit(session, message.from_user.id, "revoke_key", str(key_id))
    await message.answer(f"✅ Key #{key_id} deactivated.")


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
@router.message(Command("models"))
@admin_only
async def cmd_models(message: Message, session: AsyncSession):
    parts = message.text.split()
    query = select(AIModel).join(Provider)
    if len(parts) == 2:
        query = query.where(Provider.name == parts[1])
    result = await session.execute(query)
    models = list(result.scalars().all())
    if not models:
        await message.answer("No models found.")
        return
    lines = []
    for m in models:
        flag = "✅" if m.is_enabled else "❌"
        default = " ⭐" if m.is_default else ""
        lines.append(f"{flag} {m.model_id} ({m.display_name}){default} — ctx {m.max_context_tokens}")
    await message.answer("\n".join(lines))


@router.message(Command("addmodel"))
@admin_only
async def cmd_addmodel(message: Message, session: AsyncSession):
    parts = message.text.split(maxsplit=3)
    if len(parts) < 3:
        await message.answer("Usage: /addmodel <provider> <model_id> [display_name]")
        return
    provider_name, model_id = parts[1], parts[2]
    display_name = parts[3] if len(parts) > 3 else model_id

    result = await session.execute(select(Provider).where(Provider.name == provider_name))
    provider = result.scalar_one_or_none()
    if not provider:
        await message.answer("Unknown provider.")
        return
    session.add(AIModel(provider_id=provider.id, model_id=model_id, display_name=display_name))
    await session.commit()
    await _audit(session, message.from_user.id, "add_model", f"{provider_name}:{model_id}")
    await message.answer(f"✅ Added model {model_id} under {provider_name}.")


@router.message(Command("setdefault"))
@admin_only
async def cmd_setdefault(message: Message, session: AsyncSession):
    parts = message.text.split()
    if len(parts) != 3:
        await message.answer("Usage: /setdefault <provider> <model_id>")
        return
    provider_name, model_id = parts[1], parts[2]
    result = await session.execute(
        select(AIModel).join(Provider).where(Provider.name == provider_name, AIModel.model_id == model_id)
    )
    model = result.scalar_one_or_none()
    if not model:
        await message.answer("Model not found.")
        return
    await session.execute(update(AIModel).values(is_default=False))
    model.is_default = True
    await session.commit()
    await _audit(session, message.from_user.id, "set_default_model", f"{provider_name}:{model_id}")
    await message.answer(f"✅ Default model set to {provider_name}/{model_id}.")


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------
@router.message(Command("users"))
@admin_only
async def cmd_users(message: Message, session: AsyncSession):
    result = await session.execute(select(User).order_by(User.last_active_at.desc()).limit(20))
    users = list(result.scalars().all())
    lines = []
    for u in users:
        flag = "🚫" if u.is_banned else ("👑" if u.is_admin else "👤")
        lines.append(f"{flag} {u.telegram_id} @{u.username or '-'} plan={u.plan}")
    await message.answer("\n".join(lines) or "No users yet.")


@router.message(Command("ban"))
@admin_only
async def cmd_ban(message: Message, session: AsyncSession):
    parts = message.text.split(maxsplit=2)
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("Usage: /ban <telegram_id> [reason]")
        return
    tg_id = int(parts[1])
    reason = parts[2] if len(parts) > 2 else None
    result = await session.execute(select(User).where(User.telegram_id == tg_id))
    user = result.scalar_one_or_none()
    if not user:
        await message.answer("User not found.")
        return
    user.is_banned = True
    user.ban_reason = reason
    await session.commit()
    await _audit(session, message.from_user.id, "ban_user", f"{tg_id}: {reason}")
    await message.answer(f"🚫 Banned user {tg_id}.")


@router.message(Command("unban"))
@admin_only
async def cmd_unban(message: Message, session: AsyncSession):
    parts = message.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Usage: /unban <telegram_id>")
        return
    tg_id = int(parts[1])
    result = await session.execute(select(User).where(User.telegram_id == tg_id))
    user = result.scalar_one_or_none()
    if not user:
        await message.answer("User not found.")
        return
    user.is_banned = False
    user.ban_reason = None
    await session.commit()
    await _audit(session, message.from_user.id, "unban_user", str(tg_id))
    await message.answer(f"✅ Unbanned user {tg_id}.")


@router.message(Command("setquota"))
@admin_only
async def cmd_setquota(message: Message, session: AsyncSession):
    parts = message.text.split()
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await message.answer("Usage: /setquota <telegram_id> <daily_token_quota>")
        return
    tg_id, quota = int(parts[1]), int(parts[2])
    result = await session.execute(select(User).where(User.telegram_id == tg_id))
    user = result.scalar_one_or_none()
    if not user:
        await message.answer("User not found.")
        return
    user.daily_token_quota = quota
    await session.commit()
    await _audit(session, message.from_user.id, "set_quota", f"{tg_id}:{quota}")
    await message.answer(f"✅ Quota for {tg_id} set to {quota} tokens/day.")


# ---------------------------------------------------------------------------
# Monitoring
# ---------------------------------------------------------------------------
@router.message(Command("stats"))
@admin_only
async def cmd_stats(message: Message, session: AsyncSession):
    since_24h = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)

    total_requests = (await session.execute(select(func.count(UsageLog.id)))).scalar_one()
    total_cost = (await session.execute(select(func.coalesce(func.sum(UsageLog.estimated_cost_usd), 0)))).scalar_one()
    total_tokens = (
        await session.execute(select(func.coalesce(func.sum(UsageLog.input_tokens + UsageLog.output_tokens), 0)))
    ).scalar_one()

    recent_requests = (
        await session.execute(select(func.count(UsageLog.id)).where(UsageLog.created_at >= since_24h))
    ).scalar_one()
    recent_cost = (
        await session.execute(
            select(func.coalesce(func.sum(UsageLog.estimated_cost_usd), 0)).where(UsageLog.created_at >= since_24h)
        )
    ).scalar_one()

    by_model = await session.execute(
        select(UsageLog.provider_name, UsageLog.model_id, func.count(UsageLog.id), func.sum(UsageLog.estimated_cost_usd))
        .group_by(UsageLog.provider_name, UsageLog.model_id)
        .order_by(func.count(UsageLog.id).desc())
        .limit(10)
    )
    model_lines = [f"  {p}/{m}: {c} reqs, ${cost or 0:.4f}" for p, m, c, cost in by_model.all()]

    total_users = (await session.execute(select(func.count(User.id)))).scalar_one()
    banned_users = (await session.execute(select(func.count(User.id)).where(User.is_banned == True))).scalar_one()  # noqa: E712

    await message.answer(
        "📊 <b>Usage Statistics</b>\n\n"
        f"All-time: {total_requests} requests, {total_tokens} tokens, ${total_cost:.4f}\n"
        f"Last 24h: {recent_requests} requests, ${recent_cost:.4f}\n"
        f"Users: {total_users} total, {banned_users} banned\n\n"
        f"<b>Top models:</b>\n" + ("\n".join(model_lines) or "  (no data yet)"),
        parse_mode="HTML",
    )


@router.message(Command("errors"))
@admin_only
async def cmd_errors(message: Message, session: AsyncSession):
    result = await session.execute(select(ErrorLog).order_by(ErrorLog.created_at.desc()).limit(10))
    errors = list(result.scalars().all())
    if not errors:
        await message.answer("No errors logged. ✅")
        return
    lines = [f"[{e.created_at:%Y-%m-%d %H:%M}] {e.source}: {e.message[:150]}" for e in errors]
    await message.answer("\n\n".join(lines))


@router.message(Command("audit"))
@admin_only
async def cmd_audit(message: Message, session: AsyncSession):
    result = await session.execute(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(15))
    logs = list(result.scalars().all())
    lines = [f"[{l.created_at:%Y-%m-%d %H:%M}] {l.admin_telegram_id}: {l.action} {l.details or ''}" for l in logs]
    await message.answer("\n".join(lines) or "No audit entries yet.")


@router.message(Command("health"))
@admin_only
async def cmd_health(message: Message, session: AsyncSession):
    result = await session.execute(select(Provider).where(Provider.is_enabled == True))  # noqa: E712
    providers = list(result.scalars().all())
    vault = KeyVaultService(session)
    lines = []
    for p in providers:
        keys = await vault.get_usable_keys(p.name)
        if not keys:
            lines.append(f"❌ {p.name}: no usable keys")
            continue
        adapter = await vault.build_adapter(p.name, keys[0], p.base_url)
        ok = await adapter.health_check()
        lines.append(f"{'✅' if ok else '❌'} {p.name}: {'healthy' if ok else 'unreachable/invalid key'}")
    await message.answer("\n".join(lines) or "No enabled providers.")


# ---------------------------------------------------------------------------
# System
# ---------------------------------------------------------------------------
@router.message(Command("maintenance"))
@admin_only
async def cmd_maintenance(message: Message, session: AsyncSession):
    parts = message.text.split()
    if len(parts) != 2 or parts[1] not in ("on", "off"):
        await message.answer("Usage: /maintenance on|off")
        return
    settings.maintenance_mode = parts[1] == "on"
    await _audit(session, message.from_user.id, "maintenance_mode", parts[1])
    await message.answer(f"🛠 Maintenance mode {'ENABLED' if settings.maintenance_mode else 'disabled'}.")


@router.message(Command("backup"))
@admin_only
async def cmd_backup(message: Message, session: AsyncSession):
    """Exports providers/models config (NOT decrypted keys) as JSON for backup."""
    result = await session.execute(select(Provider))
    providers = list(result.scalars().all())
    payload = []
    for p in providers:
        payload.append(
            {
                "name": p.name,
                "display_name": p.display_name,
                "is_enabled": p.is_enabled,
                "base_url": p.base_url,
                "models": [
                    {
                        "model_id": m.model_id,
                        "display_name": m.display_name,
                        "is_enabled": m.is_enabled,
                        "is_default": m.is_default,
                        "max_context_tokens": m.max_context_tokens,
                        "input_cost_per_1k": m.input_cost_per_1k,
                        "output_cost_per_1k": m.output_cost_per_1k,
                    }
                    for m in p.models
                ],
            }
        )
    json_str = json.dumps(payload, indent=2)
    await message.answer(f"<pre>{json_str[:3500]}</pre>", parse_mode="HTML")
    if len(json_str) > 3500:
        await message.answer("(truncated — config too long for one message; consider exporting via DB dump instead)")
