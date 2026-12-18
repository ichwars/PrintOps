"""Keep device I/O away from the API event loop."""

import asyncio
import logging
from collections.abc import Coroutine
from threading import Thread
from typing import Any, TypeVar

from .transport import ProviderError

T = TypeVar("T")
_logger = logging.getLogger(__name__)


class PrinterPollIO:
    """Run device coroutines on a dedicated thread-owned event loop."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: Thread | None = None
        self._closing = False

    async def run(self, operation: Coroutine[Any, Any, T]) -> T:
        # A poll that arrives while the loop is being torn down must fail with a
        # stable code. Scheduling it would run against a stopped loop and leak an
        # un-awaited coroutine whose frame holds the decrypted API key.
        if self._closing:
            operation.close()
            raise ProviderError("poll_io_closed")
        loop = self._loop
        if loop is None:
            # ``close`` finished earlier: the next poll opens a fresh loop.
            loop = self._start_loop()
        try:
            future = asyncio.run_coroutine_threadsafe(operation, loop)
        except RuntimeError:
            # The loop stopped between the check and the handover, so the
            # coroutine was never scheduled. Close it instead of leaking it and
            # drop the dead handle, so the next poll opens a fresh loop.
            operation.close()
            if self._loop is loop:
                self._loop = self._thread = None
            raise ProviderError("poll_io_closed") from None
        return await asyncio.wrap_future(future)

    async def close(self) -> None:
        loop, thread = self._loop, self._thread
        if loop is None or thread is None:
            return
        # Reset the handles before stopping: every poll that starts from now on
        # is rejected by ``run`` instead of landing on a stopped loop.
        self._closing = True
        self._loop = self._thread = None

        async def cancel_pending() -> None:
            tasks = asyncio.all_tasks() - {asyncio.current_task()}
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        shutdown = cancel_pending()
        try:
            await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(shutdown, loop))
        except RuntimeError:
            shutdown.close()
            _logger.debug("Printer poll loop stopped before its shutdown was scheduled")
        finally:
            try:
                await asyncio.to_thread(self._join, loop, thread)
            finally:
                # Even a cancelled shutdown leaves the helper reusable, because
                # the monitor singleton polls again after a beta switch cycle.
                self._closing = False

    def _start_loop(self) -> asyncio.AbstractEventLoop:
        loop = asyncio.new_event_loop()

        def run_loop() -> None:
            try:
                loop.run_forever()
            finally:
                loop.run_until_complete(loop.shutdown_asyncgens())
                loop.close()

        self._loop = loop
        self._thread = Thread(target=run_loop, name="printer-poll-io", daemon=True)
        self._thread.start()
        return loop

    @staticmethod
    def _join(loop: asyncio.AbstractEventLoop, thread: Thread) -> None:
        try:
            loop.call_soon_threadsafe(loop.stop)
        except RuntimeError:
            _logger.debug("Printer poll loop was already closed before the stop request")
        thread.join()
