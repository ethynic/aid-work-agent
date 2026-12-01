"""Attribute PPT planning at the actual gateway provider-call boundary."""

from starlette.concurrency import run_in_threadpool

from src.llm.llm_call_logger import private_provider_call
from src.services.llm_usage_meter import normalize_usage
from src.services.ppt.models import PptPlanningUnavailable


class PptApiUsage:
    def __init__(self, request_id: str, tenant_id: str, user_id: str):
        self.request_id = request_id
        self.tenant_id = tenant_id
        self.user_id = user_id
        self._accounted_usage = None

    async def call(self, method, *, provider, model, kwargs, owner, purpose):
        with private_provider_call():
            response = await method(**kwargs)
        try:
            usage = response.get("usage")
            if response.get("_provider_usage_reported") is False:
                raise ValueError("PPT provider response has incomplete usage")
            await run_in_threadpool(self._record, usage, provider, model)
        except Exception as error:
            raise PptApiAccountingUnavailable() from error
        self._accounted_usage = usage
        return response

    def require_receipt(self, usage, **_):
        if usage is None or usage is not self._accounted_usage:
            raise PptApiAccountingUnavailable()
        self._accounted_usage = None

    def _record(self, raw, provider, model):
        from src.db.models import ChatRecordDB
        from src.services.billing import calculate_credit_cost_with_breakdown

        usage = normalize_usage(raw)
        if usage is None:
            raise ValueError("PPT provider response has no attributable usage")
        cache_creation = int(raw.get("cache_creation_tokens") or 0)
        cost, breakdown = calculate_credit_cost_with_breakdown(
            usage.input_tokens, usage.output_tokens, model,
            cached_input_tokens=usage.cached_input_tokens, cache_creation_input_tokens=cache_creation,
        )
        record = ChatRecordDB.create(
            session_id=self.request_id,
            tenant_id=self.tenant_id,
            user_id=self.user_id,
            user_message="PPT 内容规划",
            total_token_count=usage.total_tokens,
            prompt_tokens=usage.input_tokens,
            completion_tokens=usage.output_tokens,
            cached_input_tokens=usage.cached_input_tokens,
            model=model,
            provider=provider,
            source_type="ppt_api",
            credit_cost=cost,
            usage_breakdown={"chat": {
                **breakdown,
                "model": model,
                "prompt_tokens": usage.input_tokens,
                "completion_tokens": usage.output_tokens,
                "cached_input_tokens": usage.cached_input_tokens,
                "cache_creation_input_tokens": cache_creation,
                "total_tokens": usage.total_tokens,
                "credit": round(cost, 2),
            }},
        )
        if not record:
            raise RuntimeError("PPT usage could not be persisted")


class PptApiAccountingUnavailable(PptPlanningUnavailable):
    # Gateway failover must not spend a second model call on an accounting failure.
    authoritative_storage_failure = True

    def __init__(self):
        super().__init__("PPT usage could not be recorded")
