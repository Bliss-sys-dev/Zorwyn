"""Auto-restart for discord.ext.tasks loops.

By default an unhandled exception permanently kills a `@tasks.loop` (reminders, giveaways,
polls, birthdays... silently stop until the next bot restart). This patch logs the error and
restarts the loop after a short delay, giving up after MAX_RETRIES failures in a row so a
real bug cannot spin forever.
"""
from __future__ import annotations

import asyncio
import logging
import time

log = logging.getLogger("zorwyn.loops")

RESTART_DELAY = 30
MAX_RETRIES = 5
_PATCHED = False


def apply() -> None:
    global _PATCHED
    if _PATCHED:
        return
    try:
        from discord.ext import tasks
    except Exception as err:  # pragma: no cover
        log.warning("loop guard skipped: %s", err)
        return
    if not hasattr(tasks.Loop, "_error"):
        log.warning("loop guard skipped: Loop._error not found")
        return

    async def _error(self, *args):
        exc = args[-1] if args else None
        name = getattr(getattr(self, "coro", None), "__qualname__", "loop")
        log.error("Task loop %s crashed: %r", name, exc, exc_info=exc if isinstance(exc, BaseException) else None)

        now = time.monotonic()
        stamps = [t for t in getattr(self, "_guard_fails", []) if now - t < 3600]
        stamps.append(now)
        self._guard_fails = stamps
        if len(stamps) > MAX_RETRIES:
            log.error("Task loop %s failed %d times in an hour, not restarting", name, len(stamps))
            return

        async def _restart():
            await asyncio.sleep(RESTART_DELAY)
            try:
                if not self.is_running():
                    self.start()
                    log.info("Task loop %s restarted", name)
            except Exception:
                log.exception("Could not restart task loop %s", name)

        asyncio.get_running_loop().create_task(_restart())

    tasks.Loop._error = _error
    _PATCHED = True
    log.info("Task loop auto-restart active")
