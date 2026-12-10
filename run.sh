#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
.venv/bin/uvicorn aquamind.server:app --host 127.0.0.1 --port 8000
