#!/usr/bin/env bash
# Telegram AI Manager Bot — one-line installer
#
# Usage on a fresh VPS:
#   curl -fsSL https://raw.githubusercontent.com/<YOUR_GH_USERNAME>/<YOUR_REPO>/main/install.sh | bash
#
# What this does:
#   1. Installs Docker + Compose if missing
#   2. Clones (or updates) the repo
#   3. Generates a Fernet ENCRYPTION_KEY automatically
#   4. Prompts for BOT_TOKEN and ADMIN_IDS interactively
#   5. Builds and starts the stack
#
set -euo pipefail

REPO_URL="https://github.com/<YOUR_GH_USERNAME>/<YOUR_REPO>.git"
INSTALL_DIR="$HOME/ai-manager-bot"

echo "==> Telegram AI Manager Bot installer"

# --- 1. Docker ---
if ! command -v docker &>/dev/null; then
  echo "==> Installing Docker..."
  curl -fsSL https://get.docker.com | sh
  sudo usermod -aG docker "$USER" || true
fi

if ! docker compose version &>/dev/null; then
  echo "ERROR: 'docker compose' (v2 plugin) not found. Install it and re-run this script." >&2
  exit 1
fi

# --- 2. Clone or update repo ---
if [ -d "$INSTALL_DIR/.git" ]; then
  echo "==> Repo already exists, pulling latest..."
  git -C "$INSTALL_DIR" pull
else
  echo "==> Cloning repo..."
  git clone "$REPO_URL" "$INSTALL_DIR"
fi
cd "$INSTALL_DIR"

# --- 3. Build .env if it doesn't exist yet ---
if [ -f .env ]; then
  echo "==> .env already exists, keeping it as-is."
else
  echo "==> Setting up .env..."
  cp .env.example .env

  read -rp "Telegram BOT_TOKEN (from @BotFather): " BOT_TOKEN
  read -rp "Your Telegram numeric admin ID (from @userinfobot, comma-separate for multiple): " ADMIN_IDS

  ENCRYPTION_KEY=$(docker run --rm python:3.12-slim python -c \
    "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" 2>/dev/null || true)

  if [ -z "$ENCRYPTION_KEY" ]; then
    echo "==> Falling back to local python for key generation..."
    ENCRYPTION_KEY=$(python3 -c \
      "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" 2>/dev/null || true)
  fi

  if [ -z "$ENCRYPTION_KEY" ]; then
    echo "ERROR: could not generate ENCRYPTION_KEY automatically." >&2
    echo "Run this manually and paste the result into .env as ENCRYPTION_KEY=:" >&2
    echo '  pip install cryptography && python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"' >&2
    exit 1
  fi

  # sed in-place edits (portable for both GNU and BSD sed)
  sed -i.bak "s|^BOT_TOKEN=.*|BOT_TOKEN=${BOT_TOKEN}|" .env
  sed -i.bak "s|^ADMIN_IDS=.*|ADMIN_IDS=${ADMIN_IDS}|" .env
  sed -i.bak "s|^ENCRYPTION_KEY=.*|ENCRYPTION_KEY=${ENCRYPTION_KEY}|" .env
  rm -f .env.bak

  echo "==> .env configured."
fi

# --- 4. Build and start ---
echo "==> Building and starting containers..."
cd docker
docker compose up -d --build

echo ""
echo "==> Done. Tailing logs (Ctrl+C to stop watching; the bot keeps running in the background):"
sleep 2
docker compose logs -f bot
