#!/usr/bin/env bash
set -euo pipefail
WS_URL="${MCP_URL:-ws://127.0.0.1:8765}"

check_has_ws() {
  if ! curl --help all 2>/dev/null | grep -q "--ws"; then
    echo "curl without --ws support; skipping"; exit 0
  fi
}
check_has_ws

curl --no-progress-meter --ws --ws-data '{"hello":"agent","name":"curl"}' "$WS_URL" | grep -q '"role":"agent"' && echo "agent hello OK"
curl --no-progress-meter --ws --ws-data '{"hello":"bridge","daw":"curl"}' "$WS_URL" | grep -q '"role":"bridge"' && echo "bridge hello OK"

curl --no-progress-meter --ws --ws-data '{"hello":"agent","name":"smoke"}
{"category":"transport","cmd":"play"}' "$WS_URL" | grep -q '"status":"sent"' && echo "routing ack OK"
