#!/bin/bash
# ==============================================================================
# wechat_rpa 连接器更新脚本（M5，设计 §14 部署形态升级机制）
#
# 用途：连接器代码更新 + 重建容器（与 selkies 同 compose 项目，只重建连接器服务，
#       不触碰 selkies 容器——避免误伤微信登录态，设计 §9.2 约束）。
#
# 纪律（对齐 deploy/agent_update.sh / agent3_update.sh 既有脚本）：
#   1. 禁止以 root/sudo 运行（污染 git 凭据与仓库属主），以部署用户直接执行
#   2. .env 为唯一环境变量来源：脚本不 export 覆盖任何 WRC_* 变量，差异值
#      写服务器 .env（compose up 自动读取）；更新前做 .env 快照（仓库外，保留 10 份）
#   3. up --force-recreate 替代 down + up，最小停机窗口
#
# 用法：
#   bash wechat_rpa_connector_update.sh [远程分支名]
#     不传参数：git fetch + 当前分支 fast-track pull（无变更跳过重建）
#     传分支名：checkout -f -B 对齐 origin/<分支>
#
# 前置（一次性）：
#   - 部署目录为 aid-work-agent 仓库检出（本脚本位于 wechat_rpa_connector/deploy/）
#   - selkies 部署目录的 docker-compose.yml 已并入 wechat-rpa-connector.compose.yml
#     的 service 段（或 -f 叠加），COMPOSE_FILES 变量按实际部署调整
# ==============================================================================

set -e

# 禁 root（对齐 agent3_update.sh 头部防护）
if [ "$(id -u)" -eq 0 ]; then
    echo "错误：请勿用 sudo/root 运行本脚本（会污染 git 凭据与仓库属主）。" >&2
    echo "      请直接以部署用户执行，不要加 sudo：bash $0" >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# 仓库根 = 本脚本上两级（wechat_rpa_connector/deploy/ -> 仓库根）
REPO_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$REPO_DIR"

# compose 文件清单：selkies 部署目录的 compose + 连接器 service 段。
# SELKIES_COMPOSE_FILE 按实际部署路径调整（默认假设与仓库同级目录）。
SELKIES_COMPOSE_FILE="${SELKIES_COMPOSE_FILE:-$(dirname "$REPO_DIR")/wechat-selkies/docker-compose.yml}"
CONNECTOR_COMPOSE_FILE="$REPO_DIR/wechat_rpa_connector/deploy/wechat-rpa-connector.compose.yml"
SERVICE_NAME="${SERVICE_NAME:-wechat_rpa_connector}"
TARGET_BRANCH="${1:-}"

if [ ! -f "$CONNECTOR_COMPOSE_FILE" ]; then
    echo "错误：未找到连接器 compose 文件 $CONNECTOR_COMPOSE_FILE" >&2
    exit 1
fi

compose_cmd() {
    # 有 selkies compose 则叠加（同项目网络/卷），否则仅连接器段
    if [ -f "$SELKIES_COMPOSE_FILE" ]; then
        docker compose -f "$SELKIES_COMPOSE_FILE" -f "$CONNECTOR_COMPOSE_FILE" "$@"
    else
        echo "警告：未找到 $SELKIES_COMPOSE_FILE，仅按连接器 compose 执行" >&2
        docker compose -f "$CONNECTOR_COMPOSE_FILE" "$@"
    fi
}

# ===== [1] .env 快照（防覆盖，对齐 agent_update.sh 纪律：仓库外、保留 10 份）=====
ENV_FILE="$REPO_DIR/.env"
if [ -f "$ENV_FILE" ]; then
    SNAP_DIR="${ENV_SNAPSHOT_DIR:-$HOME/.env_snapshots_wechat_rpa}"
    mkdir -p "$SNAP_DIR"
    cp "$ENV_FILE" "$SNAP_DIR/.env.$(date +%Y%m%d_%H%M%S)"
    ls -1t "$SNAP_DIR"/.env.* 2>/dev/null | tail -n +11 | xargs -r rm -f
    echo "[1] .env 快照完成（$SNAP_DIR）"
else
    echo "[1] 未发现 .env（首次部署或全部走默认值），跳过快照"
fi

# ===== [2] 代码更新 =====
echo "[2] 拉取代码..."
git fetch --quiet origin
if [ -n "$TARGET_BRANCH" ]; then
    # 分支名白名单：拒绝 ..、尾斜杠与特殊字符（对齐 agent3_update.sh）
    if [[ ! "$TARGET_BRANCH" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]+$ ]] || [[ "$TARGET_BRANCH" == *..* ]] || [[ "$TARGET_BRANCH" == */ ]]; then
        echo "错误：非法分支名 $TARGET_BRANCH" >&2
        exit 1
    fi
    git checkout -f -B "$TARGET_BRANCH" "origin/$TARGET_BRANCH"
else
    git pull --ff-only --quiet origin "$(git rev-parse --abbrev-ref HEAD)"
fi

# 工作区若有未提交改动（如服务器本地 .env 不在仓库内，此处为代码改动），提示但不阻断
if [ -n "$(git status --porcelain -- wechat_rpa_connector/)" ]; then
    echo "警告：wechat_rpa_connector/ 存在未提交改动，将按当前工作区内容构建" >&2
fi

# ===== [3] 构建镜像（本地 build 形态；改用 registry 镜像后替换为 compose pull）=====
echo "[3] 构建连接器镜像..."
compose_cmd build "$SERVICE_NAME"

# ===== [4] 重建容器（仅连接器服务；selkies 容器不动）=====
echo "[4] 重建连接器容器（.env 由 compose 自动读取，脚本不 export）..."
compose_cmd up -d --force-recreate --no-deps "$SERVICE_NAME"

# ===== [5] 健康确认 =====
echo "[5] 容器状态："
docker ps --filter "name=$SERVICE_NAME" --format "  {{.Names}}  {{.Status}}"
echo "完成。首次启动后观察心跳：docker logs -f $SERVICE_NAME"
echo "提示：连接器 doctor 自检：docker exec $SERVICE_NAME python -m connector doctor --check-keys"
