#!/usr/bin/with-contenv bashio
set -euo pipefail

mkdir -p /config
export ADMIN_USERNAME="$(bashio::config 'admin_username')"
export ADMIN_PASSWORD="$(bashio::config 'admin_password')"
export APP_TIMEZONE="$(bashio::config 'timezone')"
export TELEGRAM_GROUP_ID="$(bashio::config 'telegram_group_id')"
export API_FOOTBALL_KEY="$(bashio::config 'api_football_key')"
export FOOTBALL_DATA_TOKEN="$(bashio::config 'football_data_token')"
export LOG_LEVEL="$(bashio::config 'log_level')"
export DATABASE_PATH="/config/community.db"
export PORT="8088"
export TZ="$APP_TIMEZONE"

# Keep encryption stable across restarts and add-on upgrades. An explicitly
# configured key takes priority; otherwise create a persistent key once.
CONFIGURED_KEY="$(bashio::config 'encryption_key')"
if [ -n "$CONFIGURED_KEY" ]; then
  export ENCRYPTION_KEY="$CONFIGURED_KEY"
else
  KEY_FILE="/config/encryption.key"
  if [ ! -s "$KEY_FILE" ]; then
    python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())' > "$KEY_FILE"
    chmod 600 "$KEY_FILE"
  fi
  export ENCRYPTION_KEY="$(cat "$KEY_FILE")"
fi

exec python /app/main.py
