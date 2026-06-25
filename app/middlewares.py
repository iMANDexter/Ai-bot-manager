from __future__ import annotations

import logging
import traceback
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from app.db.engine import async_session

logger = logging.getLogger(__name__)


class DbSessionMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        async with async_session() as session:
            data["session"] = session
            return await handler(event, data)


class ErrorLoggingMiddleware(BaseMiddleware):
    """Catches unhandled exceptions in handlers, logs them to DB + stdout, and tells the user something broke."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        try:
            return await handler(event, data)
        except Exception as exc:
            logger.exception("Unhandled error processing update")
            try:
                from app.db.models import ErrorLog

                session = data.get("session")
                if session is not None:
                    session.add(
                        ErrorLog(
                            source="handler",
                            message=str(exc),
                            traceback=traceback.format_exc()[:4000],
                        )
                    )
                    await session.commit()
            except Exception:
                logger.exception("Failed to write error log to DB")

            message = getattr(event, "message", None) or (event if hasattr(event, "answer") else None)
            try:
                if message is not None:
                    await message.answer("⚠️ Something went wrong processing your request. The admin has been notified.")
            except Exception:
                pass
