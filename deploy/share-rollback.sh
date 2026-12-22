#!/bin/bash
# 在服务器本机运行：bash share-rollback.sh [--dry-run] 部署备份目录 应用配置备份目录
set -eu
exec /usr/bin/python3 -B "$(dirname "$0")/share_rollback.py" "$@"
