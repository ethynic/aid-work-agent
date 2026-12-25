"""退出重登执行器（漂移恢复，2026-12-25 定版：整容器重启原语）。

RPA 退出已实勘走不通（2026-12-24 真机）：微信 4.x Linux 的「更多」菜单只有
「聊天记录迁移与备份」「锁定」两项，没有退出登录；关窗仅进托盘、进程保活。
唯一可靠原语 = 重启微信容器（实测重启后回到登录窗，记住账号为最后登录者）。

流程：docker restart wechat-selkies-* → 轮询等桌面与微信窗口恢复 → 命中登录窗
即成功（随后心跳判掉线、capture_login_qr 自动切换扫码页抓码上报）；若微信
静默恢复了旧会话（主窗直接出现，2026-12-24 20:48 实测出现过）则再重启，
有界重试。正确账号扫码后漂移与掉线告警一并解除。

安全：容器名强制 ^wechat-selkies-\d+$ 白名单，禁止任何其他容器/任意串；
docker 经 Unix socket REST API 调用（httpx UDS transport，零新依赖）。
"""

import logging
import re
import time

log = logging.getLogger("wrc.logout")

# 容器名白名单：仅允许重启 wechat-selkies-N（selkies 微信容器命名约定）
CONTAINER_NAME_RE = re.compile(r"^wechat-selkies-\d+$")
RESTART_API_TIMEOUT_SEC = 60          # docker restart 单次（SIGTERM 宽限 10s）
DESKTOP_RECOVER_TIMEOUT_SEC = 150     # 容器内 selkies/wechat 重新就绪窗口
MAX_RESTART_ATTEMPTS = 3              # 静默恢复旧会话时的重试上限
POLL_INTERVAL_SEC = 5.0


class DockerRestClient:
    """最小 Docker Engine API 客户端（Unix socket，httpx UDS transport）。"""

    def __init__(self, socket_path="/var/run/docker.sock"):
        self.socket_path = socket_path
        self._client = None

    def _http(self):
        import httpx
        if self._client is None:
            self._client = httpx.Client(
                transport=httpx.HTTPTransport(uds=self.socket_path),
                base_url="http://docker",
                timeout=RESTART_API_TIMEOUT_SEC,
            )
        return self._client

    def restart(self, container: str) -> None:
        """POST /containers/{id}/restart（容器不存在/daemon 不可达抛异常）。"""
        resp = self._http().post("/containers/%s/restart" % container, params={"t": 10})
        resp.raise_for_status()


def resolve_wechat_container(entry_local) -> str:
    """解析并校验微信容器名：引导文件 local.wechat_container 优先，
    缺省按 db_storage 路径推断（/selkies/wx1/db_storage → wechat-selkies-1）。
    非白名单形态一律拒绝（返回空串，指令按失败处理）。"""
    local = entry_local or {}
    name = str(local.get("wechat_container") or "").strip()
    if not name:
        m = re.search(r"/selkies/(wx\d+)/", str(local.get("db_storage") or ""))
        if m:
            name = "wechat-selkies-%s" % m.group(1)[2:]
    if name and CONTAINER_NAME_RE.match(name):
        return name
    return ""


def execute_logout(desktop, container_name: str, docker=None) -> dict:
    """重启微信容器直至登录窗出现。返回 {"ok", "restarts", "via", "error"}。

    desktop 为 None（未配置 desktop API）无法确认登录窗形态，视为失败；
    docker 客户端可注入（测试），缺省按 socket 路径构造。"""
    if desktop is None:
        return {"ok": False, "restarts": 0, "via": "", "error": "desktop not configured"}
    container_name = str(container_name or "")
    if not CONTAINER_NAME_RE.match(container_name):
        return {"ok": False, "restarts": 0, "via": "",
                "error": "wechat container name not allowed (must match wechat-selkies-N)"}
    docker = docker or DockerRestClient()
    last_error = ""
    for attempt in range(1, MAX_RESTART_ATTEMPTS + 1):
        try:
            docker.restart(container_name)
        except Exception as e:
            return {"ok": False, "restarts": attempt, "via": "container_restart",
                    "error": "docker restart failed: %r" % (e,)[:160]}
        log.info("bind 退出重登：微信容器已重启（第 %d 次），等待桌面恢复", attempt)
        wid = _wait_wechat_window(desktop)
        if wid is None:
            last_error = "desktop/wechat window not ready in %ds" % DESKTOP_RECOVER_TIMEOUT_SEC
            continue
        try:
            if desktop.is_login_window(wid):
                return {"ok": True, "restarts": attempt, "via": "container_restart", "error": ""}
            last_error = "wechat auto-resumed previous session (main window back)"
            log.warning("微信静默恢复旧会话（第 %d 次重启），再重启", attempt)
        except Exception as e:
            last_error = "login state check failed: %r" % (e,)[:160]
    return {"ok": False, "restarts": MAX_RESTART_ATTEMPTS, "via": "container_restart",
            "error": last_error}


def _wait_wechat_window(desktop):
    """轮询等微信窗口恢复（容器重启期间 desktop API 不可达/窗口未建均容忍）。"""
    deadline = time.time() + DESKTOP_RECOVER_TIMEOUT_SEC
    while time.time() < deadline:
        time.sleep(POLL_INTERVAL_SEC)
        try:
            wid = desktop.find_wechat_window()
            if wid is not None:
                return wid
        except Exception:
            pass  # selkies 尚未就绪
    return None
