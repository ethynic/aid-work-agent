"""出站发送消费者：平台出站轮询 → selkies desktop API RPA 敲入 → 回读核实 → ACK。

RPA 依据 my_wechat RPA 能力测试记录（2026-12-15 实测）：
- desktop API = HTTP Basic + TLS，GET /desktop 列窗口、GET /window/{id}/tree 读树、
  POST /tool 执行 click/type/key
- 微信窗口 id 会变，每次操作前现查
- 会话列表顺序会变，必须走搜索定位目标会话（4.4）
- 禁止对微信窗口发 Escape（4.1：会隐藏主窗口）
- 控件引用易失效，每次操作前重新获取（4.3）

verified 语义（设计 §5.2）：回读树核实输入框已清空 → verified=True；
未核实 = sent+verified=0（sent_unverified 从严计入熔断）。

图片发送（M1，设计 §2.3）：desktop API 无剪贴板工具，走 docker.sock 白名单通道
（wechat-selkies-*）：docker cp 图片 → xclip 写剪贴板（image/png）→ pelorus
key ctrl+v → look 核实缩略图 → 点发送 → look 核实输入框清空。
"""

import base64
import io
import logging
import os
import posixpath
import random
import re
import struct
import tarfile
import tempfile
import threading
import time
import uuid
import subprocess

from .logout import CONTAINER_NAME_RE

log = logging.getLogger("wrc.sender")

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None


class DockerClipboardOps:
    """docker.sock REST 最小客户端：容器内文件放置 / 命令执行 / 清理。

    图片粘贴通道专用（仅访问 wechat-selkies-* 容器，白名单由调用方
    resolve_wechat_container / CONTAINER_NAME_RE 强制）。全部可 mock。
    """

    def __init__(self, socket_path="/var/run/docker.sock", timeout=30.0):
        self.socket_path = socket_path
        self.timeout = timeout
        self._client = None

    def _http(self):
        import httpx
        if self._client is None:
            self._client = httpx.Client(
                transport=httpx.HTTPTransport(uds=self.socket_path),
                base_url="http://docker",
                timeout=self.timeout,
            )
        return self._client

    def put_file(self, container, local_path, remote_path):
        """docker cp 语义：本地文件 → 容器内 remote_path（tar 流 PUT archive API）。"""
        parent = posixpath.dirname(remote_path) or "/"
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            tf.add(local_path, arcname=posixpath.basename(remote_path))
        resp = self._http().put(
            "/containers/%s/archive" % container,
            params={"path": parent},
            content=buf.getvalue(),
            headers={"Content-Type": "application/x-tar"},
        )
        resp.raise_for_status()

    def exec(self, container, cmd, env=None) -> tuple:
        """docker exec：返回 (exit_code, 合并输出文本)。exec 创建失败抛异常。"""
        h = self._http()
        resp = h.post("/containers/%s/exec" % container, json={
            "Cmd": list(cmd),
            "Env": list(env or []),
            "AttachStdout": True,
            "AttachStderr": True,
        })
        resp.raise_for_status()
        exec_id = resp.json()["Id"]
        start = h.post("/exec/%s/start" % exec_id, json={"Detach": False, "Tty": False})
        start.raise_for_status()
        output = self._demux(start.content)
        inspect = h.get("/exec/%s/json" % exec_id)
        inspect.raise_for_status()
        return int(inspect.json().get("ExitCode") or 0), output

    @staticmethod
    def _demux(data: bytes) -> str:
        """docker exec 非 tty 输出流解复用：8 字节帧头（类型+长度）+ 载荷。"""
        chunks = []
        off = 0
        while off + 8 <= len(data):
            stream = data[off]
            length = struct.unpack(">I", data[off + 4:off + 8])[0]
            off += 8
            if off + length > len(data):
                break
            if stream in (0, 1):
                chunks.append(data[off:off + length])
            off += length
        if not chunks and data:
            # 兜底：部分实现直接返回裸输出
            return data.decode("utf-8", errors="replace")
        return b"".join(chunks).decode("utf-8", errors="replace")

    def remove_file(self, container, remote_path):
        """容器内文件清理（DELETE archive API；失败静默，临时文件容忍残留）。"""
        try:
            resp = self._http().delete("/containers/%s/archive" % container,
                                       params={"path": remote_path})
            resp.raise_for_status()
        except Exception as e:
            log.debug("容器临时文件清理失败 container=%s path=%s: %r", container, remote_path, e)


class SelkiesDesktop:
    """selkies desktop API 客户端（pelorus computer-use 工具面，每绑定一个）。

    实测 API 口径（lan-72 pelorus，2026-12-23，真机核实）：
    - 动作面 = POST /tool，工具：look / click / type / key / scroll / window /
      launch / screenshot / wait
    - 控件引用 ``[eN]`` **只来自 look 输出**；重新 look 后旧引用失效
    - GET /window/{id}/tree 控件树**无 ref 字段**，不可用于点击定位
    - ``key`` 工具参数名是 ``keys``（复数）
    - 窗口列表条目字段为 ``title``（无 name）
    """

    def __init__(self, base_url, username, password, timeout=15.0,
                 container_name="", docker_ops=None):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        # 图片粘贴通道（M1）：微信容器名（wechat-selkies-N 白名单）+ docker 操作封装
        self.container_name = container_name or ""
        self.docker_ops = docker_ops

    def _client(self):
        if httpx is None:
            raise RuntimeError("httpx 未安装")
        # selkies 默认自签 TLS（tailnet Basic 认证）
        return httpx.Client(auth=(self.username, self.password), verify=False,
                            timeout=self.timeout)

    def _get(self, path):
        with self._client() as c:
            resp = c.get(self.base_url + path)
            resp.raise_for_status()
            return resp.json()

    def _tool(self, name, **args):
        with self._client() as c:
            resp = c.post(self.base_url + "/tool",
                          json={"name": name, "arguments": args})
            resp.raise_for_status()
            return resp.json()

    # ---- look 输出解析（引用只来自 look，重新 look 后旧引用失效）----

    _REF_RE = re.compile(r"\[e(\d+)\]")

    def _look(self, window=None):
        """look 工具：无参=窗口清单，带 window=控件清单（文本）。"""
        out = self._tool("look", **({"window": window} if window else {}))
        return out.get("text") or "" if isinstance(out, dict) else str(out or "")

    @classmethod
    def _parse_lines(cls, look_text):
        """look 文本 → [(ref, line)]（仅保留带引用的控件行）。"""
        rows = []
        for raw in look_text.splitlines():
            m = cls._REF_RE.match(raw.strip())
            if m:
                rows.append(("e" + m.group(1), raw.strip()))
        return rows

    @classmethod
    def _quoted(cls, line):
        m = re.search(r'"([^"]*)"', line)
        return m.group(1) if m else ""

    def _find_line(self, look_text, needle, role=None):
        """按名称子串（可选 role 前缀匹配）找第一个带引用的控件行。"""
        for ref, line in self._parse_lines(look_text):
            name = self._quoted(line)
            if needle in name and (role is None or role in line):
                return ref, line
        return None, None

    def _find_list_item(self, look_text, chat_name):
        """会话列表项：名称前缀精确匹配（look 名称含未读数/预览/时间）。"""
        for ref, line in self._parse_lines(look_text):
            if "list item" in line and self._quoted(line).startswith(chat_name):
                return ref
        return None

    def _find_focused_text(self, look_text):
        """输入框：带 [focused] 标记的 text 控件（实测聊天输入框形如
        `[eN] text "群名" [focused]`）。"""
        m = re.search(r'\[e(\d+)\] text [^\n]*\[focused\]', look_text)
        return ("e" + m.group(1)) if m else None

    def _find_input_box(self, look_text, chat_name):
        """聊天输入框定位：focused text 优先，但 **a11y 名必须等于目标会话名**
        ——「会话已开」短路不能拿当前打开的其他会话的输入框凑数，否则回复会
        敲进错误会话（2026-12-24 真机串群事故：上一发送残留的会话仍打开，
        focused 命中即短路，回复发进智能体测试群而非目标群）；text 控件名
        ==会话名兜底（聊天视图内该节点唯一；标题栏带未读数/计数后缀不重名）。"""
        focused = self._find_focused_text(look_text)
        if focused:
            line = self._line_by_ref(look_text, focused)
            if line is not None and self._quoted(line) == chat_name:
                return focused
        for ref, line in self._parse_lines(look_text):
            if "text " in line and self._quoted(line) == chat_name:
                return ref
        return None

    def _line_by_ref(self, look_text, ref):
        """look 文本 → 指定 ref 的控件行（无则 None）。"""
        for r, line in self._parse_lines(look_text):
            if r == ref:
                return line
        return None

    def _find_send_button(self, look_text):
        """发送按钮（未禁用态）。"""
        for ref, line in self._parse_lines(look_text):
            m = re.search(r'button "发送"(\s*\[disabled\])?\s*$', line)
            if m and not m.group(1):
                return ref
        return None

    def find_wechat_window(self):
        """GET /desktop 窗口列表找微信主窗口 id（窗口 id 每次现查）。

        窗口列表条目字段为 title（无 name）——两者都匹配。
        app_id 区分主窗口（'wechat'）与内嵌浏览器弹窗（'WeChatAppEx'，搜一搜/
        小程序——标题同为「微信」，若误选弹窗后续 look 全空）。
        """
        data = self._get("/desktop")
        windows = data.get("windows") if isinstance(data, dict) else data
        fallback = None
        for w in (windows or []):
            if not isinstance(w, dict):
                continue
            name = str(w.get("title") or "") + str(w.get("name") or "")
            if name == "微信" or name == "wechat" or "微信" in name or "WeChat" in name:
                if str(w.get("app_id") or "") == "wechat":
                    return w.get("id")
                if fallback is None:
                    fallback = w.get("id")
        return fallback

    def close_popup_windows(self, keep_id):
        """关闭微信内嵌浏览器弹窗（app_id=WeChatAppEx，搜一搜/小程序等）。

        2026-12-24 真机定位：弹窗持有焦点期间主窗口 a11y 树间歇清空（look
        只剩窗口头），发送定位全部扑空。搜索定位会话后弹窗会残留，故每次
        发送前清理；弹窗关闭时焦点自动回到主窗口。
        """
        try:
            data = self._get("/desktop")
        except Exception:
            return
        windows = data.get("windows") if isinstance(data, dict) else data
        for w in (windows or []):
            if not isinstance(w, dict) or w.get("id") == keep_id:
                continue
            is_popup = (str(w.get("app_id") or "") == "WeChatAppEx"
                        and (w.get("title") or "") == "微信")
            if is_popup:
                try:
                    self._tool("window", action="close", window=w.get("id"))
                    time.sleep(0.5)
                except Exception:
                    pass

    # ---- 动作 ----

    def click(self, node_or_ref):
        ref = node_or_ref.get("ref") if isinstance(node_or_ref, dict) else node_or_ref
        return self._tool("click", ref=ref)

    def type_text(self, text):
        return self._tool("type", text=text)

    def press(self, key):
        # pelorus key 工具参数名为 keys（复数）
        return self._tool("key", keys=key)

    def screenshot(self):
        return self._tool("screenshot")

    # ---- 登录态判别与二维码唤出（断联通知附件，2026-12-24 真机口径）----
    # 真机核实（lan-72 wx1）：登出后登录窗 app_id 同为 'wechat'、标题同为「微信」，
    # find_wechat_window 会命中——窗口存在 ≠ 已登录。两种登录窗形态：
    # - 记忆会话一键登录页：label「当前登录用户X」+ button「进入微信」/「切换账号」（屏上无 QR）
    # - 扫码登录页：label「扫码登录」+ button「二维码」
    # 主窗口特征：搜索 TextBox / 发送按钮 / 会话列表 item。

    _LOGIN_WINDOW_MARKERS = ("进入微信", "当前登录用户", "扫码登录")

    def is_login_window(self, window=None) -> bool:
        """窗口是否登录窗（look 命中登录特征任一即判登录窗）。

        look 异常时按 False 处理（调用方保持在线语义，API 抖动不误报掉线）。"""
        try:
            text = self._look(window) if window else self._look()
        except Exception:
            return False
        return any(m in text for m in self._LOGIN_WINDOW_MARKERS)

    def switch_to_qr_login(self) -> bool:
        """登录窗停在「进入微信」一键登录页（无 QR）时点「切换账号」换出扫码页。

        仅应在账号已掉线的告警语境调用（账号本就未登录，切换登录方式无副作用）。
        返回是否成功进入扫码页。"""
        try:
            wid = self.find_wechat_window()
            if wid is None:
                return False
            out = self._look(wid)
            if "扫码登录" in out:
                return True  # 已在扫码页
            ref, _ = self._find_line(out, "切换账号")
            if ref is None:
                return False
            self.click(ref)
            time.sleep(1.5)
            out = self._look(wid)
            return "扫码登录" in out
        except Exception:
            return False

    # ---- 发送主流程（look-based，2026-12-23 真机口径重写）----

    def _locate_and_focus_input(self, chat_name):
        """打开目标会话并定位聚焦输入框（send_text / send_image 共用前置）。

        返回 (wid, input_ref)；定位失败 (None, None)。
        会话定位优先 look 会话列表按名称前缀精确匹配（look 是名称寻址，
        不受列表顺序影响）；列表没有才走搜索框（设计纪律：禁按坐标点行）。
        """
        wid = self.find_wechat_window()
        if wid is None:
            return None, None

        # 0) 清理内嵌浏览器弹窗（搜一搜/小程序）：弹窗抢焦点会让主窗口树清空
        self.close_popup_windows(wid)
        wid = self.find_wechat_window() or wid

        # 1) 打开会话。定位失败重试 3 次（2026-12-24 真机：瞬时 UI 状态/look
        #    空返回导致单次 look 双扑空，极速失败）；会话已开（输入框已在）
        #    时短路，避免搜索兜底误判。
        opened = False
        out = self._look(wid)
        for _ in range(3):
            if self._find_input_box(out, chat_name):
                opened = True  # 会话已打开（上次发送残留），直接进入敲入
                break
            ref = self._find_list_item(out, chat_name)
            if ref is not None:
                self.click(ref)
                time.sleep(0.5)
                opened = True
                break
            search_ref, _ = self._find_line(out, "搜索", role="TextBox")
            if search_ref is None:
                search_ref, _ = self._find_line(out, "搜索")
            if search_ref is not None:
                self.click(search_ref)
                time.sleep(0.3)
                self.type_text(chat_name)
                time.sleep(1.2)
                # 搜索关键词会唤起搜一搜弹窗（WeChatAppEx）抢焦点，
                # 先关弹窗再回读主窗口（否则 look 空树）
                self.close_popup_windows(wid)
                # 重新 look 取新引用（搜索弹窗/列表已变）
                out = self._look(wid)
                ref = self._find_list_item(out, chat_name)
                if ref is not None:
                    self.click(ref)
                    time.sleep(0.5)
                else:
                    # 兜底：回车选中第一个结果
                    self.press("Return")
                    time.sleep(0.5)
                opened = True
                break
            time.sleep(1.5)
            out = self._look(wid)
        if not opened:
            return None, None

        # 2) 输入框（focused text 控件）定位
        # 真机实测：开群后输入框 [focused] 标记出现有时延（渲染节奏不定，
        # 单次 look 常扑空）——重试 look，并按「text 控件名 == 会话名」兜底
        # （聊天视图内该节点唯一；标题栏带未读数/计数后缀不重名）
        inp = None
        for _ in range(5):
            out = self._look(wid)
            inp = self._find_input_box(out, chat_name)
            if inp:
                break
            time.sleep(1.2)
        if inp is None:
            log.warning("wechat 发送失败 chat=%r 输入框未定位（look 重试 5 次）", chat_name)
            return None, None
        self.click(inp)
        time.sleep(0.2)
        return wid, inp

    def send_text(self, chat_name: str, text: str) -> tuple:
        """打开目标会话 → 敲入 → 发送 → 回读核实。

        返回 (status, verified, error)：status ∈ sent/failed。
        """
        try:
            wid, inp = self._locate_and_focus_input(chat_name)
            if wid is None:
                if self.find_wechat_window() is None:
                    return "failed", False, "wechat window not found"
                return "failed", False, "session not located (list/search/input all missed)"
            if inp is None:
                return "failed", False, "input box not found"

            # 敲入正文。换行折叠：pelorus type 遇 \n 等价回车，多行回复会逐行
            # 提前发出；Phase 1 折叠为单条气泡（排版让位于完整性）
            self.type_text(text.replace("\r", " ").replace("\n", " "))
            time.sleep(0.4)

            # 3) 发送：优先点「发送」按钮——群聊回复带 @ 前缀会唤起选人弹层，
            # Return 会被弹层劫持（选中成员而非发送）；弹层开着时按钮点击实测可发。
            # 按钮缺失（禁用/改版）兜底 Return。
            out = self._look(wid)
            send_ref = self._find_send_button(out)
            if send_ref is not None:
                self.click(send_ref)
            else:
                self.press("Return")
            time.sleep(1.2)
            out = self._look(wid)
            if not self._sent_check(out, chat_name, text):
                # 回读未见 → 输入框仍有内容（弹层吞了/渲染延迟），补一次发送动作
                inp2 = self._find_focused_text(out)
                send_ref2 = self._find_send_button(out)
                if inp2 is not None and send_ref2 is not None:
                    self.click(send_ref2)
                    time.sleep(1.2)
                    out = self._look(wid)
            verified = self._sent_check(out, chat_name, text)
            return "sent", verified, None
        except Exception as e:
            return "failed", False, repr(e)[:200]

    def _sent_check(self, look_text, chat_name, text):
        """回读核实：消息列表出现本次文本（look 的消息历史 item 含正文）。"""
        probe = text.strip()[:24]
        if not probe:
            return False
        for ref, line in self._parse_lines(look_text):
            if "list item" in line and probe in self._quoted(line):
                return True
        return False

    # ---- 图片发送（M1，设计 §2.3：docker 剪贴板 + ctrl+v 粘贴）----

    _IMAGE_REMOTE_BASE = "/tmp/wrc_paste_%s.png"

    def send_image(self, chat_name: str, image_path: str) -> tuple:
        """图片发送：docker cp → xclip 剪贴板 → ctrl+v → 点发送 → 两段核实。

        返回 (status, verified, error)，与 send_text 同构。
        - 粘贴核实为宽松口径：look 树出现图片节点/缩略图即算，找不到按
          unverified 处理（继续点发送，最终以发送后图片节点消失为准）
        - 发送后核实：图片节点已消失（输入框清空）→ verified=True
        - 容器内 /tmp 临时文件发送后清理（finally 兜底）
        """
        container = self.container_name or ""
        if not container or not CONTAINER_NAME_RE.match(container):
            return "failed", False, "wechat container not configured/allowed"
        if self.docker_ops is None:
            return "failed", False, "docker ops not configured"
        if not image_path or not os.path.exists(image_path):
            return "failed", False, "image file missing: %s" % image_path
        remote = self._IMAGE_REMOTE_BASE % uuid.uuid4().hex[:12]
        pasted = False
        try:
            self.docker_ops.put_file(container, image_path, remote)
            code, out_text = self.docker_ops.exec(
                container,
                ["xclip", "-selection", "clipboard", "-t", "image/png", "-i", remote],
                env=["DISPLAY=:20"],
            )
            if code != 0:
                return "failed", False, "xclip failed exit=%s: %s" % (code, out_text[:160])

            wid, _inp = self._locate_and_focus_input(chat_name)
            if wid is None:
                return "failed", False, "session/input not located"
            self.press("ctrl+v")
            time.sleep(1.2)
            out = self._look(wid)
            pasted = self._image_pasted_check(out)
            if not pasted:
                # 宽松核实：缩略图节点未现按 unverified 处理，仍尝试发送
                #（部分版本粘贴后树里无独立图片节点，仅发送按钮解除禁用）
                log.info("wechat 图片粘贴未核实到缩略图节点 chat=%r，继续尝试发送", chat_name)

            send_ref = self._find_send_button(self._look(wid))
            if send_ref is None:
                return "failed", False, "send button not found"
            self.click(send_ref)
            time.sleep(1.5)

            out = self._look(wid)
            cleared = not self._image_pasted_check(out)
            if not cleared and pasted:
                # 图片节点仍在输入区（弹层吞了/渲染延迟），补一次发送动作
                send_ref2 = self._find_send_button(out)
                if send_ref2 is not None:
                    self.click(send_ref2)
                    time.sleep(1.5)
                    out = self._look(wid)
                    cleared = not self._image_pasted_check(out)
            return "sent", cleared, None
        except Exception as e:
            return "failed", False, repr(e)[:200]
        finally:
            try:
                self.docker_ops.remove_file(container, remote)
            except Exception:
                pass

    def _image_pasted_check(self, look_text):
        """宽松核实：look 树出现图片/缩略图节点（image/图片/img 关键词）。"""
        for _ref, line in self._parse_lines(look_text):
            low = line.lower()
            if "image" in low or "图片" in line or '"img"' in low:
                return True
        return False


def _is_png_file(path: str) -> bool:
    """按 magic bytes 判断文件是否 PNG（xclip 粘贴口径 image/png）。"""
    try:
        with open(path, "rb") as f:
            return f.read(8) == b"\x89PNG\r\n\x1a\n"
    except OSError:
        return False


def _convert_to_png(src: str, dst: str) -> None:
    """非 PNG 图片转 PNG（ffmpeg，M1 镜像内置）。失败抛 RuntimeError 由上层降级 failed。"""
    proc = subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-i", src, "-frames:v", "1", "-vcodec", "png", dst],
        capture_output=True, timeout=30)
    if proc.returncode != 0 or not os.path.exists(dst) or os.path.getsize(dst) == 0:
        raise RuntimeError("ffmpeg png convert failed: %s"
                           % proc.stderr.decode(errors="replace")[:160])


class OutboundSender:
    """出站发送消费者（每绑定一个线程，串行拟人节奏）。"""

    def __init__(self, state, client, settings, bind_id, token, chat_name_resolver,
                 desktop=None):
        self.state = state
        self.client = client
        self.settings = settings
        self.bind_id = bind_id
        self.token = token
        self.chat_name_resolver = chat_name_resolver  # callable(target_id) -> chat_name
        self.desktop = desktop  # SelkiesDesktop | None（未配置则发送降级跳过）
        self.stop_event = threading.Event()
        self.cursor = 0
        self.consecutive_fail = 0
        self.unverified_streak = 0  # sent_unverified 连续计数（F2：与 failed 分开，3 倍阈值才熔断）
        self.circuit_open = False
        self.paused = False  # 平台侧配置漂移/停用态：暂停发送（消息仍拉取暂存，按 expire_at 过期放弃）
        # 出站轮询间隔：None = 用 default_poll_interval_sec；平台下发配置后由 BindRuntime 注入
        self.poll_interval_sec = None
        self.stats = {"sent": 0, "failed": 0, "expired": 0, "sent_unverified": 0}

    # ---- 游标持久化 ----

    def load_cursor(self):
        val = self.state.get_meta("outbound_cursor:%s" % self.bind_id)
        self.cursor = int(val or 0)
        return self.cursor

    def save_cursor(self):
        self.state.set_meta("outbound_cursor:%s" % self.bind_id, str(self.cursor))

    # ---- 主循环 ----

    def run(self):
        self.load_cursor()
        while not self.stop_event.is_set():
            # 平台下发的 poll_interval_sec 优先（绑定详情/心跳响应注入），缺省回落环境配置
            interval = self.poll_interval_sec or self.settings.default_poll_interval_sec
            try:
                self._poll_once()
            except Exception as e:
                log.warning("outbound 轮询失败 bind=%s: %s", self.bind_id, e)
                interval = min(interval, 15.0)
            self.stop_event.wait(interval)

    def _poll_once(self):
        resp = self.client.fetch_outbound(self.bind_id, self.token,
                                          cursor=self.cursor, limit=5)
        if self.paused:
            # 暂停态：游标照常推进（服务端已不下发未暂停时段的消息），本地发送暂停
            try:
                self.cursor = int(resp.get("cursor") or self.cursor)
                self.save_cursor()
            except (TypeError, ValueError):
                pass
            return
        items = (resp or {}).get("items") or []
        if items:
            self.state.put_outbound(items)
            try:
                self.cursor = int(resp.get("cursor") or self.cursor)
                self.save_cursor()
            except (TypeError, ValueError):
                pass
        for row in self.state.pending_outbound():
            self._process_one(row)

    def _process_one(self, row):
        # 行结构（state.pending_outbound）：后两列为 M1 媒体扩展（旧库/旧行缺省 text）
        oid, target_id, chat_type, kind = row[0], row[1], row[2], row[3]
        text = row[5]
        expire_at = row[6]
        media_type = row[7] if len(row) > 7 else "text"
        media_b64 = row[8] if len(row) > 8 else ""
        now = time.time()
        results = []
        if expire_at and _to_epoch(expire_at) <= now:
            results.append(("expired", False, "expire_at passed"))
            self.stats["expired"] += 1
        elif self.state.sent_recorded(oid):
            # 未 ACK 重投：本地已敲入过，不重复敲入（幂等），补 ACK
            results.append(("sent", False, "already_sent_local"))
        elif self.circuit_open:
            return  # 熔断期间保持 pending，恢复后重投
        elif self.desktop is None:
            return  # 未配置 desktop API（M3 真机项待配置），保持 pending
        else:
            chat_name = self.chat_name_resolver(target_id) or ""
            if media_type == "image" and media_b64:
                status, verified, error = self._send_image_row(chat_name, media_b64)
            else:
                status, verified, error = self.desktop.send_text(chat_name, text)
            if status != "sent":
                # 临时排查日志：失败原因（error 虽随 ACK 落库，熔断排查需本地可见）
                log.warning("wechat 发送失败 bind=%s outbound=%s chat=%r type=%s err=%s",
                            self.bind_id, oid, chat_name, media_type, error)
            results.append((status, verified, error))
            if status == "sent":
                # 敲入完成即记录（未 ACK 重投时防重复敲入，设计 §5.2 ACK 幂等）
                self.state.record_sent(oid)
            self._record_outcome(status, verified)
            self._pace()
        for status, verified, error in results:
            self.state.record_ack(oid, status, verified)
            if status in ("sent", "expired"):
                self.state.pop_outbound(oid)
            self._ack([(oid, status, verified, error)])

    def _send_image_row(self, chat_name, media_b64) -> tuple:
        """媒体出站条目：base64 → 本地临时文件 →（非 PNG 先转 PNG）→ send_image。

        xclip 粘贴口径为 image/png，平台下发的可能是 JPEG 等原始字节，落盘后按
        magic bytes 判别，非 PNG 经 ffmpeg 转 PNG（M1 镜像已含 ffmpeg）。临时文件
        finally 清理；发送失败不回退文本（平台侧超限/失败已降级文本条目，连接器
        回退会造成双发）。
        """
        fd, path = tempfile.mkstemp(prefix="wrc_out_", suffix=".img")
        tmp_files = [path]
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(base64.b64decode(media_b64))
            if not _is_png_file(path):
                fd2, png_path = tempfile.mkstemp(prefix="wrc_out_", suffix=".png")
                os.close(fd2)
                tmp_files.append(png_path)
                _convert_to_png(path, png_path)
                path = png_path
            return self.desktop.send_image(chat_name, path)
        except Exception as e:
            return "failed", False, "image row send error: %r" % (e,)[:180]
        finally:
            for p in tmp_files:
                try:
                    os.unlink(p)
                except OSError:
                    pass

    def _record_outcome(self, status, verified):
        # F2（2026-12-24 真机）：sent_unverified 与 failed 不再同门槛计入熔断。
        # 微信客户端重登后渲染慢，_sent_check look 回读连续找不到新消息文本（消息
        # 实际已落群），verified=0 连锁触发熔断降级压住后续发送（outbound 被压
        # 6.5 分钟需重启恢复）。改为：failed 维持原阈值熔断（真实失败从严）；
        # unverified 单独计数、3 倍阈值才熔断（回读口径不稳定的容忍度更高），
        # 且 verified=True 恢复时双清零。
        if status == "failed":
            self.stats["failed"] += 1
            self.consecutive_fail += 1
            self.unverified_streak = 0
        elif status == "sent" and not verified:
            self.stats["sent_unverified"] += 1
            self.unverified_streak += 1
            self.consecutive_fail = 0
        else:
            self.stats["sent"] += 1
            self.consecutive_fail = 0
            self.unverified_streak = 0
        unverified_break = self.settings.send_fail_circuit_break * 3
        if self.consecutive_fail >= self.settings.send_fail_circuit_break:
            self.circuit_open = True
            log.error("发送连续失败熔断 bind=%s fails=%d（绑定降级，人工介入后重启恢复）",
                      self.bind_id, self.consecutive_fail)
        elif self.unverified_streak >= unverified_break:
            self.circuit_open = True
            log.error("发送连续未核实熔断 bind=%s unverified=%d（回读核实连续失败，"
                      "绑定降级，人工介入后重启恢复）", self.bind_id, self.unverified_streak)

    def _ack(self, results):
        payload = [{"outbound_id": oid, "status": status, "verified": verified,
                    "error": error} for oid, status, verified, error in results]
        try:
            self.client.ack_outbound(self.bind_id, self.token, payload)
        except Exception as e:
            # ACK 失败不重敲：平台重投由本地 sent_records 幂等兜底
            log.warning("ACK 失败 bind=%s oid=%s: %s", self.bind_id, results[0][0], e)

    def _pace(self):
        """发送最小间隔 3-10s 随机（拟人节奏，设计 §8.1）。"""
        delay = random.uniform(self.settings.send_min_interval_sec,
                               self.settings.send_max_interval_sec)
        self.stop_event.wait(delay)

    def stop(self):
        self.stop_event.set()


def _to_epoch(value) -> float:
    """expire_at 兼容 epoch 秒 / 'YYYY-MM-DD HH:MM:SS'。"""
    if isinstance(value, (int, float)):
        return float(value)
    try:
        import datetime
        return datetime.datetime.strptime(str(value)[:19],
                                          "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return 0.0
