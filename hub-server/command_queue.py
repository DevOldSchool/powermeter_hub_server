"""
Pending server->hub commands, one per hub.

The hub only polls us, so a command can't be pushed: it waits here until the
reply to that hub's next request. Enqueuing replaces any undelivered command.
"""
import threading
import time
from typing import Optional


class CommandQueue:
    def __init__(self):
        self._lock = threading.Lock()
        self._pending: dict[str, str] = {}
        self._last_delivered: dict[str, dict] = {}

    def enqueue(self, mac: str, command: str) -> None:
        with self._lock:
            self._pending[mac] = command.upper()

    def pending(self, mac: str) -> Optional[str]:
        with self._lock:
            command = self._pending.get(mac)
        return command

    def mark_delivered(self, mac: str) -> Optional[str]:
        with self._lock:
            command = self._pending.pop(mac, None)
            if command is not None:
                self._last_delivered[mac] = {"command": command, "at": time.time()}
        return command

    def cancel(self, mac: str) -> Optional[str]:
        with self._lock:
            command = self._pending.pop(mac, None)
        return command

    def status(self, mac: str) -> dict:
        with self._lock:
            status = {
                "pending": self._pending.get(mac),
                "last_delivered": self._last_delivered.get(mac),
            }
        return status
