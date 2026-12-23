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
"""

import logging
import random
import threading
import time

log = logging.getLogger("wrc.sender")

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None


class SelkiesDesktop:
    """selkies desktop API 客户端（每绑定一个）。"""

    def __init__(self, base_url, username, password, timeout=15.0):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout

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

    # ---- 查询 ----

    def find_wechat_window(self):
        """GET /desktop 找微信主窗口 id（窗口 id 每次现查）。"""
        data = self._get("/desktop")
        for w in self._iter_nodes(data):
            name = str(w.get("name") or "")
            if "微信" in name or "WeChat" in name:
                return w.get("id")
        return None

    def window_tree(self, wid):
        return self._get("/window/%s/tree" % wid)

    @staticmethod
    def _iter_nodes(obj):
        """深度遍历树 JSON，yield 所有 dict 节点。"""
        if isinstance(obj, dict):
            yield obj
            for v in obj.values():
                yield from SelkiesDesktop._iter_nodes(v)
        elif isinstance(obj, list):
            for v in obj:
                yield from SelkiesDesktop._iter_nodes(v)

    def find_ref(self, tree, needle, role=None):
        """按名称子串（可选 role 过滤）找第一个控件引用 [eN]。"""
        for n in self._iter_nodes(tree):
            name = str(n.get("name") or "")
            if needle in name and (role is None or n.get("role") == role):
                ref = n.get("ref")
                if ref:
                    return ref, n
        return None, None

    def find_textbox(self, tree):
        """找输入框：Tree 内所有 TextBox 取 bounds 面积最大者。"""
        best, best_area = None, 0
        for n in self._iter_nodes(tree):
            if n.get("role") not in ("TextBox", "textarea", "entry"):
                continue
            b = n.get("bounds") or {}
            area = max(1, (b.get("width") or 0) * (b.get("height") or 0))
            if area >= best_area:
                best, best_area = n, area
        return best

    # ---- 动作 ----

    def click(self, node_or_ref):
        ref = node_or_ref.get("ref") if isinstance(node_or_ref, dict) else node_or_ref
        return self._tool("click", ref=ref)

    def type_text(self, text):
        return self._tool("type", text=text)

    def press(self, key):
        return self._tool("key", key=key)

    def screenshot(self):
        return self._tool("screenshot")

    # ---- 发送主流程 ----

    def send_text(self, chat_name: str, text: str) -> tuple:
        """打开目标会话 → 敲入 → 发送 → 回读核实。

        返回 (status, verified, error)：status ∈ sent/failed。
        """
        try:
            wid = self.find_wechat_window()
            if wid is None:
                return "failed", False, "wechat window not found"
            tree = self.window_tree(wid)
            # 1) 搜索定位目标会话（会话列表顺序会变，禁按坐标点行，踩坑 4.4）
            search_ref, _ = self.find_ref(tree, "搜索", role="TextBox")
            if search_ref is None:
                search_ref, _ = self.find_ref(tree, "搜索")
            if search_ref is None:
                return "failed", False, "search box not found"
            self.click(search_ref)
            time.sleep(0.3)
            self.type_text(chat_name)
            time.sleep(1.0)
            # 搜索结果在独立弹窗（踩坑 4.5）：遍历全部窗口找匹配 list item
            hit = self._click_search_result(chat_name)
            if hit is None:
                # 兜底：主窗口回车选中第一个结果
                self.press("Return")
            time.sleep(0.5)
            # 2) 敲入正文并发送
            tree = self.window_tree(wid)
            box = self.find_textbox(tree)
            if box is None:
                return "failed", False, "input box not found"
            self.click(box)
            self.type_text(text)
            self.press("Return")
            # 3) 回读核实：输入框已清空 → verified（踩坑 4.3：重新取树）
            time.sleep(0.8)
            tree = self.window_tree(wid)
            box2 = self.find_textbox(tree)
            value = str((box2 or {}).get("value") or (box2 or {}).get("text") or "")
            verified = value.strip() == ""
            return "sent", verified, None
        except Exception as e:
            return "failed", False, repr(e)[:200]

    def _click_search_result(self, chat_name):
        """搜索弹窗中点击精确匹配的会话项。"""
        try:
            data = self._get("/desktop")
            windows = data.get("windows") if isinstance(data, dict) else data
            for w in (windows or []):
                if not isinstance(w, dict):
                    continue
                wid = w.get("id")
                if wid is None:
                    continue
                try:
                    tree = self.window_tree(wid)
                except Exception:
                    continue
                for n in self._iter_nodes(tree):
                    role = n.get("role") or ""
                    name = str(n.get("name") or "")
                    if "item" in role.lower() and name == chat_name:
                        ref = n.get("ref")
                        if ref:
                            self.click(ref)
                            return True
        except Exception:
            pass
        return None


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
        self.circuit_open = False
        self.paused = False  # 平台侧配置漂移/停用态：暂停发送（消息仍拉取暂存，按 expire_at 过期放弃）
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
            interval = self.settings.default_poll_interval_sec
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
        oid, target_id, chat_type, kind, reply_to, text, expire_at = row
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
            status, verified, error = self.desktop.send_text(chat_name, text)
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

    def _record_outcome(self, status, verified):
        if status == "failed":
            self.stats["failed"] += 1
            self.consecutive_fail += 1
        elif status == "sent" and not verified:
            self.stats["sent_unverified"] += 1
            self.consecutive_fail += 1  # sent_unverified 从严计入熔断（设计 §5.2）
        else:
            self.stats["sent"] += 1
            self.consecutive_fail = 0
        if self.consecutive_fail >= self.settings.send_fail_circuit_break:
            self.circuit_open = True
            log.error("发送连续失败熔断 bind=%s fails=%d（绑定降级，人工介入后重启恢复）",
                      self.bind_id, self.consecutive_fail)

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
