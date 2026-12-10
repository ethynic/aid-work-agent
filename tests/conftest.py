"""
根级测试配置和共享 fixtures

作用域说明：
- session: 昂贵资源，整个测试会话创建一次
- function: 每个测试函数独立使用，保证隔离
"""

import sys
import types
import os
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock

import pytest

project_root = Path(__file__).resolve().parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))
from scripts.testing_db_guard import (
    TestDatabaseSafetyError, assert_database, prepare_pytest_environment,
)

try:
    _TEST_DATABASE = prepare_pytest_environment()
except TestDatabaseSafetyError as error:
    raise pytest.UsageError(str(error)) from None


# ============================================================
# 在导入 src 模块之前 mock 外部依赖，防止 master_agent 初始化失败
# ============================================================

# mock dashscope（embedding 模块需要）
dashscope_mock = types.ModuleType("dashscope")
dashscope_mock.TextEmbedding = MagicMock()
sys.modules["dashscope"] = dashscope_mock

# mock vector_db 包（防止 agent 初始化失败）
vector_db_pkg = types.ModuleType("src.knowledge.vector_db")
vector_db_pkg.__path__ = []  # 标记为包
vector_db_pkg.__file__ = "src/knowledge/vector_db/__init__.py"
vector_db_mod = types.ModuleType("src.knowledge.vector_db.vector_db")
vector_db_mod.VectorDBSQLite = MagicMock()
vector_db_mod.get_vector_db = MagicMock()
vector_db_pkg.vector_db = vector_db_mod
sys.modules["src.knowledge.vector_db"] = vector_db_pkg
sys.modules["src.knowledge.vector_db.vector_db"] = vector_db_mod

# 在导入 src 模块之前设置测试环境变量
os.environ.setdefault("LLM_PROVIDER", "qwen")

# ============================================================
# 临时目录 fixtures
# ============================================================


@pytest.fixture
def skills_dir(tmp_path: Path) -> Path:
    """创建临时 skills 目录，含示例 SKILL.md"""
    skill_dir = tmp_path / "skills" / "test-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\n"
        "name: test-skill\n"
        "description: 测试技能\n"
        "version: 1.0.0\n"
        "---\n"
        "# 测试技能\n"
        "这是测试技能的正文内容。",
        encoding="utf-8",
    )
    return tmp_path / "skills"


@pytest.fixture
def plans_dir(tmp_path: Path) -> Path:
    """创建临时 plans 目录"""
    plans = tmp_path / "plans"
    plans.mkdir()
    return plans


# ============================================================
# Mock 工厂 fixtures
# ============================================================


@pytest.fixture
def mock_llm_gateway():
    """完全 mock 的 LLMGateway"""
    gateway = MagicMock()
    gateway.chat = AsyncMock(return_value={
        "content": "Mock response",
        "tool_calls": None,
        "finish_reason": "stop",
        "usage": {"prompt_tokens": 10, "completion_tokens": 20},
    })
    gateway.stream_chat = AsyncMock()
    gateway.stream_chat.return_value.__aiter__ = MagicMock(return_value=iter(["Mock", " chunk"]))
    gateway.chat_with_tools = AsyncMock(return_value={
        "content": None,
        "tool_calls": [],
        "finish_reason": "tool_calls",
    })
    gateway.get_model_name = MagicMock(return_value="test-model")
    gateway.get_provider_name = MagicMock(return_value="test-provider")
    gateway.key_pool_stats = MagicMock(return_value=[])
    return gateway


@pytest.fixture
def mock_llm_response():
    """工厂 fixture：快速构建 canned LLM 响应"""

    def _make(
        content: str = "Test response",
        tool_calls: Optional[list] = None,
        finish_reason: str = "stop",
    ) -> Dict[str, Any]:
        return {
            "content": content,
            "tool_calls": tool_calls,
            "finish_reason": finish_reason,
            "usage": {"prompt_tokens": 10, "completion_tokens": 20},
        }

    return _make


@pytest.fixture
def mock_tool():
    """工厂 fixture：创建 mock BaseTool 实例"""

    def _make(
        name: str = "mock_tool",
        description: str = "A mock tool",
        category: str = "general",
        execute_return: Optional[Dict[str, Any]] = None,
    ) -> MagicMock:
        tool = MagicMock()
        tool.name = name
        tool.description = description
        tool.category = category
        tool.display_name = name
        tool.execute = AsyncMock(return_value=execute_return or {"success": True})
        tool.validate_parameters = MagicMock(return_value=True)
        tool.get_missing_parameters = MagicMock(return_value=[])
        tool.to_tool_definition = MagicMock(return_value={
            "name": name,
            "description": description,
            "input_schema": {"type": "object", "properties": {}},
        })
        tool.get_display_name = MagicMock(return_value=name)
        return tool

    return _make


# ============================================================
# 测试租户兜底清理（多租户集成测试的数据卫生，2026-08-17）
#
# 集成测试 fixture 会创建真实租户做租户隔离验证（招聘/billing/video 等三表
# 均按 tenant_id 隔离，mock DB 无法验证真实 SQL 与隔离逻辑）。约定：
# 测试租户用完必须物理删除（TenantDB.delete 是软删除，行会永久残留）。
# 各 fixture 自行清理为主，这里做全局兜底：
#   - session 开始：清历史残留（上次测试进程被中断、fixture 漏删遗留）
#   - session 结束：清本次测试产生的一切测试数据（含所有含 tenant_id 的表）
# 清理规则只匹配测试命名模式，真实租户（4 位业务 code，如 YDYY/KCDB）不命中。
# ============================================================

# 测试租户识别规则（并集）；真实租户名可能含「测试」二字（如「旅行智能体(测试)」，
# 故不能用宽泛的 LIKE '%测试%'，必须精确匹配 fixture 的命名前缀模式
_TEST_TENANT_WHERE = """(
    company_name LIKE '%测试租户%'
    OR company_name LIKE 'proxy测试-%'
    OR company_name LIKE '本地工具测试-%'
    OR company_name LIKE '简历关联B租户-%'
    OR tenant_code ~ '^T[0-9A-F]{6}$'
)"""


def _purge_test_tenants() -> int:
    """物理删除所有测试租户及其在全部含 tenant_id 列表中的数据，返回删除租户数。

    无显式测试库时不导入产品 DB、不初始化池。明确目标失败必须拒绝清理。
    """
    if _TEST_DATABASE is None:
        return 0
    try:
        import src.db.database as _db
        if getattr(_db, "_pg_connection_pool", None) is None:
            _db.init_postgres_pool()
        from src.db.database import get_db_connection
        with get_db_connection() as conn:
            cur = conn.cursor()
            assert_database(cur, _TEST_DATABASE.database)
            cur.execute('SET LOCAL search_path TO public')
            cur.execute(f"SELECT tenant_id FROM public.tenants WHERE {_TEST_TENANT_WHERE}")
            tenant_ids = [r["tenant_id"] for r in cur.fetchall()]
            if not tenant_ids:
                return 0
            # 动态枚举所有含 tenant_id 列的表，逐表清空该批租户的数据（防 fixture 漏表）
            cur.execute(
                """
                SELECT table_name FROM information_schema.columns
                WHERE column_name = 'tenant_id' AND table_schema = 'public'
                """
            )
            tables = [r["table_name"] for r in cur.fetchall()]
            for table in tables:
                if table == "tenants":
                    continue
                from psycopg2 import sql
                cur.execute(sql.SQL('DELETE FROM {} WHERE tenant_id = ANY(%s)').format(
                    sql.Identifier('public', table)), (tenant_ids,))
            cur.execute(
                "DELETE FROM public.tenants WHERE tenant_id = ANY(%s)", (tenant_ids,)
            )
            conn.commit()
            return len(tenant_ids)
    except TestDatabaseSafetyError:
        raise
    except Exception:
        raise TestDatabaseSafetyError('TEST_DATABASE_CLEANUP_FAILED') from None


def pytest_sessionstart(session):
    """开跑前清历史测试残留（上次中断/漏删的测试租户及其数据）"""
    if session.config.option.collectonly or _TEST_DATABASE is None:
        return
    try:
        purged = _purge_test_tenants()
    except TestDatabaseSafetyError as error:
        raise pytest.UsageError(str(error)) from None
    if purged:
        print(f"\n[conftest] 已清理历史测试租户残留 {purged} 个")


def pytest_sessionfinish(session, exitstatus):
    """跑完后清本次测试数据（测试好了及时删除所有测试数据的兜底）"""
    if session.config.option.collectonly or _TEST_DATABASE is None:
        return
    try:
        purged = _purge_test_tenants()
    except TestDatabaseSafetyError as error:
        raise pytest.UsageError(str(error)) from None
    if purged:
        print(f"\n[conftest] 已清理本次测试租户 {purged} 个（含全部关联表数据）")


# ============================================================
# 真实实例 fixtures（无外部依赖）
# ============================================================


@pytest.fixture
def memory():
    """新鲜的 ShortTermMemory 实例"""
    from src.memory.short_term import ShortTermMemory

    return ShortTermMemory(max_messages=100, ttl=3600)


@pytest.fixture
def tool_registry():
    """空的 ToolRegistry 实例"""
    from src.tools.registry import ToolRegistry

    return ToolRegistry()


@pytest.fixture
def tool_executor(tool_registry):
    """ToolExecutor + 空 ToolRegistry"""
    from src.tools.executor import ToolExecutor

    return ToolExecutor(registry=tool_registry)


@pytest.fixture
def user_email_config():
    """测试用邮箱配置"""
    from src.models.user import UserEmail, EncryptionType

    return UserEmail(
        email_address="test@example.com",
        smtp_server="smtp.example.com",
        smtp_port=465,
        smtp_user="test@example.com",
        smtp_password="test_password",
        smtp_encryption=EncryptionType.SSL,
        imap_server="imap.example.com",
        imap_port=993,
        imap_encryption=EncryptionType.SSL,
    )


# ============================================================
# 用户行为审计日志写入隔离（Phase 3 起普通用户端点挂 @audit_action 装饰器）
#
# 部分测试直接调用端点函数（如 kb_api.delete_document、session 端点），
# 装饰器会真实 INSERT user_behavior_logs（测试库可写、表已建）产生脏数据。
# 全局 mock 写入函数兜底；审计行为本身的单测在 tests/unit/test_behavior_log.py，
# 其测试内层 with patch(...) 优先级高于本 fixture，既有断言不受影响。
# ============================================================


@pytest.fixture(autouse=True)
def _no_behavior_log_insert(monkeypatch):
    """阻断行为审计装饰器在测试中真实写 user_behavior_logs"""
    monkeypatch.setattr("src.services.behavior_log._insert_sync", lambda row: None)


@pytest.fixture(scope='session', autouse=True)
def configure_application_local_tools():
    from src.application_local_tools import configure_local_tool_products

    configure_local_tool_products()


# ============================================================
# 主线程事件循环兜底（2026-12-03）
#
# pytest-asyncio 收尾会把主线程 current event loop 置空（asyncio.run 同样）；
# 此后同进程内任何用 asyncio.get_event_loop().run_until_complete 的同步集成
# 测试直接抛 "There is no current event loop"——单文件隔离通过、全量运行
# 整批失败的典型形态。此处用 hook（在所有 fixture teardown 之后执行）保证
# 每个用例结束后主线程仍有可用循环；tests/sync_runner.py 的 run_coro_sync
# 是新代码应优先使用的显式替代。
# ============================================================


def pytest_runtest_teardown(item, nextitem):
    import asyncio

    try:
        loop = asyncio.get_event_loop()
        if loop is not None and not loop.is_closed():
            return
    except RuntimeError:
        pass
    asyncio.set_event_loop(asyncio.new_event_loop())

