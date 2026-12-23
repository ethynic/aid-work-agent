"""bootstrap 单测：0600 强制、校验、增删查。"""

import json
import os
import stat

import pytest

from connector import bootstrap
from connector.bootstrap import BootstrapError


@pytest.fixture
def data_dir(tmp_path):
    return tmp_path / "connector_data"


class TestSaveLoad:
    def test_roundtrip_and_mode(self, data_dir):
        bootstrap.add(data_dir, "bind_a", "tok_a", db_storage="/tmp/wx1", keys_file="/tmp/k.json")
        path = data_dir / bootstrap.BOOTSTRAP_FILENAME
        assert path.exists()
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        entries = bootstrap.load(data_dir)
        assert len(entries) == 1
        assert entries[0]["bind_id"] == "bind_a"
        assert entries[0]["local"]["db_storage"] == "/tmp/wx1"

    def test_missing_file_empty(self, data_dir):
        assert bootstrap.load(data_dir) == []

    def test_add_upsert(self, data_dir):
        bootstrap.add(data_dir, "bind_a", "tok1")
        bootstrap.add(data_dir, "bind_a", "tok2")
        entries = bootstrap.load(data_dir)
        assert len(entries) == 1
        assert entries[0]["connector_token"] == "tok2"

    def test_get_and_remove(self, data_dir):
        bootstrap.add(data_dir, "bind_a", "tok")
        bootstrap.add(data_dir, "bind_b", "tok")
        assert bootstrap.get(data_dir, "bind_a")["bind_id"] == "bind_a"
        assert bootstrap.remove(data_dir, "bind_a") is True
        assert bootstrap.remove(data_dir, "bind_a") is False
        assert [e["bind_id"] for e in bootstrap.load(data_dir)] == ["bind_b"]

    def test_mode_enforced_on_load(self, data_dir):
        bootstrap.add(data_dir, "bind_a", "tok")
        path = data_dir / bootstrap.BOOTSTRAP_FILENAME
        os.chmod(path, 0o644)
        bootstrap.load(data_dir)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


class TestValidation:
    def _write(self, data_dir, data):
        path = data_dir / bootstrap.BOOTSTRAP_FILENAME
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_missing_token(self, data_dir):
        self._write(data_dir, [{"bind_id": "a"}])
        with pytest.raises(BootstrapError):
            bootstrap.load(data_dir)

    def test_duplicate_bind(self, data_dir):
        self._write(data_dir, [{"bind_id": "a", "connector_token": "t"},
                               {"bind_id": "a", "connector_token": "t2"}])
        with pytest.raises(BootstrapError):
            bootstrap.load(data_dir)

    def test_not_list(self, data_dir):
        self._write(data_dir, {"bind_id": "a"})
        with pytest.raises(BootstrapError):
            bootstrap.load(data_dir)

    def test_bad_json(self, data_dir):
        path = data_dir / bootstrap.BOOTSTRAP_FILENAME
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{broken", encoding="utf-8")
        with pytest.raises(BootstrapError):
            bootstrap.load(data_dir)
