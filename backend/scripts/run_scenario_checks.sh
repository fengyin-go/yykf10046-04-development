#!/usr/bin/env bash
# 一键执行词表归因四条验收场景：临时库启动后端 → 运行 HTTP 核对脚本 → 关闭服务。
# 用法：backend/scripts/run_scenario_checks.sh [端口]
set -euo pipefail
cd "$(dirname "$0")/.."

PORT="${1:-8011}"
DB="$(mktemp -d)/attr-scenario.sqlite3"
PY="${PYTHON:-./.venv/bin/python}"
[ -x "$PY" ] || PY="python3"

echo "[run] 临时数据库：$DB"
WORKBENCH_DB="$DB" PYTHONPATH="$PWD" "$PY" -m uvicorn app.main:app \
  --host 127.0.0.1 --port "$PORT" >"/tmp/attr-scenario-${PORT}.log" 2>&1 &
SRV=$!
trap 'kill "$SRV" 2>/dev/null || true' EXIT

for _ in $(seq 1 80); do
  if "$PY" - "$PORT" <<'PYCHECK'
import sys, urllib.request
port = sys.argv[1]
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as r:
        sys.exit(0 if r.status == 200 else 1)
except Exception:
    sys.exit(1)
PYCHECK
  then break; fi
  sleep 0.5
done

"$PY" scripts/verify_attribution_flow.py "http://127.0.0.1:${PORT}"
