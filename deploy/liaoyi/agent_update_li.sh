#!/bin/bash

# ==============================================================================
# AI 数字员工系统 - 快速更新脚本【聊易私有云适配版】
# 服务器：agent.0635easy.com（47.104.107.85），用户 ubuntu，仓库根 /var/www/agent/app
# 与诺度版（deploy/agent_update_nd.sh）的差异：
#   1. 运行用户 ubuntu；git 访问走 SSH 只读部署密钥 /home/ubuntu/.ssh/codex_readonly
#      （core.sshCommand 仓库级配置），无 .git-credentials（凭据自愈段改为密钥自检）
#   2. compose 为 docker-compose.main.yml + deploy/liaoyi/docker-compose.agent-runner.yml
#      overlay（worker 2.5g 专用裸机版）；不能探测仓库根级 docker-compose.agent-runner.yml
#      —— 那是 243 版 overlay，内存配置不同
#   3. npm 缓存卷名 liaoyi_npm_cache
#   4. aid-postgres 在独立 compose 项目（/var/www/agent/postgres），本脚本不触碰
# 其余流程（dist.new 原子切换、前后端并行、/tmp 修复、增量 pip、发布前 PG 连通自检）
# 与诺度/243 版保持一致。
#
# 用法：bash agent_update_li.sh [recreate|提交哈希]
#   recreate = 仅重建容器使修改后的 .env 生效（不拉代码、不编译前端；
#              只做 PG 连通自检 + 后端/runner 容器重建 + CPU 限制 + /tmp 权限
#              兜底 + 依赖补装）。docker restart 不会重读 env，必须 force-recreate
#              重建；重建会丢弃容器可写层里的 pip 安装，故依赖补装必须执行
#   提交哈希 = 更新到指定版本；不传 = 更新到 origin/master 最新
# ==============================================================================

# 禁止以 root/sudo 运行：root 身份的 git/写文件操作会把仓库 .git 内部文件改成
# root 属主，导致 ubuntu 后续免密 fetch 失败。脚本以 ubuntu 用户直接运行。
if [ "$(id -u)" -eq 0 ]; then
    echo "错误：请勿用 sudo/root 运行本脚本（会污染 git 凭据与仓库属主）。" >&2
    echo "      请直接以 ubuntu 用户执行，不要加 sudo：bash $0" >&2
    exit 1
fi

set -e

START_TS=$(date +%s)

echo "=========================================="
echo "  AI 数字员工系统 - 快速更新（聊易私有云）"
echo "=========================================="

# 模式参数：recreate = 仅重建容器使 .env 生效（不拉代码、不编译前端）
RECREATE_ONLY=0
if [ "${1:-}" = "recreate" ]; then
    RECREATE_ONLY=1
    echo "[模式] recreate：仅重建容器使 .env 生效（跳过拉代码/前端编译/依赖安装）"
fi

REPO_DIR="/var/www/agent/app"
FRONTEND_DIR="$REPO_DIR/frontend"
DIST_DIR="$FRONTEND_DIR/dist"
BUILD_LOG="$REPO_DIR/log/frontend-build.log"
RUN_USER="ubuntu"
SSH_KEY="/home/ubuntu/.ssh/codex_readonly"

# 配置 Git 安全目录（避免所有权检查错误）
git config --global --add safe.directory "$REPO_DIR" 2>/dev/null || true

# ── 以下拉代码/前端编译段仅在标准更新模式执行（recreate 模式跳到第 4.5 步）──
if [ "$RECREATE_ONLY" -eq 0 ]; then

# 0. 自检 SSH 只读部署密钥（本环境 git 走 SSH，无 .git-credentials）
if [ ! -f "$SSH_KEY" ] || [ "$(stat -c %a "$SSH_KEY" 2>/dev/null)" != "600" ]; then
    echo "错误：$SSH_KEY 缺失或权限非 600，git fetch 将失败。请先修复（chmod 600）。"
    exit 1
fi
if ! git -C "$REPO_DIR" config core.sshCommand | grep -q codex_readonly; then
    echo "  修复 core.sshCommand..."
    git -C "$REPO_DIR" config core.sshCommand \
        "ssh -i $SSH_KEY -o BatchMode=yes -o StrictHostKeyChecking=accept-new"
fi

# 0.5 .env 快照（防覆盖：诺度 2026-10-22 .env 客户 key 覆盖丢失事故。
#    快照存仓库外目录，git 操作不波及；保留最近 10 份；.env 缺失直接中止，
#    防止把更新发到未初始化环境）
ENV_SNAPSHOT_DIR="$(dirname "$REPO_DIR")/env_snapshots"
if [ ! -f "$REPO_DIR/.env" ]; then
    echo "错误：$REPO_DIR/.env 不存在，中止更新（环境未初始化？）。"
    exit 1
fi
mkdir -p "$ENV_SNAPSHOT_DIR"
cp "$REPO_DIR/.env" "$ENV_SNAPSHOT_DIR/.env_$(date +%Y%m%d_%H%M%S)"
ls -1t "$ENV_SNAPSHOT_DIR"/.env_* 2>/dev/null | tail -n +11 | xargs -r rm -f
echo "[0.5] .env 已快照到 $ENV_SNAPSHOT_DIR（保留最近 10 份）"

# 1. 拉取代码（可选参数：目标 git 提交版本号，短哈希/长哈希/tag 均可；
#    不传则更新到 origin/master 最新）
echo "[1] 拉取代码..."
cd "$REPO_DIR"
OLD_HEAD=$(git rev-parse HEAD)
echo "更新前版本: $(git log -1 --format='%cd %s' --date=format:'%Y-%m-%d %H:%M:%S')"
git fetch --all
if [ -n "$1" ]; then
    if ! git cat-file -e "$1^{commit}" 2>/dev/null; then
        echo "错误：仓库中不存在提交 $1（先确认已 fetch，且版本号正确）"
        exit 1
    fi
    TARGET_REF="$1"
else
    TARGET_REF="origin/master"
fi
git reset --hard "$TARGET_REF"
echo "更新后版本: $(git log -1 --format='%cd %s' --date=format:'%Y-%m-%d %H:%M:%S')"
NEW_HEAD=$(git rev-parse HEAD)
find . -type d -name "__pycache__" -exec chmod -R 777 {} + 2>/dev/null || true

# 1.1 清除 Python 字节码缓存（避免旧代码运行）
echo "[1.1] 清除 Python .pyc 缓存..."
find . -type f -name "*.pyc" -delete 2>/dev/null || true
find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true

# 2. 前端依赖安装（node_modules 持久化在宿主机，增量安装；npmmirror 源）
echo "[2] 安装前端依赖..."
sudo docker run --rm \
    -v "$FRONTEND_DIR":/app \
    -v liaoyi_npm_cache:/root/.npm \
    -w /app node:22-alpine \
    sh -c "npm config set registry https://registry.npmmirror.com && npm install --no-audit --no-fund --prefer-offline"

# 3. 前端校验 + 编译到 dist.new（后台执行，与后端重启并行）。
#    2026-11-24 优化：typecheck/边界检查原本串行卡在后端重启之前（约 2 分钟）。
#    它们不产出 dist、不影响 nginx，只需在 dist 原子切换（步骤 9）前通过即可，
#    故移入后台校验链与后端重启并行，省约 2 分钟。
#    校验链：typecheck -> 边界检查 -> vite build -> 产物校验，任一失败都不会
#    生成 dist.new，步骤 8 的 wait 会失败并在切换前中止，前端保持旧版零空窗。
#    代价：类型/边界错误时后端已重启（多一次服务重启），属可接受取舍。
#    旧 dist 一直保留到原子切换，编译期间前端零空窗。
echo "[3] 前端校验 + 编译 dist.new（后台，与后端重启并行）..."
sudo rm -rf "$DIST_DIR.new"
mkdir -p "$(dirname "$BUILD_LOG")"
(
  sudo docker run --rm -v "$FRONTEND_DIR":/app -w /app node:22-alpine npm run typecheck \
  && sudo docker run --rm -v "$FRONTEND_DIR":/app -w /app node:22-alpine \
      node scripts/check-dependency-boundaries.mjs --scope=web \
  && sudo docker run --rm -v "$FRONTEND_DIR":/app -w /app node:22-alpine \
      sh -c "npm config set registry https://registry.npmmirror.com && npx vite build --outDir dist.new" \
  && sudo docker run --rm -v "$FRONTEND_DIR":/app -w /app node:22-alpine \
      node scripts/verify-web-build.mjs /app/dist.new
) > "$BUILD_LOG" 2>&1 &
FRONTEND_PID=$!

fi  # 结束：标准更新模式专属段（SSH 自检/快照/拉代码/前端编译）

# 4.5 发布前自检：容器间数据库连通性（诺度 2026-10-23 事故教训）。
#    服务器重启后 dockerd 偶发未能编程 iptables，容器访问 postgres:5432 全超时
#    ——此时重建 aid-agent-api 必然起不来，全站 404。
echo "[4.5] 发布前自检：容器间数据库连通性..."
if sudo docker ps --format '{{.Names}}' | grep -qx 'aid-agent-api'; then
    if ! sudo docker exec aid-agent-api python -c "
import os, sys, psycopg2
try:
    psycopg2.connect(os.environ['DATABASE_URL'], connect_timeout=5).close()
except Exception as e:
    print(f'PG 连接失败: {e}', file=sys.stderr)
    sys.exit(1)
"; then
        echo "错误：容器内无法连接 PostgreSQL（典型原因：服务器重启后 docker iptables 规则丢失）。" >&2
        echo "  修复：sudo systemctl restart docker（重建 iptables 并自动拉起容器），完成后重跑本脚本。" >&2
        sudo kill "$FRONTEND_PID" 2>/dev/null || true
        exit 1
    fi
    echo "    PG 连通性正常"
else
    echo "  警告：aid-agent-api 容器未运行，跳过连通性自检（首次部署或服务未启动？）"
fi

# 5. 后端重启（与前端编译并行）
#    显式列出 api/background 两个服务，避免连 redis 一起重建造成 ~10s 不可用窗口；
#    runner overlay 固定取 deploy/liaoyi/ 版本（仓库根级同名文件是 243 版，勿用），
#    不叠加会被 --remove-orphans 把 runner-api/runner-worker/runner-monitor 删掉
echo "[5] 重启后端服务..."
RUNNER_OVERLAY="deploy/liaoyi/docker-compose.agent-runner.yml"
COMPOSE_ARGS=(-f docker-compose.main.yml)
if [ -f "$RUNNER_OVERLAY" ]; then
    COMPOSE_ARGS+=(-f "$RUNNER_OVERLAY")
    echo "    已叠加 $RUNNER_OVERLAY"
else
    echo "  警告：未找到 $RUNNER_OVERLAY，将仅按 docker-compose.main.yml 重建（runner 会被 --remove-orphans 删除！）"
fi
# --progress plain：禁用 tty 动态进度（\r/ANSI 清行），避免与其它输出混写后回显列错位
sudo docker compose --progress plain "${COMPOSE_ARGS[@]}" up -d --force-recreate --remove-orphans --wait \
    aid-agent-api aid-agent-background

# runner 服务重建使新代码生效；服务名 runner-api / runner-worker
if [ -f "$RUNNER_OVERLAY" ]; then
    RUNNER_SERVICES=$(sudo docker compose "${COMPOSE_ARGS[@]}" config --services 2>/dev/null \
        | grep -E '^runner' || true)
    if [ -n "$RUNNER_SERVICES" ]; then
        # shellcheck disable=SC2086
        sudo docker compose --progress plain "${COMPOSE_ARGS[@]}" up -d --force-recreate $RUNNER_SERVICES
        echo "    runner 服务已重建: $(echo $RUNNER_SERVICES | tr '\n' ' ')"
    else
        echo "  警告：overlay 中未找到 runner-* 服务定义，未重建 runner"
    fi
    # 从主 API 容器内验证 runner-api 可达（DNS + /health），失败仅告警不阻断
    if sudo docker exec aid-agent-api python -c \
        "import urllib.request; urllib.request.urlopen('http://runner-api:8091/health', timeout=5)" \
        2>/dev/null; then
        echo "    runner-api 健康检查通过"
    else
        echo "  警告：runner-api /health 不可达（渠道对话将报 RUNNER_SERVICE_UNAVAILABLE），请检查 runner 容器"
    fi
fi

# 6. 施加 CPU 限制（docker compose 非 swarm 会忽略 deploy.resources；
#    内存上限已在 compose 文件用 mem_limit 声明，此处不再用 docker update 覆盖内存）
echo "[6] 施加容器 CPU 限制..."
sudo docker update --cpus 2 aid-agent-api
sudo docker update --cpus 1 aid-agent-background

# 7. 修复容器内 /tmp 权限（运行时兜底）
echo "[7] 修复容器 /tmp 权限..."
if ! sudo docker exec -u root aid-agent-api chmod 1777 /tmp 2>/dev/null; then
  echo "  chmod 失败，尝试 mount remount..."
  sudo docker exec -u root aid-agent-api mount -o remount,mode=1777 /tmp 2>/dev/null || \
      echo "  警告：两种方式均失败，appuser 可能无法写入 /tmp"
fi
sudo docker exec -u root aid-agent-api ls -ld /tmp || true

# ── 以下前端切换段仅在标准更新模式执行 ──
if [ "$RECREATE_ONLY" -eq 0 ]; then

# 8. 等待前端编译完成
echo "[8] 等待前端编译完成..."
if ! wait "$FRONTEND_PID"; then
  echo "  错误：前端编译失败，详见 $BUILD_LOG"
  echo "  后端已更新但前端仍为旧版本，请检查后重跑本脚本"
  exit 1
fi

# 9. 原子切换 dist（同一文件系统内两步 mv，切换瞬间旧→新；nginx 走 /index.html 兜底）
echo "[9] 原子切换前端 dist..."
sudo rm -rf "$DIST_DIR.old"
[ -d "$DIST_DIR" ] && sudo mv "$DIST_DIR" "$DIST_DIR.old"
sudo mv "$DIST_DIR.new" "$DIST_DIR"
# 保留企微可信域名校验文件：企微不定期复核，文件丢失会导致可信域名回退为待审核
sudo ls "$DIST_DIR.old"/WW_verify_*.txt >/dev/null 2>&1 && \
    sudo cp "$DIST_DIR.old"/WW_verify_*.txt "$DIST_DIR"/
sudo rm -rf "$DIST_DIR.old"
# dist 由 root 容器创建，属主为 root；恢复为 ubuntu，避免 root 属主文件干扰后续 git 更新
sudo chown -R "$RUN_USER:$RUN_USER" "$DIST_DIR"
sudo chmod 777 "$DIST_DIR" # dist 目录需要 777 权限，否则无法ftp上传微信验证文件

fi  # 结束：标准更新模式专属段（前端切换）

# 10. 增量安装 requirements.txt 中新增的依赖（快速更新脚本不重建镜像）
#     两种模式都必须执行：recreate 同样会 --force-recreate，丢弃容器可写层里的
#     既有安装；标准模式还可能引入新依赖。
#     注意：api/background/runner-api/runner-worker/heavy-tools/runner-monitor 共用
#     同一镜像，docker exec 的安装只落在单个容器的可写层，其它容器不会继承；
#     因此必须对本 compose project 内所有同镜像容器逐个安装，否则 Runner 侧
#     运行时 import 新依赖直接失败（2026-11-20 事故：仅主 API 装了 rfc8785，
#     Runner worker 全部缺包）。彻底解法仍是定期重建镜像，把依赖固化进镜像层。
echo "[10] 增量安装新增依赖（本项目全部同镜像容器）..."
# 本项目 compose 为 docker-compose.main.yml + liaoyi overlay；project 名以主 API 容器标签为准
PIP_PROJECT=$(sudo docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' aid-agent-api 2>/dev/null || true)
[ -z "$PIP_PROJECT" ] && PIP_PROJECT="${PWD##*/}"
PIP_CONTAINERS=$(sudo docker ps --filter "label=com.docker.compose.project=$PIP_PROJECT" \
    --format '{{.Image}} {{.Names}}' | awk '$1 == "aid-agent-api:latest" {print $2}')
if [ -z "$PIP_CONTAINERS" ]; then
    echo "  警告：未匹配到同镜像容器，退回仅安装 aid-agent-api"
    PIP_CONTAINERS="aid-agent-api"
fi
PIP_TMPDIR=$(mktemp -d)
PIP_RUNNING=0
for c in $PIP_CONTAINERS; do
    echo "    -> $c"
    # 并发安装的输出重定向到各自日志文件：4 个 docker exec 共享 tty 直写会与
    # 主循环回显交错，pip [notice] 等行混写导致回显列错位（仅显示问题，安装不受影响）
    ( sudo docker exec -u root "$c" \
          pip install --no-cache-dir -r /app/requirements.txt \
          -i https://mirrors.cloud.tencent.com/pypi/simple \
          --quiet > "$PIP_TMPDIR/$c.log" 2>&1 || echo "$c" >> "$PIP_TMPDIR/failed" ) &
    PIP_RUNNING=$((PIP_RUNNING + 1))
    # 限制并发 4 个：多副本同时跑 pip 的内存峰值偏高
    if [ "$PIP_RUNNING" -ge 4 ]; then
        wait -n || true
        PIP_RUNNING=$((PIP_RUNNING - 1))
    fi
done
wait || true
if [ -s "$PIP_TMPDIR/failed" ]; then
    echo "  警告：以下容器依赖安装失败，对应功能可能不可用：$(tr '\n' ' ' < "$PIP_TMPDIR/failed")"
    for c in $(cat "$PIP_TMPDIR/failed"); do
        echo "  ---- $c pip 日志末尾 ----"
        tail -n 5 "$PIP_TMPDIR/$c.log" 2>/dev/null || true
    done
else
    echo "    全部容器依赖安装完成"
fi
rm -rf "$PIP_TMPDIR"

echo ""
echo "=========================================="
if [ "$RECREATE_ONLY" -eq 1 ]; then
echo "  容器重建完成（.env 已生效，代码未更新）"
else
echo "  更新完成！"
fi
echo "=========================================="
ELAPSED=$(( $(date +%s) - START_TS ))
echo "总耗时: $(( ELAPSED / 60 )) 分 $(( ELAPSED % 60 )) 秒"
