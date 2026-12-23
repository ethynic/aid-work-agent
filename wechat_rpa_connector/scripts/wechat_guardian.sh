#!/bin/bash
# ==============================================================================
# wechat_rpa 微信进程守护脚本（M5，设计 §9.2「容器守护脚本」）
#
# 职责（设计定版边界）：
#   1. 周期检测 selkies 容器内微信进程状态 + desktop API 探活（与 connector doctor
#      同口径：任意 HTTP 响应即存活，连接/超时失败 = 探测失败）
#   2. 微信进程缺失或连续 N 次探测失败（卡死）→ 杀微信进程 → 重新 launch
#   3. launch 后打印「手机确认」提示——登录态恢复必须账号所有者手机确认（§9.1），
#      脚本不承诺无人值守自愈
#   4. 不自动重启 selkies 容器本身（避免误伤登录态，设计 §9.2 既定约束）；
#      selkies 容器异常由心跳上报告警、人工处置
#
# 运行方式（宿主机，与 selkies 同主机）：
#   常驻循环：nohup bash wechat_guardian.sh >> log/wechat_guardian.log 2>&1 &
#   单次检测：bash wechat_guardian.sh --once
#   建议用 systemd timer / supervisor 常驻；配合重启脚本自动拉起
#
# 配置（全部走环境变量，差异写 .env / systemd unit Environment=，禁 export 纪律）：
#   SELKIES_CONTAINER        selkies 容器名（默认 wechat-selkies）
#   SELKIES_DESKTOP_API      desktop API 宿主映射地址 host:port（默认 127.0.0.1:3101）
#   GUARDIAN_INTERVAL_SEC    检测间隔秒（默认 60）
#   WECHAT_STUCK_THRESHOLD   连续探测失败多少次判定卡死（默认 3，约 3 分钟）
#   WECHAT_RELAUNCH_COOLDOWN 两次恢复动作最小间隔秒（默认 600，防 flapping）
#   SELKIES_LAUNCH_CMD       容器内 launch 命令（默认 /launch，须与 selkies 镜像一致）
# ==============================================================================

set -u

SELKIES_CONTAINER="${SELKIES_CONTAINER:-wechat-selkies}"
SELKIES_DESKTOP_API="${SELKIES_DESKTOP_API:-127.0.0.1:3101}"
GUARDIAN_INTERVAL_SEC="${GUARDIAN_INTERVAL_SEC:-60}"
WECHAT_STUCK_THRESHOLD="${WECHAT_STUCK_THRESHOLD:-3}"
WECHAT_RELAUNCH_COOLDOWN="${WECHAT_RELAUNCH_COOLDOWN:-600}"
SELKIES_LAUNCH_CMD="${SELKIES_LAUNCH_CMD:-/launch}"

FAIL_COUNT=0
LAST_RELAUNCH_TS=0

log() {
    printf '%s [wechat_guardian] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"
}

# desktop API 探活：任意 HTTP 响应即存活（对齐 connector doctor probe_desktop_api 口径）
probe_desktop_api() {
    local code
    code=$(curl -sk -o /dev/null -w '%{http_code}' --max-time 5 \
        "https://${SELKIES_DESKTOP_API}/" 2>/dev/null)
    # curl 失败（连接拒绝/超时）时 code 为空或 000
    [ -n "$code" ] && [ "$code" != "000" ]
}

# 微信进程是否存在（容器内）
wechat_proc_alive() {
    docker exec "$SELKIES_CONTAINER" pgrep -f "WeChat" >/dev/null 2>&1
}

do_recover() {
    local now reason="$1"
    now=$(date +%s)
    if [ $((now - LAST_RELAUNCH_TS)) -lt "$WECHAT_RELAUNCH_COOLDOWN" ]; then
        log "检测到异常（${reason}）但处于冷却窗口内（上次恢复距今 $((now - LAST_RELAUNCH_TS))s），跳过"
        return 0
    fi
    LAST_RELAUNCH_TS=$now
    log "开始恢复：原因=${reason} 容器=${SELKIES_CONTAINER}"
    # 杀微信进程（容器还在，只动微信进程——不重启 selkies）
    docker exec "$SELKIES_CONTAINER" pkill -f "WeChat" 2>/dev/null || true
    sleep 5
    # 重新 launch（命令须与 selkies 镜像一致，SELKIES_LAUNCH_CMD 可配）
    if docker exec "$SELKIES_CONTAINER" bash -lc "$SELKIES_LAUNCH_CMD" >>"${GUARDIAN_LOG:-/dev/null}" 2>&1; then
        log "微信进程已重新 launch"
    else
        log "launch 命令执行失败（检查 SELKIES_LAUNCH_CMD=${SELKIES_LAUNCH_CMD} 是否与 selkies 镜像一致）"
    fi
    cat <<'NOTICE'
================================================================
  微信进程已被守护脚本重启。登录态恢复需要账号所有者手机确认：
  请打开微信手机版，在弹出的确认提示中点击确认（必要时扫码）。
  确认前渠道不可用（掉线期间消息无法补拉）；恢复后连接器心跳
  会自动上报 wechat_online=true，告警自动解除。
================================================================
NOTICE
    log "已输出手机确认提示，等待下一轮探测确认恢复"
}

check_once() {
    if wechat_proc_alive; then
        if probe_desktop_api; then
            FAIL_COUNT=0
            log "正常：微信进程在跑，desktop API 可达"
        else
            FAIL_COUNT=$((FAIL_COUNT + 1))
            log "异常：微信进程存在但 desktop API 探测失败（连续 ${FAIL_COUNT}/${WECHAT_STUCK_THRESHOLD}）"
            if [ "$FAIL_COUNT" -ge "$WECHAT_STUCK_THRESHOLD" ]; then
                do_recover "desktop_api_stuck_${FAIL_COUNT}次"
                FAIL_COUNT=0
            fi
        fi
    else
        # 进程直接消失：无需等阈值，立即拉起（杀进程步骤保留，清理残留）
        log "异常：微信进程不存在，立即恢复"
        do_recover "wechat_proc_missing"
        FAIL_COUNT=0
    fi
}

main() {
    if ! command -v docker >/dev/null 2>&1; then
        log "致命：宿主机无 docker 命令"
        exit 1
    fi
    if ! docker inspect "$SELKIES_CONTAINER" >/dev/null 2>&1; then
        log "致命：容器 ${SELKIES_CONTAINER} 不存在（检查 SELKIES_CONTAINER 配置）。"
        log "注意：本脚本不创建/重启 selkies 容器——容器异常属人工处置范围（设计 §9.2）"
        exit 1
    fi
    if [ "${1:-}" = "--once" ]; then
        check_once
        exit 0
    fi
    log "守护启动：容器=${SELKIES_CONTAINER} api=${SELKIES_DESKTOP_API} interval=${GUARDIAN_INTERVAL_SEC}s threshold=${WECHAT_STUCK_THRESHOLD}"
    while true; do
        # 单轮检测异常不退出守护循环（docker exec 偶发失败不致命）
        check_once || log "本轮检测执行出错，继续下一轮"
        sleep "$GUARDIAN_INTERVAL_SEC"
    done
}

main "$@"
