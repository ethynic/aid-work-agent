"""槽内并发容量计算与事件循环停跳看门狗（A 方案，设计 §6）。

resolve_slot_concurrency：执行进程内协程并发容量；监督进程显式传参
（--slot-concurrency）优先于 config.slot_concurrency。置
AGENT_RUNNER_SLOT_CONCURRENCY=1 即回退单执行体拓扑。
（2026-11-13 重工具服务化 §9：按角色判型的池路由退役，全部 worker 等价，
并发统一走本函数，不再有 general 强制 1 的钳制。）

LoopWatchdog：心跳线程周期性 call_soon_threadsafe 投递探针，探针在事件循环内
执行并更新时间戳；超过阈值未响应即判定循环停跳（11-05 假异步类挂死，pgrep
healthcheck 探测不到），回收本进程全部执行体（既有中断/恢复语义）后硬退，
由监督进程的容器重启路径拉起新进程（"永久损失"降级为"短暂损失"）。
"""

import os
import threading
import time

from loguru import logger


def resolve_slot_concurrency(config, explicit=None):
    """监督进程显式传参（--slot-concurrency）优先，其次 config.slot_concurrency。"""
    return explicit if explicit is not None else config.slot_concurrency


class LoopWatchdog:

    def __init__(self, loop, executions, worker_id, *, threshold_seconds=15,
                 probe_interval=5):
        self.loop = loop
        self.executions = executions
        self.worker_id = worker_id
        self.threshold_seconds = threshold_seconds
        self.probe_interval = probe_interval
        self._last_seen = time.monotonic()
        self._stopping = threading.Event()
        self._triggered = False
        self._thread = None

    def _probe(self):
        self._last_seen = time.monotonic()

    def _recover_owned_attempts(self):
        """同步 DB 回收本 worker 全部执行体；失败不阻断硬退（租约过期兜底）。

        ExecutionRepository 的同步方法本就经 asyncio.to_thread 在多线程并发使用，
        看门狗线程内直接复用同一实例与连接工厂。"""
        attempts = self.executions.owned_attempts(self.worker_id)
        for attempt in attempts:
            try:
                self.executions.interrupt_attempt(attempt)
            except Exception as error:
                logger.warning('AgentRunner watchdog reclaim failed runner={} kind={}',
                    attempt.runner_id, type(error).__name__)
        return attempts

    def _dump_thread_stacks(self) -> None:
        """触发时把全线程 Python 栈 dump 进日志（stderr 再兜底一份）。

        os._exit(1) 会跳过一切收尾，不 dump 则停跳现场永久丢失，只能盲猜
        阻塞点（2026-12-04 第 3 次同类事故教训，前两次均靠现场复现才定位）。
        dump 必须在回收执行体之前做：回收耗时期间阻塞线程仍在，栈最完整。
        """
        import sys
        import traceback
        thread_names = {t.ident: t.name for t in threading.enumerate()}
        main_tid = threading.main_thread().ident
        try:
            frames = sys._current_frames()
        except Exception:
            logger.opt(exception=True).warning(
                'AgentRunner watchdog stack dump unavailable (sys._current_frames failed)')
            return
        for tid, frame in frames.items():
            try:
                stack = ''.join(traceback.format_stack(frame))
                logger.error('AgentRunner watchdog stack dump thread={}(tid={}) main={}\n{}',
                    thread_names.get(tid, '?'), tid, tid == main_tid, stack)
            except Exception:
                logger.opt(exception=True).warning(
                    'AgentRunner watchdog stack dump failed tid={}', tid)
        try:
            # faulthandler 兜底：直接写 stderr，覆盖日志管道自身异常的场景
            import faulthandler
            faulthandler.dump_traceback()
        except Exception:
            pass

    def _watch(self):
        while not self._stopping.wait(self.probe_interval):
            try:
                self.loop.call_soon_threadsafe(self._probe)
            except RuntimeError:
                # 事件循环已关闭（正常退出），看门狗随之结束。
                return
            if time.monotonic() - self._last_seen <= self.threshold_seconds:
                continue
            if self._triggered:
                continue
            self._triggered = True
            logger.error('AgentRunner loop watchdog triggered worker={} threshold={}s; '
                         'reclaiming owned attempts and exiting', self.worker_id,
                         self.threshold_seconds)
            self._dump_thread_stacks()
            try:
                reclaimed = self._recover_owned_attempts()
                logger.warning('AgentRunner watchdog reclaimed attempts={} count={}',
                    self.worker_id, len(reclaimed))
            except Exception as error:
                logger.opt(exception=True).warning(
                    'AgentRunner watchdog reclaim unavailable; lease expiry will recover')
            os._exit(1)

    def start(self):
        self._thread = threading.Thread(target=self._watch, name='runner-loop-watchdog', daemon=True)
        self._thread.start()

    def stop(self):
        self._stopping.set()
