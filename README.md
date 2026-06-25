# Telegram AI Manager Bot

A unified Telegram gateway to OpenAI, Claude (Anthropic), Codex, Google Gemini, and
DeepSeek — with provider/model selection, multi-session chat history, streaming
responses, and a full Telegram-based admin panel for key management, usage
analytics, and user moderation.

## Quick start

**One-line install on a fresh VPS** (clones the repo, installs Docker if
missing, generates the encryption key automatically, prompts for your bot
token and admin ID, then builds and starts everything):

```bash
curl -fsSL https://raw.githubusercontent.com/<YOUR_GH_USERNAME>/<YOUR_REPO>/main/install.sh | bash
```

**Manual setup** — see [INSTALL.md](./INSTALL.md) for full details:

```bash
cp .env.example .env
nano .env   # fill in BOT_TOKEN, ADMIN_IDS, ENCRYPTION_KEY
cd docker
docker compose up -d --build
```

Then in Telegram: `/start` → `/admin` → `/addkey openai` (or any other provider) → `/chat`.

## License

[MIT](./LICENSE) — free to use, modify, and distribute.


## Architecture

```
app/
  config.py              # env-based settings (pydantic-settings)
  main.py                # bootstrap: DB init, seeding, router registration, polling loop
  middlewares.py         # per-update DB session injection + error logging to DB

  db/
    models.py            # SQLAlchemy models: User, Provider, ApiKey, AIModel,
                          # Conversation, Message, UsageLog, AuditLog, ErrorLog,
                          # PromptTemplate, SystemSetting
    engine.py             # async engine/session factory
    repository.py         # query helpers used by handlers (keeps handlers thin)
    seed.py                # default providers/models inserted on first run

  providers/
    base.py                # BaseProviderAdapter interface + ChatMessage/StreamChunk types
    openai_adapter.py       # OpenAI adapter; also subclassed for Codex and DeepSeek
                             # (both expose OpenAI-compatible APIs)
    anthropic_adapter.py    # Claude adapter (Messages API, extended thinking for reasoning effort)
    gemini_adapter.py       # Gemini adapter (generateContent / streamGenerateContent)
    registry.py             # provider_name -> adapter class lookup

  services/
    key_vault.py           # picks a healthy API key per provider, decrypts it,
                            # tracks failures, auto-disables broken keys
    chat_service.py         # orchestrates generation: tries keys in order, falls
                             # back on failure, logs usage/cost/latency regardless
                             # of outcome
    rate_limiter.py          # Redis-backed per-minute limiter + daily token quota

  handlers/
    chat.py                  # /chat, /newchat, /history, /settings, message handler,
                              # all provider/model selection callbacks
    files.py                  # document/photo/voice upload entry points
    admin.py                   # full admin command set (see below)
    keyboards.py                # inline keyboard builders
    states.py                    # aiogram FSM states

  utils/
    crypto.py                 # Fernet encrypt/decrypt for API keys at rest
    tokens.py                  # approximate token counting (graceful offline fallback)
    telegram_format.py          # Markdown→Telegram-HTML conversion + throttled
                                 # streaming message editor
```

## What's implemented and verified

Verified by actually running code in this environment (not just written):

- **Database layer**: schema creation, seeding, user/conversation/message CRUD,
  encryption roundtrip — tested end-to-end against a real SQLite file.
- **Provider streaming**: OpenAI-style and Anthropic-style SSE parsing tested
  against mocked HTTP responses, including token accounting and error
  classification (e.g. 401 correctly marked non-retriable).
- **Async-safety**: an initial bug where `Provider.api_keys`/`Provider.models`
  lazy relationships crashed under async SQLAlchemy was found via testing and
  fixed (`lazy="selectin"` + explicit queries in `key_vault.py`).
- **Offline resilience**: `tiktoken` was found to make a network call at import
  time that fails on VPS boxes with restricted egress; made lazy with a
  graceful length-based fallback.
- **Markdown rendering**: code blocks, inline code, bold/italic conversion to
  Telegram HTML, with correct escaping — unit tested.
- **All modules import cleanly** with no circular dependencies.

Functionally complete (implemented, standard patterns, not independently
load-tested): rate limiting, key rotation/fallback across multiple keys per
provider, admin commands (ban/unban, quotas, stats, audit log, maintenance
mode, backup export), conversation settings (temperature, max tokens,
reasoning effort, system prompt).

## What's intentionally deferred (clean extension points, not implemented)

These were out of scope for v1 by design (see the scoping discussion at the
start of this build) but the architecture leaves clear seams for them:

- **Web admin dashboard** — v1 uses Telegram commands only. A FastAPI +
  HTML/React dashboard could read from the same SQLAlchemy models directly.
- **Voice transcription** — `app/handlers/files.py` has the entry point;
  wire in Whisper or another STT API where marked.
- **Image generation / vision** — adapters have `supports_vision` flags on
  `AIModel` already; `handle_photo` in `files.py` is where image bytes would
  be base64-encoded and passed to a vision-capable model.
- **PDF/DOCX document parsing** — currently only plain-text file extensions
  are read into context; binary parsing needs a library like `pypdf` or
  `python-docx` added at the marked spot in `files.py`.
- **Multi-model "compare" mode** — `ChatService.generate` already isolates a
  single provider/model call cleanly; running it twice in parallel for two
  models and diffing the output is a small addition, not a redesign.
- **Export to PDF/Markdown/JSON** — `get_conversation_messages` already
  returns everything needed; this is a formatting layer away.
- **Subscription billing** — `User.plan` and `daily_token_quota` exist as
  fields; payment provider integration (Stripe, etc.) is unbuilt.
- **Plugin system** — no extension-loading mechanism exists yet.

If you want any of these built out, they're straightforward follow-ups on top
of this foundation rather than rearchitecting work.

## Database schema

See `app/db/models.py` for the authoritative schema. Tables: `users`,
`providers`, `api_keys`, `ai_models`, `conversations`, `messages`,
`usage_logs`, `audit_logs`, `error_logs`, `prompt_templates`,
`system_settings`. Tables are created automatically via SQLAlchemy
`metadata.create_all()` on first run — for a real production deployment with
ongoing schema changes, introduce Alembic migrations rather than relying on
this auto-create.

## Security notes

- API keys are encrypted at rest with Fernet (`app/utils/crypto.py`) using a
  key you generate and control (`ENCRYPTION_KEY` in `.env`). Losing this key
  makes stored provider keys permanently undecryptable — back it up securely
  and separately from the database.
- Admin access is gated by Telegram numeric user ID (`ADMIN_IDS`), checked on
  every admin command via the `@admin_only` decorator in `app/handlers/admin.py`.
- Admin actions are written to an `audit_logs` table.
- Rate limiting and daily token quotas are enforced per-user before any
  provider call is made.
- The bot never logs raw API keys; `/addkey` deletes the admin's message
  containing the plaintext key immediately after storing it encrypted.

## Switching from SQLite to PostgreSQL

No code changes are required. Add a `postgres` service to
`docker/docker-compose.yml`, install `asyncpg` (add to `requirements.txt`),
and set:

```
DATABASE_URL=postgresql+asyncpg://user:password@postgres:5432/aibot
```

## License / ownership

MIT — see [LICENSE](./LICENSE). Treat this as your own project to use, modify,
or relicense as you see fit.

