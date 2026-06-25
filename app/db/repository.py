from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.db.models import Conversation, Message, User


async def get_or_create_user(session: AsyncSession, tg_user) -> User:
    result = await session.execute(select(User).where(User.telegram_id == tg_user.id))
    user = result.scalar_one_or_none()
    if user:
        user.username = tg_user.username
        user.first_name = tg_user.first_name
        await session.commit()
        return user

    user = User(
        telegram_id=tg_user.id,
        username=tg_user.username,
        first_name=tg_user.first_name,
        language_code=tg_user.language_code,
        is_admin=tg_user.id in settings.admin_id_list,
        daily_token_quota=settings.default_daily_token_quota,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


async def get_active_conversation(session: AsyncSession, user: User, conversation_id: int | None = None) -> Conversation | None:
    if conversation_id:
        result = await session.execute(
            select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user.id)
        )
        return result.scalar_one_or_none()
    result = await session.execute(
        select(Conversation)
        .where(Conversation.user_id == user.id, Conversation.is_archived == False)  # noqa: E712
        .order_by(Conversation.updated_at.desc())
    )
    return result.scalars().first()


async def list_conversations(session: AsyncSession, user: User, limit: int = 20) -> list[Conversation]:
    result = await session.execute(
        select(Conversation)
        .where(Conversation.user_id == user.id, Conversation.is_archived == False)  # noqa: E712
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def create_conversation(
    session: AsyncSession, user: User, provider_name: str, model_id: str, title: str = "New chat"
) -> Conversation:
    convo = Conversation(user_id=user.id, provider_name=provider_name, model_id=model_id, title=title)
    session.add(convo)
    await session.commit()
    await session.refresh(convo)
    return convo


async def delete_conversation(session: AsyncSession, conversation_id: int, user: User) -> bool:
    # Load the row and delete via the ORM so the "all, delete-orphan" cascade removes
    # its messages too. A bulk DELETE would bypass the cascade and (with SQLite FK
    # enforcement off by default) leave orphaned message rows behind.
    result = await session.execute(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user.id)
    )
    convo = result.scalar_one_or_none()
    if convo is None:
        return False
    await session.delete(convo)
    await session.commit()
    return True


async def get_conversation_messages(session: AsyncSession, conversation_id: int, limit: int | None = None) -> list[Message]:
    limit = limit or settings.max_history_messages
    result = await session.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(limit)
    )
    messages = list(result.scalars().all())
    messages.reverse()
    return messages


async def add_message(
    session: AsyncSession,
    conversation_id: int,
    role: str,
    content: str,
    provider_name: str | None = None,
    model_id: str | None = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
) -> Message:
    msg = Message(
        conversation_id=conversation_id,
        role=role,
        content=content,
        provider_name=provider_name,
        model_id=model_id,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )
    session.add(msg)
    await session.commit()
    return msg
