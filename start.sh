#!/usr/bin/env bash
# One command: install what's missing, build the UI, start the app on http://localhost:8000
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d .venv ]; then
  uv venv -q .venv --python 3.12
  uv pip install -q --python .venv/bin/python anthropic fastapi "uvicorn[standard]" httpx python-dotenv
fi
if [ ! -d web/node_modules ]; then (cd web && npm install --silent); fi
(cd web && npm run build --silent)

PORT="${PORT:-8000}"
echo "Hiring Signal Agent → http://localhost:$PORT"
exec .venv/bin/uvicorn server:app --port "$PORT"
