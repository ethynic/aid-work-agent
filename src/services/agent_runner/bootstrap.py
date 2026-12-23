"""Independent AgentRunner API entry point. Does not migrate or execute on startup."""

import argparse
import asyncio
import os
from contextlib import asynccontextmanager


def create_app():
    from src.application_local_tools import configure_local_tool_products
    from src.config.settings import settings
    if settings.agent_runner.enabled:
        if not settings.agent_runner.peers or not settings.agent_runner.web_service_token:
            raise RuntimeError("AGENT_RUNNER_SERVICE_AUTH_REQUIRED")
    from .api import create_app as build_app
    configure_local_tool_products()
    app = build_app()

    @asynccontextmanager
    async def infrastructure(_app):
        owns_pool = False
        try:
            if settings.agent_runner.enabled:
                from src.db.database import get_postgres_pool, init_postgres_pool
                from .repository import RunnerRepository
                if get_postgres_pool() is None:
                    await asyncio.to_thread(init_postgres_pool)
                    owns_pool = True
                await asyncio.to_thread(RunnerRepository().assert_schema)
            yield
        finally:
            if owns_pool:
                from src.db.database import close_postgres_pool
                await asyncio.to_thread(close_postgres_pool)

    app.router.lifespan_context = infrastructure
    return app


def main():
    # Runner API 与 worker/background 一致接入 setup_logging（含 error_log_sink）：
    # 此前 API 侧只有 loguru 默认 stderr sink，ERROR 不进 log_error 表也不落文件，
    # 周巡检对 runner API 故障全盲（2026-12-23 全容器巡检结论）
    try:
        from src.config.logging import setup_logging
        setup_logging(log_level=os.getenv('LOG_LEVEL', 'INFO'))
    except Exception as logging_err:
        print(f'runner api setup_logging failed: {logging_err}', flush=True)
    from src.config.settings import settings
    import uvicorn
    parser = argparse.ArgumentParser(description="Run the independent AgentRunner HTTP API")
    parser.add_argument("--host", default=settings.agent_runner.host)
    parser.add_argument("--port", default=settings.agent_runner.port, type=int)
    arguments = parser.parse_args()
    uvicorn.run(create_app(), host=arguments.host, port=arguments.port, access_log=False)


if __name__ == "__main__":
    main()
