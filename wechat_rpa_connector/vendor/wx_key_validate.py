#!/usr/bin/env python3
"""验证 keytrap/sched_scan 产出的候选 AES-256 密钥对哪些库有效（页 1 判据）。

用法:
    python3 -I wx_key_validate.py --dbroot <db_storage路径> --keys <keys文件>

keys 文件格式（keytrap 输出）: 每行含 key=<hex>；也接受纯 hex 行（每行一个 64 hex）。
判据: AES-256 解密页 1 的 [16:32]（ECB 单块），XOR 页尾 IV（[4016:4032]）后
应等于 SQLite 头 16..31 字节: 10 00 [1|2] [1|2] 50 40 20 20。
输出: 每个候选密钥命中的库列表；JSON 摘要写入 stdout。
"""
import argparse, glob, json, os, sys

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
except ImportError:
    sys.exit("需要 cryptography 库（lan-72 host 已有）")

HEADER16 = bytes([0x10, 0x00, 0x01, 0x01, 0x50, 0x40, 0x20, 0x20])
# 判据宽松化: 页大小 0x1000 + 版本 1/2 + 保留 80（两套值）
OK_SETS = [
    {0x10, 0x00, 0x01, 0x01, 0x50, 0x40, 0x20, 0x20},
    {0x10, 0x00, 0x01, 0x02, 0x50, 0x40, 0x20, 0x20},
    {0x10, 0x00, 0x02, 0x01, 0x50, 0x40, 0x20, 0x20},
    {0x10, 0x00, 0x02, 0x02, 0x50, 0x40, 0x20, 0x20},
]


def load_dbs(dbroot):
    dbs = []
    for path in sorted(glob.glob(os.path.join(dbroot, "**", "*.db"), recursive=True)):
        with open(path, "rb") as f:
            page = f.read(4096)
        if len(page) < 4096 or page[:16] == b"SQLite format 3\x00":
            continue
        dbs.append({"path": os.path.relpath(path, dbroot),
                    "ct": page[16:32], "iv": page[4016:4032]})
    return dbs


def check(key, db):
    c = Cipher(algorithms.AES(key), modes.ECB())
    d = c.decryptor()
    p = bytes(a ^ b for a, b in zip(d.update(db["ct"]), db["iv"]))
    # 修复（本地补丁 D 同批）：原为 list(p[:8]) in OK_SETS——list 与 set 永不相等，判定恒 False
    return set(p[:8]) in OK_SETS


def load_keys(path):
    keys, seen = [], set()

    # vendor 补丁 D（读取层兼容）：passive_scan_poc --json-out 输出
    # {"databases": {db_path: hex}}（嵌套或平铺），keytrap 输出为文本行——两种都接受
    raw = open(path).read().strip()
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and isinstance(data.get("databases"), dict):
                data = data["databases"]
            if isinstance(data, dict):
                values = list(data.values())
            elif isinstance(data, list):
                values = data
            else:
                values = []
            for v in values:
                if isinstance(v, str) and len(v) == 64 and v not in seen:
                    try:
                        keys.append(bytes.fromhex(v))
                        seen.add(v)
                    except ValueError:
                        pass
            return keys
        except json.JSONDecodeError:
            pass

    for line in raw.splitlines():
        line = line.strip()
        k = None
        if "key=" in line:
            k = line.split("key=", 1)[1].split()[0]
        elif len(line) == 64:
            try:
                bytes.fromhex(line)
                k = line
            except ValueError:
                pass
        if k and len(k) == 64 and k not in seen:
            try:
                keys.append(bytes.fromhex(k))
                seen.add(k)
            except ValueError:
                pass
    return keys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dbroot", required=True)
    ap.add_argument("--keys", required=True)
    args = ap.parse_args()

    dbs = load_dbs(args.dbroot)
    keys = load_keys(args.keys)
    print(f"候选密钥 {len(keys)} 个，加密库 {len(dbs)} 个", file=sys.stderr)
    result = {"databases": {}, "keys": []}
    for ki, key in enumerate(keys):
        hits = [db["path"] for db in dbs if check(key, db)]
        result["keys"].append({"index": ki, "key": key.hex(), "hits": hits})
        for h in hits:
            result["databases"][h] = key.hex()
        if hits:
            # 契约：stdout 只输出 JSON 摘要（docstring 约定），进度行走 stderr
            print(f"key#{ki} {key.hex()} -> {len(hits)} 个库: {hits[:5]}{'...' if len(hits) > 5 else ''}",
                  file=sys.stderr)
    miss = [db["path"] for db in dbs if db["path"] not in result["databases"]]
    result["unmatched_dbs"] = miss
    print(json.dumps(result, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
