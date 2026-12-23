"""连接器配置：全部经环境变量注入（禁 export 覆盖部署纪律由部署脚本遵守）。"""

import os
from dataclasses import dataclass, field
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
VENDOR_DIR = APP_DIR / "vendor"
DEFAULT_DATA_DIR = APP_DIR / "connector_data"

# 攒批与截断默认值（设计 §5.1）
DEFAULT_BATCH_WINDOW_SEC = 3.0
DEFAULT_BATCH_MAX_MSGS = 50
DEFAULT_BATCH_HARD_LIMIT = 100
DEFAULT_TEXT_TRUNCATE_CHARS = 2000
# 心跳间隔上界也是绑定配置缓存 TTL 上界（设计 §4.1）
DEFAULT_HEARTBEAT_INTERVAL_SEC = 60.0
DEFAULT_POLL_INTERVAL_SEC = 60.0


def _get(env, name, default):
    v = env.get(name)
    return v if v not in (None, "") else default


@dataclass
class Settings:
    platform_base_url: str = ""
    data_dir: Path = DEFAULT_DATA_DIR
    api_prefix: str = "/api/channels/wechat_rpa"

    # 攒批策略
    batch_window_sec: float = DEFAULT_BATCH_WINDOW_SEC
    batch_max_msgs: int = DEFAULT_BATCH_MAX_MSGS
    batch_hard_limit: int = DEFAULT_BATCH_HARD_LIMIT
    text_truncate_chars: int = DEFAULT_TEXT_TRUNCATE_CHARS

    # 心跳 / 轮询
    heartbeat_interval_sec: float = DEFAULT_HEARTBEAT_INTERVAL_SEC
    default_poll_interval_sec: float = DEFAULT_POLL_INTERVAL_SEC

    # HTTP
    http_timeout_sec: float = 15.0

    # 上报失败重试（整批保留，指数退避上限）
    report_retry_backoff_base: float = 2.0
    report_retry_backoff_max: float = 60.0

    # 监控器子进程
    monitor_restart_backoff_max: float = 30.0
    monitor_output_timeout_sec: float = 120.0

    # 出站发送（M3 生效）
    send_min_interval_sec: float = 3.0
    send_max_interval_sec: float = 10.0
    send_fail_circuit_break: int = 5

    # 密钥加密口令的环境变量名（keysop 用）
    keys_passphrase_env: str = field(default="WRC_KEYS_PASSPHRASE", repr=False)

    @classmethod
    def from_env(cls, env=None) -> "Settings":
        env = os.environ if env is None else env
        data_dir = _get(env, "WRC_CONNECTOR_DATA_DIR", "") or str(DEFAULT_DATA_DIR)
        return cls(
            platform_base_url=_get(env, "WRC_PLATFORM_BASE_URL", "").rstrip("/"),
            data_dir=Path(data_dir),
            batch_window_sec=float(_get(env, "WRC_BATCH_WINDOW_SEC", DEFAULT_BATCH_WINDOW_SEC)),
            batch_max_msgs=int(_get(env, "WRC_BATCH_MAX_MSGS", DEFAULT_BATCH_MAX_MSGS)),
            batch_hard_limit=int(_get(env, "WRC_BATCH_HARD_LIMIT", DEFAULT_BATCH_HARD_LIMIT)),
            text_truncate_chars=int(_get(env, "WRC_TEXT_TRUNCATE_CHARS", DEFAULT_TEXT_TRUNCATE_CHARS)),
            heartbeat_interval_sec=float(_get(env, "WRC_HEARTBEAT_INTERVAL_SEC", DEFAULT_HEARTBEAT_INTERVAL_SEC)),
            default_poll_interval_sec=float(_get(env, "WRC_POLL_INTERVAL_SEC", DEFAULT_POLL_INTERVAL_SEC)),
            http_timeout_sec=float(_get(env, "WRC_HTTP_TIMEOUT_SEC", 15)),
        )

    def ensure_dirs(self) -> None:
        """connector_data 目录规范：本体 0700，keys 子目录存放密钥 JSON（0600 文件）。"""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "keys").mkdir(exist_ok=True)
        (self.data_dir / "status").mkdir(exist_ok=True)
        try:
            os.chmod(self.data_dir, 0o700)
            os.chmod(self.data_dir / "keys", 0o700)
        except OSError:
            pass

    @property
    def keys_dir(self) -> Path:
        return self.data_dir / "keys"

    @property
    def status_dir(self) -> Path:
        return self.data_dir / "status"

    @property
    def state_db_path(self) -> Path:
        return self.data_dir / "state.db"

    @property
    def bootstrap_path(self) -> Path:
        return self.data_dir / "bootstrap.json"
