#!/bin/sh
# 轮询等待微信主进程出现后启动 keytrap
# 用法: trap_runner.sh <outfile> [timeout_sec]
OUT="$1"
TMO="${2:-120}"
i=0
PID=""
while [ $i -lt $((TMO * 10)) ]; do
    for p in /proc/[0-9]*/cmdline; do
        c=$(tr '\0' ' ' < "$p" 2>/dev/null)
        case "$c" in
            /usr/bin/wechat|"/usr/bin/wechat "*) PID=$(echo "$p" | cut -d/ -f3) ;;
        esac
    done
    [ -n "$PID" ] && break
    sleep 0.1
    i=$((i + 1))
done
if [ -z "$PID" ]; then
    echo "wechat process not found within ${TMO}s" >&2
    exit 1
fi
echo "wechat pid=$PID, attaching keytrap..." >&2
exec /out/keytrap "$PID" /opt/wechat/wechat "$OUT"
