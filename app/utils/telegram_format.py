from __future__ import annotations

import asyncio
import re

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message

TELEGRAM_MAX_LEN = 4096


def markdown_to_telegram_html(text: str) -> str:
    """
    Convert common Markdown (as produced by LLMs) to Telegram-safe HTML.
    Handles fenced code blocks, inline code, bold, italics. Escapes raw HTML first.
    """
    def escape(s: str) -> str:
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    # Protect fenced code blocks first so we don't mangle their contents
    code_blocks = []

    def stash_block(match: re.Match) -> str:
        lang = match.group(1) or ""
        code = escape(match.group(2))
        code_blocks.append(f'<pre><code class="language-{lang}">{code}</code></pre>' if lang else f"<pre>{code}</pre>")
        return f"\x00BLOCK{len(code_blocks) - 1}\x00"

    text = re.sub(r"```(\w*)\n(.*?)```", stash_block, text, flags=re.DOTALL)

    # Inline code
    inline_codes = []

    def stash_inline(match: re.Match) -> str:
        inline_codes.append(f"<code>{escape(match.group(1))}</code>")
        return f"\x00INLINE{len(inline_codes) - 1}\x00"

    text = re.sub(r"`([^`\n]+)`", stash_inline, text)

    text = escape(text)

    # Bold / italics (after escaping, since escape doesn't touch * or _)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<!\w)_(.+?)_(?!\w)", r"<i>\1</i>", text)

    # Restore stashed blocks
    for i, block in enumerate(code_blocks):
        text = text.replace(f"\x00BLOCK{i}\x00", block)
    for i, code in enumerate(inline_codes):
        text = text.replace(f"\x00INLINE{i}\x00", code)

    return text


def chunk_text(text: str, limit: int = TELEGRAM_MAX_LEN) -> list[str]:
    """Split text into chunks under `limit`, preferring to break on newlines."""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        window = remaining[:limit]
        # Prefer a clean break on a newline; fall back to a hard cut.
        split_at = window.rfind("\n")
        if split_at < limit // 2:  # no useful newline → hard cut
            split_at = limit
        chunks.append(remaining[:split_at])
        remaining = remaining[split_at:].lstrip("\n")
    if remaining:
        chunks.append(remaining)
    return chunks


class StreamEditor:
    """
    Buffers streamed tokens and edits a single Telegram message at a throttled
    interval, to stay well under Telegram's edit-rate limits.
    """

    def __init__(self, message: Message, min_interval: float = 0.8):
        self.message = message
        self.min_interval = min_interval
        self.buffer = ""
        self._last_sent = ""
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._closed = False

    def feed(self, delta: str) -> None:
        self.buffer += delta
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._flush_loop())

    async def _flush_loop(self) -> None:
        async with self._lock:
            await asyncio.sleep(self.min_interval)
            await self._do_edit()

    async def _do_edit(self) -> None:
        if self._closed or self.buffer == self._last_sent:
            return
        # Show only the tail while streaming (leave headroom for HTML tag expansion).
        display = self.buffer[-3800:]
        html = markdown_to_telegram_html(display) + " ▌"
        try:
            await self.message.edit_text(html, parse_mode="HTML")
            self._last_sent = self.buffer
        except TelegramBadRequest:
            # Ignore transient edit races / "not modified"; finalize() reconciles the full text.
            pass

    @staticmethod
    async def _safe_edit(message: Message, raw: str) -> bool:
        """Edit a message with HTML, falling back to plain text if Telegram rejects the markup."""
        try:
            await message.edit_text(markdown_to_telegram_html(raw), parse_mode="HTML")
            return True
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc):
                return True
            try:
                await message.edit_text(raw)  # plain text, no entities
                return True
            except TelegramBadRequest:
                return False

    async def finalize(self) -> None:
        self._closed = True
        if self._task and not self._task.done():
            try:
                await self._task
            except Exception:
                pass

        if not self.buffer.strip():
            try:
                await self.message.edit_text("(empty response)")
            except TelegramBadRequest:
                pass
            return

        # Telegram caps messages at 4096 chars; HTML tags add length, so chunk the raw
        # text below that and convert each chunk independently. The first chunk replaces
        # the streaming placeholder; the rest are sent as follow-up messages.
        chunks = chunk_text(self.buffer, 3800)
        await self._safe_edit(self.message, chunks[0])
        for extra in chunks[1:]:
            try:
                await self.message.answer(markdown_to_telegram_html(extra), parse_mode="HTML")
            except TelegramBadRequest:
                try:
                    await self.message.answer(extra)
                except TelegramBadRequest:
                    pass
