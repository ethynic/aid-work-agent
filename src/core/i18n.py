"""轻量 i18n 消息目录（设计见 docs/system/design-i18n-multilanguage-support.md §5.1）

- 语言代码统一 BCP 47：zh-CN（默认）、en。其他变体（en-US、zh-cn 等）归一化为主代码
- t() fail-open：缺 key / 目录加载失败时回落 zh-CN 原文并 logger.warning，不抛异常
- 消息目录随代码入库（项目根 locales/*.json），进程内首次使用时加载一次并缓存；
  无热更新需求（改文案走发版）
- HTTP 链路：LanguageMiddleware 解析 X-Language（信任为事实源）写入 ContextVar，
  任何 t() 调用前须已完成中间件解析；无 HTTP 上下文（Runner/渠道/定时任务）时
  由调用方按完整语言链解析后显式传 locale 参数

注意：本模块 import 无副作用（不加载目录、不建连接），符合包初始化规范。
"""

import json
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Dict, Optional

from loguru import logger

# 支持的语言（新增语言只需扩充此集合并补 locales/<code>.json，机制零改动）
SUPPORTED_LOCALES = ("zh-CN", "en")
DEFAULT_LOCALE = "zh-CN"

# ContextVar：LanguageMiddleware 写入，get_locale() 读取（与 current_tenant_id 同模式）
_current_locale: ContextVar[Optional[str]] = ContextVar("current_locale", default=None)

# 目录缓存（首次使用时加载，进程内复用）
_catalogs: Dict[str, Dict[str, Any]] = {}


def normalize_locale(value: Optional[str]) -> Optional[str]:
    """归一化语言标识到支持的主代码；不支持的值返回 None

    - zh / zh-cn / zh-CN / zh-Hans-CN -> zh-CN
    - en / en-US / en-GB -> en
    - 其他（如 ja）返回 None（未支持语言回落解析链下一级）
    """
    if not value or not isinstance(value, str):
        return None
    v = value.strip().replace("_", "-")
    if not v:
        return None
    lower = v.lower()
    if lower.startswith("zh"):
        return "zh-CN"
    if lower.startswith("en"):
        return "en"
    return None


def get_locale() -> str:
    """读取当前请求语言（LanguageMiddleware 解析）；未设置时返回默认 zh-CN"""
    return _current_locale.get() or DEFAULT_LOCALE


def set_locale(locale: Optional[str]) -> None:
    """写入当前请求语言（仅 LanguageMiddleware / 显式上下文注入使用）"""
    _current_locale.set(normalize_locale(locale))


def set_locale_scoped(locale: Optional[str]):
    """写入语言并返回 reset token（长处理链用：入口 set、finally reset 恢复原值，
    避免覆盖外层上下文——如 HTTP 链路 LanguageMiddleware 已写入的请求语言）"""
    return _current_locale.set(normalize_locale(locale))


def reset_locale(token) -> None:
    """恢复 set_locale_scoped 返回的 token（finally 中调用）"""
    _current_locale.reset(token)


def clear_locale() -> None:
    """清空当前请求语言（测试隔离 / 请求结束兜底）"""
    _current_locale.set(None)


def _load_catalog(locale: str) -> Dict[str, Any]:
    """加载单个语言目录；文件缺失/损坏返回空 dict（t() 会回落并告警）"""
    if locale in _catalogs:
        return _catalogs[locale]
    path = Path(__file__).resolve().parents[2] / "locales" / f"{locale}.json"
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("catalog root must be a JSON object")
        _catalogs[locale] = data
        return data
    except FileNotFoundError:
        if locale != DEFAULT_LOCALE:
            logger.warning(f"i18n 目录文件不存在: {path}")
        _catalogs[locale] = {}
        return {}
    except (json.JSONDecodeError, ValueError) as e:
        logger.opt(exception=True).error(f"i18n 目录文件损坏: {path}: {e}")
        _catalogs[locale] = {}
        return {}


def t(key: str, locale: Optional[str] = None, **kwargs: Any) -> str:
    """按 key 取本地化文案

    Args:
        key: 点分 key（如 "errors.insufficient_credit"）
        locale: 显式指定语言；缺省用 get_locale()（HTTP 链路）。
            无 HTTP 上下文的场景（渠道/Runner/推送）必须按语言链解析后显式传入
        **kwargs: {name} 插值占位符
    Returns:
        本地化文案；fail-open：缺 key / 插值失败时回落 zh-CN 原文，仍缺失则返回 key 本身
    """
    target = normalize_locale(locale) or get_locale()
    catalog = _load_catalog(target)
    text = catalog.get(key)
    if text is None:
        # 回落 zh-CN
        fallback = _load_catalog(DEFAULT_LOCALE).get(key)
        if fallback is None:
            logger.warning(f"i18n 缺 key: {key} (locale={target})")
            return key
        logger.warning(f"i18n locale={target} 缺 key，回落 zh-CN: {key}")
        text = fallback
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError, ValueError) as e:
            logger.warning(f"i18n 插值失败: {key} (locale={target}): {e}")
    return text
