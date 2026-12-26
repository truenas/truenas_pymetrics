from __future__ import annotations

from collections.abc import Callable, Hashable
import logging
import time

__all__ = ("REPEAT_SECONDS", "RepeatLog")

REPEAT_SECONDS = 3600


class RepeatLog:
    """Logs the same error again only after an hour, so that a broken system does not fill the log."""

    def __init__(self, logger: logging.Logger, clock: Callable[[], float] = time.monotonic) -> None:
        self.logger = logger
        self.clock = clock
        self.last: dict[Hashable, float] = {}

    def error(self, key: Hashable, message: str, *args: object) -> None:
        now = self.clock()
        if key not in self.last or now - self.last[key] >= REPEAT_SECONDS:
            self.last[key] = now
            self.logger.error(message, *args)
