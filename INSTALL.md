# VPS Installation Guide

This guide deploys the bot on a fresh small VPS (1 vCPU / 1GB RAM is sufficient
for moderate usage; 2GB recommended if you expect many concurrent users).

## 1. Prerequisites

- A VPS running Ubuntu 22.04/24.04 or Debian 12 (these instructions assume that)
- A Telegram bot token from [@BotFather](https://t.me/BotFather)
- Your own Telegram numeric user ID from [@userinfobot](https://t.me/userinfobot)
- API keys for whichever AI providers you plan to use (you can add these later, after the bot is running)

## 2. Install Docker

```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
newgrp docker   # or log out and back in
docker --version
docker compose version
```

## 3. Get the code onto the VPS

```bash
git clone https://github.com/iMANDexter/Ai-bot-manager.git ai-manager-bot
cd ai-manager-bot
# (or: scp -r the project folder to the VPS, then cd into it)
```

## 4. Configure environment

```bash
cp .env.example .env
nano .env
```

Fill in at minimum:
- `BOT_TOKEN` — from BotFather
- `ADMIN_IDS` — your Telegram numeric ID (comma-separated if multiple admins)
- `ENCRYPTION_KEY` — generate with:
  ```bash
  docker run --rm python:3.12-slim python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
  ```
  (If you don't have Docker pull access yet, install `cryptography` locally with
  `pip install cryptography` and run the same one-liner.)

Leave `DATABASE_URL` and `REDIS_URL` as their defaults unless you have a reason to change them.

## 5. Build and start

```bash
cd docker
docker compose up -d --build
docker compose logs -f bot
```

You should see `Database initialized and default providers/models seeded.` followed by
`Starting polling…`. Leave this running, or press Ctrl+C to detach (the `-d` flag already
runs it in the background).

## 6. First-run setup in Telegram

Open a DM with your bot and run, in order:

```
/start
/admin
/providers
```

Add at least one API key for a provider you want to use:

```
/addkey openai
```

The bot will prompt you to send the raw key as your next message — send it, and the bot
will delete that message automatically after storing it encrypted in the database.
Repeat `/addkey <provider>` for any other providers (`anthropic`, `gemini`, `deepseek`, `codex`).

Check connectivity:

```
/health
```

Set a sensible default model for new users:

```
/setdefault openai gpt-4.1
```

You (and any other users you allow) can now run `/chat` to pick a provider/model and start talking.

## 7. Keeping it running

The `restart: unless-stopped` policy in `docker-compose.yml` means the bot survives VPS
reboots and crashes automatically, as long as Docker's own service is enabled:

```bash
sudo systemctl enable docker
```

## 8. Updating to a new version of the code

```bash
cd ai-manager-bot
git pull
cd docker
docker compose up -d --build
```

The SQLite database lives in a named Docker volume (`bot-data`), so it persists across
rebuilds and redeploys automatically.

## 9. Backups

The most important data is the SQLite database (conversation history, users, encrypted
API keys) and your `.env` file (specifically `ENCRYPTION_KEY` — without it, stored API
keys become permanently undecryptable).

```bash
# Back up the database volume
docker run --rm -v ai-manager-bot_bot-data:/data -v $(pwd):/backup alpine \
  tar czf /backup/bot-data-backup-$(date +%F).tar.gz -C /data .

# Back up your .env separately, somewhere secure (NOT in git)
cp .env ~/secure-backups/env-backup-$(date +%F)
```

Restore by reversing the tar command into a fresh volume, and restoring `.env` before
starting the containers.

## 10. Monitoring resource usage

```bash
docker stats
```

The compose file caps the bot at 320MB RAM / 0.7 CPU and Redis at 160MB / 0.3 CPU,
which comfortably fits a 1GB VPS alongside the OS itself. If you consistently see the
bot near its memory limit under real load, either raise the limit in
`docker-compose.yml` or move to a larger VPS — that's a sign of genuine traffic, not
a config mistake.

## 11. Common issues

**Bot doesn't respond at all**
Check `docker compose logs -f bot` for `Unauthorized` (wrong `BOT_TOKEN`) or connection
errors. Confirm outbound HTTPS to `api.telegram.org` isn't blocked by a VPS firewall.

**"No active API key configured for X"**
You haven't added a key for that provider yet, or all keys for it have been
auto-disabled after repeated failures. Run `/listkeys <provider>` to check status, and
`/addkey <provider>` to add a fresh one.

**Admin commands say "Admin access only" even though you're the owner**
Double-check `ADMIN_IDS` in `.env` matches your numeric Telegram ID exactly (not your
@username), then restart: `docker compose restart bot`.

**Database locked errors under heavy concurrent use**
SQLite handles moderate concurrent load fine but isn't built for high write
concurrency. If you outgrow it, switch `DATABASE_URL` to a PostgreSQL connection
string and add a `postgres` service to `docker-compose.yml` — the SQLAlchemy models
require no changes to support this.
