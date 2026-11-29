"""Verify local release-batch artifacts and promote an approved signed index."""

import argparse
import base64
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

from src.local_tools.runtime_releases import (  # noqa: E402
    MAX_ARTIFACT_BYTES, MAX_PAYLOAD_BYTES, ReleaseEntry, ReleaseIndex,
    index_path, parse_document, parse_signed_index, plain_file, read_envelope,
)

PLUGIN_VERIFIER = REPO / "clients" / "runtime-plugin-packaging" / "verify-signature.mjs"
CHUNK_SIZE = 1024 * 1024


class PublicationError(ValueError):
    """Safe message for the local publisher operator."""


def _artifact_source(directories: list[Path], filename: str) -> Path:
    sources = {directory / filename for directory in directories if (directory / filename).exists()}
    if len(sources) != 1:
        raise PublicationError(f"批准制品必须有且仅有一个来源：{filename}")
    source = sources.pop()
    plain_file(source)
    return source


def _read_document(file: Path, limit: int):
    if plain_file(file).st_size > limit:
        raise PublicationError("审批文档或制品清单超过大小限制")
    with file.open("rb") as source:
        data = source.read(limit + 1)
    if len(data) > limit:
        raise PublicationError("审批文档或制品清单超过大小限制")
    return parse_document(data)


def _check_bytes(entry: ReleaseEntry, source: Path, staged: Path | None = None):
    info = plain_file(source)
    if info.st_size != entry.bytes:
        raise PublicationError(f"制品大小与批准记录不符：{entry.filename}")
    digest = hashlib.sha256()
    length = 0
    with source.open("rb") as incoming:
        output = staged.open("xb") if staged is not None else None
        try:
            for chunk in iter(lambda: incoming.read(CHUNK_SIZE), b""):
                length += len(chunk)
                if length > entry.bytes:
                    raise PublicationError(f"制品大小与批准记录不符：{entry.filename}")
                digest.update(chunk)
                if output is not None:
                    output.write(chunk)
            if output is not None:
                output.flush()
                os.fsync(output.fileno())
        finally:
            if output is not None:
                output.close()
    if length != entry.bytes or digest.hexdigest() != entry.sha256:
        raise PublicationError(f"制品摘要与批准记录不符：{entry.filename}")


def _verify_installer(entry: ReleaseEntry, channel: str, source: Path, staged: Path):
    manifest = _read_document(source.parent / "runtime-release-manifest.json", 8 * 1024 * 1024)
    app_id = "cn.aidingyi.agent.runtime" + (".acceptance" if channel == "acceptance" else "")
    expected = {"schemaVersion": 1, "profile": channel, "appId": app_id, "platform": "win32", "arch": "x64",
                "fileName": entry.filename, "size": entry.bytes, "sha256": entry.sha256, "version": entry.version}
    if not isinstance(manifest, dict) or any(manifest.get(key) != value for key, value in expected.items()):
        raise PublicationError("Runtime 安装器与打包清单、通道或版本不一致")
    with staged.open("rb") as file:
        header = file.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            raise PublicationError("Runtime 安装器没有有效的 Windows PE 标头")
        file.seek(struct.unpack_from("<I", header, 60)[0])
        if file.read(4) != b"PE\0\0":
            raise PublicationError("Runtime 安装器没有有效的 Windows PE 标头")


def _verify_plugin(entry: ReleaseEntry, channel: str, staged: Path, trust: Path | None, work: Path):
    if trust is None:
        raise PublicationError("发布插件需要显式指定该发行通道的插件公开信任文件")
    roots = _read_document(trust, 1024 * 1024)
    if not isinstance(roots, dict) or roots.get("profile") != channel:
        raise PublicationError("插件公开信任文件通道与发行索引不一致")
    with tempfile.TemporaryDirectory(prefix="plugin-", dir=work) as directory:
        directory = Path(directory)
        envelope = directory / "envelope.json"
        payload = directory / "payload.zip"
        manifest = directory / "runtime-manifest.json"
        with zipfile.ZipFile(staged) as archive:
            if sorted(archive.namelist()) != ["envelope.json", "payload.zip"]:
                raise PublicationError("插件外层包结构无效")
            if archive.getinfo("envelope.json").file_size > 65536 or archive.getinfo("payload.zip").file_size > MAX_ARTIFACT_BYTES:
                raise PublicationError("插件包超过验包大小限制")
            envelope.write_bytes(archive.read("envelope.json"))
            with archive.open("payload.zip") as incoming, payload.open("xb") as copied:
                shutil.copyfileobj(incoming, copied, length=CHUNK_SIZE)
        with zipfile.ZipFile(payload) as bundle:
            inventory = bundle.infolist()
            manifests = [item for item in inventory if item.filename == "runtime-manifest.json"]
            if len(manifests) != 1 or manifests[0].file_size > 8 * 1024 * 1024:
                raise PublicationError("插件缺少唯一且有效的 Runtime 清单")
            manifest.write_bytes(bundle.read(manifests[0]))
        for document in (_read_document(envelope, 65536), _read_document(manifest, 8 * 1024 * 1024)):
            if not isinstance(document, dict) or (document.get("provider_id"), document.get("provider_version")) != (entry.id, entry.version):
                raise PublicationError("插件身份或版本与批准索引不一致")
        result = subprocess.run(
            ["node", str(PLUGIN_VERIFIER), str(envelope), str(payload), str(manifest), str(trust)],
            capture_output=True, timeout=180, check=False,
        )
        if result.returncode != 0 or result.stdout.strip() != b"SIGNATURE_OK":
            raise PublicationError("插件发布者签名或清单摘要校验失败")


def _release_binding(directory: Path, entry: ReleaseEntry) -> tuple[Path, dict]:
    identity = {"kind": entry.kind, "id": entry.id, "version": entry.version}
    key = hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode("ascii")).hexdigest()
    return directory / f"{key}.json", {**identity, "artifact_id": entry.artifact_id, "bytes": entry.bytes}


def _bind_release_version(path: Path, record: dict, work: Path):
    temp = work / path.name
    with temp.open("xb") as file:
        file.write(json.dumps(record, separators=(",", ":")).encode("ascii"))
        file.flush()
        os.fsync(file.fileno())
    try:
        os.link(temp, path)
    except FileExistsError:
        pass
    if _read_document(path, 4096) != record:
        raise PublicationError("同一通道内已记录的发行版本不能更换制品")


def publish(root: Path, approval: Path, keyfile: Path, directories: list[Path], plugin_trust: Path | None):
    index = ReleaseIndex.model_validate(_read_document(approval, MAX_PAYLOAD_BYTES))
    if index.expires_at <= time.time_ns() // 1_000_000:
        raise PublicationError("发行索引有效期必须晚于当前时间")
    # Keep the release key outside the publication root. Only the signed envelope is public.
    if keyfile.is_relative_to(root):
        raise PublicationError("签名私钥必须存放在制品目录之外")
    with keyfile.open("rb") as source:
        key = load_pem_private_key(source.read(16384), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise PublicationError("需要 Ed25519 PEM 发布私钥")
    payload = json.dumps(index.model_dump(exclude_none=True), ensure_ascii=False,
                         separators=(",", ":"), sort_keys=True).encode("utf-8")
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise PublicationError("批准索引超过签名载荷大小限制")
    envelope = json.dumps({"payload": base64.b64encode(payload).decode("ascii"),
                           "signature": base64.b64encode(key.sign(payload)).decode("ascii")}, separators=(",", ":")).encode("ascii")
    parse_signed_index(envelope, key.public_key())

    current = index_path(root, index.channel, index.tenant_id)
    artifacts = root / "artifacts"
    versions = root / "versions" / index.channel
    for directory in (current.parent, artifacts, versions):
        directory.mkdir(parents=True, exist_ok=True)
        if directory.resolve(strict=True) != directory:
            raise PublicationError("发行目录必须是本地普通目录")
    lock = current.with_suffix(".lock")
    try:
        lock.mkdir()
    except FileExistsError:
        raise PublicationError("相同范围已有发布锁，请等待或确认上次发布已退出") from None
    try:
        if current.exists():
            _, previous = parse_signed_index(read_envelope(current), key.public_key())
            if previous.channel != index.channel or previous.tenant_id != index.tenant_id or previous.sequence >= index.sequence:
                raise PublicationError("发行范围必须不变，序号必须严格大于当前批准索引")
        with tempfile.TemporaryDirectory(prefix=".stage-", dir=artifacts) as directory:
            work = Path(directory)
            bindings = [_release_binding(versions, entry) for entry in index.entries]
            for path, record in bindings:
                if path.exists() and _read_document(path, 4096) != record:
                    raise PublicationError("同一通道内已记录的发行版本不能更换制品")
            for entry in index.entries:
                source = _artifact_source(directories, entry.filename)
                staged = work / entry.artifact_id
                _check_bytes(entry, source, staged)
                if entry.kind == "runtime":
                    _verify_installer(entry, index.channel, source, staged)
                else:
                    _verify_plugin(entry, index.channel, staged, plugin_trust, work)
                destination = artifacts / entry.artifact_id
                try:
                    os.link(staged, destination)
                except FileExistsError:
                    pass
                # A preexisting hash name is reused only when the approved bytes match.
                _check_bytes(entry, destination)
            for path, record in bindings:
                _bind_release_version(path, record, work)
        if index.expires_at <= time.time_ns() // 1_000_000:
            raise PublicationError("发行索引已过期，当前批准索引未改变")
        with tempfile.TemporaryDirectory(prefix=".promote-", dir=current.parent) as directory:
            candidate = Path(directory) / "index.json"
            with candidate.open("xb") as output:
                output.write(envelope)
                output.flush()
                os.fsync(output.fileno())
            _, verified = parse_signed_index(read_envelope(candidate), key.public_key())
            if verified != index:
                raise PublicationError("落盘索引与批准参数不一致")
            os.replace(candidate, current)
        return index
    finally:
        lock.rmdir()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Publication root")
    parser.add_argument("--approval", type=Path, required=True, help="Approved index JSON payload")
    parser.add_argument("--signing-key", type=Path, required=True, help="Local Ed25519 private key PEM file")
    parser.add_argument("--artifacts", type=Path, action="append", default=[], help="Local release-batch delivery directory, repeatable")
    parser.add_argument("--plugin-trust", type=Path, help="Publisher trust JSON matching the selected channel")
    args = parser.parse_args()
    try:
        index = publish(args.root.resolve(), args.approval.resolve(), args.signing_key.resolve(),
                        [directory.resolve() for directory in args.artifacts],
                        args.plugin_trust.resolve() if args.plugin_trust else None)
    except PublicationError as error:
        print(f"发布失败：{error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, RecursionError, InvalidSignature, zipfile.BadZipFile, subprocess.TimeoutExpired):
        print("发布失败：不能核对审批记录、签名或制品文件。当前索引未获批准替换。", file=sys.stderr)
        return 1
    print(json.dumps({"channel": index.channel, "sequence": index.sequence, "artifacts": len(index.entries)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
