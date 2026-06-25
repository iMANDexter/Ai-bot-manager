from __future__ import annotations

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repository import add_message, get_active_conversation, get_or_create_user

router = Router(name="files")

MAX_DOC_BYTES = 15 * 1024 * 1024  # 15MB safety cap for small-VPS RAM usage


@router.message(lambda m: m.document is not None)
async def handle_document(message: Message, session: AsyncSession, state: FSMContext, bot):
    user = await get_or_create_user(session, message.from_user)
    if user.is_banned:
        return
    doc = message.document
    if doc.file_size and doc.file_size > MAX_DOC_BYTES:
        await message.answer("⚠️ File too large (max 15MB on this deployment).")
        return

    data = await state.get_data()
    convo = await get_active_conversation(session, user, data.get("conversation_id"))
    if not convo:
        await message.answer("Start a chat first with /chat, then send your document.")
        return

    file = await bot.get_file(doc.file_id)
    buf = await bot.download_file(file.file_path)
    raw = buf.read()

    text_extensions = (".txt", ".md", ".csv", ".json", ".py", ".js", ".log", ".yaml", ".yml")
    if doc.file_name and doc.file_name.lower().endswith(text_extensions):
        try:
            content = raw.decode("utf-8", errors="replace")
        except Exception:
            content = "(could not decode file as text)"
        prompt = f"[User uploaded file: {doc.file_name}]\n\n{content[:12000]}"
        await add_message(session, convo.id, "user", prompt)
        await message.answer(
            "📄 File received and added to the conversation context. Send a message describing what you'd like me to do with it."
        )
    else:
        await message.answer(
            "📄 I received the file, but binary document parsing (PDF/DOCX extraction) isn't wired into this "
            "deployment yet — only plain-text files are added to context automatically. "
            "This is a clean extension point in app/handlers/files.py."
        )


@router.message(lambda m: m.photo is not None)
async def handle_photo(message: Message, session: AsyncSession, state: FSMContext):
    user = await get_or_create_user(session, message.from_user)
    if user.is_banned:
        return
    data = await state.get_data()
    convo = await get_active_conversation(session, user, data.get("conversation_id"))
    if not convo:
        await message.answer("Start a chat first with /chat, then send your image.")
        return

    # Vision support depends on the provider/model; here we just acknowledge and
    # note this is the extension point for sending image bytes to vision-capable models.
    await message.answer(
        "🖼 Image received. Vision support for the selected model can be wired in "
        "app/handlers/files.py (download via bot.get_file, base64-encode, pass as an image "
        "content block to the provider adapter)."
    )


@router.message(lambda m: m.voice is not None or m.audio is not None)
async def handle_voice(message: Message):
    await message.answer(
        "🎤 Voice message received. Transcription isn't wired into this deployment yet — "
        "plug in OpenAI Whisper or another speech-to-text API in app/handlers/files.py to enable it."
    )
