"""Authenticated distribution of the current, locally approved Runtime release."""

import base64
import hashlib
import json
import re
import stat
import time
from os import stat_result
from pathlib import Path
from typing import Annotated, Literal, Self

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

MAX_PAYLOAD_BYTES = 384 * 1024
MAX_ENVELOPE_BYTES = 530 * 1024
MAX_ARTIFACT_BYTES = 512 * 1024 * 1024
MAX_SAFE_INTEGER = 2**53 - 1
DOWNLOAD_PREFIX = "/_aid_runtime_releases/"
CHANNELS = ("acceptance", "production")

VERSION_PATTERN = r"^(0|[1-9][0-9]{0,15})(\.(0|[1-9][0-9]{0,15})){2}$"
Version = Annotated[str, StringConstraints(pattern=VERSION_PATTERN)]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
DeviceId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")]


def is_release_version(value: object) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(VERSION_PATTERN, value) is not None
        and all(int(part) <= MAX_SAFE_INTEGER for part in value.split("."))
    )


class ReleaseUnavailable(ValueError):
    """The configured release is absent or outside the authenticated scope."""


class ReleaseEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["runtime", "plugin"]
    id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_.-]{0,63}$")]
    version: Version
    artifact_id: Digest
    filename: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,179}$")]
    platform: Literal["win-x64"]
    bytes: int = Field(ge=1, le=MAX_ARTIFACT_BYTES)
    sha256: Digest
    install_mode: Literal["manual", "plugin"]
    min_runtime_version: Version | None = None
    max_runtime_version: Version | None = None
    min_host_version: Version | None = None

    @model_validator(mode="after")
    def check_identity(self) -> Self:
        if self.artifact_id != self.sha256:
            raise ValueError("Artifact ID must equal the approved SHA-256")
        if self.kind == "runtime":
            if self.id != "runtime" or self.install_mode != "manual" or not self.filename.endswith(".exe"):
                raise ValueError("Runtime installer identity is invalid")
        elif self.install_mode != "plugin" or not self.filename.endswith(".aidplugin.zip"):
            raise ValueError("Plugin archive identity is invalid")
        versions = {field: tuple(map(int, getattr(self, field).split("."))) for field in
                    ("version", "min_runtime_version", "max_runtime_version", "min_host_version")
                    if getattr(self, field) is not None}
        if any(part > MAX_SAFE_INTEGER for version in versions.values() for part in version):
            raise ValueError("Version component is outside the supported range")
        if (versions.get("min_runtime_version", (0, 0, 0)) >
                versions.get("max_runtime_version", (MAX_SAFE_INTEGER,) * 3)):
            raise ValueError("Runtime compatibility range is reversed")
        if any(getattr(self, field) is None for field in self.model_fields_set
               & {"min_runtime_version", "max_runtime_version", "min_host_version"}):
            raise ValueError("Omit unspecified version bounds")
        return self


class ReleaseIndex(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[1]
    product: Literal["aid-runtime"]
    channel: Literal["acceptance", "production"]
    tenant_id: str = Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")
    sequence: int = Field(ge=1, le=MAX_SAFE_INTEGER)
    expires_at: int = Field(ge=1, le=MAX_SAFE_INTEGER)
    device_ids: list[DeviceId] = Field(default_factory=list, max_length=4096)
    entries: list[ReleaseEntry] = Field(max_length=256)

    @model_validator(mode="before")
    @classmethod
    def check_schema_version(cls, value):
        if isinstance(value, dict) and type(value.get("schema_version")) is not int:
            raise ValueError("Schema version must be an integer")
        return value

    @model_validator(mode="after")
    def check_unique_entries(self) -> Self:
        if len(set(self.device_ids)) != len(self.device_ids):
            raise ValueError("Device allowlist contains duplicates")
        if (len({entry.artifact_id for entry in self.entries}) != len(self.entries)
                or len({(entry.kind, entry.id, entry.version) for entry in self.entries}) != len(self.entries)):
            raise ValueError("Release index contains duplicate artifacts or versions")
        return self


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Release document contains duplicate fields")
    return result


def parse_document(data: bytes):
    return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)


def _base64_bytes(value, expected_size: int | None = None) -> bytes:
    if not isinstance(value, str):
        raise ValueError("Expected Base64 string")
    decoded = base64.b64decode(value, validate=True)
    if (expected_size is not None and len(decoded) != expected_size) or base64.b64encode(decoded).decode("ascii") != value:
        raise ValueError("Invalid release encoding")
    return decoded


def parse_signed_index(data: bytes, public_key: Ed25519PublicKey) -> tuple[dict, ReleaseIndex]:
    if len(data) > MAX_ENVELOPE_BYTES:
        raise ValueError("Release envelope exceeds its size limit")
    envelope = parse_document(data)
    if not isinstance(envelope, dict) or envelope.keys() != {"payload", "signature"}:
        raise ValueError("Invalid release envelope")
    payload = _base64_bytes(envelope["payload"])
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise ValueError("Release payload exceeds its size limit")
    public_key.verify(_base64_bytes(envelope["signature"], 64), payload)
    return envelope, ReleaseIndex.model_validate(parse_document(payload))


def index_path(root: Path, channel: str, tenant_id: str) -> Path:
    tenant_hash = hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()
    return root / "indexes" / channel / f"{tenant_hash}.json"


def plain_file(path: Path) -> stat_result:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.resolve(strict=True) != path:
        raise ValueError("Expected a release file inside its publication directory")
    return info


def read_envelope(path: Path) -> bytes:
    plain_file(path)
    with path.open("rb") as source:
        return source.read(MAX_ENVELOPE_BYTES + 1)


def load_release_scope(config, channel: str, tenant_id: str, device_id: str) -> tuple[Path, dict, ReleaseIndex]:
    """Select the current index using identity from device authentication only."""
    if channel not in CHANNELS or not config.root:
        raise ReleaseUnavailable
    raw_key = config.acceptance_public_key if channel == "acceptance" else config.production_public_key
    if not raw_key or raw_key == (config.production_public_key if channel == "acceptance" else config.acceptance_public_key):
        raise ReleaseUnavailable
    try:
        root = Path(config.root).resolve(strict=True)
        key = Ed25519PublicKey.from_public_bytes(_base64_bytes(raw_key, 32))
        envelope, index = parse_signed_index(read_envelope(index_path(root, channel, tenant_id)), key)
        if (index.channel != channel or index.tenant_id != tenant_id
                or index.expires_at <= time.time_ns() // 1_000_000
                or (index.device_ids and device_id not in index.device_ids)):
            raise ReleaseUnavailable
        return root, envelope, index
    except (OSError, ValueError, InvalidSignature, RecursionError):
        raise ReleaseUnavailable from None


def artifact_headers(config, channel: str, tenant_id: str, device_id: str, artifact_id: str) -> dict[str, str]:
    root, _, index = load_release_scope(config, channel, tenant_id, device_id)
    entry = next((item for item in index.entries if item.artifact_id == artifact_id), None)
    if entry is None:
        raise ReleaseUnavailable
    try:
        if plain_file(root / "artifacts" / entry.artifact_id).st_size != entry.bytes:
            raise ReleaseUnavailable
    except (OSError, ValueError):
        raise ReleaseUnavailable from None
    return {
        "X-Accel-Redirect": DOWNLOAD_PREFIX + entry.artifact_id,
        "Content-Disposition": f'attachment; filename="{entry.filename}"; filename*=UTF-8\'\'{entry.filename}',
        "Cache-Control": "private, no-store",
    }
