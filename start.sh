#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

export OLLAMA_MODEL="${OLLAMA_MODEL:-qwen2.5:7b-instruct-q4_K_M}"
export MARGARET_MODEL="${MARGARET_MODEL:-margaret}"
export OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434}"
REQUESTED_PORT="${PORT:-8000}"
PORT="$(python3 - "${REQUESTED_PORT}" <<'PY'
import socket, sys
start = int(sys.argv[1])
for p in range(start, start + 50):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("0.0.0.0", p))
            print(p)
            break
        except OSError:
            continue
else:
    print(start)
PY
)"
if [ "${PORT}" != "${REQUESTED_PORT}" ]; then
  echo "Port ${REQUESTED_PORT} is already in use — using free port ${PORT}."
fi

# Start Ollama if it isn't already running
if ! curl -sf "${OLLAMA_URL}/api/tags" >/dev/null 2>&1; then
  echo "Starting Ollama server..."
  nohup ollama serve >/tmp/ollama-margaret.log 2>&1 &
  for _ in $(seq 1 20); do
    if curl -sf "${OLLAMA_URL}/api/tags" >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done
fi

if ! curl -sf "${OLLAMA_URL}/api/tags" >/dev/null 2>&1; then
  echo "ERROR: Could not start Ollama. Check /tmp/ollama-margaret.log"
  exit 1
fi

# Ensure custom Margaret Modelfile is built in Ollama
if [ -f "Modelfile" ] && ! ollama list 2>/dev/null | awk '{print $1}' | grep -q "^${MARGARET_MODEL}\(:latest\)\?$"; then
  echo "Building custom Ollama model '${MARGARET_MODEL}' from Modelfile..."
  ollama create "${MARGARET_MODEL}" -f Modelfile
fi

echo "=================================================="
echo "  Margaret Voice Simulation"
echo "  Persona: ${MARGARET_MODEL} (from Modelfile)"
echo "  Judge:   ${OLLAMA_MODEL}"
echo "  Local:  http://localhost:${PORT}"
echo ""
echo "  To share over HTTPS with Tailscale:"
echo "    1. sudo systemctl start tailscaled"
echo "    2. Private (tailnet): tailscale serve ${PORT}"
echo "       OR Public demo:    tailscale funnel ${PORT}"
echo "=================================================="

exec python3 -m uvicorn server:app --host 0.0.0.0 --port "${PORT}"
