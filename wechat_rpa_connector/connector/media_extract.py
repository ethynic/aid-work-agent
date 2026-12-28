"""媒体提取（M1）：解密读库核心收编（vendor wx_monitor_v2 → 自有）+ 语音/图片提取。

收编范围（vendor 将退役，本模块不得 import vendor）：
- DbReader（dec_page / walk_btree / leaf_rows / parse_record）：AES-CBC 页解密 +
  WAL 当前代 overlay 直读，约 200 行原样收编；make_mac_key 修正为显式传 key
  （vendor 版依赖模块级全局变量）。
- 语音：解密读 message/media_0.db 表 VoiceInfo（col[2]=消息 rowid、col[4]=SILK
  BLOB，头 \\x02#!SILK_），另解密 message_0.db 对应 Msg_ 表行读 col[14] 扩展
  protobuf（f5.f2 为微信自带转写文本，极简 varint 解析）。
- 图片：读 wxgf 容器文件（cache/{YYYY-MM}/Message/{chat_md5}/ImageTemp/
  {local_id}_{msg_ts}_mid_temp_convert，内部 HEVC 码流）→ ffmpeg 解码为 JPEG；
  ffmpeg 失败时剥离容器头到首个 VPS/SPS NAL 重试（社区 stilburn007/
  wechat-emoticon-exporter MIT 实现语义）。文件不存在/解码失败返回 None
  （fail-closed，调用方降级占位）。

密钥：复用 keysop 链路——keys JSON 若为 WRCKEY1 加密容器则内存解密（口令
WRC_KEYS_PASSPHRASE），明文落地仅存在于内存，不写磁盘。

fail-closed 纪律（设计 §2.1）：任何提取失败不阻塞消息上报，调用方降级占位。
"""

import base64
import hashlib
import hmac as hm
import io
import json
import logging
import os
import shlex
import struct
import subprocess
import tempfile
import time
import wave
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from . import keysop

log = logging.getLogger("wrc.media_extract")

PAGE_SZ, RESERVE = 4096, 80
HDR = b"SQLite format 3\x00"

SILK_MAGIC = b"\x02#!SILK_"
WXGF_MAGIC = b"wxgf"
# HEVC 参数集 NAL 起始（VPS / SPS）：wxgf 头剥离定位点
HEVC_NAL_HEADS = (b"\x00\x00\x00\x01\x40\x01", b"\x00\x00\x00\x01\x42\x01")

# 消息 local_type（M0 spike 附录 A1 类型码）
LOCAL_TYPE_IMAGE = 3
LOCAL_TYPE_VOICE = 34

DEFAULT_SAMPLE_RATE = 16000
DEFAULT_MAX_MEDIA_BYTES = 10 * 1024 * 1024   # 单文件上报上限（设计 §2.2）
DEFAULT_MAX_IMAGE_EDGE = 1280                # JPEG 长边上限（A3「限边长/质量」）


class MediaExtractError(Exception):
    pass


# ---------------------------------------------------------------------------
# 解密读库核心（vendor wx_monitor_v2.py 收编，2026-12-23 实测版本）
# ---------------------------------------------------------------------------

def read_stable(path, tries=4):
    """读文件内容，长度稳定（写入已完成）才返回。"""
    d = Path(path).read_bytes()
    for _ in range(tries - 1):
        time.sleep(0.15)
        d2 = Path(path).read_bytes()
        if len(d2) == len(d):
            return d
        d = d2
    return d


def dec_page(pgno, page, key):
    """单页 AES-CBC 解密（页尾 RESERVE 区含 IV/HMAC，正文区解密；页 1 保留 16B 文件头）。"""
    iv = page[PAGE_SZ - RESERVE:PAGE_SZ - RESERVE + 16]
    ct = page[16:PAGE_SZ - RESERVE] if pgno == 1 else page[0:PAGE_SZ - RESERVE]
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    pt = dec.update(ct) + dec.finalize()
    return (HDR + pt) if pgno == 1 else pt


def make_mac_key(key, salt16):
    """WAL 帧 HMAC 密钥（PBKDF2-SHA512 两轮；收编修正：key 显式传参）。"""
    return hashlib.pbkdf2_hmac("sha512", key, bytes(b ^ 0x3A for b in salt16), 2, dklen=32)


def page_hmac_ok(mk, page, pgno):
    data = page[16:PAGE_SZ - RESERVE + 16] if pgno == 1 else page[0:PAGE_SZ - RESERVE + 16]
    d = hm.new(mk, data, hashlib.sha512)
    d.update(struct.pack("<I", pgno))
    return hm.compare_digest(d.digest(), page[PAGE_SZ - 64:])


def varint(b, i):
    """SQLite varint 解码，返回 (值, 新偏移)。"""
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
    """SQLite 记录头 → 值列表（serial type 解码；BLOB 保留 bytes，文本解码 utf-8）。"""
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
    """单库读取：主库整库解密 + WAL 当前代（salt1 最大）overlay。"""

    def __init__(self, db_path, enc_key):
        self.path = db_path
        self.key = enc_key
        self.mk = None

    def poll(self):
        """返回 (主库明文页 dict, overlay dict pgno→明文页)。"""
        main = read_stable(self.path)
        if not self.mk:
            self.mk = make_mac_key(self.key, main[:16])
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
        """表叶页 → [(rowid, vals, overflow)]；溢出链自动重组；非叶页返回 None。"""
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
        """内页 → 子页号列表（非内页返回 None）。"""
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
        """遍历表 btree，yield (src, rowid, vals, overflow, pgno)。"""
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


# ---------------------------------------------------------------------------
# 密钥与公共定位
# ---------------------------------------------------------------------------

def load_db_keys(keys_file, passphrase=None):
    """密钥 JSON 加载；WRCKEY1 加密容器内存解密（明文不落盘），平铺/嵌套两种结构兼容。

    返回 {库名: hex 密钥串}，如 {"message/message_0.db": "...", "message/media_0.db": "..."}。
    """
    raw = Path(keys_file).read_bytes()
    if raw.startswith(keysop.MAGIC):
        passphrase = passphrase or os.environ.get("WRC_KEYS_PASSPHRASE", "")
        if not passphrase:
            raise MediaExtractError("密钥为 WRCKEY1 加密容器但缺少口令（WRC_KEYS_PASSPHRASE）")
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        salt, nonce, ct = raw[7:23], raw[23:35], raw[35:]
        key = keysop._derive(passphrase.encode(), salt)
        try:
            plain = AESGCM(key).decrypt(nonce, ct, None)
        except Exception as e:
            raise MediaExtractError("密钥容器解密失败: %r" % (e,)) from e
        data = json.loads(plain)
    else:
        data = json.loads(raw)
    if isinstance(data, dict) and isinstance(data.get("databases"), dict):
        data = data["databases"]
    if not isinstance(data, dict) or not data:
        raise MediaExtractError("密钥 JSON 结构异常（无库名映射）")
    return data


def chat_md5_from_chat_id(chat_id) -> str:
    """chat_id → Msg_ 分表后缀 md5；监控器反查失败时 chat_id 本身是裸 Msg_ 表名。"""
    chat_id = str(chat_id or "")
    if chat_id.startswith("Msg_"):
        return chat_id[4:]
    return hashlib.md5(chat_id.encode()).hexdigest()


def _table_roots(reader, plain, overlay):
    """master 表（页 1 btree）→ {表名: 根页号}。"""
    roots = {}
    for _src, _rowid, vals, _ov, _p in reader.walk_btree(1, plain, overlay):
        if vals and vals[0] == "table" and vals[1]:
            roots[vals[1]] = vals[3]
    return roots


def resolve_wxgf_path(wx_root, chat_md5, local_id, msg_ts) -> str:
    """wxgf ImageTemp 文件路径（M0 附录 A3）：
    {wx_root}/cache/{YYYY-MM}/Message/{chat_md5}/ImageTemp/{local_id}_{msg_ts}_mid_temp_convert
    """
    month = time.strftime("%Y-%m", time.localtime(msg_ts or time.time()))
    return os.path.join(str(wx_root), "cache", month, "Message", str(chat_md5),
                        "ImageTemp", "%s_%s_mid_temp_convert" % (local_id, msg_ts))


# ---------------------------------------------------------------------------
# 语音：VoiceInfo BLOB 提取 + 转写 protobuf 解析 + SILK→WAV
# ---------------------------------------------------------------------------

def extract_voice_blob(db_storage, key, local_id, reader_cls=DbReader):
    """media_0.db VoiceInfo：col[2]==消息 rowid 的行，取 col[4] SILK BLOB（头 \\x02#!SILK_）。

    返回 bytes 或 None（无行/头不符/库不可读）。
    """
    path = os.path.join(db_storage, "message", "media_0.db")
    if not os.path.exists(path):
        return None
    reader = reader_cls(path, key)
    plain, overlay = reader.poll()
    root = _table_roots(reader, plain, overlay).get("VoiceInfo")
    if not root:
        return None
    for _src, _rowid, vals, _ov, _p in reader.walk_btree(root, plain, overlay):
        if len(vals) > 4 and vals[2] == local_id:
            blob = vals[4]
            if isinstance(blob, bytes) and blob[:len(SILK_MAGIC)] == SILK_MAGIC:
                return blob
            return None
    return None


def _pb_fields(buf):
    """极简 protobuf 解码：顶层各字段号 → 值列表（varint / 长度定界，定界保留 bytes）。"""
    fields = {}
    i = 0
    n = len(buf)
    while i < n:
        try:
            tag, i = varint(buf, i)
        except (IndexError, TypeError):
            return fields
        fno, wt = tag >> 3, tag & 7
        if wt == 0:
            v, i = varint(buf, i)
        elif wt == 2:
            ln, i = varint(buf, i)
            v = buf[i:i + ln]; i += ln
        elif wt == 5:
            v = buf[i:i + 4]; i += 4
        elif wt == 1:
            v = buf[i:i + 8]; i += 8
        else:
            return fields  # 未知 wire type（SGROUP 等），放弃剩余解析
        if i > n:
            return fields
        fields.setdefault(fno, []).append(v)
    return fields


def parse_voice_transcript(ext_blob) -> str:
    """消息行 col[14] 扩展 protobuf → f5.f2 微信自带转写文本（M0 附录 A2 实测结构）。

    无转写/结构不符返回空串。
    """
    if not isinstance(ext_blob, (bytes, bytearray)):
        return ""
    try:
        top = _pb_fields(bytes(ext_blob))
        for v in top.get(5, []):
            if not isinstance(v, (bytes, bytearray)):
                continue
            sub = _pb_fields(bytes(v))
            for t in sub.get(2, []):
                if isinstance(t, (bytes, bytearray)):
                    s = bytes(t).decode("utf-8", errors="replace").strip()
                    if s:
                        return s
    except Exception:
        return ""
    return ""


def extract_voice_transcript(db_storage, key, chat_md5, local_id, reader_cls=DbReader) -> str:
    """message_0.db Msg_{chat_md5} 表 rowid==local_id 行的 col[14] → 转写文本。"""
    path = os.path.join(db_storage, "message", "message_0.db")
    if not os.path.exists(path):
        return ""
    reader = reader_cls(path, key)
    plain, overlay = reader.poll()
    root = _table_roots(reader, plain, overlay).get("Msg_" + str(chat_md5))
    if not root:
        return ""
    for _src, _rowid, vals, _ov, _p in reader.walk_btree(root, plain, overlay):
        if len(vals) > 14 and _rowid == local_id:
            return parse_voice_transcript(vals[14])
    return ""


def _pcm_to_wav(pcm, sample_rate, channels=1, sample_width=2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(sample_width)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


def silk_to_wav(silk_bytes, sample_rate=DEFAULT_SAMPLE_RATE, decoder_cmd=None) -> bytes:
    """SILK → WAV（独立实现，语义对齐 src/utils/audio_format.py decode_silk_to_wav，
    不 import src/）。

    优先 pysilk-mod（平台同款）；未安装时回落可配置外部命令
    （decoder_cmd 或环境变量 WRC_SILK_DECODE_CMD，接受 {in}/{out} 占位符，
    输出 PCM 或 WAV 均可）。解码失败抛 MediaExtractError（fail-closed）。
    """
    # 最小有效 SILK：10B 头 + 至少一帧；过短数据会使 C 扩展 segfault，提前拦截
    if not silk_bytes or len(silk_bytes) < 50:
        raise MediaExtractError("SILK 数据过短（%s 字节），疑似损坏" % (len(silk_bytes or b"")))
    try:
        import pysilk  # 平台侧同款解码库（requirements 可选依赖）
    except ImportError:
        pysilk = None
    if pysilk is not None:
        try:
            pcm = pysilk.decode(silk_bytes, to_wav=False, sample_rate=sample_rate)
            return _pcm_to_wav(pcm, sample_rate)
        except Exception as e:
            raise MediaExtractError("pysilk 解码失败: %r" % (e,)) from e
    cmd_tpl = decoder_cmd or os.environ.get("WRC_SILK_DECODE_CMD") or ""
    if not cmd_tpl:
        raise MediaExtractError("SILK 解码器不可用（缺 pysilk 且未配置 WRC_SILK_DECODE_CMD）")
    try:
        parts = shlex.split(cmd_tpl)
        need_files = any("{in}" in p or "{out}" in p for p in parts)
        with tempfile.TemporaryDirectory(prefix="wrc_silk_") as td:
            if need_files:
                src = os.path.join(td, "in.silk")
                dst = os.path.join(td, "out.wav")
                Path(src).write_bytes(silk_bytes)
                cmd = [p.replace("{in}", src).replace("{out}", dst) for p in parts]
            else:
                cmd = parts  # 约定：命令从 stdin 读、stdout 写
                dst = None
            proc = subprocess.run(cmd, input=silk_bytes if not need_files else None,
                                  capture_output=True, timeout=60)
            if proc.returncode != 0:
                raise MediaExtractError("外部 SILK 解码命令失败 exit=%s: %s" % (
                    proc.returncode, proc.stderr.decode(errors="replace")[:200]))
            out = Path(dst).read_bytes() if dst else proc.stdout
            if out[:4] == b"RIFF":
                return out  # 外部命令已输出 WAV
            return _pcm_to_wav(out, sample_rate)
    except MediaExtractError:
        raise
    except Exception as e:
        raise MediaExtractError("外部 SILK 解码异常: %r" % (e,)) from e


# ---------------------------------------------------------------------------
# 图片：wxgf（HEVC 容器）→ ffmpeg → JPEG
# ---------------------------------------------------------------------------

def strip_wxgf_header(data: bytes):
    """ffmpeg 失败时的兜底：剥离 wxgf 容器头，从首个 VPS/SPS NAL 起返回 HEVC 码流。

    定位不到 NAL 返回 None（保持原样重试无意义）。
    """
    if not data or not data.startswith(WXGF_MAGIC):
        return None
    for head in HEVC_NAL_HEADS:
        idx = data.find(head)
        if idx > 0:
            return data[idx:]
    return None


def _ffmpeg_decode(data, ffmpeg, timeout, max_edge):
    """喂 ffmpeg 出 JPEG bytes；失败返回 None。"""
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", "pipe:0"]
    if max_edge:
        # 长边限幅（min(iw, max_edge)），逗号在 filter 表达式内须转义
        cmd += ["-vf", "scale=min(iw\\,%d):-2" % int(max_edge)]
    cmd += ["-frames:v", "1", "-q:v", "2", "-f", "mjpeg", "pipe:1"]
    try:
        proc = subprocess.run(cmd, input=data, capture_output=True, timeout=timeout)
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as e:
        log.debug("wxgf ffmpeg 解码失败: %r", e)
        return None
    if proc.returncode != 0 or not proc.stdout:
        log.debug("wxgf ffmpeg 退出 %s stderr=%s", proc.returncode,
                  proc.stderr.decode(errors="replace")[:200])
        return None
    return proc.stdout


def decode_wxgf(data, ffmpeg="ffmpeg", timeout=30.0, max_edge=DEFAULT_MAX_IMAGE_EDGE):
    """wxgf 容器 → JPEG bytes；失败剥离容器头重试一次；仍失败返回 None。"""
    if not data:
        return None
    out = _ffmpeg_decode(data, ffmpeg, timeout, max_edge)
    if out:
        return out
    stripped = strip_wxgf_header(data)
    if stripped is not None and stripped != data:
        return _ffmpeg_decode(stripped, ffmpeg, timeout, max_edge)
    return None


# ---------------------------------------------------------------------------
# 统一入口：MediaExtractor（ingest 侧 duck-type 调用 build_media）
# ---------------------------------------------------------------------------

class MediaExtractor:
    """每绑定一个实例：密钥惰性加载 + 语音/图片提取（全部 fail-closed 降级占位）。

    build_media 返回 (text_override, media|None)：
    - 语音有转写 → text_override=转写文本、media=None（免 ASR，直接进文本链路）
    - 语音无转写且 WAV 提取成功 → media={media_type: voice, filename, data_b64}
    - 图片 JPEG 提取成功 → media={media_type: image, filename, data_b64}
    - 其余（失败/超限）→ (None, None)，调用方落占位文本且不上报 media
    """

    def __init__(self, db_storage, keys_file, wx_root=None, ffmpeg="ffmpeg",
                 max_media_bytes=DEFAULT_MAX_MEDIA_BYTES, max_image_edge=DEFAULT_MAX_IMAGE_EDGE,
                 sample_rate=DEFAULT_SAMPLE_RATE, reader_cls=DbReader, passphrase=None):
        self.db_storage = db_storage
        self.keys_file = keys_file
        # db_storage 的父目录即 xwechat_files/<wxid>（cache 与 db_storage 同级）
        self.wx_root = wx_root or os.path.dirname(os.path.normpath(str(db_storage)))
        self.ffmpeg = ffmpeg
        self.max_media_bytes = max_media_bytes
        self.max_image_edge = max_image_edge
        self.sample_rate = sample_rate
        self._reader_cls = reader_cls
        self._keys = None
        self._keys_error = None
        self._passphrase = passphrase

    # ---- 密钥（惰性，失败缓存避免每条媒体消息重试解密）----

    def _key_for(self, name) -> bytes:
        if self._keys is None:
            if self._keys_error is not None:
                raise self._keys_error
            try:
                self._keys = load_db_keys(self.keys_file, self._passphrase)
            except Exception as e:
                self._keys_error = MediaExtractError("密钥加载失败: %r" % (e,))
                log.warning("媒体提取密钥加载失败 keys=%s: %r", self.keys_file, e)
                raise self._keys_error
        hexkey = self._keys.get(name) or ""
        if not hexkey:
            raise MediaExtractError("密钥映射缺少 %s" % name)
        return bytes.fromhex(hexkey)

    # ---- 语音 ----

    def voice_transcript(self, chat_md5, local_id) -> str:
        return extract_voice_transcript(self.db_storage, self._key_for("message/message_0.db"),
                                        chat_md5, local_id, reader_cls=self._reader_cls)

    def voice_wav(self, local_id) -> bytes:
        blob = extract_voice_blob(self.db_storage, self._key_for("message/media_0.db"),
                                  local_id, reader_cls=self._reader_cls)
        if blob is None:
            return None
        return silk_to_wav(blob, sample_rate=self.sample_rate)

    # ---- 图片 ----

    def image_jpeg(self, chat_md5, local_id, msg_ts) -> bytes:
        path = resolve_wxgf_path(self.wx_root, chat_md5, local_id, msg_ts)
        if not os.path.exists(path):
            log.debug("wxgf 不存在（图未被渲染）path=%s", path)
            return None
        try:
            data = Path(path).read_bytes()
        except OSError as e:
            log.debug("wxgf 读取失败 path=%s: %r", path, e)
            return None
        return decode_wxgf(data, ffmpeg=self.ffmpeg, max_edge=self.max_image_edge)

    # ---- ingest 统一入口 ----

    def build_media(self, chat_id, local_id, msg_ts, local_type):
        """返回 (text_override, media|None)。任何失败降级 (None, None)，不抛异常。"""
        try:
            return self._build_media(chat_id, local_id, msg_ts, local_type)
        except Exception as e:
            log.warning("媒体提取失败 chat=%s local_id=%s type=%s: %r",
                        chat_id, local_id, local_type, e)
            return None, None

    def _build_media(self, chat_id, local_id, msg_ts, local_type):
        if local_id is None:
            return None, None
        chat_md5 = chat_md5_from_chat_id(chat_id)
        if local_type == LOCAL_TYPE_VOICE:
            transcript = self.voice_transcript(chat_md5, local_id)
            if transcript:
                return transcript, None
            wav = self.voice_wav(local_id)
            if wav is not None and len(wav) <= self.max_media_bytes:
                media = {
                    "media_type": "voice",
                    "filename": "voice_%s.wav" % local_id,
                    "data_b64": base64.b64encode(wav).decode("ascii"),
                }
                return None, media
            return None, None
        if local_type == LOCAL_TYPE_IMAGE:
            jpg = self.image_jpeg(chat_md5, local_id, msg_ts)
            if jpg is not None and len(jpg) <= self.max_media_bytes:
                media = {
                    "media_type": "image",
                    "filename": "image_%s.jpg" % local_id,
                    "data_b64": base64.b64encode(jpg).decode("ascii"),
                }
                return None, media
            return None, None
        return None, None
