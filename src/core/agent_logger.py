"""
技能执行日志记录器

记录 skill_execute 的执行结果到日志文件。

日志文件按天分割，命名格式：log/agent/skill_execute_YYYYMMDD.jsonl
每行一条 JSON 记录，一条日志前后各空一行。

（原 agent_session_logs / log_agent_iteration 已于 2026-12-10 移除——
零调用方死代码，信息由追踪库 obs_traces/obs_spans 覆盖。）
"""

import json
from datetime import datetime
from pathlib import Path


# 日志根目录
_LOG_DIR = Path("log/agent")


def _get_skill_execute_log_file() -> Path:
    """
    获取当天的 skill_execute 日志文件路径。

    Returns:
        当天日志文件路径，格式：log/agent/skill_execute_YYYYMMDD.jsonl
    """
    _LOG_DIR.mkdir(parents=True, exist_ok=True)
    date_str = datetime.now().strftime("%Y%m%d")
    return _LOG_DIR / f"skill_execute_{date_str}.jsonl"


def log_skill_execute(
    skill_name: str,
    command: str,
    session_id: str = "",
    user_id: str = "",
    success: bool = False,
    exit_code: int = 0,
    stdout: str = "",
    stderr: str = "",
    error: str = "",
    duration: float = 0,
    input_content: str = "",
) -> None:
    """
    记录 skill_execute 的执行结果。

    Args:
        skill_name: 技能名称
        command: 执行的命令
        session_id: 会话ID
        user_id: 用户ID
        success: 是否成功
        exit_code: 退出码
        stdout: 标准输出（超出 2000 字符会截断）
        stderr: 标准错误（超出 2000 字符会截断）
        error: 错误信息
        duration: 执行耗时（秒）
        input_content: 传给子进程 stdin 的输入内容（超出 2000 字符会截断）
    """
    try:
        record = {
            "timestamp": datetime.now().isoformat(),
            "skill_name": skill_name,
            "command": command[:500] if command else "",
            "session_id": session_id,
            "user_id": user_id,
            "input_content": input_content[:5000] if input_content else "",
            "success": success,
            "exit_code": exit_code,
            "stdout": stdout[:10000] if stdout else "",
            "stderr": stderr[:10000] if stderr else "",
            "error": error[:500] if error else "",
            "duration": round(duration, 3) if duration else 0,
        }

        log_file = _get_skill_execute_log_file()
        with open(log_file, "a", encoding="utf-8") as f:
            if f.tell() > 0:
                f.write("\n")
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    except Exception:
        # 日志记录失败不影响主流程
        pass
