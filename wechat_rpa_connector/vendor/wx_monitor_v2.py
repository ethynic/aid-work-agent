#!/usr/bin/env python3
"""实时监控 v2：主库基线 + WAL 当前代叶子页直读（不合并，绕开 WCDB 改动的 commit 语义）。
用法: python3 -I wx_monitor_v2.py <db_storage路径> <db_keys.json> [输出文件]
原理:
  - 主库整库解密 → btree 遍历建 pgno→表 映射 + 每表 sort_seq 基线
  - WAL 按 salt1 代际取当前代（最大 salt1），HMAC 校验后作为页 overlay
  - overlay 内页传递映射给新分配页；仅解析归属 Msg_/Name2Id 的表叶页
  - 行按 sort_seq 去重增量输出，正文 zstd 解压
aid-work-agent vendor 补丁（2026-12-23，仅输出层，核心解密/水位逻辑不动）:
  - 环境变量 WX_MONITOR_JSON=1：消息行输出 JSON Lines（chat_id/local_id/sort_seq/
    local_type/sender_wxid/sender_name/msg_ts/text 全量不截断），状态日志改走 stderr
  - 环境变量 WX_MONITOR_STATUS_FILE=<path>：每轮结束原子写 JSON 状态文件
    （水位表、近期会话 seen_chats、last_error），供连接器心跳 recent_chats 与 doctor
"""
import hashlib, hmac as hm, json, os, sqlite3, struct, subprocess, sys, time
from collections import defaultdict
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

PAGE_SZ, RESERVE = 4096, 80
HDR = b"SQLite format 3\x00"
POLL = 3.0
SHM = "/dev/shm/wxmon2"
os.makedirs(SHM, exist_ok=True)

DBROOT, KEYS_PATH = sys.argv[1], sys.argv[2]
KEYS = json.load(open(KEYS_PATH))
# vendor 补丁 C（读取层兼容）：passive_scan_poc --json-out 写出 {"databases": {...}}
# 嵌套结构（vendor README 补丁 B），keytrap 文本转 JSON 为顶层平铺映射——两种都接受
if isinstance(KEYS, dict) and isinstance(KEYS.get("databases"), dict):
    KEYS = KEYS["databases"]
OUT = open(sys.argv[3], "a", buffering=1) if len(sys.argv) > 3 else sys.stdout

# ---- vendor 补丁：JSON 行输出 + 状态文件 ----
JSON_MODE = os.environ.get("WX_MONITOR_JSON") == "1"
STATUS_PATH = os.environ.get("WX_MONITOR_STATUS_FILE") or ""

def log(*a):
    # JSON 模式下 stdout 只承载消息 JSON 行，状态日志改走 stderr
    if JSON_MODE:
        sys.stderr.write(" ".join(str(x) for x in a) + "\n")
    else:
        OUT.write(" ".join(str(x) for x in a) + "\n")

def log_msg(obj):
    """消息行：JSON 模式输出结构化 JSON（全量不截断），普通模式保持人类可读文本。

    vendor 补丁 E（缓冲修复）：连接器以 `python -I` 启动本脚本，isolated mode 忽略
    PYTHONUNBUFFERED，stdout 为 8KB 块缓冲——少量消息行永远攒不满缓冲，管道读端
    （连接器 pump 线程）阻塞收不到任何行。每行写后显式 flush。
    """
    if JSON_MODE:
        OUT.write(json.dumps(obj, ensure_ascii=False) + "\n")
        OUT.flush()
    else:
        ts = time.strftime("%H:%M:%S", time.localtime(obj.get("msg_ts") or 0))
        text = str(obj.get("text", "")).replace("\n", " ")[:150]
        OUT.write("[%s] %s | %s: %s\n" % (ts, obj.get("chat_name", ""), obj.get("sender_name", ""), text))
        OUT.flush()

# 近期会话与轮次状态（连接器心跳 recent_chats / doctor 诊断消费）
seen_chats = {}   # chat_id -> {"chat_id","chat_name","chat_type","last_ts"}
_state = {"rounds": 0, "last_error": None, "started": time.time()}

def chat_type_of(chat_id):
    return "group" if str(chat_id).endswith("@chatroom") else "direct"

def write_status(baseline_ready, last_seq):
    if not STATUS_PATH:
        return
    try:
        snap = {
            "ts": time.time(),
            "pid": os.getpid(),
            "started": _state["started"],
            "rounds": _state["rounds"],
            "baseline_ready": baseline_ready,
            "last_error": _state["last_error"],
            "tables": dict(last_seq),
            "chats": sorted(seen_chats.values(), key=lambda c: -c.get("last_ts", 0))[:100],
        }
        tmp = STATUS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(snap, f, ensure_ascii=False)
        os.replace(tmp, STATUS_PATH)
    except Exception as e:
        sys.stderr.write("[monitor2] status write fail: %r\n" % (e,))
# ---- vendor 补丁结束 ----

def read_stable(path, tries=4):
    d = open(path, "rb").read()
    for i in range(tries - 1):
        time.sleep(0.15)
        d2 = open(path, "rb").read()
        if len(d2) == len(d):
            return d
        d = d2
    return d

def dec_page(pgno, page, key):
    iv = page[PAGE_SZ - RESERVE:PAGE_SZ - RESERVE + 16]
    ct = page[16:PAGE_SZ - RESERVE] if pgno == 1 else page[0:PAGE_SZ - RESERVE]
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    pt = dec.update(ct) + dec.finalize()
    return (HDR + pt) if pgno == 1 else pt

def make_mac_key(salt16):
    return hashlib.pbkdf2_hmac("sha512", key, bytes(b ^ 0x3A for b in salt16), 2, dklen=32)

def page_hmac_ok(mk, page, pgno):
    data = page[16:PAGE_SZ - RESERVE + 16] if pgno == 1 else page[0:PAGE_SZ - RESERVE + 16]
    d = hm.new(mk, data, hashlib.sha512)
    d.update(struct.pack("<I", pgno))
    return hm.compare_digest(d.digest(), page[PAGE_SZ - 64:])

def varint(b, i):
    n = 0
    for k in range(9):
        c = b[i]; i += 1
        if k == 8:
            return (n << 8) | c, i
        n = (n << 7) | (c & 0x7F)
        if not c & 0x80:
            return n, i
    return n, i

def parse_record(buf):
    hlen, i = varint(buf, 0)
    types = []
    while i < hlen:
        t, i = varint(buf, i)
        types.append(t)
    vals, i = [], hlen
    for t in types:
        if t == 0: vals.append(None)
        elif 1 <= t <= 6:
            n = {1: 1, 2: 2, 3: 3, 4: 4, 5: 6, 6: 8}[t]
            vals.append(int.from_bytes(buf[i:i + n], "big", signed=True)); i += n
        elif t == 7: vals.append(struct.unpack(">d", buf[i:i + 8])[0]); i += 8
        elif t == 8: vals.append(0)
        elif t == 9: vals.append(1)
        else:
            n = (t - 13) // 2 if t % 2 else (t - 12) // 2
            v = buf[i:i + n]; i += n
            vals.append(v.decode("utf-8", errors="replace") if t % 2 else v)
    return vals

class DbReader:
    """单库读取：main + WAL overlay"""
    def __init__(self, db_path, enc_key):
        self.path = db_path
        self.key = enc_key
        self.mk = None

    def poll(self):
        """返回 (plain_pages dict, overlay dict pgno→pt)"""
        main = read_stable(self.path)
        if not self.mk:
            self.mk = make_mac_key(main[:16])
        plain = {}
        for i in range(len(main) // PAGE_SZ):
            pg = main[i * PAGE_SZ:(i + 1) * PAGE_SZ]
            if pg[:16] == HDR:
                plain[i + 1] = pg
            else:
                try:
                    plain[i + 1] = dec_page(i + 1, pg, self.key)
                except Exception:
                    pass
        # WAL → 当前代 overlay（salt1 最大的一代）
        overlay = {}
        if os.path.exists(self.path + "-wal"):
            wal = read_stable(self.path + "-wal")
            frames = []
            off = 32
            while off + 24 + PAGE_SZ <= len(wal):
                pgno, dbsz, fs1, fs2 = struct.unpack(">4I", wal[off:off + 16])
                frames.append((fs1, fs2, pgno, wal[off + 24:off + 24 + PAGE_SZ]))
                off += 24 + PAGE_SZ
            if frames:
                cur = max(f[0] for f in frames)
                for fs1, fs2, pgno, page in frames:
                    if fs1 != cur:
                        continue
                    if page_hmac_ok(self.mk, page, pgno):
                        try:
                            overlay[pgno] = dec_page(pgno, page, self.key)
                        except Exception:
                            pass
        return plain, overlay

    def get_page(self, pgno, plain, overlay):
        return overlay.get(pgno) or plain.get(pgno)

    def leaf_rows(self, pg, rowid_page1=False, plain=None, overlay=None):
        """表叶页 → [(rowid, vals, overflow)]；溢出链自动重组；非叶页返回 None"""
        hdr = 100 if rowid_page1 else 0
        if len(pg) < hdr + 8 or pg[hdr] != 13:
            return None
        ncell = struct.unpack(">H", pg[hdr + 3:hdr + 5])[0]
        U = PAGE_SZ - RESERVE - hdr
        X = U - 35
        M = ((U - 12) * 32 // 255) - 23
        out = []
        for k in range(ncell):
            try:
                cp = struct.unpack(">H", pg[hdr + 8 + 2 * k:hdr + 10 + 2 * k])[0]
                plen, i = varint(pg, cp)
                rowid, i = varint(pg, i)
                ov = None
                if plen <= X:
                    rec = pg[i:i + plen]
                else:
                    K = M + ((plen - M) % (U - 4))
                    rec = pg[i:i + K]
                    ov = struct.unpack(">I", pg[i + K:i + K + 4])[0]
                    # 跟随溢出链补齐（每页 4B 下一页指针 + 内容）
                    remain = plen - K
                    while ov and remain > 0 and plain is not None:
                        opg = self.get_page(ov, plain, overlay)
                        if opg is None:
                            break
                        ov = struct.unpack(">I", opg[0:4])[0]
                        take = min(remain, PAGE_SZ - RESERVE - 4)
                        rec += opg[4:4 + take]
                        remain -= take
                out.append((rowid, parse_record(rec), ov))
            except Exception:
                continue
        return out

    def children(self, pg, rowid_page1=False):
        """内页 → 子页号列表"""
        hdr = 100 if rowid_page1 else 0
        t = pg[hdr] if len(pg) > hdr else 0
        if t not in (2, 5):
            return None
        n = struct.unpack(">H", pg[hdr + 3:hdr + 5])[0]
        ch = [struct.unpack(">I", pg[hdr + 8:hdr + 12])[0]]
        for k in range(n):
            cp = struct.unpack(">H", pg[hdr + 12 + 2 * k:hdr + 14 + 2 * k])[0]
            ch.append(struct.unpack(">I", pg[cp:cp + 4])[0])
        return ch

    def walk_btree(self, root, plain, overlay):
        """遍历表 btree，yield (src, rowid, vals, overflow, pgno)"""
        stack, vis = [root], set()
        while stack:
            p = stack.pop()
            if p in vis:
                continue
            vis.add(p)
            pg = self.get_page(p, plain, overlay)
            if pg is None:
                continue
            hdr = 100 if p == 1 else 0
            ch = self.children(pg, p == 1)
            if ch is not None:
                stack.extend(ch)
                continue
            rows = self.leaf_rows(pg, p == 1, plain, overlay)
            if rows:
                for rowid, vals, ov in rows:
                    yield ("overlay" if p in overlay else "main", rowid, vals, ov, p)

# ---- 全局状态 ----
key = bytes.fromhex(KEYS["message/message_0.db"])
contact_key = bytes.fromhex(KEYS["contact/contact.db"]) if "contact/contact.db" in KEYS else None
nick = {}
name_by_rowid = {}
rev_map = {}

def refresh_contact():
    try:
        r = DbReader(os.path.join(DBROOT, "contact/contact.db"), contact_key)
        plain, overlay = r.poll()
        # master → contact 表根
        root = None
        mroot = None
        for src, rowid, vals, ov, p in r.walk_btree(1, plain, overlay):
            if vals and vals[0] == "table":
                if vals[1] == "contact":
                    root = vals[3]
                elif vals[1] == "Name2Id":
                    mroot = vals[3]
        if root:
            for src, rowid, vals, ov, p in r.walk_btree(root, plain, overlay):
                if len(vals) >= 12 and isinstance(vals[1], str) and vals[1]:
                    nick[vals[1]] = vals[11] if isinstance(vals[11], str) else ""
    except Exception as e:
        log("[contact] refresh fail:", repr(e))

def refresh_revmap(reader, plain, overlay, tables):
    """message 库 Name2Id + contact 用户名 → md5 反查"""
    global name_by_rowid, rev_map
    ids = set()
    mroot = tables.get("Name2Id")
    if mroot:
        for src, rowid, vals, ov, p in reader.walk_btree(mroot, plain, overlay):
            if vals and isinstance(vals[0], str) and vals[0]:
                name_by_rowid[rowid] = vals[0]
                ids.add(vals[0])
    ids.update(nick.keys())
    rev_map = {"Msg_" + hashlib.md5(n.encode()).hexdigest(): n for n in ids}

def zstd_dec(b):
    if isinstance(b, bytes) and b[:4] == b"\x28\xb5\x2f\xfd":
        p = subprocess.run(["zstd", "-d"], input=b, capture_output=True)
        return p.stdout.decode("utf-8", errors="replace")
    if isinstance(b, bytes):
        return b.decode("utf-8", errors="replace")
    return b or ""

def main():
    refresh_contact()
    log("[monitor2] 启动，昵称 %d 个，基线采集..." % len(nick))
    reader = DbReader(os.path.join(DBROOT, "message/message_0.db"), key)
    last_seq = {}
    defer_count = {}  # 新分表追平暂缓计数（反查未命中重试，连免 10 轮放弃）
    ct_refresh = time.time()

    def emit_msg_row(tab, rowid, vals):
        """单行消息处理（vendor 补丁）：解密正文 → JSON 行输出 → seen_chats 更新。

        overlay 增量扫描与新分表追平共用；rev_map/nick/name_by_rowid 读全局最新值。
        """
        sid = vals[4] if len(vals) > 4 else 0
        ltype = vals[2] if len(vals) > 2 else 0
        ctime = vals[5] if len(vals) > 5 else 0
        mc = vals[12] if len(vals) > 12 else ""
        seq = vals[3] if len(vals) > 3 and isinstance(vals[3], int) else 0
        try:
            # 按 zstd 魔数分发（WCDB_CT_message_content 实测有 1/4 等多值，不可依赖）
            if isinstance(mc, bytes) and mc[:4] == b"\x28\xb5\x2f\xfd":
                content = zstd_dec(mc)
            elif isinstance(mc, bytes):
                content = mc.decode("utf-8", errors="replace")
            else:
                content = mc or ""
        except Exception as e:
            content = "<解压失败 %s>" % e
        chat_id = rev_map.get(tab, tab)
        cname = nick.get(chat_id, chat_id)
        skey = name_by_rowid.get(sid, "")
        sname = nick.get(skey, skey or "id%s" % sid)
        # zstd 正文格式 = "发送者wxid:\n内容"，前缀剥离（发送者已单独显示）
        pfx = skey + ":\n" if skey else ""
        if pfx and isinstance(content, str) and content.startswith(pfx):
            content = content[len(pfx):]
        log_msg({
            "kind": "msg", "chat_id": chat_id, "chat_name": cname,
            "chat_type": chat_type_of(chat_id),
            "local_id": rowid, "sort_seq": seq, "local_type": ltype,
            "sender_wxid": skey, "sender_name": sname, "msg_ts": ctime,
            "text": content,
        })
        if chat_id:
            prev = seen_chats.get(chat_id) or {}
            seen_chats[chat_id] = {"chat_id": chat_id, "chat_name": cname,
                                   "chat_type": chat_type_of(chat_id),
                                   "last_ts": max(ctime or 0, prev.get("last_ts", 0))}
    while True:
        try:
            t0 = time.time()
            plain, overlay = reader.poll()
            # master → 表根（overlay 优先，新表也能看到）
            tables = {}
            for src, rowid, vals, ov, p in reader.walk_btree(1, plain, overlay):
                if vals and vals[0] == "table" and vals[1]:
                    tables[vals[1]] = vals[3]
            msg_tabs = {n: r for n, r in tables.items() if n.startswith("Msg_")}
            # 基线（首轮）：全树扫描取每表 max(sort_seq)
            if not last_seq:
                for n, root in msg_tabs.items():
                    mx = 0
                    for src, rowid, vals, ov, p in reader.walk_btree(root, plain, {}):
                        if len(vals) > 3 and isinstance(vals[3], int):
                            mx = max(mx, vals[3])
                    last_seq[n] = mx
                refresh_revmap(reader, plain, overlay, tables)
                log("[monitor2] 基线 %d 个会话表，开始监听..." % len(last_seq))
            # 新出现的分表：先从主库建立基线，避免整表历史当新消息刷出。
            # vendor 补丁（2026-12-25）：① 新表出现时先刷新联系人映射再定基线——
            # rev_map 原本只在首轮基线构建，监控器启动后新建的群聊表名永远无法反查
            # 回 @chatroom id，候选列表只能出现裸 Msg_ 表名；② 建群/加群后的首批
            # 消息（msg_ts >= 监控器启动时刻）随基线一并追平输出，不再整段吞掉。
            new_tabs = [(n, root) for n, root in msg_tabs.items() if n not in last_seq]
            if new_tabs:
                refresh_contact()
                refresh_revmap(reader, plain, overlay, tables)
            for n, root in new_tabs:
                mx = 0
                catch_rows = []
                for src, rowid, vals, ov, p in reader.walk_btree(root, plain, {}):
                    if len(vals) > 3 and isinstance(vals[3], int):
                        seq = vals[3]
                        if seq > mx:
                            mx = seq
                        ctime = vals[5] if len(vals) > 5 and isinstance(vals[5], int) else 0
                        if ctime >= _state["started"]:
                            catch_rows.append((seq, rowid, vals))
                if catch_rows and not rev_map.get(n):
                    # 反查未命中（群刚建、contact 条目未落库）：本轮不建基线留到下轮
                    # 追平，防止这批启动后消息被基线永久吞掉；连免 10 轮仍未命中则
                    # 放弃追平回退旧行为（整表重放由平台 client_msg_id 幂等兜底）
                    defer_count[n] = defer_count.get(n, 0) + 1
                    if defer_count[n] <= 10:
                        log("[monitor2] 新分表 %s 反查未命中，暂缓建基线待下轮追平（第 %d 次）"
                            % (n, defer_count[n]))
                        continue
                    log("[monitor2] 新分表 %s 连续未命中，放弃追平直接建基线 seq=%d" % (n, mx))
                defer_count.pop(n, None)
                # 水位在追平输出全部成功后推进（与 overlay 路径「emit 成功才推水位」一致）
                if catch_rows and rev_map.get(n):
                    log("[monitor2] 新分表 %s，基线 seq=%d，追平启动后消息 %d 条"
                        % (rev_map.get(n, n), mx, len(catch_rows)))
                    for seq, rowid, vals in sorted(catch_rows, key=lambda x: x[0]):
                        emit_msg_row(n, rowid, vals)
                last_seq[n] = mx
                if not catch_rows:
                    log("[monitor2] 新分表 %s，基线 seq=%d" % (rev_map.get(n, n), mx))
            # WAL overlay 中新分配页的归属：内页传递映射
            pg2tab = {}
            for n, root in tables.items():
                stack, vis = [root], set()
                while stack:
                    p = stack.pop()
                    if p in vis:
                        continue
                    vis.add(p)
                    pg2tab.setdefault(p, n)
                    pg = reader.get_page(p, plain, overlay)
                    if pg is None:
                        continue
                    ch = reader.children(pg, p == 1)
                    if ch:
                        stack.extend(ch)
            changed = True
            while changed:  # overlay 内页 → 未映射子页传递归属
                changed = False
                for pgno, pg in overlay.items():
                    ch = reader.children(pg)
                    if ch:
                        owner = pg2tab.get(pgno)
                        if owner:
                            for cpg in ch:
                                if cpg not in pg2tab:
                                    pg2tab[cpg] = owner
                                    changed = True
            # 解析 overlay 表叶页
            new_count = 0
            for pgno, pg in sorted(overlay.items()):
                tab = pg2tab.get(pgno)
                if not tab or (not tab.startswith("Msg_") and tab != "Name2Id"):
                    continue
                rows = reader.leaf_rows(pg, False, plain, overlay)
                if rows is None:
                    continue
                if tab == "Name2Id":
                    for rowid, vals, ov in rows:
                        if vals and isinstance(vals[0], str) and vals[0]:
                            name_by_rowid[rowid] = vals[0]
                    continue
                seq_i = 3  # sort_seq 列序
                for rowid, vals, ov in rows:
                    seq = vals[seq_i] if len(vals) > seq_i and isinstance(vals[seq_i], int) else 0
                    if seq <= last_seq.get(tab, 0):
                        continue
                    emit_msg_row(tab, rowid, vals)
                    last_seq[tab] = seq  # 成功输出后才推进水位（出错行下轮重试）
                    new_count += 1
            if new_count:
                log("--- 本轮新增 %d 条 (%.1fs) ---" % (new_count, time.time() - t0))
            if time.time() - ct_refresh > 120:
                refresh_contact()
                # vendor 补丁：rev_map 随昵称刷新重建——监控器启动后新建的群聊
                # （md5 表名）才能在下一轮反查回真实 @chatroom id
                refresh_revmap(reader, plain, overlay, tables)
                ct_refresh = time.time()
            write_status(bool(last_seq), last_seq)
        except Exception as e:
            log("[monitor2] err:", repr(e))
            _state["last_error"] = repr(e)
        _state["rounds"] += 1
        time.sleep(POLL)

main()
