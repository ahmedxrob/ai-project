#!/usr/bin/with-contenv bashio
set -e
umask 077
export XROB_DATA_DIR="/config"
export XROB_TELEGRAM_TOKEN="$(bashio::config 'telegram_bot_token')"
export XROB_TELEGRAM_CHAT_ID="$(bashio::config 'telegram_allowed_chat_id')"
export XROB_LOGIN_USERNAME="$(bashio::config 'login_username')"
export XROB_LOGIN_PASSWORD="$(bashio::config 'login_password')"
export XROB_AUTO_BACKUPS="$(bashio::config 'automatic_backups')"
export XROB_BACKUP_RETENTION="$(bashio::config 'backup_retention')"
export TZ="$(bashio::config 'timezone')"
mkdir -p /config
exec python /app/main.py
