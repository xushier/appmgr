#!/bin/sh
# 入口脚本：按 PUID/PGID 调整运行用户，只对顶层目录 chown（避免大目录卡启动）。
set -eu

PUID="${PUID:-1000}"
PGID="${PGID:-1000}"

if [ "$(id -u)" = "0" ]; then
    if [ "$(id -g appuser)" != "$PGID" ]; then
        groupmod -o -g "$PGID" appuser 2>/dev/null || true
    fi
    if [ "$(id -u appuser)" != "$PUID" ]; then
        usermod -o -u "$PUID" appuser 2>/dev/null || true
    fi

    mkdir -p /data/db /data/tmp /data/icons /data/meta \
             /data/mount/inbox /data/mount/Z /data/mount/.appmanager
    for dir in /data /data/db /data/tmp /data/icons /data/meta; do
        [ -d "$dir" ] && chown "$PUID:$PGID" "$dir" 2>/dev/null || true
    done
    if [ -d /data/mount ]; then
        for dir in /data/mount /data/mount/inbox /data/mount/Z /data/mount/.appmanager; do
            [ -d "$dir" ] && chown "$PUID:$PGID" "$dir" 2>/dev/null || true
        done
    else
        echo "警告：$APP_MOUNT_ROOT 未挂载，扫描与整理功能不可用（浏览与设置仍可用）" >&2
    fi

    exec gosu "$PUID:$PGID" "$@"
fi

exec "$@"