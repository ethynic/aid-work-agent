"""doctor 单测：拓扑检查、监控器状态检查、探活、汇总退出码。"""

import json

from connector import doctor
from connector.config import Settings


class TestTopology:
    def test_missing_paths_fail(self, tmp_path):
        s = Settings()
        s.data_dir = tmp_path
        issues, info = doctor.check_topology({"bind_id": "b", "local": {}})
        assert any(l == "FAIL" for l, _ in issues)

    def test_ok_paths(self, tmp_path):
        db = tmp_path / "db"
        db.mkdir()
        keys = tmp_path / "keys.json"
        keys.write_text("{}", encoding="utf-8")
        import os
        os.chmod(keys, 0o600)
        issues, info = doctor.check_topology(
            {"bind_id": "b", "local": {"db_storage": str(db), "keys_file": str(keys)}})
        assert not any(l == "FAIL" for l, _ in issues)


class TestMonitorStatus:
    def test_missing_warn(self, tmp_path):
        s = Settings()
        s.data_dir = tmp_path
        issues, _ = doctor.check_monitor_status(s, "b1")
        assert issues and issues[0][0] == "WARN"

    def test_stale_warn(self, tmp_path):
        s = Settings()
        s.data_dir = tmp_path
        (s.status_dir).mkdir(parents=True, exist_ok=True)
        f = s.status_dir / "monitor_b1.json"
        f.write_text(json.dumps({"ts": 0, "rounds": 0, "baseline_ready": False,
                                 "last_error": "boom", "tables": {}}), encoding="utf-8")
        issues, summary = doctor.check_monitor_status(s, "b1")
        assert any("boom" in m for _, m in issues)
        assert summary["rounds"] == 0


class TestProbe:
    def test_probe_unreachable(self):
        ok, detail = doctor.probe_desktop_api("http://127.0.0.1:1", timeout=0.5)
        assert ok is False


class TestRunDoctor:
    def test_empty_bootstrap_warn_only(self, tmp_path, capsys):
        s = Settings()
        s.data_dir = tmp_path
        code = doctor.run_doctor(s, as_json=True)
        out = json.loads(capsys.readouterr().out)
        assert code == 0
        assert out["exit"] == "ok"

    def test_json_output_fail_on_bad_topology(self, tmp_path, capsys):
        s = Settings()
        s.data_dir = tmp_path
        from connector import bootstrap as bm
        bm.add(s.data_dir, "b1", "tok", db_storage="/nonexistent", keys_file="/no/k.json")
        code = doctor.run_doctor(s, as_json=True)
        out = json.loads(capsys.readouterr().out)
        assert code == 1
        assert out["exit"] == "fail"
