"""
Central configuration. All values come from environment variables (.env file).
Never hardcode secrets here.
"""
from __future__ import annotations

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Telegram ---
    bot_token: str
    admin_ids: str = ""  # comma-separated Telegram user IDs, e.g. "111111,222222"

    # --- Database ---
    database_url: str = f"sqlite+aiosqlite:///{BASE_DIR / 'data' / 'bot.db'}"

    # --- Redis (caching, rate limiting, FSM storage) ---
    redis_url: str = "redis://redis:6379/0"

    # --- Security ---
    # Fernet key used to encrypt provider API keys at rest.
    # Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    encryption_key: str

    # --- Rate limiting defaults ---
    default_rate_limit_per_minute: int = 15
    default_daily_token_quota: int = 200_000

    # --- Behavior ---
    max_history_messages: int = 20  # messages kept as context per conversation
    stream_edit_interval_seconds: float = 0.8  # min seconds between Telegram message edits while streaming
    request_timeout_seconds: int = 120
    log_level: str = "INFO"

    # --- Maintenance ---
    maintenance_mode: bool = False

    @property
    def admin_id_list(self) -> list[int]:
        return [int(x) for x in self.admin_ids.split(",") if x.strip()]


settings = Settings()
