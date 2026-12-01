"""The release routes must authorize the same scoped index on every download."""

import base64
import hashlib
import json
import select
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from src.config.settings import RuntimeReleasesConfig
from src.local_tools import api
from src.local_tools.runtime_releases import ReleaseIndex, index_path, parse_signed_index
from src.local_tools.security import sha256_hex

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "contracts" / "runtime-host" / "v1"
PUBLISHER = ROOT / "clients" / "agent-desktop" / "scripts" / "publish-runtime-release.py"
BASE = "/api/local-tools/runtime/releases"
CONTENT = b"independent binary bytes"


def public_key(key):
    return base64.b64encode(key.public_key().public_bytes_raw()).decode("ascii")


def payload_for(content=CONTENT, **changes):
    digest = hashlib.sha256(content).hexdigest()
    return {"schema_version": 1, "product": "aid-runtime", "channel": "acceptance", "sequence": 1,
            "tenant_id": "tenant-a", "device_ids": ["device-a"], "expires_at": time.time_ns() // 1_000_000 + 60_000,
            "entries": [{"kind": "runtime", "id": "runtime", "install_mode": "manual", "version": "2.0.0",
                         "bytes": len(content), "platform": "win-x64", "artifact_id": digest, "sha256": digest,
                         "filename": "AID-Work-Runtime-2.0.0-win-x64-acceptance-unsigned.exe"}], **changes}


def envelope_for(payload, key):
    source = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return {"payload": base64.b64encode(source).decode("ascii"),
            "signature": base64.b64encode(key.sign(source)).decode("ascii")}


def store_index(root, payload, key, *, channel=None, tenant=None):
    path = index_path(root, channel or payload["channel"], tenant or payload["tenant_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    envelope = envelope_for(payload, key)
    path.write_text(json.dumps(envelope), encoding="utf-8")
    return envelope


def access(token):
    return {"Authorization": "Bearer " + token}


@pytest.fixture
def server(tmp_path, monkeypatch):
    acceptance = Ed25519PrivateKey.generate()
    production = Ed25519PrivateKey.generate()
    config = RuntimeReleasesConfig(root=str(tmp_path), acceptance_public_key=public_key(acceptance),
                                   production_public_key=public_key(production))
    monkeypatch.setattr(api.settings, "runtime_releases", config)
    identities = {
        sha256_hex("test-a"): {"tenant_id": "tenant-a", "id": "device-a"},
        sha256_hex("test-b"): {"tenant_id": "tenant-a", "id": "device-b"},
        sha256_hex("test-other-tenant"): {"tenant_id": "tenant-b", "id": "device-a"},
    }
    monkeypatch.setattr(api.repository, "get_device_by_token_hash", identities.get)
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app) as client:
        yield client, config, acceptance, production


def test_authentication_scope_revocation_and_withdrawal_apply_to_index_and_artifact(server, tmp_path):
    client, _, acceptance, _ = server
    payload = payload_for()
    envelope = store_index(tmp_path, payload, acceptance)
    digest = payload["entries"][0]["artifact_id"]
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts" / digest).write_bytes(CONTENT)
    index = f"{BASE}/acceptance/index"
    artifact = f"{BASE}/acceptance/artifacts/{digest}"

    for route in (index, artifact):
        assert client.get(route).status_code == 401
        assert client.get(route, headers=access("test-revoked")).status_code == 401
        assert client.get(route, headers=access("test-b")).status_code == 404
        assert client.get(route, headers=access("test-other-tenant"), params={"tenant_id": "tenant-a"}).status_code == 404
    response = client.get(index, headers=access("test-a"))
    assert response.json() == envelope
    assert response.headers["Cache-Control"] == "private, no-store"
    response = client.get(artifact, headers={**access("test-a"), "Range": "bytes=4-"})
    assert response.headers["X-Accel-Redirect"] == "/_aid_runtime_releases/" + digest
    assert response.headers["Content-Disposition"] == (
        'attachment; filename="AID-Work-Runtime-2.0.0-win-x64-acceptance-unsigned.exe"; '
        "filename*=UTF-8''AID-Work-Runtime-2.0.0-win-x64-acceptance-unsigned.exe")
    assert response.content == b""  # The production alias transfers the file, not an API worker.
    store_index(tmp_path, payload_for(sequence=2, entries=[]), acceptance)
    assert client.get(artifact, headers=access("test-a")).status_code == 404
    assert (tmp_path / "artifacts" / digest).read_bytes() == CONTENT


def test_wrong_key_expired_and_misplaced_index_are_unavailable(server, tmp_path):
    client, config, acceptance, production = server
    index = f"{BASE}/production/index"
    headers = access("test-a")
    store_index(tmp_path, payload_for(channel="production"), acceptance)
    assert client.get(index, headers=headers).status_code == 404
    store_index(tmp_path, payload_for(channel="acceptance"), production, channel="production")
    assert client.get(index, headers=headers).status_code == 404
    store_index(tmp_path, payload_for(channel="production", expires_at=1), production)
    assert client.get(index, headers=headers).status_code == 404
    store_index(tmp_path, payload_for(channel="production", tenant_id="tenant-b"), production, tenant="tenant-a")
    assert client.get(index, headers=headers).status_code == 404
    store_index(tmp_path, payload_for(channel="production", device_ids=[]), production)
    assert client.get(index, headers=access("test-b")).status_code == 200
    config.production_public_key = config.acceptance_public_key
    assert client.get(index, headers=headers).status_code == 404
    config.root = ""
    assert client.get(f"{BASE}/acceptance/index", headers=headers).status_code == 404


def test_signed_index_does_not_authorize_a_file_symlink_or_changed_size(server, tmp_path):
    client, _, acceptance, _ = server
    payload = payload_for()
    store_index(tmp_path, payload, acceptance)
    digest = payload["entries"][0]["artifact_id"]
    artifact = tmp_path / "artifacts" / digest
    artifact.parent.mkdir()
    (tmp_path / "copy.bin").write_bytes(CONTENT)
    artifact.symlink_to(tmp_path / "copy.bin")
    route = f"{BASE}/acceptance/artifacts/{digest}"
    assert client.get(route, headers=access("test-a")).status_code == 404
    artifact.unlink()
    artifact.write_bytes(CONTENT + b"changed")
    assert client.get(route, headers=access("test-a")).status_code == 404


def test_release_shape_is_shared_and_cannot_mix_package_identity():
    fixture = json.loads((CONTRACT / "fixtures" / "release-index.json").read_bytes())[0]["value"]
    schema = json.loads((CONTRACT / "schemas" / "release-index.schema.json").read_bytes())
    Draft202012Validator(schema).validate(fixture)
    assert ReleaseIndex.model_validate(fixture).entries[1].id == "ai.aidwork.boss-recruiting"
    for change in ({"filename": "../payload.exe"}, {"id": "not-runtime"}, {"install_mode": "plugin"},
                   {"version": "01.0.0"}, {"bytes": True}, {"sha256": "f" * 64}, {"min_runtime_version": None}):
        with pytest.raises(ValidationError):
            ReleaseIndex.model_validate({**fixture, "entries": [{**fixture["entries"][0], **change}]})


def test_publisher_validates_release_manifest_and_never_overwrites_the_approved_scope(tmp_path):
    release = tmp_path / "release"
    release.mkdir()
    publication = tmp_path / "publication"
    artifact = bytearray(68)
    artifact[:2] = b"MZ"
    struct.pack_into("<I", artifact, 60, 64)
    artifact[64:] = b"PE\0\0"
    payload = payload_for(artifact)
    entry = payload["entries"][0]
    accepted = release / entry["filename"]
    accepted.write_bytes(artifact)
    manifest = {"schemaVersion": 1, "profile": payload["channel"], "appId": "cn.aidingyi.agent.runtime.acceptance",
                "platform": "win32", "arch": "x64", "fileName": entry["filename"], "size": entry["bytes"],
                "sha256": entry["sha256"], "version": entry["version"]}
    (release / "runtime-release-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    signing_key = Ed25519PrivateKey.generate()
    key_file = tmp_path / "test-signing-key.pem"
    key_file.write_bytes(signing_key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    approval = tmp_path / "approval.json"

    def run(candidate):
        approval.write_text(json.dumps(candidate), encoding="utf-8")
        result = subprocess.run([sys.executable, str(PUBLISHER), "--root", str(publication),
                                 "--approval", str(approval), "--signing-key", str(key_file), "--artifacts", str(release)],
                                capture_output=True, check=False)
        assert b"test-signing-key.pem" not in result.stdout + result.stderr
        assert b"PRIVATE KEY" not in result.stdout + result.stderr
        return result.returncode

    assert run(payload) == 0
    current = index_path(publication, "acceptance", "tenant-a")
    original = current.read_bytes()
    assert parse_signed_index(original, signing_key.public_key())[1].sequence == 1
    assert (publication / "artifacts" / entry["artifact_id"]).read_bytes() == artifact
    assert run(payload) == 1  # A rerun cannot publish an equal/lower sequence.
    accepted.write_bytes(b"X" + artifact[1:])
    assert run({**payload, "sequence": 2}) == 1
    assert current.read_bytes() == original
    accepted.write_bytes(artifact)
    (release / "runtime-release-manifest.json").write_text(json.dumps({**manifest, "profile": "production"}), encoding="utf-8")
    assert run({**payload, "sequence": 2}) == 1
    assert current.read_bytes() == original
    assert run({**payload, "sequence": 2, "entries": []}) == 0
    withdrawn = current.read_bytes()
    assert parse_signed_index(withdrawn, signing_key.public_key())[1].entries == []
    changed = artifact + b"valid but different PE bytes"
    candidate = payload_for(changed, sequence=3)
    new_entry = candidate["entries"][0]
    accepted.write_bytes(changed)
    (release / "runtime-release-manifest.json").write_text(
        json.dumps({**manifest, "size": new_entry["bytes"], "sha256": new_entry["sha256"]}), encoding="utf-8")
    assert run(candidate) == 1  # Withdrawal does not permit reopening a version with new bytes.
    assert current.read_bytes() == withdrawn


@pytest.fixture
def agent2_publication(tmp_path):
    key = Ed25519PrivateKey.generate()
    key_file = tmp_path / "test-signing-key.pem"
    key_file.write_bytes(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    root = tmp_path / "published"
    plugin_digest = hashlib.sha256(CONTENT).hexdigest()
    plugin = {
        "kind": "plugin", "id": "ai.aidwork.wecom", "version": "1.3.1", "install_mode": "plugin",
        "filename": "wecom-1.3.1.aidplugin.zip", "bytes": len(CONTENT), "platform": "win-x64",
        "artifact_id": plugin_digest, "sha256": plugin_digest, "min_host_version": "0.2.25",
    }
    store_index(root, payload_for(entries=[plugin]), key)
    (root / "versions" / "acceptance").mkdir(parents=True)
    (root / "artifacts").mkdir()
    (root / "artifacts" / plugin_digest).write_bytes(CONTENT)

    def prepare(name, *args, expected=0):
        upload = tmp_path / name
        result = subprocess.run([sys.executable, str(PUBLISHER), "prepare-agent2", "--snapshot", str(root),
                                 "--upload", str(upload), "--signing-key", str(key_file),
                                 "--plugin-trust", str(tmp_path / "not-needed.json"), *map(str, args)],
                                capture_output=True, check=False)
        assert result.returncode == expected, result.stderr.decode()
        assert b"test-signing-key.pem" not in result.stdout + result.stderr
        return upload

    def promote(upload, *, expected=0, trust=key):
        result = subprocess.run([sys.executable, str(PUBLISHER), "promote-agent2", "--root", str(root),
                                 "--upload", str(upload)], input=public_key(trust).encode(),
                                capture_output=True, check=False)
        assert result.returncode == expected, result.stderr.decode()
        return result

    def installer(label, suffix=b""):
        directory = tmp_path / label
        directory.mkdir(parents=True)
        content = bytearray(68)
        content[:2] = b"MZ"
        struct.pack_into("<I", content, 60, 64)
        content[64:] = b"PE\0\0"
        content += suffix
        entry = payload_for(content)["entries"][0]
        (directory / entry["filename"]).write_bytes(content)
        manifest = {"schemaVersion": 1, "profile": "acceptance", "appId": "cn.aidingyi.agent.runtime.acceptance",
                    "platform": "win32", "arch": "x64", "fileName": entry["filename"], "size": entry["bytes"],
                    "sha256": entry["sha256"], "version": entry["version"]}
        (directory / "runtime-release-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return directory, entry

    return key, root, plugin, prepare, promote, installer


@pytest.mark.parametrize("layout", ["flat", "component-directories"])
def test_agent2_publish_keeps_signed_entries_and_device_scope_without_old_local_packages(agent2_publication, layout):
    key, root, plugin, prepare, promote, installer = agent2_publication
    current = index_path(root, "acceptance", "tenant-a")
    original = current.read_bytes()
    grouped = layout == "component-directories"
    delivery, entry = installer("batch/runtime" if grouped else "batch")
    batch = delivery.parent if grouped else delivery
    if grouped:
        installer("batch/previous/runtime", b"not the approved batch")
    upload = prepare("upload", "--artifacts", batch)
    assert current.read_bytes() == original
    assert list((upload / "artifacts").iterdir()) == [upload / "artifacts" / entry["sha256"]]

    result = json.loads(promote(upload).stdout)
    assert result["state"] == "activated"
    assert result["sequence"] == 2
    assert result["versions"] == ["ai.aidwork.wecom@1.3.1", "runtime@2.0.0"]
    _, index = parse_signed_index(current.read_bytes(), key.public_key())
    assert index.device_ids == ["device-a"]
    assert index.entries[0].model_dump(exclude_none=True) == plugin
    assert 6.99 * 86400 * 1000 < index.expires_at - time.time_ns() // 1_000_000 <= 7 * 86400 * 1000
    assert (root / "artifacts" / entry["sha256"]).read_bytes() == (delivery / entry["filename"]).read_bytes()


def test_agent2_renew_refuses_missing_content_wrong_trust_and_stale_publication(agent2_publication):
    key, root, plugin, prepare, promote, _ = agent2_publication
    current = index_path(root, "acceptance", "tenant-a")
    original = current.read_bytes()
    candidate = prepare("candidate", "--renew", "--device-id", "device-b")
    competing = prepare("competing", "--renew")
    assert not list((candidate / "artifacts").iterdir())
    promote(candidate, expected=1, trust=Ed25519PrivateKey.generate())
    assert current.read_bytes() == original
    artifact = root / "artifacts" / plugin["sha256"]
    artifact.unlink()
    promote(candidate, expected=1)
    assert current.read_bytes() == original
    artifact.write_bytes(CONTENT)

    promote(candidate)
    latest = current.read_bytes()
    _, index = parse_signed_index(latest, key.public_key())
    assert index.sequence == 2
    assert index.device_ids == ["device-b"]
    promote(competing, expected=1)
    assert current.read_bytes() == latest


def test_agent2_withdraw_is_explicit_and_retains_historical_version_binding(agent2_publication):
    key, root, _, prepare, promote, installer = agent2_publication
    current = index_path(root, "acceptance", "tenant-a")
    batch, entry = installer("old")
    promote(prepare("initial", "--artifacts", batch))
    prepare("typo", "--withdraw", "runtime@2.0.1", expected=1)
    promote(prepare("withdraw", "--withdraw", "runtime@2.0.0"))
    withdrawn = current.read_bytes()
    _, index = parse_signed_index(withdrawn, key.public_key())
    assert [entry.id for entry in index.entries] == ["ai.aidwork.wecom"]
    assert (root / "artifacts" / entry["sha256"]).is_file()

    changed_batch, changed_entry = installer("changed", b"rebuilt under the same version")
    promote(prepare("changed-upload", "--artifacts", changed_batch), expected=1)
    assert current.read_bytes() == withdrawn
    assert not (root / "artifacts" / changed_entry["sha256"]).exists()


def test_agent2_requires_explicit_selection_when_multiple_scopes_exist(agent2_publication):
    key, root, plugin, prepare, promote, _ = agent2_publication
    other = index_path(root, "acceptance", "tenant-b")
    store_index(root, payload_for(tenant_id="tenant-b", device_ids=["device-b"], entries=[plugin]), key)
    original = other.read_bytes()
    prepare("ambiguous", "--renew", expected=1)
    promote(prepare("selected", "--renew", "--tenant-id", "tenant-a"))
    assert other.read_bytes() == original


@pytest.mark.skipif(sys.platform != "linux", reason="Agent2 promotion locks run on Linux")
def test_agent2_promotion_can_resume_after_the_publisher_is_killed(agent2_publication):
    key, root, _, prepare, promote, _ = agent2_publication
    current = index_path(root, "acceptance", "tenant-a")
    lock_path = root / ".acceptance-publish.lock"
    original = current.read_bytes()
    upload = prepare("interrupted", "--renew")
    hold_before_replace = """
import os, runpy, signal, sys

def hold(*args):
    print("ready to replace", flush=True)
    signal.pause()

os.replace = hold
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
    arguments = [sys.executable, "-c", hold_before_replace, str(PUBLISHER), "promote-agent2",
                 "--root", str(root), "--upload", str(upload)]
    with subprocess.Popen(arguments, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as publisher:
        try:
            publisher.stdin.write(public_key(key))
            publisher.stdin.close()
            assert select.select([publisher.stdout], [], [], 10)[0], "publisher never reached index replacement"
            assert publisher.stdout.readline().strip() == "ready to replace"
            assert "已有发布" in promote(upload, expected=1).stderr.decode()
            assert current.read_bytes() == original
            lock_inode = lock_path.stat().st_ino
        finally:
            publisher.kill()
            publisher.wait(timeout=5)

    assert current.read_bytes() == original
    assert json.loads(promote(upload).stdout)["sequence"] == 2
    assert lock_path.stat().st_ino == lock_inode
