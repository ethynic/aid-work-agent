#!/usr/bin/env python3
"""passive_scan_poc.py — 被动扫描密钥提取 PoC（对齐 aid-work-agent e2dafbf linuxmem.ts 方案）

目的：验证 codec_ctx 掩码密钥块 + movabs 代码段掩码 + 页 1 判据在微信 Linux 4.1.13.29（lan-72）成立，
作为 keytrap（ptrace 断点）路线的替代/兜底。全程只读 /proc，零进程写入，不触发反调试。

用法（sidecar 容器内：--pid=container:<wechat容器> --cap-add=SYS_PTRACE，db_storage 只读挂载）：
  python3 -I passive_scan_poc.py <db_storage> [对照真值.json]

判据出处：aid-work-agent clients/experiments/weixin-cli-decode-prep/docs/weixin-cli-decode-prep.md §7.2
（原路径 docs/design/weixin/weixin-cli-decode-prep.md 已随微信 CLI 删除并归档到上述目录）
"""
import json
import os
import re
import sys
import time

CODEC_FEATURE = bytes([0x00, 0xE8, 0x03, 0x00, 0x02, 0x00, 0x00, 0x00])  # kdf_iter=256000 + fast_kdf_iter=2
CHUNK = 4 * 1024 * 1024
DATA_TAIL = 16
SQLITE_MAGIC = b'SQLite format 3\x00'
POINTER_MIN = 0x1000
POINTER_MAX = 0x800000000000
MOVABS = re.compile(rb'[\x48\x49][\xb8-\xbf]')

DBROOT = ''

SALT_TABLE = set()  # 调试用：当前 salt 集合


def log(msg):
    print(msg, file=sys.stderr, flush=True)


# ---------- 纯 Python AES-256 解密（仅判据所需，FIPS-197 自检） ----------

def _build_tables():
    def gmul(a, b):
        r = 0
        for _ in range(8):
            if b & 1:
                r ^= a
            hi = a & 0x80
            a = (a << 1) & 0xFF
            if hi:
                a ^= 0x1B
            b >>= 1
        return r

    inv = [0] * 256
    for a in range(1, 256):
        for b in range(1, 256):
            if gmul(a, b) == 1:
                inv[a] = b
                break

    def rotl(x, n):
        return ((x << n) | (x >> (8 - n))) & 0xFF

    sbox = [0] * 256
    for x in range(256):
        s = inv[x] if x else 0
        sbox[x] = (s ^ rotl(s, 1) ^ rotl(s, 2) ^ rotl(s, 3) ^ rotl(s, 4) ^ 0x63) & 0xFF
    inv_sbox = [0] * 256
    for x, s in enumerate(sbox):
        inv_sbox[s] = x
    return sbox, inv_sbox


_SBOX, _INV_SBOX = _build_tables()
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36, 0x6C, 0xD8]


def _expand_key_256(key):
    words = [list(key[i * 4:i * 4 + 4]) for i in range(8)]
    for i in range(8, 60):
        t = list(words[i - 1])
        if i % 8 == 0:
            t = t[1:] + t[:1]
            t = [_SBOX[b] for b in t]
            t[0] ^= _RCON[i // 8 - 1]
        elif i % 8 == 4:
            t = [_SBOX[b] for b in t]
        words.append([a ^ b for a, b in zip(words[i - 8], t)])
    # 15 组轮密钥，每组 4 字（列主序拍平）
    return [sum((words[r * 4 + c] for c in range(4)), []) for r in range(15)]


def _inv_shift_rows(s):
    # InvShiftRows：行 r 右移 r → out[row][col] = in[row][(col - r) mod 4]（列主序存储）
    out = [0] * 16
    for c in range(4):
        for r in range(4):
            out[c * 4 + r] = s[((c - r) % 4) * 4 + r]
    return out


def _inv_mix_columns(s):
    out = [0] * 16
    for c in range(4):
        col = s[c * 4:c * 4 + 4]
        for r in range(4):
            v = 0
            for k, mul in enumerate((0x0E, 0x0B, 0x0D, 0x09)):
                v ^= _gmul_fast(col[(r + k) % 4], mul)
            out[c * 4 + r] = v
    return out


def _gmul(a, b):
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return r


_GMUL_CACHE = {}


def _gmul_fast(a, b):
    key = a * 256 + b
    v = _GMUL_CACHE.get(key)
    if v is None:
        v = _gmul(a, b)
        _GMUL_CACHE[key] = v
    return v


def _inv_cipher(block, round_keys):
    s = [block[i] ^ round_keys[14][i] for i in range(16)]
    for rnd in range(13, 0, -1):
        s = _inv_shift_rows(s)
        s = [_INV_SBOX[b] for b in s]
        s = [s[i] ^ round_keys[rnd][i] for i in range(16)]
        s = _inv_mix_columns(s)
    s = _inv_shift_rows(s)
    s = [_INV_SBOX[b] for b in s]
    s = [s[i] ^ round_keys[0][i] for i in range(16)]
    return bytes(s)


def _self_test():
    key = bytes(range(32))
    pt = bytes.fromhex('00112233445566778899aabbccddeeff')
    ct = bytes.fromhex('8ea2b7ca516745bfeafc49904b496089')  # FIPS-197 附录 C.3 AES-256
    rk = _expand_key_256(key)
    ok = _inv_cipher(ct, rk) == pt
    log(f'AES 自检（FIPS-197 C.3）: {"通过" if ok else "失败"}')
    return ok


def page1_ok(key, page1_cache, relpath):
    if relpath not in page1_cache:
        try:
            with open(os.path.join(DBROOT, relpath), 'rb') as f:
                f.seek(16)
                ct = f.read(32)
                f.seek(4016)
                iv = f.read(16)
            page1_cache[relpath] = (ct, iv) if len(ct) == 32 and len(iv) == 16 else None
        except OSError:
            page1_cache[relpath] = None
    cached = page1_cache[relpath]
    if cached is None:
        return False
    ct, iv = cached
    rk = _expand_key_256(key)
    b1 = bytes(a ^ b for a, b in zip(_inv_cipher(ct[0:16], rk), iv))
    b2 = bytes(a ^ b for a, b in zip(_inv_cipher(ct[16:32], rk), ct[0:16]))
    p = b1 + b2
    return (p[0] << 8 | p[1]) == 4096 and p[2] in (1, 2) and p[3] in (1, 2) \
        and p[4] == 80 and p[5] == 0x40 and p[6] == 0x20 and p[7] == 0x20


# ---------- /proc 只读访问 ----------

class Mem:
    def __init__(self, pid):
        self.fd = os.open(f'/proc/{pid}/mem', os.O_RDONLY)

    def read(self, addr, length):
        buf = os.pread(self.fd, length, addr)
        if len(buf) != length:
            raise OSError('短读')
        return buf


def u32(buf, off):
    return int.from_bytes(buf[off:off + 4], 'little')


def u64(buf, off):
    return int.from_bytes(buf[off:off + 8], 'little')


def plausible(v):
    return POINTER_MIN < v < POINTER_MAX


def find_wechat_pid():
    for n in os.listdir('/proc'):
        if not n.isdigit():
            continue
        try:
            exe = os.readlink(f'/proc/{n}/exe')
        except OSError:
            continue
        if os.path.basename(exe).lower() == 'wechat':
            return int(n)
    return None


def parse_maps(text):
    regs = []
    for line in text.splitlines():
        m = re.match(r'^([0-9a-f]+)-([0-9a-f]+)\s+(\S+)\s+\S+\s+\S+\s+\S+\s*(.*)$', line.strip())
        if m:
            regs.append((int(m.group(1), 16), int(m.group(2), 16), m.group(3), m.group(4).strip()))
    return regs


def scannable(path):
    if path.startswith('/dev/') and not path.startswith('/dev/shm/'):
        return False
    return not (path.startswith('[vvar') or path.startswith('[vdso') or path.startswith('[vsyscall'))


def collect_salts(root):
    table = {}
    count = 0
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            if not fn.lower().endswith('.db'):
                continue
            count += 1
            p = os.path.join(dirpath, fn)
            try:
                with open(p, 'rb') as f:
                    head = f.read(16)
            except OSError:
                continue
            if len(head) < 16 or head == SQLITE_MAGIC:
                continue
            salt = head.hex()
            if salt not in table:
                table[salt] = os.path.relpath(p, root)
    return table, count


# ---------- codec_ctx 扫描（rw 区域） ----------

def handle_ctx(mem, ctx, salt_table, contexts):
    try:
        if u32(mem.read(ctx + 0x10, 4), 0) != 32:
            return
        if u32(mem.read(ctx + 0x1C, 4), 0) != 4096:
            return
        if u32(mem.read(ctx + 0x24, 4), 0) != 80:
            return
        salt_ptr = u64(mem.read(ctx + 0x48, 8), 0)
        if not plausible(salt_ptr):
            return
        salt_hex = mem.read(salt_ptr, 16).hex()
        if salt_hex not in salt_table:
            return
        blocks = contexts.setdefault(salt_hex, set())
        header = mem.read(ctx + 0x68, 16)  # 两个槽指针一次读
        for k in (0, 8):
            provider = u64(header, k)
            if not plausible(provider):
                continue
            fields = mem.read(provider, 0x18)
            for off in (8, 0x10):
                bp = u64(fields, off)
                if not plausible(bp):
                    continue
                try:
                    blocks.add(mem.read(bp, 32).hex())
                except OSError:
                    continue
    except OSError:
        return


def dump_ctx_fields(mem, ctx, n):
    """调试：打印特征命中点的候选字段值"""
    try:
        vals = {}
        for off in (0x10, 0x1C, 0x24):
            try:
                vals[hex(off)] = u32(mem.read(ctx + off, 4), 0)
            except OSError:
                vals[hex(off)] = 'unreadable'
        try:
            vals['+0x48(ptr)'] = hex(u64(mem.read(ctx + 0x48, 8), 0))
            sp = u64(mem.read(ctx + 0x48, 8), 0)
            if plausible(sp):
                salt_hex = mem.read(sp, 16).hex()
                vals['salt'] = salt_hex
                vals['salt_in_table'] = salt_hex in SALT_TABLE
        except OSError:
            vals['+0x48(ptr)'] = 'unreadable'
        print(f'[debug] 命中#{n} ctx={hex(ctx)} 字段={vals}', file=sys.stderr, flush=True)
    except OSError as e:
        print(f'[debug] 命中#{n} ctx={hex(ctx)} 读取失败 {e}', file=sys.stderr, flush=True)


def collect_contexts(mem, regs, salt_table):
    contexts = {}
    hits = 0
    total = 0
    for start, end, perms, path in regs:
        if not scannable(path) or not perms.startswith('rw'):
            continue
        total += end - start
        pos = start
        while pos < end:
            length = min(CHUNK, end - pos)
            try:
                buf = mem.read(pos, length)
            except OSError:
                break
            idx = buf.find(CODEC_FEATURE)
            while idx != -1:
                hits += 1
                if os.environ.get('DEBUG'):
                    dump_ctx_fields(mem, pos + idx - 4, hits)
                handle_ctx(mem, pos + idx - 4, salt_table, contexts)
                idx = buf.find(CODEC_FEATURE, idx + 1)
            if pos + length >= end:
                break
            pos += length - DATA_TAIL
    log(f'rw 区域共 {total >> 20}MiB，特征命中 {hits} 次，有效 codec_ctx {len(contexts)} 个')
    return contexts


# ---------- movabs 掩码提取（主程序 r-x 区域） ----------

def build_masks(imms):
    masks = []
    seen = set()
    n = len(imms)

    def extend(chain):
        if len(chain) == 4:
            mask = b''.join(imms[i][1] for i in chain)
            h = mask.hex()
            if h not in seen:
                seen.add(h)
                masks.append(mask)
            return
        last_off = imms[chain[-1]][0]
        for j in range(chain[-1] + 1, n):
            gap = imms[j][0] - last_off
            if gap < 10:
                continue
            if gap > 18:
                break
            chain.append(j)
            extend(chain)
            chain.pop()

    for i in range(n):
        extend([i])
    return masks


def scan_code_masks(mem, regs, exe_path):
    imms = []
    total = 0
    for start, end, perms, path in regs:
        if not scannable(path) or perms[0] != 'r' or perms[2] != 'x':
            continue
        if path != exe_path:
            continue
        total += end - start
        pos = start
        while pos < end:
            length = min(CHUNK, end - pos)
            try:
                buf = mem.read(pos, length)
            except OSError:
                break
            if len(buf) >= 10:
                base = pos
                # 末尾留 9 字节防跨界截断（下一块从 pos+length-9 重叠）
                for m in MOVABS.finditer(buf[:len(buf) - 9] if pos + length < end else buf):
                    imms.append((base + m.start(), buf[m.start() + 2:m.start() + 10]))
            if pos + length >= end:
                break
            pos += length - 9
    log(f'主程序 r-x 共 {total >> 20}MiB，movabs 候选 {len(imms)} 条')
    imms.sort()
    # 去重（同 offset 可能因块重叠出现两次）
    dedup = []
    last_off = -1
    for off, b in imms:
        if off != last_off:
            dedup.append((off, b))
            last_off = off
    masks = build_masks(dedup)
    log(f'四连 movabs 掩码候选 {len(masks)} 组')
    return masks


# ---------- 主流程 ----------

def main():
    global DBROOT
    if len(sys.argv) < 2:
        log(f'用法：python3 -I {sys.argv[0]} <db_storage> [对照真值.json] [--json-out <path>]')
        return 2
    # aid-work-agent vendor 补丁：--json-out <path> 把解出的 库↔密钥映射 写为 JSON
    # （格式 {"databases": {...}, "generated_at": ...}，文件权限 600），供 wx_monitor_v2 消费
    args = list(sys.argv[1:])
    json_out = None
    if '--json-out' in args:
        i = args.index('--json-out')
        json_out = args[i + 1] if i + 1 < len(args) else None
        del args[i:i + 2]
    DBROOT = args[0].rstrip('/')
    truth_path = args[1] if len(args) > 1 else None

    t0 = time.time()
    _self_test()
    pid = find_wechat_pid()
    if not pid:
        log('未找到 wechat 进程')
        return 1
    exe_path = os.readlink(f'/proc/{pid}/exe')
    log(f'wechat pid={pid} exe={exe_path}')

    salt_table, nfiles = collect_salts(DBROOT)
    SALT_TABLE.update(salt_table)
    log(f'db_storage 共 {nfiles} 个 .db，加密库 {len(salt_table)} 个（按 salt 去重）')

    with open(f'/proc/{pid}/maps', 'r', encoding='latin1') as f:
        regs = parse_maps(f.read())
    mem = Mem(pid)

    contexts = collect_contexts(mem, regs, salt_table)
    if not contexts:
        log('未找到 codec_ctx（库未打开？）')
        return 1

    masks = scan_code_masks(mem, regs, exe_path)
    if not masks:
        log('未提取到掩码候选')
        return 1

    # 先验真值密钥（验证判据实现无误）
    page1_cache = {}
    truth = {}
    if truth_path:
        with open(truth_path) as f:
            truth = json.load(f)
        ok = sum(1 for rel, khex in truth.items() if page1_ok(bytes.fromhex(khex), page1_cache, rel))
        log(f'真值密钥判据复核：{ok}/{len(truth)} 通过' + ('（判据实现可信）' if ok == len(truth) else '（⚠ 有未通过，判据或路径有误）'))

    # 找掩码：参照库逐候选验证
    mask = None
    for salt, blocks in contexts.items():
        rel = salt_table[salt]
        for m in masks:
            for bhex in blocks:
                key = bytes(x ^ y for x, y in zip(bytes.fromhex(bhex), m))
                if page1_ok(key, page1_cache, rel):
                    mask = m
                    log(f'掩码命中：参照库 {rel}（掩码不输出明文）')
                    break
            if mask:
                break
        if mask:
            break
    if not mask:
        log('全部掩码候选 × 全部掩码密钥块未通过页 1 判据')
        return 1

    # 逐库求密钥并复核
    solved = {}
    for salt, blocks in contexts.items():
        rel = salt_table[salt]
        for bhex in sorted(blocks):
            key = bytes(x ^ y for x, y in zip(bytes.fromhex(bhex), mask))
            if page1_ok(key, page1_cache, rel):
                solved[rel] = key.hex()
                break
    log(f'被动扫描解出 {len(solved)}/{len(salt_table)} 库，耗时 {time.time() - t0:.1f}s')

    # vendor 补丁：密钥映射落盘（生产分发入口，禁入日志/代码）
    if json_out:
        try:
            with open(json_out, 'w', encoding='utf-8') as f:
                json.dump({'databases': solved, 'generated_at': int(time.time())},
                          f, ensure_ascii=False, indent=2)
            os.chmod(json_out, 0o600)
            log(f'密钥映射已写出：{json_out}（{len(solved)} 库，权限 600）')
        except Exception as e:
            log(f'JSON 输出失败：{e!r}')

    if truth:
        both = {rel: khex for rel, khex in solved.items() if rel in truth}
        hit = sum(1 for rel, khex in both.items() if truth[rel] == khex)
        miss = [rel for rel, khex in both.items() if truth[rel] != khex]
        extra_scan = sorted(set(solved) - set(truth))
        extra_truth = sorted(set(truth) - set(solved))
        log(f'与 keytrap 真值比对：交集 {len(both)} 库，密钥一致 {hit}/{len(both)}'
            + (f'，不一致 {miss}' if miss else '（全部一致）'))
        if extra_scan:
            log(f'仅被动扫描解出（真值 JSON 未收录）：{extra_scan}')
        if extra_truth:
            log(f'真值有而被动扫描未出（库未打开）：{extra_truth}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
