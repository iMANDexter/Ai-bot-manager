<div align="center">

# 🤖 Telegram AI Manager Bot

**One Telegram bot. Five AI providers. Encrypted keys, automatic failover, usage analytics, and a full admin panel — all inside Telegram.**

[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![aiogram](https://img.shields.io/badge/aiogram-3.15-2CA5E0?logo=telegram&logoColor=white)](https://docs.aiogram.dev/)
[![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-2.0%20async-D71F00)](https://www.sqlalchemy.org/)
[![Redis](https://img.shields.io/badge/Redis-rate%20limiting-DC382D?logo=redis&logoColor=white)](https://redis.io/)
[![Docker](https://img.shields.io/badge/Docker-compose-2496ED?logo=docker&logoColor=white)](https://docs.docker.com/compose/)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

[Quick start](#-quick-start) · [Features](#-features) · [Commands](#-command-reference) · [Architecture](#-architecture) · [Security](#-security) · [Roadmap](#-deferred-by-design)

</div>

---

## What it does

A unified Telegram gateway to **OpenAI, Claude (Anthropic), Codex, Google Gemini and DeepSeek**. Pick a provider and model from inline keyboards, chat with streaming responses and persistent multi-session history, and run the whole thing — API keys, quotas, bans, analytics — from Telegram commands. No web panel to host, no dashboard to secure.

| Provider | Adapter | Seeded models |
|---|---|---|
| 🟢 **OpenAI** | `openai_adapter.py` | `gpt-4.1`, `o4-mini` |
| 🟣 **Anthropic** | `anthropic_adapter.py` | `claude-sonnet-4-6`, `claude-haiku-4-5` |
| 🔵 **Gemini** | `gemini_adapter.py` | `gemini-2.5-pro`, `gemini-2.5-flash` |
| 🔷 **DeepSeek** | OpenAI-compatible subclass | `deepseek-chat`, `deepseek-reasoner` |
| ⚫ **Codex** | OpenAI-compatible subclass | `code-davinci-002` |

More models can be added at runtime with `/addmodel` — no redeploy.

---

## ✨ Features

| | |
|---|---|
| 🔐 **Keys encrypted at rest** | Fernet-encrypted in the DB. Added via `/addkey`, which deletes your message the moment it is stored. |
| 🔁 **Automatic key failover** | Multiple keys per provider; a failing key is retried, then auto-disabled. |
| 💬 **Streaming responses** | SSE parsing for OpenAI-style and Anthropic-style streams, with throttled message edits. |
| 🗂️ **Multi-session history** | Named conversations per user, switchable and deletable from inline keyboards. |
| 🎛️ **Per-chat tuning** | Temperature, max tokens, system prompt, reasoning effort. |
| 📊 **Usage analytics** | Tokens, cost and latency logged per call — success or failure. |
| 🚦 **Rate limits & quotas** | Redis per-minute limiter plus daily token quota, enforced before any provider call. |
| 🛡️ **Admin panel in Telegram** | Bans, quotas, stats, health, audit log, maintenance mode, config backup. |
| 🐳 **One-line deploy** | Docker Compose with Redis; SQLite by default, PostgreSQL by config. |

---

## 🚀 Quick start

**One-line install on a fresh VPS** — clones the repo, installs Docker if missing, generates the encryption key, prompts for your bot token and admin ID, then builds and starts everything:

```bash
curl -fsSL https://raw.githubusercontent.com/iMANDexter/Ai-bot-manager/main/install.sh | bash
```

> [!TIP]
> Piping a script into `bash` runs code you have not read. Download it first if you prefer: `curl -fsSLO https://raw.githubusercontent.com/iMANDexter/Ai-bot-manager/main/install.sh && less install.sh && bash install.sh`

**Manual setup** — full details in [INSTALL.md](./INSTALL.md):

```bash
cp .env.example .env
nano .env   # BOT_TOKEN, ADMIN_IDS, ENCRYPTION_KEY
cd docker
docker compose up -d --build
```

Generate the encryption key with:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

**First run in Telegram:**

```
/start  →  /admin  →  /addkey openai  →  /chat
```

---

## 🎛️ Command reference

### Everyone

| Command | What it does |
|---|---|
| `/start` | Register and see the welcome screen |
| `/help` | Command list |
| `/chat` | Pick a provider and model, start chatting |
| `/newchat` | Start a fresh conversation |
| `/history` | Browse, reopen or delete past conversations |
| `/settings` | Temperature, max tokens, system prompt, reasoning effort |
| `/cancel` | Abort the current input step |

### Admin only

Gated by numeric Telegram ID (`ADMIN_IDS`) through an `@admin_only` decorator; every action is written to `audit_logs`.

| Command | What it does |
|---|---|
| `/admin` | Admin menu |
| `/providers` · `/toggleprovider` | List providers, enable/disable one |
| `/addkey` · `/listkeys` · `/revokekey` | Add (encrypted), list (masked) or revoke an API key |
| `/models` · `/addmodel` · `/setdefault` | Manage the model catalogue and the default model |
| `/users` · `/ban` · `/unban` · `/setquota` | User moderation and per-user token quotas |
| `/stats` · `/health` | Usage/cost analytics and a live component health check |
| `/errors` · `/audit` | Recent error log and admin audit trail |
| `/maintenance` | Toggle maintenance mode for non-admins |
| `/backup` | Export providers/models config as JSON (**never** decrypted keys) |

---

## 🏗️ Architecture

<details>
<summary><b>Full project tree with responsibilities</b></summary>

```
app/
  config.py              # env-based settings (pydantic-settings)
  main.py                # bootstrap: DB init, seeding, router registration, polling loop
  middlewares.py         # per-update DB session injection + error logging to DB

  db/
    models.py            # User, Provider, ApiKey, AIModel, Conversation, Message,
                         # UsageLog, AuditLog, ErrorLog, PromptTemplate, SystemSetting
    engine.py            # async engine / session factory
    repository.py        # query helpers used by handlers (keeps handlers thin)
    seed.py              # default providers/models inserted on first run

  providers/
    base.py              # BaseProviderAdapter interface + ChatMessage/StreamChunk types
    openai_adapter.py    # OpenAI adapter; subclassed for Codex and DeepSeek
    anthropic_adapter.py # Claude Messages API, extended thinking for reasoning effort
    gemini_adapter.py    # generateContent / streamGenerateContent
    registry.py          # provider_name -> adapter class lookup

  services/
    key_vault.py         # picks a healthy key, decrypts it, tracks failures,
                         # auto-disables broken keys
    chat_service.py      # orchestrates generation: key fallback, usage/cost/latency
                         # logging regardless of outcome
    rate_limiter.py      # Redis per-minute limiter + daily token quota

  handlers/
    chat.py              # /chat, /newchat, /history, /settings + all callbacks
    files.py             # document/photo/voice entry points
    admin.py             # full admin command set
    keyboards.py         # inline keyboard builders
    states.py            # aiogram FSM states

  utils/
    crypto.py            # Fernet encrypt/decrypt for API keys at rest
    tokens.py            # approximate token counting (graceful offline fallback)
    telegram_format.py   # Markdown -> Telegram HTML + throttled streaming editor
```

</details>

**Request path:** message → middleware injects a DB session → rate limiter → `ChatService` → `KeyVault` picks and decrypts a key → provider adapter streams tokens back → `telegram_format` edits the reply on a throttle → usage row written either way.

### Data model

`users`, `providers`, `api_keys`, `ai_models`, `conversations`, `messages`, `usage_logs`, `audit_logs`, `error_logs`, `prompt_templates`, `system_settings` — authoritative definitions in `app/db/models.py`.

> [!NOTE]
> Tables are created with `metadata.create_all()` on first run. For production with ongoing schema changes, introduce Alembic migrations instead of relying on auto-create.

### PostgreSQL instead of SQLite

No code changes. Add a `postgres` service to `docker/docker-compose.yml`, add `asyncpg` to `requirements.txt`, then:

```
DATABASE_URL=postgresql+asyncpg://user:password@postgres:5432/aibot
```

---

## ✅ Verified by running, not just writing

- **Database layer** — schema creation, seeding, user/conversation/message CRUD and encryption roundtrip, tested end-to-end against a real SQLite file.
- **Provider streaming** — OpenAI-style and Anthropic-style SSE parsing tested against mocked HTTP responses, including token accounting and error classification (`401` correctly marked non-retriable).
- **Async-safety fix** — `Provider.api_keys` / `Provider.models` lazy relationships crashed under async SQLAlchemy; found by testing, fixed with `lazy="selectin"` plus explicit queries in `key_vault.py`.
- **Offline resilience** — `tiktoken` made a network call at import time that fails on egress-restricted VPS boxes; made lazy with a length-based fallback.
- **Markdown rendering** — code blocks, inline code, bold/italic to Telegram HTML with correct escaping, unit tested.
- **All modules import cleanly**, no circular dependencies.

Implemented with standard patterns but not independently load-tested: rate limiting, multi-key rotation/fallback, the admin command set, and per-conversation settings.

---

## 🔒 Security

- **Provider keys are never in env files.** They are added at runtime via `/addkey`, encrypted with Fernet (`app/utils/crypto.py`) and stored in the database. The admin's plaintext message is deleted immediately after storage.
- **`ENCRYPTION_KEY` is a master password.** Lose it and every stored provider key becomes permanently undecryptable. Back it up separately from the database.
- **Admin access** is gated by numeric Telegram ID and checked on every admin command; actions land in `audit_logs`.
- **Quotas and rate limits** are enforced before any provider call, so an abusive user cannot burn your credits.
- **Logs never contain raw keys**; `/listkeys` shows masked values and `/backup` exports config without decrypted secrets.

---

## 🧭 Deferred by design

Out of scope for v1, with clean seams left in place:

| Feature | Where it plugs in |
|---|---|
| Web admin dashboard | FastAPI reading the same SQLAlchemy models |
| Voice transcription | `handlers/files.py` entry point — wire in Whisper/STT |
| Vision / image input | `AIModel.supports_vision` exists; `handle_photo` in `files.py` |
| PDF / DOCX parsing | marked spot in `files.py` (`pypdf`, `python-docx`) |
| Multi-model compare | run `ChatService.generate` twice in parallel and diff |
| Export to PDF/MD/JSON | `get_conversation_messages` already returns everything |
| Subscription billing | `User.plan` and `daily_token_quota` fields exist |
| Plugin system | no extension loader yet |

---

## 📜 License

[MIT](./LICENSE) — free to use, modify, relicense. Treat it as your own project.
