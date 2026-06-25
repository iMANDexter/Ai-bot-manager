from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import AIModel, Conversation, Provider
from app.db.repository import (
    add_message,
    create_conversation,
    delete_conversation,
    get_active_conversation,
    get_conversation_messages,
    get_or_create_user,
    list_conversations,
)
from app.handlers.keyboards import (
    chat_settings_keyboard,
    confirm_delete_keyboard,
    conversation_actions_keyboard,
    conversations_keyboard,
    models_keyboard,
    providers_keyboard,
    reasoning_keyboard,
)
from app.handlers.states import ChatStates
from app.providers.base import ChatMessage, GenerationConfig
from app.services.chat_service import ChatService
from app.services.rate_limiter import RateLimiter
from app.utils.telegram_format import StreamEditor
from app.utils.tokens import estimate_tokens

logger = logging.getLogger(__name__)
router = Router(name="chat")


async def _check_banned(message: Message, user) -> bool:
    if user.is_banned:
        await message.answer(f"🚫 You are banned from using this bot.\nReason: {user.ban_reason or 'not specified'}")
        return True
    return False


@router.message(Command("start"))
async def cmd_start(message: Message, session: AsyncSession, state: FSMContext):
    user = await get_or_create_user(session, message.from_user)
    if await _check_banned(message, user):
        return
    await state.clear()
    await message.answer(
        "👋 <b>Welcome to the AI Manager Bot</b>\n\n"
        "I'm your gateway to OpenAI, Claude, Codex, Gemini, and DeepSeek — all in one chat.\n\n"
        "• /chat — pick a provider &amp; model and start talking\n"
        "• /history — view and resume past conversations\n"
        "• /settings — adjust temperature, system prompt, reasoning effort\n"
        "• /newchat — start a fresh conversation\n"
        "• /help — full command list",
        parse_mode="HTML",
    )


@router.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "<b>Commands</b>\n"
        "/chat — choose provider &amp; model, then chat\n"
        "/newchat — start a new conversation (keeps current model)\n"
        "/history — list your conversations\n"
        "/settings — temperature, max tokens, reasoning, system prompt\n"
        "/cancel — cancel current input prompt\n\n"
        "Just send any message to chat with the currently selected model. "
        "Send a document or photo to analyze it.",
        parse_mode="HTML",
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    await state.set_state(ChatStates.chatting)
    await message.answer("Cancelled.")


@router.message(Command("chat"))
async def cmd_chat(message: Message, session: AsyncSession):
    user = await get_or_create_user(session, message.from_user)
    if await _check_banned(message, user):
        return
    result = await session.execute(select(Provider).where(Provider.is_enabled == True))  # noqa: E712
    providers = list(result.scalars().all())
    if not providers:
        await message.answer("No providers are currently enabled. Please contact the admin.")
        return
    await message.answer("Choose a provider:", reply_markup=providers_keyboard(providers))


@router.callback_query(F.data == "back:providers")
async def cb_back_providers(callback: CallbackQuery, session: AsyncSession):
    result = await session.execute(select(Provider).where(Provider.is_enabled == True))  # noqa: E712
    providers = list(result.scalars().all())
    await callback.message.edit_text("Choose a provider:", reply_markup=providers_keyboard(providers))
    await callback.answer()


@router.callback_query(F.data.startswith("provider:"))
async def cb_provider_selected(callback: CallbackQuery, session: AsyncSession):
    provider_name = callback.data.split(":", 1)[1]
    result = await session.execute(
        select(AIModel).join(Provider).where(Provider.name == provider_name, AIModel.is_enabled == True)  # noqa: E712
    )
    models = list(result.scalars().all())
    if not models:
        await callback.answer("No models configured for this provider yet.", show_alert=True)
        return
    await callback.message.edit_text(
        f"Choose a model for <b>{provider_name}</b>:",
        reply_markup=models_keyboard(provider_name, models),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "switch_model")
async def cb_switch_model(callback: CallbackQuery, session: AsyncSession):
    result = await session.execute(select(Provider).where(Provider.is_enabled == True))  # noqa: E712
    providers = list(result.scalars().all())
    await callback.message.edit_text("Choose a provider:", reply_markup=providers_keyboard(providers))
    await callback.answer()


@router.callback_query(F.data.startswith("model:"))
async def cb_model_selected(callback: CallbackQuery, session: AsyncSession, state: FSMContext):
    _, provider_name, model_id = callback.data.split(":", 2)
    user = await get_or_create_user(session, callback.from_user)

    convo = await create_conversation(session, user, provider_name, model_id, title=f"{model_id} chat")
    await state.set_state(ChatStates.chatting)
    await state.update_data(conversation_id=convo.id)

    await callback.message.edit_text(
        f"✅ Started a new chat with <b>{provider_name} / {model_id}</b>.\n"
        f"Just type your message to begin. Use /settings to adjust parameters.",
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(Command("newchat"))
async def cmd_newchat(message: Message, session: AsyncSession, state: FSMContext):
    user = await get_or_create_user(session, message.from_user)
    if await _check_banned(message, user):
        return
    data = await state.get_data()
    last_convo = await get_active_conversation(session, user, data.get("conversation_id"))
    provider_name = last_convo.provider_name if last_convo else (user.default_provider or "openai")
    model_id = last_convo.model_id if last_convo else (user.default_model or "gpt-4.1")

    convo = await create_conversation(session, user, provider_name, model_id, title=f"{model_id} chat")
    await state.set_state(ChatStates.chatting)
    await state.update_data(conversation_id=convo.id)
    await message.answer(f"✅ New chat started with <b>{provider_name}/{model_id}</b>.", parse_mode="HTML")


@router.message(Command("history"))
async def cmd_history(message: Message, session: AsyncSession):
    user = await get_or_create_user(session, message.from_user)
    if await _check_banned(message, user):
        return
    conversations = await list_conversations(session, user)
    if not conversations:
        await message.answer("You have no conversations yet. Use /chat to start one.")
        return
    await message.answer("Your conversations:", reply_markup=conversations_keyboard(conversations))


@router.callback_query(F.data == "list_chats")
async def cb_list_chats(callback: CallbackQuery, session: AsyncSession):
    user = await get_or_create_user(session, callback.from_user)
    conversations = await list_conversations(session, user)
    if not conversations:
        await callback.message.edit_text("You have no conversations yet. Use /chat to start one.")
        return
    await callback.message.edit_text("Your conversations:", reply_markup=conversations_keyboard(conversations))
    await callback.answer()


@router.callback_query(F.data == "new_chat")
async def cb_new_chat(callback: CallbackQuery, session: AsyncSession, state: FSMContext):
    user = await get_or_create_user(session, callback.from_user)
    data = await state.get_data()
    last_convo = await get_active_conversation(session, user, data.get("conversation_id"))
    provider_name = last_convo.provider_name if last_convo else (user.default_provider or "openai")
    model_id = last_convo.model_id if last_convo else (user.default_model or "gpt-4.1")

    convo = await create_conversation(session, user, provider_name, model_id, title=f"{model_id} chat")
    await state.set_state(ChatStates.chatting)
    await state.update_data(conversation_id=convo.id)
    await callback.message.edit_text(
        f"✅ New chat started with <b>{provider_name}/{model_id}</b>.\nJust type your message to begin.",
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("open_convo:"))
async def cb_open_convo(callback: CallbackQuery, session: AsyncSession, state: FSMContext):
    convo_id = int(callback.data.split(":")[1])
    user = await get_or_create_user(session, callback.from_user)
    convo = await get_active_conversation(session, user, convo_id)
    if not convo:
        await callback.answer("Conversation not found.", show_alert=True)
        return
    await state.set_state(ChatStates.chatting)
    await state.update_data(conversation_id=convo.id)

    history = await get_conversation_messages(session, convo.id, limit=6)
    preview = "\n".join(f"<i>{m.role}</i>: {m.content[:80]}" for m in history) or "(no messages yet)"
    await callback.message.edit_text(
        f"📂 <b>{convo.title}</b> — {convo.provider_name}/{convo.model_id}\n\n{preview}\n\n"
        f"Send a message to continue, or manage this chat below.",
        reply_markup=conversation_actions_keyboard(convo.id),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("delete_convo:"))
async def cb_delete_convo_confirm(callback: CallbackQuery):
    convo_id = int(callback.data.split(":")[1])
    await callback.message.edit_text(
        "Are you sure you want to delete this conversation? This cannot be undone.",
        reply_markup=confirm_delete_keyboard(convo_id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("confirm_delete:"))
async def cb_delete_convo(callback: CallbackQuery, session: AsyncSession, state: FSMContext):
    convo_id = int(callback.data.split(":")[1])
    user = await get_or_create_user(session, callback.from_user)
    ok = await delete_conversation(session, convo_id, user)
    data = await state.get_data()
    if data.get("conversation_id") == convo_id:
        await state.update_data(conversation_id=None)
    await callback.answer("Deleted." if ok else "Not found.")
    conversations = await list_conversations(session, user)
    if conversations:
        await callback.message.edit_text("Your conversations:", reply_markup=conversations_keyboard(conversations))
    else:
        await callback.message.edit_text("You have no conversations left. Use /chat to start one.")


@router.callback_query(F.data == "back:chat")
async def cb_back_chat(callback: CallbackQuery):
    await callback.message.delete()
    await callback.answer()


# ---------------------------------------------------------------------------
# Settings menu
# ---------------------------------------------------------------------------
@router.message(Command("settings"))
async def cmd_settings(message: Message, session: AsyncSession, state: FSMContext):
    user = await get_or_create_user(session, message.from_user)
    data = await state.get_data()
    convo = await get_active_conversation(session, user, data.get("conversation_id"))
    if not convo:
        await message.answer("Start a chat first with /chat.")
        return
    await message.answer(
        f"⚙️ Settings for current chat ({convo.provider_name}/{convo.model_id}):\n"
        f"Temperature: {convo.temperature if convo.temperature is not None else 'default'}\n"
        f"Max tokens: {convo.max_tokens or 'default'}\n"
        f"Reasoning: {convo.reasoning_effort or 'default'}\n"
        f"System prompt: {(convo.system_prompt[:80] + '…') if convo.system_prompt else 'none'}",
        reply_markup=chat_settings_keyboard(convo),
    )


@router.callback_query(F.data == "set_temp")
async def cb_set_temp(callback: CallbackQuery, state: FSMContext):
    await state.set_state(ChatStates.awaiting_temperature)
    await callback.message.edit_text("Send a temperature value between 0.0 and 2.0 (e.g. 0.7):")
    await callback.answer()


@router.message(ChatStates.awaiting_temperature)
async def msg_set_temp(message: Message, session: AsyncSession, state: FSMContext):
    try:
        value = float(message.text.strip())
        assert 0.0 <= value <= 2.0
    except (ValueError, AssertionError):
        await message.answer("Please send a number between 0.0 and 2.0.")
        return
    user = await get_or_create_user(session, message.from_user)
    data = await state.get_data()
    convo = await get_active_conversation(session, user, data.get("conversation_id"))
    convo.temperature = value
    await session.commit()
    await state.set_state(ChatStates.chatting)
    await message.answer(f"✅ Temperature set to {value}.")


@router.callback_query(F.data == "set_maxtokens")
async def cb_set_maxtokens(callback: CallbackQuery, state: FSMContext):
    await state.set_state(ChatStates.awaiting_max_tokens)
    await callback.message.edit_text("Send the max output tokens (e.g. 2048):")
    await callback.answer()


@router.message(ChatStates.awaiting_max_tokens)
async def msg_set_maxtokens(message: Message, session: AsyncSession, state: FSMContext):
    try:
        value = int(message.text.strip())
        assert 1 <= value <= 64000
    except (ValueError, AssertionError):
        await message.answer("Please send an integer between 1 and 64000.")
        return
    user = await get_or_create_user(session, message.from_user)
    data = await state.get_data()
    convo = await get_active_conversation(session, user, data.get("conversation_id"))
    convo.max_tokens = value
    await session.commit()
    await state.set_state(ChatStates.chatting)
    await message.answer(f"✅ Max tokens set to {value}.")


@router.callback_query(F.data == "set_system_prompt")
async def cb_set_system_prompt(callback: CallbackQuery, state: FSMContext):
    await state.set_state(ChatStates.awaiting_system_prompt)
    await callback.message.edit_text("Send the system prompt / custom instructions for this chat:")
    await callback.answer()


@router.message(ChatStates.awaiting_system_prompt)
async def msg_set_system_prompt(message: Message, session: AsyncSession, state: FSMContext):
    user = await get_or_create_user(session, message.from_user)
    data = await state.get_data()
    convo = await get_active_conversation(session, user, data.get("conversation_id"))
    convo.system_prompt = message.text
    await session.commit()
    await state.set_state(ChatStates.chatting)
    await message.answer("✅ System prompt updated.")


@router.callback_query(F.data == "set_reasoning")
async def cb_set_reasoning(callback: CallbackQuery):
    await callback.message.edit_text("Choose reasoning effort:", reply_markup=reasoning_keyboard())
    await callback.answer()


@router.callback_query(F.data.startswith("reasoning:"))
async def cb_reasoning_value(callback: CallbackQuery, session: AsyncSession, state: FSMContext):
    level = callback.data.split(":")[1]
    user = await get_or_create_user(session, callback.from_user)
    data = await state.get_data()
    convo = await get_active_conversation(session, user, data.get("conversation_id"))
    convo.reasoning_effort = level
    await session.commit()
    await callback.message.edit_text(f"✅ Reasoning effort set to {level}.")
    await callback.answer()


# ---------------------------------------------------------------------------
# Main chat message handler
# ---------------------------------------------------------------------------
@router.message(F.text, ~F.text.startswith("/"))
async def handle_chat_message(message: Message, session: AsyncSession, state: FSMContext):
    user = await get_or_create_user(session, message.from_user)
    if await _check_banned(message, user):
        return

    if settings.maintenance_mode and not user.is_admin:
        await message.answer("🛠 The bot is currently under maintenance. Please try again shortly.")
        return

    rate_limiter = RateLimiter()
    allowed, _ = await rate_limiter.check_and_increment(user.telegram_id, settings.default_rate_limit_per_minute)
    if not allowed:
        await message.answer("⏳ You're sending messages too fast. Please slow down.")
        return

    tokens_today = await rate_limiter.get_tokens_used_today(user.telegram_id)
    quota = user.daily_token_quota or settings.default_daily_token_quota
    if tokens_today >= quota:
        await message.answer("📊 You've reached your daily usage quota. It resets at midnight UTC.")
        return

    data = await state.get_data()
    convo = await get_active_conversation(session, user, data.get("conversation_id"))
    if not convo:
        await message.answer("Please choose a provider and model first with /chat.")
        return
    await state.update_data(conversation_id=convo.id)

    await add_message(session, convo.id, "user", message.text)
    history = await get_conversation_messages(session, convo.id)
    chat_messages = [ChatMessage(role=m.role, content=m.content) for m in history if m.role in ("user", "assistant")]

    model_row_result = await session.execute(
        select(AIModel).join(Provider).where(Provider.name == convo.provider_name, AIModel.model_id == convo.model_id)
    )
    model_row = model_row_result.scalar_one_or_none()

    config = GenerationConfig(
        temperature=convo.temperature if convo.temperature is not None else (model_row.default_temperature if model_row else 0.7),
        max_tokens=convo.max_tokens or (model_row.default_max_output_tokens if model_row else 2048),
        reasoning_effort=convo.reasoning_effort,
        system_prompt=convo.system_prompt,
        stream=model_row.supports_streaming if model_row else True,
    )

    placeholder = await message.answer("💭 Thinking…")
    editor = StreamEditor(placeholder, min_interval=settings.stream_edit_interval_seconds)

    chat_service = ChatService(session)
    final_text = ""
    final_in = final_out = 0
    error_text: str | None = None

    async for chunk in chat_service.generate(user, chat_messages, convo.provider_name, convo.model_id, config):
        if chunk.error:
            error_text = chunk.error
            break
        if chunk.delta:
            final_text += chunk.delta
            editor.feed(chunk.delta)
        if chunk.finished:
            final_in, final_out = chunk.input_tokens, chunk.output_tokens

    if error_text:
        await editor.finalize()
        await placeholder.edit_text(f"⚠️ {error_text}")
        return

    await editor.finalize()
    await add_message(
        session, convo.id, "assistant", final_text,
        provider_name=convo.provider_name, model_id=convo.model_id,
        input_tokens=final_in, output_tokens=final_out,
    )
    await rate_limiter.add_tokens_used(user.telegram_id, final_in + final_out or estimate_tokens(final_text))
