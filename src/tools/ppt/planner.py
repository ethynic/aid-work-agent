"""兼容旧规划器调用，从工具执行上下文绑定模型网关与用量归属。"""

from src.services.ppt.planner import PPTPlanner as _PPTPlanner
from src.services.ppt.planner import SYSTEM_PROMPT as SYSTEM_PROMPT


class PPTPlanner(_PPTPlanner):
    def __init__(self):
        super().__init__(self._resolve_gateway, self._record_tool_usage)

    @staticmethod
    def _resolve_gateway():
        from src.tools.context import resolve_llm_gateway

        gateway = resolve_llm_gateway()
        if gateway is not None:
            return gateway
        from src.llm.gateway import llm_gateway

        return llm_gateway

    @staticmethod
    def _record_tool_usage(usage, *, source, model):
        from src.services.session_record import record_background_llm_usage

        record_background_llm_usage(usage, source=source, model=model)
