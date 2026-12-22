"""collector_browser 浏览器探测的单元测试。

安装包不带浏览器：找不到浏览器时必须给出用户能看懂的 BROWSER_NOT_FOUND
错误，而不是要求客户机跑 `playwright install chromium`。探测顺序为系统
Chrome → 系统 Edge → Playwright bundle；注册表 App Paths 覆盖装在非默认
目录的情况，读注册表失败一律按没有处理。
"""

import sys
import types
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CLI_ROOT = (
    Path(__file__).resolve().parents[3] / "clients" / "association-client-cli"
)


@pytest.fixture()
def browser_module(monkeypatch):
    """加载真实的 runtime.collector_browser（每次全新 import）。"""
    monkeypatch.syspath_prepend(str(CLI_ROOT))
    for name in ("runtime.collector_browser", "runtime"):
        sys.modules.pop(name, None)
    import runtime.collector_browser as browser

    yield browser
    for name in ("runtime.collector_browser", "runtime"):
        sys.modules.pop(name, None)


@pytest.fixture()
def isolated_paths(monkeypatch, tmp_path):
    """环境变量全部指向临时目录，排除真机安装的浏览器/Playwright 干扰。"""
    program_files = tmp_path / "Program Files"
    program_files_x86 = tmp_path / "Program Files (x86)"
    local_appdata = tmp_path / "LocalAppData"
    for directory in (program_files, program_files_x86, local_appdata):
        directory.mkdir()
    monkeypatch.setenv("ProgramFiles", str(program_files))
    monkeypatch.setenv("ProgramFiles(x86)", str(program_files_x86))
    monkeypatch.setenv("LOCALAPPDATA", str(local_appdata))
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "ms-playwright"))
    return types.SimpleNamespace(
        program_files=program_files,
        program_files_x86=program_files_x86,
        local_appdata=local_appdata,
        tmp_path=tmp_path,
    )


def _make_exe(directory: Path, relative: str) -> str:
    exe = directory / relative
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"")
    return str(exe)


def _install_fake_winreg(monkeypatch, values, error=None):
    """注册一个假 winreg 模块。values: {(hive, subkey): 默认值}；error 非
    None 时 OpenKey 一律抛该异常（模拟键不存在/无权限）。"""
    import contextlib

    class FakeKey:
        pass

    def query_value_ex(key, _name):
        return values[(key.hive, key.subkey)], 1

    def open_key_with_context(hive, subkey):
        if error is not None:
            raise error
        if (hive, subkey) not in values:
            raise FileNotFoundError(subkey)
        key = FakeKey()
        key.hive = hive
        key.subkey = subkey
        return contextlib.nullcontext(key)

    fake = types.SimpleNamespace(
        HKEY_LOCAL_MACHINE="HKLM",
        HKEY_CURRENT_USER="HKCU",
        OpenKey=open_key_with_context,
        QueryValueEx=query_value_ex,
    )
    monkeypatch.setitem(sys.modules, "winreg", fake)
    return fake


APP_PATHS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{}"


def test_edge_only_machine_finds_edge(browser_module, isolated_paths, monkeypatch):
    # 隔离注册表：真机 App Paths 可能登记真实 chrome.exe，混入候选会破坏断言
    _install_fake_winreg(monkeypatch, {})
    edge = _make_exe(
        isolated_paths.program_files_x86,
        "Microsoft/Edge/Application/msedge.exe",
    )

    candidates = browser_module._chrome_candidates()

    assert candidates == [edge]


def test_chrome_precedes_edge_when_both_installed(browser_module, isolated_paths, monkeypatch):
    _install_fake_winreg(monkeypatch, {})
    chrome = _make_exe(
        isolated_paths.program_files,
        "Google/Chrome/Application/chrome.exe",
    )
    edge = _make_exe(
        isolated_paths.program_files_x86,
        "Microsoft/Edge/Application/msedge.exe",
    )

    candidates = browser_module._chrome_candidates()

    assert candidates == [chrome, edge]


def test_registry_app_path_discovers_non_default_install(browser_module, isolated_paths, monkeypatch):
    chrome = _make_exe(isolated_paths.tmp_path, "portable/Chrome/chrome.exe")
    edge = _make_exe(
        isolated_paths.program_files_x86,
        "Microsoft/Edge/Application/msedge.exe",
    )
    _install_fake_winreg(
        monkeypatch,
        {
            ("HKLM", APP_PATHS.format("chrome.exe")): chrome,
            ("HKCU", APP_PATHS.format("chrome.exe")): chrome,
        },
    )

    candidates = browser_module._chrome_candidates()

    assert candidates == [chrome, edge]


def test_registry_error_is_ignored(browser_module, isolated_paths, monkeypatch):
    """读注册表抛错（键不存在/无权限）按没有处理，不影响其余探测。"""
    chrome = _make_exe(
        isolated_paths.program_files,
        "Google/Chrome/Application/chrome.exe",
    )
    _install_fake_winreg(monkeypatch, {}, error=PermissionError("denied"))

    candidates = browser_module._chrome_candidates()

    assert candidates == [chrome]


def test_missing_winreg_module_is_ignored(browser_module, isolated_paths, monkeypatch):
    """非 Windows 平台没有 winreg 模块：探测正常走文件路径。"""
    monkeypatch.setitem(sys.modules, "winreg", None)
    chrome = _make_exe(
        isolated_paths.program_files,
        "Google/Chrome/Application/chrome.exe",
    )

    candidates = browser_module._chrome_candidates()

    assert candidates == [chrome]


@pytest.mark.asyncio
async def test_ensure_collector_browser_raises_user_facing_error_when_no_browser(
    browser_module, isolated_paths, monkeypatch
):
    """没有任何候选浏览器：抛 BROWSER_NOT_FOUND，文案面向最终用户。"""
    _install_fake_winreg(monkeypatch, {})

    async def not_ready():
        return False

    spawned = []

    class FakePopen:
        def __init__(self, cmd, **_kwargs):
            spawned.append(cmd)

    monkeypatch.setattr(browser_module.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(browser_module, "_cdp_ready", not_ready)

    with pytest.raises(RuntimeError) as exc_info:
        await browser_module.ensure_collector_browser()

    message = str(exc_info.value)
    assert message.startswith("BROWSER_NOT_FOUND")
    assert "未找到 Google Chrome 或 Microsoft Edge 浏览器" in message
    assert "playwright" not in message.lower()
    assert not spawned, "找不到浏览器时不应尝试启动任何进程"


@pytest.mark.asyncio
async def test_ensure_collector_browser_keeps_not_ready_error_code(
    browser_module, isolated_paths, monkeypatch
):
    """端口未就绪的错误码与语义保持不变，地址来自专用端口常量。"""
    from src.services.association_browser_endpoint import CDP_URL

    _install_fake_winreg(monkeypatch, {})
    _make_exe(
        isolated_paths.program_files,
        "Google/Chrome/Application/chrome.exe",
    )
    checks = {"count": 0}

    async def never_ready():
        checks["count"] += 1
        return False

    async def instant_sleep(_seconds):
        return None

    spawned = []

    class FakePopen:
        def __init__(self, cmd, **_kwargs):
            spawned.append(cmd)

    monkeypatch.setattr(browser_module.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(browser_module, "_cdp_ready", never_ready)
    monkeypatch.setattr("asyncio.sleep", instant_sleep)

    with pytest.raises(RuntimeError) as exc_info:
        await browser_module.ensure_collector_browser()

    message = str(exc_info.value)
    assert message.startswith("BROWSER_NOT_READY")
    assert CDP_URL in message
    assert checks["count"] > 1
    assert spawned, "端口未就绪时应已尝试 spawn 浏览器"


@pytest.mark.asyncio
async def test_ensure_collector_browser_launch_args_disable_https_first(
    browser_module, isolated_paths, monkeypatch
):
    """自启浏览器必须禁用 Chrome 的 HTTPS 优先特性。

    connect_over_cdp 接管自己启动的浏览器拿不到 Playwright launch 的默认
    禁用参数，漏掉 HttpsUpgrades / HttpsFirstBalancedModeAutoEnable 会把只有
    http 的协会官网自动升级成 https 并拦截回退（net::ERR_BLOCKED_BY_CLIENT）。
    """
    from src.services.association_browser_endpoint import CDP_PORT, CDP_URL

    chrome = _make_exe(isolated_paths.tmp_path, "portable/Chrome/chrome.exe")
    _install_fake_winreg(
        monkeypatch,
        {("HKLM", APP_PATHS.format("chrome.exe")): chrome},
    )

    checks = {"count": 0}

    async def ready_after_spawn():
        checks["count"] += 1
        return checks["count"] > 1

    spawned = []

    class FakePopen:
        def __init__(self, cmd, **_kwargs):
            spawned.append(cmd)

    monkeypatch.setattr(browser_module.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(browser_module, "_cdp_ready", ready_after_spawn)

    assert await browser_module.ensure_collector_browser() == CDP_URL

    assert len(spawned) == 1
    cmd = spawned[0]
    assert cmd[0] == chrome
    assert f"--remote-debugging-port={CDP_PORT}" in cmd
    assert CDP_PORT == 9333
    disable_args = [a for a in cmd if a.startswith("--disable-features=")]
    assert len(disable_args) == 1
    features = disable_args[0].split("=", 1)[1].split(",")
    assert "HttpsUpgrades" in features
    assert "HttpsFirstBalancedModeAutoEnable" in features
    assert "Translate" in features
    assert "IsolateOrigins" in features
    assert "site-per-process" in features
