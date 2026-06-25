from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.db.models import AIModel, Conversation, Provider


def providers_keyboard(providers: list[Provider]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for p in providers:
        if p.is_enabled:
            builder.button(text=p.display_name, callback_data=f"provider:{p.name}")
    builder.adjust(2)
    return builder.as_markup()


def models_keyboard(provider_name: str, models: list[AIModel]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for m in models:
        if m.is_enabled:
            label = ("⭐ " if m.is_default else "") + m.display_name
            builder.button(text=label, callback_data=f"model:{provider_name}:{m.model_id}")
    builder.button(text="« Back to providers", callback_data="back:providers")
    builder.adjust(1)
    return builder.as_markup()


def chat_settings_keyboard(conversation: Conversation) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="🔁 Switch model", callback_data="switch_model")
    builder.button(text="🌡 Temperature", callback_data="set_temp")
    builder.button(text="📏 Max tokens", callback_data="set_maxtokens")
    if conversation.provider_name in ("openai", "anthropic", "gemini", "deepseek"):
        builder.button(text="🧠 Reasoning effort", callback_data="set_reasoning")
    builder.button(text="📝 System prompt", callback_data="set_system_prompt")
    builder.button(text="« Back", callback_data="back:chat")
    builder.adjust(2)
    return builder.as_markup()


def reasoning_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for level in ("low", "medium", "high", "none"):
        builder.button(text=level.capitalize(), callback_data=f"reasoning:{level}")
    builder.adjust(2)
    return builder.as_markup()


def conversations_keyboard(conversations: list[Conversation]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for c in conversations:
        label = f"{c.title} ({c.provider_name}/{c.model_id})"[:60]
        builder.button(text=label, callback_data=f"open_convo:{c.id}")
    builder.button(text="➕ New chat", callback_data="new_chat")
    builder.adjust(1)
    return builder.as_markup()


def conversation_actions_keyboard(conversation_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="🗑 Delete", callback_data=f"delete_convo:{conversation_id}")
    builder.button(text="« Back to list", callback_data="list_chats")
    builder.adjust(2)
    return builder.as_markup()


def confirm_delete_keyboard(conversation_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Confirm delete", callback_data=f"confirm_delete:{conversation_id}")
    builder.button(text="❌ Cancel", callback_data="list_chats")
    builder.adjust(2)
    return builder.as_markup()
