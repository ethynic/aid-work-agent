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
#
# 用法：bash agent_update_li.sh [recreate|提交哈希]
#   recreate = 仅重建容器使修改后的 .env 生效（不拉代码、不编译前端；
#              只做 PG 连通自检 + 后端/runner 容器重建 + CPU 限制 + /tmp 权限
#              兜底 + 依赖补装）。docker restart 不会重读 env，必须 force-recreate
#              重建；重建会丢弃容器可写层里的 pip 安装，故依赖补装必须执行
#   提交哈希 = 更新到指定版本；不传 = 更新到 origin/master 最新
#
# 变更记录（2026-12-01 输出精简 + 自更新重入，对齐 agent2_update.sh 口径）：
#   a) main() 整体先解析再执行——此前 git reset --hard 更新脚本自身后，Bash 从
#      新文件的旧字节偏移继续读取，命令被错位解析，回显混行/列错位（截图事故根因）
#   b) 检出后脚本内容变化即 exec 重启自身执行新版（AID_DEPLOY_RERUN 防死循环），
#      修复「本轮仍跑 fetch 前的旧副本」导致上轮修复不生效
#   c) compose up 输出重定向到文件：成功零输出，失败才回显错误尾部；
#      支持 --progress 的引擎加 quiet（TTY 进度帧重绘是列错位的另一来源）
#   d) git fetch/reset 静默、npm 加 --loglevel=error
#   e) docker update 输出抑制、删除 /tmp ls 回显
#   f) pip 加 --disable-pip-version-check（[notice] 2 行 × 容器数），
#      目标容器清单改单行汇总（去掉逐容器 "-> 名" 行）
#   g) 分段计时（step_done），末尾打印分段耗时汇总
# ==============================================================================

set -e

main() {

# 禁止以 root/sudo 运行：root 身份的 git/写文件操作会把仓库 .git 内部文件改成
# root 属主，导致 ubuntu 后续免密 fetch 失败。脚本以 ubuntu 用户直接运行。
if [ "$(id -u)" -eq 0 ]; then
    echo "错误：请勿用 sudo/root 运行本脚本（会污染 git 凭据与仓库属主）。" >&2
    echo "      请直接以 ubuntu 用户执行，不要加 sudo：bash $0" >&2
    exit 1
fi

START_TS=$(date +%s)
LAST_TS=$START_TS
TIMING_LIST=""
step_done() {
    local NOW LBL="${1:-}"
    NOW=$(date +%s)
    echo "  [计时] 本段 $(( NOW - LAST_TS ))s / 累计 $(( NOW - START_TS ))s"
    [ -n "$LBL" ] && TIMING_LIST="${TIMING_LIST:+$TIMING_LIST + }${LBL}$(( NOW - LAST_TS ))s"
    LAST_TS=$NOW
}

# compose 支持 --progress 时静默进度输出（TTY 进度帧重绘会灌出数千行发布日志）
if sudo docker compose up --help 2>&1 | grep -q -- '--progress'; then
    COMPOSE_QUIET=(--progress quiet)
else
    COMPOSE_QUIET=()
fi

# compose 输出收口：成功时全量重定向到文件，正常路径零输出；
# 失败时回显过滤掉 swap-limit/进度噪音后的错误尾部
COMPOSE_LOG=/tmp/agent_li_compose.log
compose_up() {
    local desc="$1"; shift
    if ! sudo docker compose "${COMPOSE_QUIET[@]}" "$@" >"$COMPOSE_LOG" 2>&1; then
        echo "错误：$desc 失败，关键输出如下："
        grep -vE 'swap limit|Running [0-9]+/' "$COMPOSE_LOG" | tail -40
        return 1
    fi
}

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

# 发布脚本自更新机制：检出目标版本后若脚本自身内容已变化，exec 重启自身执行
# 新版——避免整轮发布跑在 fetch 前的旧副本上、需要手动跑两遍。
# AID_DEPLOY_RERUN=1 守卫只允许重入一次，杜绝死循环；脚本未变化不重入。
SCRIPT_PATH=$(readlink -f "$0" 2>/dev/null || printf '%s' "$0")
SCRIPT_SELF_HASH=$(sha256sum "$SCRIPT_PATH" 2>/dev/null | cut -d' ' -f1 || true)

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

# 1. 拉取代码（可选参数：目标 git 提交版本号，短哈希/长哈希/tag 均可；
#    不传则更新到 origin/master 最新）
echo "[1] 拉取代码..."
cd "$REPO_DIR"
echo "更新前版本: $(git log -1 --format='%cd %s' --date=format:'%Y-%m-%d %H:%M:%S')"
git fetch --all --quiet
if [ -n "$1" ]; then
    if ! git cat-file -e "$1^{commit}" 2>/dev/null; then
        echo "错误：仓库中不存在提交 $1（先确认已 fetch，且版本号正确）"
        exit 1
    fi
    TARGET_REF="$1"
else
    TARGET_REF="origin/master"
fi
git reset --hard --quiet "$TARGET_REF"
echo "更新后版本: $(git log -1 --format='%cd %s' --date=format:'%Y-%m-%d %H:%M:%S')"
# 自更新重入：脚本文件随本次检出变化 -> exec 新版（重入后再比较必然相同，
# 且 AID_DEPLOY_RERUN 守卫兜底，不会死循环）
NEW_SELF_HASH=$(sha256sum "$SCRIPT_PATH" 2>/dev/null | cut -d' ' -f1 || true)
if [ "${AID_DEPLOY_RERUN:-0}" != "1" ] && [ -n "$SCRIPT_SELF_HASH" ] \
   && [ "$NEW_SELF_HASH" != "$SCRIPT_SELF_HASH" ]; then
    echo "[1.2] 发布脚本已随本次更新变化，exec 重启以执行新版脚本（仅重入一次）..."
    AID_DEPLOY_RERUN=1 exec bash "$SCRIPT_PATH" "$@"
fi
find . -type d -name "__pycache__" -exec chmod -R 777 {} + 2>/dev/null || true

# 1.1 清除 Python 字节码缓存（避免旧代码运行）
find . -type f -name "*.pyc" -delete 2>/dev/null || true
find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
step_done "拉取+清缓存"

# 2. 前端依赖安装（node_modules 持久化在宿主机，增量安装；npmmirror 源）
echo "[2] 安装前端依赖..."
sudo docker run --rm \
    -v "$FRONTEND_DIR":/app \
    -v liaoyi_npm_cache:/root/.npm \
    -w /app node:22-alpine \
    sh -c "npm config set registry https://registry.npmmirror.com && npm install --no-audit --no-fund --prefer-offline --loglevel=error"
step_done "npm"

# 3. 前端校验 + 编译到 dist.new（后台执行，与后端重启并行）。
#    校验链：typecheck -> 边界检查 -> vite build -> 产物校验，任一失败都不会
#    生成 dist.new，步骤 8 的 wait 会失败并在切换前中止，前端保持旧版零空窗。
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
step_done "前端后台"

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
else
    echo "  警告：未找到 $RUNNER_OVERLAY，将仅按 docker-compose.main.yml 重建（runner 会被 --remove-orphans 删除！）"
fi
# --wait 只等主 API/background；runner 服务不带 --wait（就绪靠下方 /health 探测告警）
compose_up "后端主服务重启（api/background）" "${COMPOSE_ARGS[@]}" \
    up -d --force-recreate --remove-orphans --wait aid-agent-api aid-agent-background

# runner 服务重建使新代码生效；服务名 runner-api / runner-worker / heavy-tools
# （heavy-tools 必须一并重建：代码 bind-mount 更新后进程不重启一直跑旧模块，
#   与 243 版 agent_update.sh 变更记录 12 同款修复，2026-12-08）
if [ -f "$RUNNER_OVERLAY" ]; then
    RUNNER_SERVICES=$(sudo docker compose "${COMPOSE_ARGS[@]}" config --services 2>/dev/null \
        | grep -E '^runner|^heavy-tools' || true)
    if [ -n "$RUNNER_SERVICES" ]; then
        # shellcheck disable=SC2086
        compose_up "runner 服务重建" "${COMPOSE_ARGS[@]}" up -d --force-recreate $RUNNER_SERVICES
    else
        echo "  警告：overlay 中未找到 runner-*/heavy-tools 服务定义，未重建 runner"
    fi
    # 从主 API 容器内验证 runner-api 可达（DNS + /health），失败仅告警不阻断
    if sudo docker exec aid-agent-api python -c \
        "import urllib.request; urllib.request.urlopen('http://runner-api:8091/health', timeout=5)" \
        2>/dev/null; then
        echo "    主服务就绪（api/background Healthy），runner-api 健康检查通过"
    else
        echo "  警告：runner-api /health 不可达（渠道对话将报 RUNNER_SERVICE_UNAVAILABLE），请检查 runner 容器"
    fi
else
    echo "    主服务已就绪（api/background Healthy）"
fi
step_done "重启后端"

# 6. 施加 CPU 限制（docker compose 非 swarm 会忽略 deploy.resources；
#    内存上限已在 compose 文件用 mem_limit 声明，此处不再用 docker update 覆盖内存）
sudo docker update --cpus 2 aid-agent-api >/dev/null
sudo docker update --cpus 1 aid-agent-background >/dev/null
step_done "资源限制"

# 7. 修复容器内 /tmp 权限（运行时兜底）
if ! sudo docker exec -u root aid-agent-api chmod 1777 /tmp 2>/dev/null; then
  sudo docker exec -u root aid-agent-api mount -o remount,mode=1777 /tmp 2>/dev/null || \
      echo "  警告：/tmp 权限修复两种方式均失败，appuser 可能无法写入 /tmp"
fi
step_done "权限修复"

# ── 以下前端切换段仅在标准更新模式执行 ──
if [ "$RECREATE_ONLY" -eq 0 ]; then

# 8. 等待前端编译完成
echo "[8] 等待前端编译完成..."
if ! wait "$FRONTEND_PID"; then
  echo "  错误：前端编译失败，详见 $BUILD_LOG"
  echo "  后端已更新但前端仍为旧版本，请检查后重跑本脚本"
  exit 1
fi
step_done "等待前端"

# 9. 原子切换 dist（同一文件系统内两步 mv，切换瞬间旧→新；nginx 走 /index.html 兜底）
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
step_done "dist切换"

fi  # 结束：标准更新模式专属段（前端切换）

# 10. 增量安装 requirements.txt 中新增的依赖（快速更新脚本不重建镜像）
#     两种模式都必须执行：recreate 同样会 --force-recreate，丢弃容器可写层里的
#     既有安装；标准模式还可能引入新依赖。必须对本 compose project 内所有同镜像
#     容器逐个安装（docker exec 的安装只落在单容器可写层，2026-11-20 事故）。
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
echo "    目标 $(echo $PIP_CONTAINERS | wc -w) 个容器（并发 4）: $(echo $PIP_CONTAINERS | tr '\n' ' ')"
PIP_TMPDIR=$(mktemp -d)
PIP_RUNNING=0
for c in $PIP_CONTAINERS; do
    # 并发安装的输出重定向到各自日志文件：并发 docker exec 共享 tty 直写会与主循环
    # 回显交错混写（仅显示问题，安装不受影响）；--disable-pip-version-check 去掉
    # 每次 2 行的 [notice] 升级提示
    ( sudo docker exec -u root "$c" \
          pip install --no-cache-dir -r /app/requirements.txt \
          -i https://mirrors.cloud.tencent.com/pypi/simple \
          --quiet --disable-pip-version-check > "$PIP_TMPDIR/$c.log" 2>&1 \
          || echo "$c" >> "$PIP_TMPDIR/failed" ) &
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
fi
rm -rf "$PIP_TMPDIR"
step_done "依赖安装"

echo ""
echo "=========================================="
if [ "$RECREATE_ONLY" -eq 1 ]; then
echo "  容器重建完成（.env 已生效，代码未更新）"
else
echo "  更新完成！"
fi
ELAPSED=$(( $(date +%s) - START_TS ))
echo "总耗时: $(( ELAPSED / 60 )) 分 $(( ELAPSED % 60 )) 秒"
echo "分段耗时: $TIMING_LIST | 总计 ${ELAPSED}s"

}

{ main "$@"; exit $?; }
