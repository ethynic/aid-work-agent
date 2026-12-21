"""文心采集用的常驻调试浏览器管理。

复用单一常开 CDP 实例避风控（见 memory wenxin-reuse-session-anti-captcha：
新开浏览器问 2 个就触发验证码，同一会话连问 20+ 不触发）。

cli 启动 collect 时调 ensure_wenxin_browser() 确保浏览器开着：
- 已开（9333 可达）→ 直接复用
- 未开 → spawn detached Chrome/Edge（独立 user-data-dir，不碰用户日常浏览器），
  脱离父进程，cli 退出后浏览器常驻，后续 collect 复用
- 启动参数显式禁用 Chrome 的 HTTPS 优先特性（HttpsUpgrades、
  HttpsFirstBalancedModeAutoEnable）：采集器里有只有 http 的协会官网，
  自动升级成 https 会被拦截回退（net::ERR_BLOCKED_BY_CLIENT）

文心无需登录，全新 profile 可用；首次若弹验证码，由 wenxin_collect.py 上报。
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path

import httpx

# 9333 是协会客户端专用调试端口（9222 与 BOSS 简历助手同端口，会借用对方浏览器）
from src.services.association_browser_endpoint import CDP_PORT, CDP_URL

READY_TIMEOUT_SECONDS = 15


def _registry_app_paths(exe_name: str) -> list[str]:
    """从注册表 App Paths 读取浏览器可执行文件路径。

    覆盖装在非默认目录的情况。读不到（键不存在、非 Windows、无权限）按没有
    处理，不抛异常。
    """
    try:
        import winreg
    except Exception:  # 非 Windows 平台无 winreg 模块
        return []
    paths: list[str] = []
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(
                hive,
                rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}",
            ) as key:
                value, _value_type = winreg.QueryValueEx(key, None)
        except Exception:  # 键不存在 / 无权限
            continue
        if isinstance(value, str) and value.strip():
            # 注册表值可能带引号（安装器写法），去掉后再交给 is_file 校验
            paths.append(value.strip().strip('"'))
    return paths


def _chrome_candidates() -> list[str]:
    """探测可用的浏览器可执行文件路径：系统 Chrome → 系统 Edge → Playwright bundle。"""
    seen: list[str] = []
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local_appdata = os.environ.get("LOCALAPPDATA", "")
    # 系统 Chrome：固定安装路径 + 注册表 App Paths（覆盖非默认目录安装）
    chrome_paths = [
        os.path.join(program_files, "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(program_files_x86, "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(local_appdata, "Google", "Chrome", "Application", "chrome.exe"),
    ]
    chrome_paths.extend(_registry_app_paths("chrome.exe"))
    # 系统 Microsoft Edge：Windows 自带，纯 Chromium 内核同样满足采集需要
    edge_paths = [
        os.path.join(program_files_x86, "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(program_files, "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(local_appdata, "Microsoft", "Edge", "Application", "msedge.exe"),
    ]
    edge_paths.extend(_registry_app_paths("msedge.exe"))
    for c in chrome_paths + edge_paths:
        if c and Path(c).is_file():
            seen.append(c)
    # Playwright bundle chromium（复用 playwright_check.py 的探测逻辑）
    pw_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or os.path.join(local_appdata, "ms-playwright")
    pw_root = Path(pw_path)
    if pw_root.exists():
        for d in sorted(pw_root.glob("chromium-*")):
            exe = d / "chrome-win" / "chrome.exe"
            if exe.is_file():
                seen.append(str(exe))
    # 去重保序
    deduped: list[str] = []
    for c in seen:
        if c not in deduped:
            deduped.append(c)
    return deduped


def _user_data_dir() -> str:
    """独立 user-data-dir，与 cli-config.json 同根（%APPDATA%/association-client/）。"""
    base = os.environ.get("APPDATA", str(Path.home()))
    return str(Path(base) / "association-client" / "wenxin-chrome-profile")


async def _cdp_ready() -> bool:
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{CDP_URL}/json/version")
            return resp.status_code == 200
    except Exception:
        return False


async def ensure_wenxin_browser() -> str:
    """确保 9333 调试浏览器开着，返回 cdp url。已开复用；没开 spawn detached 浏览器。

    spawn 参数显式禁用 HTTPS 优先（HttpsUpgrades、HttpsFirstBalancedModeAutoEnable），
    保持只有 http 的协会官网可直接导航，详见模块 docstring。
    """
    if await _cdp_ready():
        return CDP_URL

    candidates = _chrome_candidates()
    if not candidates:
        raise RuntimeError(
            "BROWSER_NOT_FOUND: 未找到 Google Chrome 或 Microsoft Edge 浏览器"
        )
    exe = candidates[0]

    cmd = [
        exe,
        f"--remote-debugging-port={CDP_PORT}",
        f"--user-data-dir={_user_data_dir()}",
        "--no-first-run",
        "--no-default-browser-check",
        # HttpsUpgrades + HttpsFirstBalancedModeAutoEnable：Chrome 的 HTTPS 优先模式会把 http 官网
        # 自动升级成 https，站点没有 https 时拦截回退（net::ERR_BLOCKED_BY_CLIENT）；采集器里有
        # 只有 http 的协会官网，必须保持 http 导航可用。Playwright launch 自带这两项禁用，
        # 但 connect_over_cdp 接管自己启动的浏览器时不会带上，所以在这里显式禁用。
        "--disable-features=Translate,IsolateOrigins,site-per-process,"
        "HttpsUpgrades,HttpsFirstBalancedModeAutoEnable",
        "about:blank",
    ]
    # detached：脱离父进程，cli 退出后浏览器常驻（Windows 用 DETACHED_PROCESS）
    creationflags = 0
    if os.name == "nt":
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
    subprocess.Popen(cmd, creationflags=creationflags, close_fds=True)

    # 轮询等就绪
    for _ in range(int(READY_TIMEOUT_SECONDS * 2)):
        if await _cdp_ready():
            return CDP_URL
        await asyncio.sleep(0.5)
    raise RuntimeError(
        f"WENXIN_BROWSER_NOT_READY: {CDP_URL} 未在 {READY_TIMEOUT_SECONDS}s 内就绪"
    )
