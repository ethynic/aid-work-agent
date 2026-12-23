"""连接器 CLI 入口。

    python -m connector run                     守护进程
    python -m connector doctor [--check-keys] [--json] [bind_id]
    python -m connector bootstrap add|list|remove ...
    python -m connector scan-keys --db-storage P --out P [--truth P]
    python -m connector validate-keys --db-root P --keys P
    python -m connector encrypt-keys --src P --dst P / decrypt-keys
"""

import argparse
import json
import logging
import os
import sys

from . import VERSION, bootstrap as bootstrap_mod, doctor, keysop
from .config import Settings


def _settings_from_env() -> Settings:
    return Settings.from_env()


def cmd_bootstrap(args) -> int:
    s = _settings_from_env()
    if args.op == "add":
        if not args.bind_id or not args.token:
            print("需要 --bind-id 与 --token", file=sys.stderr)
            return 2
        entry = bootstrap_mod.add(
            s.data_dir, args.bind_id, args.token,
            db_storage=args.db_storage, keys_file=args.keys_file,
            account_wxid=args.account_wxid, account_name=args.account_name,
            desktop_api_base=args.desktop_api_base, selkies_user=args.selkies_user,
            selkies_password=args.selkies_password)
        print("已保存绑定 %s（引导文件权限 0600）" % entry["bind_id"])
        return 0
    if args.op == "list":
        entries = bootstrap_mod.load(s.data_dir)
        for e in entries:
            local = e.get("local") or {}
            print(json.dumps({"bind_id": e["bind_id"],
                              "token": e["connector_token"][:4] + "***",
                              "db_storage": local.get("db_storage", ""),
                              "keys_file": local.get("keys_file", "")},
                             ensure_ascii=False))
        print("共 %d 个绑定" % len(entries))
        return 0
    if args.op == "remove":
        ok = bootstrap_mod.remove(s.data_dir, args.bind_id)
        print("已删除" if ok else "不存在")
        return 0 if ok else 1
    return 2


def cmd_scan_keys(args) -> int:
    if not args.db_storage or not args.out:
        print("需要 --db-storage 与 --out", file=sys.stderr)
        return 2
    code, err_tail = keysop.scan_keys(args.db_storage, args.out, truth_path=args.truth)
    print("passive_scan 退出码 %s" % code)
    if code != 0:
        print(err_tail, file=sys.stderr)
    return code


def cmd_validate_keys(args) -> int:
    try:
        data = keysop.validate_keys(args.db_root, args.keys)
    except keysop.KeysOpError as e:
        print(str(e), file=sys.stderr)
        return 1
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def cmd_crypt(args) -> int:
    passphrase = os.environ.get("WRC_KEYS_PASSPHRASE", "")
    try:
        if args.op == "encrypt-keys":
            keysop.encrypt_file(args.src, args.dst, passphrase)
        else:
            keysop.decrypt_file(args.src, args.dst, passphrase)
    except keysop.KeysOpError as e:
        print(str(e), file=sys.stderr)
        return 1
    print("完成: %s -> %s（0600）" % (args.src, args.dst))
    return 0


def cmd_run(_args) -> int:
    logging.basicConfig(
        level=os.environ.get("WRC_LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    from .runner import ConnectorRunner
    runner = ConnectorRunner(_settings_from_env(), connector_version=VERSION)
    try:
        runner.run_forever()
    except KeyboardInterrupt:
        runner.shutdown()
    return 0


def cmd_doctor(args) -> int:
    logging.basicConfig(level=logging.WARNING)
    return doctor.run_doctor(_settings_from_env(), bind_id=args.bind_id,
                             check_keys=args.check_keys, as_json=args.json)


def build_parser():
    p = argparse.ArgumentParser(prog="connector", description="wechat_rpa_connector")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("run").set_defaults(func=cmd_run)

    d = sub.add_parser("doctor", help="自检诊断")
    d.add_argument("bind_id", nargs="?", default=None)
    d.add_argument("--check-keys", action="store_true", help="执行密钥 HMAC 验证")
    d.add_argument("--json", action="store_true", help="JSON 输出")
    d.set_defaults(func=cmd_doctor)

    b = sub.add_parser("bootstrap", help="引导凭据管理")
    bsub = b.add_subparsers(dest="op", required=True)
    badd = bsub.add_parser("add")
    badd.add_argument("--bind-id", required=True)
    badd.add_argument("--token", required=True)
    badd.add_argument("--db-storage", default=None)
    badd.add_argument("--keys-file", default=None)
    badd.add_argument("--account-wxid", default=None)
    badd.add_argument("--account-name", default=None)
    badd.add_argument("--desktop-api-base", default=None,
                      help="selkies desktop API（如 https://127.0.0.1:3001/api/pelorus）")
    badd.add_argument("--selkies-user", default=None)
    badd.add_argument("--selkies-password", default=None)
    blist = bsub.add_parser("list")
    brem = bsub.add_parser("remove")
    brem.add_argument("--bind-id", required=True)
    b.set_defaults(func=cmd_bootstrap)

    k = sub.add_parser("scan-keys", help="被动扫描提取密钥（sidecar 环境执行）")
    k.add_argument("--db-storage", required=True)
    k.add_argument("--out", required=True)
    k.add_argument("--truth", default=None)
    k.set_defaults(func=cmd_scan_keys)

    v = sub.add_parser("validate-keys", help="密钥 HMAC 配对验证")
    v.add_argument("--db-root", required=True)
    v.add_argument("--keys", required=True)
    v.set_defaults(func=cmd_validate_keys)

    c = sub.add_parser("encrypt-keys", help="密钥 JSON 加密为 WRCKEY1 容器")
    c.add_argument("--src", required=True)
    c.add_argument("--dst", required=True)
    c.set_defaults(func=cmd_crypt, op="encrypt-keys")
    dc = sub.add_parser("decrypt-keys", help="WRCKEY1 容器解密为明文 JSON")
    dc.add_argument("--src", required=True)
    dc.add_argument("--dst", required=True)
    dc.set_defaults(func=cmd_crypt, op="decrypt-keys")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
