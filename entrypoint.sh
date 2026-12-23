#!/usr/bin/env bash
set -euo pipefail
log(){ echo "[entrypoint] $*" >&2; }
mkdir -p "${DATA_DIR:-/app/data}" "${STATE_DIR:-/app/.state}"
if [ -n "${CONFIG_FILE:-}" ]; then mkdir -p "$(dirname "$CONFIG_FILE")"; fi
if [ -n "${APPSTATE_FILE:-}" ] && [ ! -f "$APPSTATE_FILE" ]; then
  log "Session file not found at APPSTATE_FILE=$APPSTATE_FILE"
  log "Place a valid appstate file at that path before starting the bot"
fi
if [ -f /app/build-info/fbchat-commit.txt ]; then
  log "fbchat-v2 source: $(cat /app/build-info/fbchat-commit.txt)"
  log "E2EE bridge patch: $(cat /app/build-info/bridge-patch.txt 2>/dev/null || echo unknown)"
fi
if [ -n "${FBCHAT_E2EE_BIN:-}" ] && [ -x "$FBCHAT_E2EE_BIN" ]; then
  log "E2EE bridge binary is available"
else
  log "E2EE bridge missing; disabling E2EE for this process"
  export ENABLE_E2EE=0
fi
if [ -f .env ]; then
  set -a; source .env; set +a
fi
exec python Lucifer.py
