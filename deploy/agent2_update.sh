#!/bin/bash

# 先解析完整函数体，避免检出目标版本覆盖本脚本后，Bash 从新文件的旧偏移继续读取。
main() {
# 参数必须在身份检查、Git 配置和凭据修复之前验证。
DEPLOY_BRANCH="master"
BRANCH_SET=false
SHOW_HELP=false
while [ "$#" -gt 0 ]; do
    case "$1" in
        --branch)
            if [ "$BRANCH_SET" = true ] || [ "$#" -lt 2 ] || [ -z "$2" ] || [[ "$2" == -* ]]; then
                echo "错误：--branch 只能指定一次，且必须提供 origin 分支名。" >&2
                return 1
            fi
            DEPLOY_BRANCH="$2"
            BRANCH_SET=true
            shift 2
            ;;
        --help|-h)
            SHOW_HELP=true
            shift
            ;;
        *)
            echo "错误：未知参数：$1。使用 --help 查看用法。" >&2
            return 1
            ;;
    esac
done
if [[ "$DEPLOY_BRANCH" == refs/* ]] || ! git check-ref-format --branch "$DEPLOY_BRANCH" >/dev/null 2>&1 \
   || ! git check-ref-format "refs/heads/$DEPLOY_BRANCH" >/dev/null 2>&1; then
    echo "错误：请提供合法的 origin 分支名，不接受 tag、SHA 或完整 ref。" >&2
    return 1
fi
if [ "$SHOW_HELP" = true ]; then
    echo "用法：bash $0 [--branch <origin分支名>] [--help]"
    echo "默认发布 origin/master；例如 --branch feature/ask-user-question-card。"
    return 0
fi

# 禁止以 root/sudo 运行（2026-10-19 事故防护）：
# sudo 会保留 HOME=/home/ubuntu，root 身份的 git/写文件操作还会把仓库 .git 内部
# 文件改成 root 属主，导致 ubuntu 后续免密 fetch 失败、git 反复索要密码。
# 本脚本设计为以 ubuntu 用户直接运行（需要提权处已自带 sudo，ubuntu 已配 NOPASSWD）。
if [ "$(id -u)" -eq 0 ]; then
    echo "错误：请勿用 sudo/root 运行本脚本（会污染 git 凭据与仓库属主）。" >&2
    echo "      请直接以 ubuntu 用户执行，不要加 sudo：bash $0" >&2
    exit 1
fi

# ==============================================================================
# AI 数字员工系统（测试环境 agent2）- 快速更新脚本（不重建 Docker 镜像）
# 用途: 仅更新代码，快速重启服务
# ==============================================================================
# 变更记录：
#   1. 前端编译输出到 dist.new，编译期间 nginx 继续服务旧 dist，build 完成后
#      原子切换（两步 mv），消除原「rm -rf dist/* → npm run build」造成的 ~30s 前端空窗
#   2. 前端编译（后台）与后端重启（up）并行，总停机时间 ≈ 后端重启耗时
#   3. 用 up --force-recreate --remove-orphans 替代 down + up，省去全停窗口
#   4. up 后用 docker update 施加 cgroup 资源限制（compose 非 swarm 会忽略
#      deploy.resources，资源值在脚本内维护，为唯一来源）
#   5. npm install 挂命名卷缓存
#      并加 --no-audit --prefer-offline，消除全新容器重拉包元数据导致的数分钟卡顿
#   6. 原子切换后把 dist 属主恢复为 ubuntu（node 容器以 root 编译，产物属主为 root）
#   7. 新增 Node PPT 渲染器构建步骤：renderer-node 的 node_modules/dist 是
#      gitignore 覆盖的 untracked 构建产物（git reset --hard 不会删除），用
#      node:22-alpine 侧车容器 npm ci + tsc 构建，产物留在宿主机挂载目录，
#      容器内 node 直接执行；dist 比 package-lock 新且依赖齐全时跳过构建
#   8. 新增 git 凭据自愈：.git-credentials 两次被 root 身份的 git/写文件操作
#      覆盖属主为 root（600），ubuntu 读不到导致 git fetch 交互索要密码、
#      脚本 set -e 直接失败（2026-10-14 事故）。fetch 前检测属主/可读性异常
#      即从 /root/.git-credentials.bak（root:root 600 备份件，防连带被改）
#      恢复内容并 chown 回 ubuntu；凭据本体不入 git 仓库
#      （2026-10-19 加固：内容被清空为 0 字节时属主仍可能是 ubuntu，仅查属主会
#       漏判，改为同时检查 codeup 凭据是否存在，缺失即从备份件恢复）
#   9. 2026-11-14 修正 [8] 步 worker 容器匹配模式：池路由退役（B1）后 worker
#      按 Compose 副本序号命名 agent2-runner-worker-1..N，旧 general/light
#      模式匹配不到导致 TMPDIR 权限修复被跳过（2026-11-13 部署手工兜底）；
#      heavy-tools 纳入同一兜底循环
#  10. 2026-11-20 [11] 步增量依赖安装由「仅主 API 容器」改为「本 compose project
#      内全部同镜像容器」（api/background/runner-api/worker/heavy-tools/monitor）：
#      docker exec 的 pip 安装只落在单容器可写层，Runner 不继承主 API 的安装，
#      导致 rfc8785 仅主 API 有、4 个 worker 全缺
#  11. 2026-11-26 三项调整：
#      a) 等待语义对齐生产（agent_update.sh）：--wait 只等主 API/background，
#         runner 服务（runner-api/worker/monitor/heavy-tools）单独 up
#         --force-recreate 不阻塞等待健康，发布后仅对 runner-api 做 /health 探测
#         （失败仅告警）。此前 --wait 全量等待把 runner-monitor（start_period 4m）
#         等 healthcheck 串进发布总时长，发布耗时比生产多 1.5 分钟
#      b) 删除 Node PPT 渲染器构建步骤：dist/render.js 是 untracked 构建产物，
#         渲染器源码（src/tools/ppt/renderer-node/src/*.ts 或 package-lock.json）
#         变更时需手工重建，命令见 git 历史中本步骤原实现（npm ci + npm run build）
#      c) 新增分段计时：每步结束打印「本段/累计」耗时，定位发布慢的环节
#  12. 2026-11-26 两项调整：
#      a) compose up 加 --progress quiet（版本探测兼容旧引擎）：TTY 进度帧重绘
#         重定向时会灌出数千行发布日志
#      b) pip 依赖安装转后台（[7.5]）与前端编译等待并行：两段互不依赖，
#         总时长取 max(前端等待, pip) 而非相加；失败仍汇总告警
#      c) 前端校验链拆双通道并行：typecheck/边界检查（门禁）与 vite build/
#         产物校验（产出 dist.new）互不依赖，墙钟时间取 max(两通道)，
#         两通道都通过才切换 dist，门禁不放松
#      d) 脚本自更新重入：检出后脚本内容变化即 exec 重启自身执行新版
#         （AID_DEPLOY_RERUN=1 守卫防死循环），发布不再需要手动跑两遍
#  13. 2026-11-27 输出精简（正常路径 ≤60 行）：
#      a) compose up 输出重定向到文件，成功不打进度、失败才回显错误尾部——
#         不依赖 --progress（旧引擎探测失败时 TTY 进度帧会灌出千余行日志）
#      b) git fetch/checkout 静默（版本行已自打）、npm 加 --loglevel=error
#      c) docker update 输出抑制（成功回显容器名）、删除 /tmp ls 回显
#      d) pip 加 --disable-pip-version-check（[notice] 升级提示每次 2 行×9 容器）
#      e) pip 目标容器清单改单行汇总（去掉逐容器 "-> 名" 行）
#  14. 2026-12-10 pip 并发 4→2：254 发布窗口内存峰值撞车（vite/typecheck/pip/后端
#      .pyc 冷启动编译叠加，7.5GB 内存触发 swap 颠簸，发布 90s→248s；空闲实测
#      vite build 48s 证明非代码问题），削 pip 并发 ~500MB 峰值。配套服务器侧：
#      agent3 开发容器暂停、root crontab 04:30 清 swap（/usr/local/bin/clear_swap.sh）
#  15. 2026-12-10 发布提速定版（当日 90s→236-272s 排查结论：page cache 冷读 +
#      内存超卖，脚本与代码无问题；预热缓存后同日同代码实测恢复 90s）：
#      a) [1.1] 删除全量 .pyc 清理：git checkout 已更新文件 mtime，Python 按
#         mtime+size 自动失效旧字节码，语义等价；全量清理迫使 7 个容器每次
#         发布冷启动全量重编译 1133 个 .py，冷缓存下贡献约 40s（86s→46s 实测）。
#         原 [1.1] 改为预热 node_modules/frontend/src 后端 src 到 page cache，
#         消除发布窗口（双前端 lane + 容器冷启动 + pip 并发）的磁盘冷读
#      b) 前端 typecheck 增量化：tsconfig.web.json 开 incremental（vue-tsc 2.x
#         实测 39s→14s），tsbuildinfo 落 frontend/ 并入 .gitignore
# ==============================================================================

set -e

START_TS=$(date +%s)
LAST_TS=$START_TS
TIMING_LIST=""
step_done() {
    local NOW LBL="${1:-}"
    NOW=$(date +%s)
    echo "  [计时] 本段 $(( NOW - LAST_TS ))s / 累计 $(( NOW - START_TS ))s"
    # 无标签调用（理论不存在，兜底）只计时不进汇总
    [ -n "$LBL" ] && TIMING_LIST="${TIMING_LIST:+$TIMING_LIST + }${LBL}$(( NOW - LAST_TS ))s"
    LAST_TS=$NOW
}

# 发布日志（2026-12-02）：每次发布结束（成功或失败）追加一行到服务器本地日志，
# 便于追踪发布历史。记录在 /var/www/agent2/log/（与 frontend-build.log 同目录，
# log/ 已 gitignore，不会触发发布目录「未提交修改」检查）；写日志失败不影响发布。
# 版本区间 = 发布前..发布后；自更新 exec 重入时经 AID_DEPLOY_ORIG_HEAD 传递
# 真实发布前版本（重入后 HEAD 已是检出后的新版本）。
# 注意：自更新 exec 重入不触发 EXIT trap（进程被替换），新版脚本注册自己的 trap。
DEPLOY_LOG=/var/www/agent2/log/deploy_history.log
deploy_log_exit() {
    local STATUS="$1"
    local ELAPSED=$(( $(date +%s) - START_TS ))
    printf '%s | %s | branch=%s | %s | %ds\n' \
        "$(date '+%Y-%m-%d %H:%M:%S')" "$STATUS" "${DEPLOY_BRANCH:-?}" \
        "${OLD_HEAD:0:8}${OLD_HEAD:+..}${NEW_HEAD:0:8}" "$ELAPSED" >>"$DEPLOY_LOG" 2>/dev/null || true
}
trap 'deploy_log_exit FAILED' EXIT

# compose 支持 --progress 时静默进度输出（TTY 进度帧重绘会灌出数千行发布日志）
if docker compose up --help 2>&1 | grep -q -- '--progress'; then
    COMPOSE_QUIET=(--progress quiet)
else
    COMPOSE_QUIET=()
fi

# compose 输出收口（2026-11-27）：成功时全量重定向到文件，正常路径零输出；
# 失败时回显过滤掉 swap-limit/进度噪音后的错误尾部。兼容不支持 --progress
# 的旧引擎（探测失败也不再有进度帧刷屏）
COMPOSE_LOG=/tmp/agent2_compose.log
compose_up() {
    local desc="$1"; shift
    if ! docker compose "${COMPOSE_FILES[@]}" "${COMPOSE_QUIET[@]}" "$@" >"$COMPOSE_LOG" 2>&1; then
        echo "错误：$desc 失败，关键输出如下："
        grep -vE 'swap limit|Running [0-9]+/' "$COMPOSE_LOG" | tail -40
        return 1
    fi
}

echo "=========================================="
echo "  AI 数字员工系统（测试） - 快速更新"
echo "=========================================="

# 发布脚本自更新机制（2026-11-26）：检出目标版本后若脚本自身内容已变化，
# exec 重启自身执行新版——避免整轮发布跑在旧解析代码上、需要手动跑两遍。
# AID_DEPLOY_RERUN=1 守卫只允许重入一次，杜绝死循环；脚本未变化不重入。
SCRIPT_PATH=$(readlink -f "$0" 2>/dev/null || printf '%s' "$0")
SCRIPT_SELF_HASH=$(sha256sum "$SCRIPT_PATH" 2>/dev/null | cut -d' ' -f1 || true)

FRONTEND_DIR="/var/www/agent2/frontend"
DIST_DIR="$FRONTEND_DIR/dist"
BUILD_LOG="/var/www/agent2/log/frontend-build.log"

# 配置 Git 安全目录（避免所有权检查错误）
git config --global --add safe.directory /var/www/agent2 2>/dev/null || true

# 0. 自愈 git 凭据（见变更记录 8）
CREDS_FILE="/home/ubuntu/.git-credentials"
CREDS_BAK="/root/.git-credentials.bak"
CREDS_MARKER="codeup.aliyun.com"
if ! sudo test -f "$CREDS_BAK"; then
    sudo install -m 600 -o root -g root /dev/null "$CREDS_BAK" 2>/dev/null || true
fi
# 触发条件：属主/可读性异常，或内容已丢失 codeup 凭据。文件被清空为 0 字节时
# 属主仍可能是 ubuntu，仅查属主会漏判（2026-10-19 事故加固）
if [ ! -r "$CREDS_FILE" ] || [ "$(stat -c %U "$CREDS_FILE" 2>/dev/null)" != "ubuntu" ] \
   || ! grep -q "$CREDS_MARKER" "$CREDS_FILE" 2>/dev/null; then
    echo "[0] 检测到 git 凭据文件异常（$(stat -c '%U:%G %a' "$CREDS_FILE" 2>/dev/null || echo '不可读')），自愈修复..."
    if sudo test -s "$CREDS_BAK"; then
        sudo cp "$CREDS_BAK" "$CREDS_FILE"
    fi
    sudo chown ubuntu:ubuntu "$CREDS_FILE"
    sudo chmod 600 "$CREDS_FILE"
    echo "    已恢复属主 ubuntu:ubuntu（600）"
fi
# 备份件为空但当前凭据有效时回填，保证下次损坏可自愈（首次部署 / 备份丢失场景）
if ! sudo test -s "$CREDS_BAK" && grep -q "$CREDS_MARKER" "$CREDS_FILE" 2>/dev/null; then
    sudo cp "$CREDS_FILE" "$CREDS_BAK"
    sudo chown root:root "$CREDS_BAK"
    sudo chmod 600 "$CREDS_BAK"
fi
if ! grep -q "$CREDS_MARKER" "$CREDS_FILE" 2>/dev/null; then
    echo "错误：$CREDS_FILE 缺少 codeup.aliyun.com 凭据且备份件为空，无法自愈。"
    echo "  请手工修复凭据文件后，执行：sudo install -m 600 -o root -g root $CREDS_FILE $CREDS_BAK"
    exit 1
fi

# 1. 拉取代码
echo "[1] 拉取最新代码..."
cd "/var/www/agent2"
# 发布前版本：自更新 exec 重入时 HEAD 已是检出后的新版本，用首次运行传入的
# AID_DEPLOY_ORIG_HEAD 保留真实发布前版本（日志用）
OLD_HEAD=${AID_DEPLOY_ORIG_HEAD:-$(git rev-parse HEAD)}
# 重入时 HEAD 已是新版本，「更新前版本」按 OLD_HEAD 显示（自更新传递的真实发布前版本）
echo "更新前版本: $(git log -1 --format='%cd %s' --date='format:%Y-%m-%d %H:%M:%S' "$OLD_HEAD")"
# 不自动 stash/clean/reset，避免覆盖人工修改；忽略文件由 checkout 的保护检查处理。
if ! WORKTREE_STATUS=$(git status --porcelain --untracked-files=all); then
    echo "错误：无法检查发布目录状态，发布已中止。" >&2
    exit 1
fi
if [ -n "$WORKTREE_STATUS" ]; then
    echo "错误：发布目录存在未提交修改或未跟踪文件，请先人工处理。" >&2
    exit 1
fi
echo "发布分支: origin/$DEPLOY_BRANCH"
# 显式请求源 ref：远端已删除但本地仍有缓存时也必须失败，绝不回退 master。
if ! git fetch --no-tags --quiet origin "+refs/heads/$DEPLOY_BRANCH:refs/remotes/origin/$DEPLOY_BRANCH"; then
    echo "错误：无法获取 origin/$DEPLOY_BRANCH，发布已中止。" >&2
    exit 1
fi
if ! TARGET_SHA=$(git rev-parse --verify "refs/remotes/origin/$DEPLOY_BRANCH^{commit}"); then
    echo "错误：远程分支提交不可解析，发布已中止。" >&2
    exit 1
fi
echo "发布提交: $TARGET_SHA"
# detached HEAD 保留原本地分支指针；不覆盖目标版本路径上的 ignored 文件。
if ! git checkout --detach --quiet --no-overwrite-ignore "$TARGET_SHA"; then
    echo "错误：无法安全检出目标提交，发布已中止。" >&2
    exit 1
fi
echo "更新后版本: $(git log -1 --format='%cd %s' --date='format:%Y-%m-%d %H:%M:%S')"
NEW_HEAD=$(git rev-parse HEAD)
# 自更新重入：脚本文件随本次检出变化 -> exec 新版（重入后再比较必然相同，
# 且 AID_DEPLOY_RERUN 守卫兜底，不会死循环）
NEW_SELF_HASH=$(sha256sum "$SCRIPT_PATH" 2>/dev/null | cut -d' ' -f1 || true)
if [ "${AID_DEPLOY_RERUN:-0}" != "1" ] && [ -n "$SCRIPT_SELF_HASH" ] \
   && [ "$NEW_SELF_HASH" != "$SCRIPT_SELF_HASH" ]; then
    echo "[1.2] 发布脚本已随本次更新变化，exec 重启以执行新版脚本（仅重入一次）..."
    AID_DEPLOY_RERUN=1 AID_DEPLOY_ORIG_HEAD="$OLD_HEAD" exec bash "$SCRIPT_PATH" "$@"
fi

# 制品来自宿主目录，公钥通过 API 的 env_file 注入。只检查是否配置，不执行 .env 或输出公钥。
RUNTIME_RELEASES_DIR=/var/lib/aid-runtime-releases
RUNTIME_RELEASES_OVERLAY=""
if [ -d "$RUNTIME_RELEASES_DIR" ] || { [ -r .env ] && awk '
    match($0, /^[[:space:]]*(export[[:space:]]+)?RUNTIME_RELEASES_(ACCEPTANCE|PRODUCTION)_PUBLIC_KEY[[:space:]]*[:=]/) {
        name = substr($0, 1, RLENGTH)
        value = substr($0, RLENGTH + 1)
        sub(/^.*RUNTIME_RELEASES_/, "", name)
        sub(/[[:space:]]*[:=]$/, "", name)
        sub(/[[:space:]]+#.*$/, "", value)
        gsub(/^[[:space:]]+|[[:space:]]+$/, "", value)
        configured[name] = value != "" && value !~ /^(""|\047\047)(#.*)?$/
    }
    END {
        exit !(configured["ACCEPTANCE_PUBLIC_KEY"] || configured["PRODUCTION_PUBLIC_KEY"])
    }
' .env; }; then
    RUNTIME_RELEASES_OVERLAY=docker-compose.runtime-releases.yml
    if [ ! -d "$RUNTIME_RELEASES_DIR" ]; then
        echo "错误：已配置 Runtime 制品发布，但缺少宿主目录 $RUNTIME_RELEASES_DIR，未重建后端。" >&2
        exit 1
    fi
    if [ ! -f "$RUNTIME_RELEASES_OVERLAY" ]; then
        echo "错误：已配置 Runtime 制品发布，但目标版本缺少 $RUNTIME_RELEASES_OVERLAY，未重建后端。" >&2
        exit 1
    fi
fi

find . -type d -name "__pycache__" -exec chmod -R 777 {} + 2>/dev/null || true

# 1.1 预热发布热数据到 page cache（2026-12-10 排查定版，见变更记录 15）
echo "[1.1] 预热源码与依赖到 page cache..."
find "$FRONTEND_DIR/node_modules" "$FRONTEND_DIR/src" ./src -type f -print0 2>/dev/null \
    | xargs -0 -n 64 -P 2 cat >/dev/null 2>&1 || true
step_done "拉取+预热"

# 2. 前端依赖安装（node_modules 已持久化在宿主机，增量安装，通常很快）
#    npm 缓存用命名卷持久化（容器内 /root/.npm 每次销毁，
#    否则全新容器需向 registry 重新拉取全部包元数据，up to date 也会耗时数分钟）；
#    --no-audit 跳过 audit 网络请求（国内直连 registry.npmjs.org 的 audit 端点极慢）
echo "[2] 安装前端依赖..."
docker run --rm \
    -v "$FRONTEND_DIR":/app \
    -v agent2_npm_cache:/root/.npm \
    -w /app node:22-alpine \
    npm install --no-audit --no-fund --prefer-offline --loglevel=error
step_done "npm"

# 3. 前端校验 + 编译到 dist.new（后台执行，与后端重启并行，2026-11-24 优化）。
#    typecheck/边界检查不产出 dist、不影响 nginx，只需在 dist 原子切换前通过；
#    移入后台校验链与后端重启并行（原串行卡在重启前约 2 分钟）。
#    校验链任一失败都不会生成 dist.new，等待段会在切换前中止，前端零空窗；
#    代价：类型/边界错误时后端已重启（多一次服务重启），属可接受取舍。
#    build 用 npx vite build --outDir（npm run build 是复合命令，追加 --outDir
#    会透传给最后的 verify 脚本导致误解析）
# 双通道并行（2026-11-26）：串行链 ~83s 是发布最大单项。typecheck/边界检查是
# 门禁（不产出 dist），vite build/产物校验产出 dist.new——两通道互不依赖，
# 拆分后墙钟时间 = max(两通道)。两通道都必须通过才允许切换 dist（门禁不放松）；
# 代价：typecheck 失败时 build 已跑完（白编译一次），属可接受取舍。
echo "[3] 前端校验 + 编译 dist.new（双通道后台，与后端重启并行）..."
sudo rm -rf "$DIST_DIR.new"
mkdir -p "$(dirname "$BUILD_LOG")"
(
  docker run --rm -v "$FRONTEND_DIR":/app -w /app node:22-alpine npm run typecheck \
  && docker run --rm -v "$FRONTEND_DIR":/app -w /app node:22-alpine \
      node scripts/check-dependency-boundaries.mjs --scope=web
) > "$BUILD_LOG.a" 2>&1 &
LANE_A_PID=$!
(
  docker run --rm -v "$FRONTEND_DIR":/app -w /app node:22-alpine \
      npx vite build --outDir dist.new \
  && docker run --rm -v "$FRONTEND_DIR":/app -w /app node:22-alpine \
      node scripts/verify-web-build.mjs /app/dist.new
) > "$BUILD_LOG.b" 2>&1 &
LANE_B_PID=$!
step_done "前端后台"

# 5. 后端重启（与前端编译并行）。
#    注：Node PPT 渲染器构建步骤已于 2026-11-26 删除（见变更记录 11b）——
#    renderer-node 源码（src/tools/ppt/renderer-node/src 或 package-lock.json）
#    变更时需手工重建 dist/render.js，用 node:22-alpine 侧车容器
#    npm ci + npm run build，npm 缓存卷 agent2_npm_cache 可复用。
#    不先 down：up --force-recreate 会自动 stop→remove→create，api 与 background
#    由 compose 串行错开重建，避免所有容器同时停止的全停窗口
#    AgentRunner overlay：分支含 docker-compose.agent-runner.yml 时叠加一并重建
#    （runner-api/runner-worker/runner-monitor）。必须与主 compose 一起传给同一条 up，否则
#    --remove-orphans 会把 overlay 服务当孤儿容器删除。KF 恢复原主 API 渠道入口；
#    发布前须按 docs/guides/deployment/agent-runner-deploy-checklist.md 完成旧 KF 存量/送达核对与 cursor 交接，
#    停止旧 KF 消费者及仍读写 gate 的旧 Runner API/worker，清理专属凭据；
#    主 API 启动会执行 gate 退役迁移，不能只等孤儿清理。
#    --remove-orphans 只移除同 compose project 的旧 KF 容器，发布后须核对实际残留。
#    overlay 缺失（如早期分支）自动退回纯主 compose。
#    agent2 的 runner-api 固定容器名须避免被其它 compose project 占用；worker
#    使用 Compose project/service/副本序号命名，按 overlay 的 replicas 扩槽。
#    三个宿主变量在此固定为 test 环境专属值，避免接错网络/目录。
echo "[5] 重启后端服务..."
COMPOSE_FILES=(-f docker-compose.test.yml)
if [ -f docker-compose.agent-runner.yml ]; then
    COMPOSE_FILES+=(-f docker-compose.agent-runner.yml)
    # AgentRunner overlay 的插值变量（网络/宿主目录/槽位/内存/DB 池）一律以服务器
    # .env 为唯一来源（compose up 会重读 .env，无需额外操作），脚本不再 export 覆盖。
    # 2026-11-13 重工具服务化（§9 池路由退役）：LIGHT_SLOTS/GENERAL_SLOTS/
    # AGENT_RUNNER_ROLE 已废弃，单一 runner-worker 服务；agent2 应配置：
    #   AGENT_RUNNER_NETWORK=aid-network2、
    #   AGENT_RUNNER_UPLOADS_HOST_DIR=/var/www/qb3_upload/agent2_uploads、
    #   AGENT_RUNNER_STORAGE_HOST_DIR=/var/www/qb3_upload/agent2_storage、
    #   AGENT_RUNNER_WORKER_SLOTS=4、AGENT_RUNNER_SLOT_CONCURRENCY=5、
    #   AGENT_RUNNER_WORKER_MEMORY=1.5g、
    #   HEAVY_TOOLS_MODE=remote、HEAVY_TOOLS_URL=http://heavy-tools:8093、
    #   HEAVY_TOOLS_REPLICAS=1、HEAVY_TOOLS_CONCURRENCY=1、HEAVY_TOOLS_MEMORY=2g
    echo "    叠加 AgentRunner overlay（runner-api/runner-worker/heavy-tools/runner-monitor）"
    # 互斥预检：用本环境主 API 容器的 compose project 标签锚定当前 project 名
    # （首次部署容器不存在时退回目录名，与 compose 默认 project 命名一致）
    CURRENT_PROJECT=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' aid-agent-api2 2>/dev/null || true)
    [ -z "$CURRENT_PROJECT" ] && CURRENT_PROJECT="${PWD##*/}"
    for c in aid-runner-api; do
        OWNER=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$c" 2>/dev/null || true)
        if [ -n "$OWNER" ] && [ "$OWNER" != "$CURRENT_PROJECT" ]; then
            echo "错误：容器 $c 已被 compose project '$OWNER'（另一环境）占用。"
            echo "  请先核对该环境的 runner-api 容器归属，再处理命名冲突。"
            exit 1
        fi
    done
else
    echo "    未发现 AgentRunner overlay，仅主 compose"
fi
if [ -n "$RUNTIME_RELEASES_OVERLAY" ]; then
    COMPOSE_FILES+=(-f "$RUNTIME_RELEASES_OVERLAY")
    echo "    叠加 Runtime 制品只读挂载"
fi
# --wait 只等主 API/background（2026-11-26 对齐生产 agent_update.sh 语义）：
# runner 服务（runner-api/runner-worker/runner-monitor/heavy-tools）的
# healthcheck（monitor start_period 4m、heavy-tools 60s）不再串进发布总时长
compose_up "后端主服务重启（api/background）" up -d --force-recreate --remove-orphans --wait \
    aid-agent-api aid-agent-background
echo "    主服务已就绪（api/background Healthy）"

# runner 服务重建使新代码生效；不带 --wait（与生产对齐，就绪靠下方 /health 探测告警）
RUNNER_SERVICES=$(docker compose "${COMPOSE_FILES[@]}" config --services 2>/dev/null \
    | grep -E '^runner|^heavy-tools' || true)
if [ -n "$RUNNER_SERVICES" ]; then
    # shellcheck disable=SC2086
    compose_up "runner 服务重建" up -d --force-recreate $RUNNER_SERVICES
    echo "    runner 服务已重建（不等待健康）: $(echo $RUNNER_SERVICES | tr '\n' ' ')"
fi
# runner-api 可达性探测（失败仅告警不阻断，重建后异步就绪）
if docker exec aid-agent-api2 python -c \
    "import urllib.request; urllib.request.urlopen('http://runner-api:8091/health', timeout=5)" \
    2>/dev/null; then
    echo "    runner-api 健康检查通过"
else
    echo "  警告：runner-api /health 暂不可达（重建后异步就绪，稍后 docker ps 核对），渠道对话可能短暂 RUNNER_SERVICE_UNAVAILABLE"
fi
step_done "重启后端"

# 7. 施加资源限制（docker compose 非 swarm 会忽略 deploy.resources，改用 docker update
#    显式施加 cgroup 限制；资源值在本脚本内维护，为唯一来源）
#    runner-api 为轻量 IO 进程给 0.5C/512M；worker 限额由 overlay 每副本配置。
#    容器不存在时（未启用 overlay 的分支）docker update 报错忽略。
echo "[6] 施加容器资源限制..."
docker update --cpus 1 --memory 1G --memory-reservation 512M aid-agent-api2 >/dev/null
docker update --cpus 0.5 --memory 512M --memory-reservation 256M aid-agent-background2 >/dev/null
for c in aid-runner-api; do
    docker update --cpus 0.5 --memory 512M --memory-reservation 256M "$c" >/dev/null 2>/dev/null \
        || echo "  跳过 $c（不存在）"
done
step_done "资源限制"

# 8. 修复容器内 /tmp 与 /home/appuser/tmp 权限（运行时兜底）。
#    /tmp 是 tmpfs 且模式选项在本机引擎不可靠，Dockerfile 的 chmod 不生效，
#    正常路径由 entrypoint fix_tmp.sh 修复；此处兜底「代码已更新但镜像未重建」
#    的容器。/home/appuser/tmp 是 worker 的 TMPDIR：compose 挂 tmpfs 后按镜像
#    目录模式落 755 root:root，gosu appuser 写不进会使 Playwright 渲染等报
#    EACCES（2026-11-12 事故），必须恢复 appuser 属主。
echo "[7] 修复容器 /tmp 与 /home/appuser/tmp 权限..."
docker exec -u root aid-agent-api2 chmod 1777 /tmp 2>/dev/null \
    || echo "  警告：aid-agent-api2 /tmp chmod 失败"
# 2026-11-13 池路由退役（B1）：worker 容器改为 Compose 副本序号命名
# agent2-runner-worker-1..N（旧 general/light 命名已废弃）；
# heavy-tools 同镜像入口，一并在旧镜像场景下兜底
for c in $(docker ps --format '{{.Names}}' | grep -E '^agent2-runner-worker-[0-9]+$|^aid-heavy-tools$|^aid-runner-api$'); do
    if docker exec -u root "$c" sh -c "chmod 1777 /tmp && chown appuser:appgroup /home/appuser/tmp" 2>/dev/null; then
        # 以 appuser 身份自检可写性，失败时输出可 grep 的警告
        docker exec -u 1000 "$c" sh -c "touch /home/appuser/tmp/.perm_probe && rm -f /home/appuser/tmp/.perm_probe" 2>/dev/null \
            || echo "  警告：$c appuser 无法写 /home/appuser/tmp，请核对镜像内 fix_tmp.sh 版本"
    else
        echo "  警告：$c 权限修复失败（容器不存在或 exec 异常）"
    fi
done
step_done "权限修复"

# 7.5 增量依赖安装转后台（2026-11-26）：与前端编译等待并行，两段互不依赖。
#     整个安装循环放进子壳——wait -n 在子壳内只可见 pip 任务，不会误等前台
#     FRONTEND_PID。注意：必须对本 compose project 全部同镜像容器逐个安装，
#     docker exec 的安装只落在单容器可写层，其它容器不会继承；而 [5] 的
#     --force-recreate 又会丢弃容器内既有安装（2026-11-20 rfc8785 事故）。
#     彻底解法仍是定期重建镜像，使依赖固化进镜像层。
echo "[7.5] 启动增量依赖安装（后台，与前端编译等待并行）..."
PIP_PROJECT=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' aid-agent-api2 2>/dev/null || true)
[ -z "$PIP_PROJECT" ] && PIP_PROJECT="${PWD##*/}"
PIP_CONTAINERS=$(docker ps --filter "label=com.docker.compose.project=$PIP_PROJECT" \
    --format '{{.Image}} {{.Names}}' | awk '$1 == "aid-agent-api:latest" {print $2}')
if [ -z "$PIP_CONTAINERS" ]; then
    echo "  警告：未匹配到同镜像容器，退回仅安装 aid-agent-api2"
    PIP_CONTAINERS="aid-agent-api2"
fi
PIP_TMPDIR=$(mktemp -d)
echo "    目标 $(echo $PIP_CONTAINERS | wc -w) 个容器（并发 2，后台）: $(echo $PIP_CONTAINERS | tr '\n' ' ')"
(
    PIP_RUNNING=0
    for c in $PIP_CONTAINERS; do
        ( docker exec -u root "$c" \
              pip install --no-cache-dir -r /app/requirements.txt \
              -i https://mirrors.cloud.tencent.com/pypi/simple \
              --quiet --disable-pip-version-check || echo "$c" >> "$PIP_TMPDIR/failed" ) &
        PIP_RUNNING=$((PIP_RUNNING + 1))
        # 限制并发 2 个（2026-12-10 由 4 降为 2）：发布窗口与 vite/typecheck/后端
        # .pyc 编译叠加，内存峰值触发 swap 颠簸（254 发布 90s→248s 排查结论）
        if [ "$PIP_RUNNING" -ge 2 ]; then
            wait -n || true
            PIP_RUNNING=$((PIP_RUNNING - 1))
        fi
    done
    wait || true
) &
PIP_PID=$!
step_done "pip后台启动"

echo "[8] 等待前端校验与编译完成..."
# 两个通道都要等（避免遗留孤儿进程），任一失败即中止且不切换 dist
LANE_FAIL=""
if ! wait "$LANE_A_PID"; then LANE_FAIL="typecheck/边界检查"; fi
if ! wait "$LANE_B_PID"; then LANE_FAIL="${LANE_FAIL:+$LANE_FAIL }vite构建/产物校验"; fi
if [ -n "$LANE_FAIL" ]; then
  echo "  错误：前端失败环节 [$LANE_FAIL]，详见 $BUILD_LOG.a / $BUILD_LOG.b"
  echo "  后端已更新但前端仍为旧版本，请检查后重跑本脚本"
  exit 1
fi
step_done "等待前端"

# 10. 原子切换 dist（同一文件系统内两步 mv，切换瞬间旧→新；nginx 走 /index.html 兜底）
echo "[9] 原子切换前端 dist..."
sudo rm -rf "$DIST_DIR.old"
[ -d "$DIST_DIR" ] && mv "$DIST_DIR" "$DIST_DIR.old"
mv "$DIST_DIR.new" "$DIST_DIR"
# 保留企微可信域名校验文件：企微不定期复核，文件丢失会导致可信域名回退为待审核
ls "$DIST_DIR.old"/WW_verify_*.txt >/dev/null 2>&1 && \
    sudo cp "$DIST_DIR.old"/WW_verify_*.txt "$DIST_DIR"/
sudo rm -rf "$DIST_DIR.old"
# dist 由 docker root 容器创建，属主为 root；恢复为 ubuntu，避免残留 root 属主文件
# 在后续 git 更新/排查时造成 Permission denied 干扰（2026-09-20 事故）
sudo chown -R ubuntu:ubuntu "$DIST_DIR"
sudo chmod 777 "$DIST_DIR" # dist 目录需要 777 权限，否则无法ftp上传微信验证文件
step_done "dist切换"

# 10. 等待增量依赖安装完成（[7.5] 后台启动，已与前端编译等待并行）
echo "[10] 等待依赖安装完成..."
if ! wait "$PIP_PID"; then
    echo "  警告：pip 后台任务异常退出，见上方输出"
fi
if [ -s "$PIP_TMPDIR/failed" ]; then
    echo "  警告：以下容器依赖安装失败，对应功能可能不可用：$(tr '\n' ' ' < "$PIP_TMPDIR/failed")"
else
    echo "    全部容器依赖安装完成"
fi
rm -rf "$PIP_TMPDIR"
step_done "pip收尾"

if [ -n "$RUNTIME_RELEASES_OVERLAY" ]; then
    if ! RUNTIME_RELEASES_MOUNT=$(docker inspect --format \
        '{{range .Mounts}}{{if eq .Destination "/app/runtime-releases"}}{{.Type}} {{.Source}} {{.RW}}{{end}}{{end}}' \
        aid-agent-api2 2>/dev/null) || [ "$RUNTIME_RELEASES_MOUNT" != "bind $RUNTIME_RELEASES_DIR false" ]; then
        echo "错误：aid-agent-api2 未验证到 $RUNTIME_RELEASES_DIR 到 /app/runtime-releases 的只读挂载，本次发布未通过校验。" >&2
        exit 1
    fi
fi

echo ""
echo "更新完成！"
echo "=========================================="
ELAPSED=$(( $(date +%s) - START_TS ))
echo "总耗时: $(( ELAPSED / 60 )) 分 $(( ELAPSED % 60 )) 秒"
echo "分段耗时: $TIMING_LIST | 总计 ${ELAPSED}s"

# 发布成功：撤销失败 trap，避免双写
trap - EXIT
deploy_log_exit SUCCESS

}

{ main "$@"; exit $?; }
