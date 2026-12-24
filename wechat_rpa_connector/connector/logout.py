"""RPA 退出登录执行器（漂移恢复「退出并重新登录」，2026-12-24）。

触发：平台经心跳响应下发 logout_relogin 指令（登录账号与接管账号不符，租户
管理员在绑定详情页点击）。执行：更多菜单 → 键盘导航枚举菜单项 → 找到退出
登录入口 → 确认 → 等登录窗出现。之后的心跳自然判掉线并抓二维码上报（复用
capture_login_qr 链路），正确账号扫码后漂移清除。

真机口径（lan-72 wx1 实测，2026-12-24）：
- 「更多」弹出菜单本体不可 a11y 定位（look 只返回主窗口镜像 off-screen），
  仅键盘导航有效；菜单项只能按位置枚举（首项=聊天记录迁移与备份）
- 打开的各对话框（迁移备份/设置等）有标题可识别，均可 window close 关闭；
  退出登录确认框与登录窗有正常 a11y
- 自校正：每次 Enter 后按窗口标题分类——退出登录确认 → 点击确认；无害对话框
  （迁移备份/设置）→ 关闭并试下一项；未开窗（分隔线）→ 继续下一项
"""

import logging
import time

log = logging.getLogger("wrc.logout")

# 键盘导航步进上限（菜单项数有界；超过按枚举失败处理）
MAX_MENU_ITEMS = 6
# 每步窗口稳定等待
STEP_SLEEP_SEC = 1.2
# 退出成功后等登录窗出现
LOGIN_WINDOW_TIMEOUT_SEC = 20


def execute_logout(desktop) -> dict:
    """执行退出登录，返回 {"ok": bool, "via": str, "error": str}。

    via 记录命中路径（menu_exit=菜单直接退出 / settings_exit=设置内退出），
    便于真机排查菜单项顺序变化。desktop None 或任何异常均安全返回 ok=False
    （指令消费失败不影响心跳主链路，下轮心跳重试）。
    """
    if desktop is None:
        return {"ok": False, "via": "", "error": "desktop not configured"}
    try:
        wid = desktop.find_wechat_window()
        if wid is None:
            return {"ok": False, "via": "", "error": "wechat window not found"}
        # 锁定态处理（真机 2026-12-24：菜单键盘导航可能命中「锁定」，且微信
        # Linux 有自动锁定）——先点「解锁以继续使用」，等主窗口 a11y 恢复；
        # 解锁若需手机确认而未完成，返回明确错误（租户解锁后重试按钮）
        if _handle_locked(desktop, wid):
            return {"ok": False, "via": "locked", "error": "wechat locked (unlock not confirmed on phone)"}
        more_ref = _find_more_ref(desktop, wid)
        if more_ref is None:
            return {"ok": False, "via": "", "error": "更多 button not found"}

        base_windows = _wechat_window_ids(desktop)
        for step in range(1, MAX_MENU_ITEMS + 1):
            # 打开菜单（可能残留上次未关的对话框，先收口）
            _close_stray_dialogs(desktop, base_windows)
            cur_more = _find_more_ref(desktop, wid) or more_ref
            desktop.click(cur_more)
            time.sleep(STEP_SLEEP_SEC)
            for _ in range(step):
                desktop.press("Down")
                time.sleep(0.25)
            desktop.press("Return")
            time.sleep(STEP_SLEEP_SEC)

            new_windows = _wechat_window_ids(desktop) - base_windows
            if not new_windows:
                continue  # 分隔线/无效项：试下一项
            result = _handle_opened_window(desktop, new_windows)
            if result is not None:
                ok = _wait_login_window(desktop)
                return {"ok": ok, "via": result, "error": "" if ok else "login window not seen"}
        _close_stray_dialogs(desktop, base_windows)
        return {"ok": False, "via": "", "error": "exit entry not found in menu (%d items)" % MAX_MENU_ITEMS}
    except Exception as e:
        log.debug("退出登录执行异常（不影响心跳）", exc_info=True)
        return {"ok": False, "via": "", "error": repr(e)[:200]}


def _find_more_ref(desktop, wid):
    """主窗口 look 找「更多」按钮 ref（行含 [eN] 前缀；取首个=外层按钮）。

    look 有瞬时空返回/树不完整形态（sender 同款经验），重试 3 次。"""
    for attempt in range(3):
        for ref, line in desktop._parse_lines(desktop._look(wid)):
            if 'button "更多"' in line:
                return ref
        time.sleep(1.0)
    return None


def _handle_locked(desktop, wid) -> bool:
    """窗口是否锁定态；是则点「解锁以继续使用」并等解锁完成。

    返回 True = 仍锁定（无法继续）；False = 未锁定或已解锁。"""
    for attempt in range(3):
        text = desktop._look(wid)
        if "已被锁定" not in text:
            return False  # 未锁定（含 look 空返回时按未锁定处理，由 more 重试兜底）
        if not _click_button(desktop, text, "解锁以继续使用"):
            time.sleep(1.5)
            continue
        # 等解锁完成（手机确认可能需要数秒），主窗口 a11y 恢复 = 锁定标签消失
        deadline = time.time() + 30
        while time.time() < deadline:
            time.sleep(2.0)
            text = desktop._look(wid)
            if "已被锁定" not in text:
                time.sleep(1.0)
                return False
        return True  # 解锁未被确认，仍锁定
    return True


def _wechat_window_ids(desktop) -> set:
    """当前全部 wechat 窗口 id 集合（用于识别菜单点击后新开的窗口）。"""
    try:
        data = desktop._get("/desktop")
    except Exception:
        return set()
    windows = data.get("windows") if isinstance(data, dict) else data
    return {w.get("id") for w in (windows or [])
            if isinstance(w, dict) and str(w.get("app_id") or "") == "wechat"}


def _close_stray_dialogs(desktop, base_windows) -> None:
    """关闭本轮基线之外残留的 wechat 对话框（上一轮枚举遗留）。"""
    try:
        data = desktop._get("/desktop")
    except Exception:
        return
    windows = data.get("windows") if isinstance(data, dict) else data
    for w in (windows or []):
        if not isinstance(w, dict) or w.get("id") in base_windows:
            continue
        if str(w.get("app_id") or "") != "wechat":
            continue
        try:
            desktop._tool("window", action="close", window=w.get("id"))
            time.sleep(0.4)
        except Exception:
            pass


def _handle_opened_window(desktop, new_window_ids):
    """分类处理 Enter 打开的窗口：退出登录 → 确认并返回命中路径；
    无害对话框 → 关闭返回 None（继续枚举）。"""
    try:
        data = desktop._get("/desktop")
    except Exception:
        return None
    windows = data.get("windows") if isinstance(data, dict) else data
    for w in (windows or []):
        if not isinstance(w, dict) or w.get("id") not in new_window_ids:
            continue
        wid = w.get("id")
        title = str(w.get("title") or "")
        text = desktop._look(wid) if wid else ""
        if "退出登录" in text:
            # 退出登录确认框（或含该按钮的设置页）：点第一个退出登录按钮
            if _click_button(desktop, text, "退出登录"):
                time.sleep(STEP_SLEEP_SEC)
                # 二次确认框（确认按钮同样叫退出登录）
                confirm_wid = _focused_dialog_id(desktop, new_window_ids)
                if confirm_wid is not None:
                    text2 = desktop._look(confirm_wid)
                    if "退出登录" in text2:
                        _click_button(desktop, text2, "退出登录")
                        time.sleep(STEP_SLEEP_SEC)
                return "exit-dialog:%s" % (title or wid)
            return None
        if title in ("聊天记录迁移与备份", "设置", "锁定", "关于微信"):
            # 无害对话框：设置页可能内嵌退出登录入口，一并探测
            if title == "设置" and "退出登录" in text:
                if _click_button(desktop, text, "退出登录"):
                    time.sleep(STEP_SLEEP_SEC)
                    confirm_wid = _focused_dialog_id(desktop, new_window_ids)
                    if confirm_wid is not None:
                        text2 = desktop._look(confirm_wid)
                        if "退出登录" in text2:
                            _click_button(desktop, text2, "退出登录")
                            time.sleep(STEP_SLEEP_SEC)
                    return "settings_exit"
            try:
                desktop._tool("window", action="close", window=wid)
            except Exception:
                pass
            time.sleep(0.4)
            return None
        # 未知窗口：保守关闭继续枚举（不点其中任何按钮）
        try:
            desktop._tool("window", action="close", window=wid)
        except Exception:
            pass
        time.sleep(0.4)
        return None
    return None


def _click_button(desktop, look_text, name) -> bool:
    """look 文本中按按钮名点击（首个精确名命中）。"""
    for ref, line in desktop._parse_lines(look_text):
        if ('button "%s"' % name) in line:
            try:
                desktop.click(ref)
                return True
            except Exception:
                return False
    return False


def _focused_dialog_id(desktop, exclude_ids):
    """点击后可能弹出的二次确认框：focused 的 wechat 新窗口。"""
    try:
        data = desktop._get("/desktop")
    except Exception:
        return None
    windows = data.get("windows") if isinstance(data, dict) else data
    for w in (windows or []):
        if (isinstance(w, dict) and w.get("focused")
                and str(w.get("app_id") or "") == "wechat"
                and w.get("id") not in exclude_ids):
            return w.get("id")
    return None


def _wait_login_window(desktop) -> bool:
    """轮询等待登录窗出现（旧主窗消失/新窗命中登录特征）。"""
    deadline = time.time() + LOGIN_WINDOW_TIMEOUT_SEC
    while time.time() < deadline:
        try:
            wid = desktop.find_wechat_window()
            if wid is not None and desktop.is_login_window(wid):
                return True
        except Exception:
            pass
        time.sleep(1.5)
    return False
