from __future__ import annotations

import asyncio
import sys
import threading
from typing import Any, Coroutine, Optional, TypeVar

T = TypeVar("T")


class PlaywrightRunner:
    """Отдельный поток с ProactorEventLoop — нужен для Playwright на Windows."""

    def __init__(self) -> None:
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._started = False

    def ensure_started(self) -> None:
        if self._started:
            return
        self._thread = threading.Thread(target=self._thread_main, daemon=True, name="playwright")
        self._thread.start()
        if not self._ready.wait(timeout=30):
            raise RuntimeError("Playwright thread failed to start")
        self._started = True

    def _thread_main(self) -> None:
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._ready.set()
        self._loop.run_forever()

    async def run(self, coro: Coroutine[Any, Any, T]) -> T:
        self.ensure_started()
        assert self._loop is not None
        main_loop = asyncio.get_running_loop()
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return await main_loop.run_in_executor(None, lambda: future.result(timeout=3600))

    def shutdown(self) -> None:
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._started = False


_runner = PlaywrightRunner()


def get_runner() -> PlaywrightRunner:
    return _runner
