"""同步驱动协程的稳健入口（全量运行下 get_event_loop 会 RuntimeError）。

前置的异步测试收尾（pytest-asyncio teardown / asyncio.run）会把主线程的
current event loop 置空；此后 `asyncio.get_event_loop().run_until_complete()`
在 Python 3.10+ 直接抛 RuntimeError（"There is no current event loop"），
表现为单文件隔离通过、全量运行整批失败。统一改用每次新建的独立事件循环。
"""
import asyncio


def run_coro_sync(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        try:
            loop.close()
        finally:
            asyncio.set_event_loop(None)
