#!/usr/bin/env bash
# keytrap 编译脚本（本地/非 Dockerfile 场景使用；Docker 构建已内置 gcc 编译）
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
gcc -O2 -o "${DIR}/vendor/keytrap" "${DIR}/vendor/keytrap.c"
echo "编译完成: ${DIR}/vendor/keytrap"
