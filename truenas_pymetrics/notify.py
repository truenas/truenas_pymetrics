from __future__ import annotations

import logging
import os
import socket

__all__ = ("logger", "notify")

logger = logging.getLogger(__name__)


def notify(message: str) -> None:
    """Send a message such as READY=1 to systemd. Without systemd, do nothing."""
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return
    if address.startswith("@"):
        address = "\0" + address[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.sendto(message.encode(), address)
    except OSError as error:
        logger.warning("Cannot send a message to systemd: %s", error)
