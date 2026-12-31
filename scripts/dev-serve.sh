#!/bin/sh
# 本地演示启动脚本（开发用，不进镜像）
set -eu
cd "$(dirname "$0")/.."
PID=$(powershell -NoProfile -Command "(Get-NetTCPConnection -LocalPort 8077 -State Listen).OwningProcess" 2>/dev/null | tr -d '\r' || true)
if [ -n "${PID:-}" ]; then taskkill //F //PID "$PID" >/dev/null 2>&1 || true; sleep 3; fi
rm -rf .demo/data .demo/mount/Z .demo/mount/.appmanager .demo/mount/software .demo/mount/inbox
mkdir -p .demo/data .demo/mount/Z .demo/mount/software .demo/mount/inbox
export APP_DATA_DIR="$PWD/.demo/data"
export APP_MOUNT_ROOT="$PWD/.demo/mount"
export APP_SECRET_KEY="demo-secret-key-0123456789abcdefghij"
export APP_SEVEN_ZIP_BIN="$PWD/frontend/node_modules/7zip-bin-full/win/x64/7z.exe"
nohup python -m uvicorn app.asgi:app --host 127.0.0.1 --port 8077 > .demo/server.log 2>&1 &
sleep 10
curl -s -o /dev/null -w "server:%{http_code}\n" http://127.0.0.1:8077/api/setup/status