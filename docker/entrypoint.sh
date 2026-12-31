#!/bin/sh
# 入口脚本：按 PUID/PGID 调整运行用户，只对顶层目录 chown（避免大目录卡启动）。
# 目录名一律读环境变量（与 app/config.py 的默认值保持一致），不在这里写死。
set -eu

PUID="${PUID:-1000}"
PGID="${PGID:-1000}"

DATA_DIR="${APP_DATA_DIR:-/data}"
MOUNT_ROOT="${APP_MOUNT_ROOT:-/data/mount}"
# 三个受管目录（相对挂载根）：待整理 / 软件库 / .appmanager
INBOX_DIR="${APP_INBOX_DIR:-待整理}"
LIBRARY_DIR="${APP_LIBRARY_DIR:-软件库}"
INTERNAL_DIR="${APP_INTERNAL_DIR:-.appmanager}"

if [ "$(id -u)" = "0" ]; then
    if [ "$(id -g appuser)" != "$PGID" ]; then
        groupmod -o -g "$PGID" appuser 2>/dev/null || true
    fi
    if [ "$(id -u appuser)" != "$PUID" ]; then
        usermod -o -u "$PUID" appuser 2>/dev/null || true
    fi

    # 程序数据目录：db（含 backup）/ tmp / icons
    mkdir -p "$DATA_DIR/db" "$DATA_DIR/tmp" "$DATA_DIR/icons"
    # 受管目录：只在挂载存在时创建（挂载根不存在说明用户没挂 /data/mount）
    if [ -d "$MOUNT_ROOT" ]; then
        mkdir -p "$MOUNT_ROOT/$INBOX_DIR" "$MOUNT_ROOT/$LIBRARY_DIR" "$MOUNT_ROOT/$INTERNAL_DIR"
        for dir in "$MOUNT_ROOT" "$MOUNT_ROOT/$INBOX_DIR" "$MOUNT_ROOT/$LIBRARY_DIR" "$MOUNT_ROOT/$INTERNAL_DIR"; do
            [ -d "$dir" ] && chown "$PUID:$PGID" "$dir" 2>/dev/null || true
        done
    else
        echo "警告：$MOUNT_ROOT 未挂载，扫描与整理功能不可用（浏览与设置仍可用）" >&2
    fi

    for dir in "$DATA_DIR" "$DATA_DIR/db" "$DATA_DIR/tmp" "$DATA_DIR/icons"; do
        [ -d "$dir" ] && chown "$PUID:$PGID" "$dir" 2>/dev/null || true
    done

    exec gosu "$PUID:$PGID" "$@"
fi

exec "$@"
