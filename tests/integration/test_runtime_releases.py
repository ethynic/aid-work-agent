"""The release routes must authorize the same scoped index on every download."""

import base64
import hashlib
import json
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
