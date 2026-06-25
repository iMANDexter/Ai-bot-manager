from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class ChatStates(StatesGroup):
    chatting = State()
    awaiting_temperature = State()
    awaiting_max_tokens = State()
    awaiting_system_prompt = State()


class AdminStates(StatesGroup):
    awaiting_api_key = State()
    awaiting_new_model_id = State()
    awaiting_ban_user_id = State()
    awaiting_unban_user_id = State()
    awaiting_quota_value = State()
