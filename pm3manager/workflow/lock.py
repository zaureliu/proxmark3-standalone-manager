"""Exclusão mútua entre compilação e gravação."""

from __future__ import annotations

import threading
from pathlib import Path

from pm3manager.errors import AppError


class OperationLock:
    def __init__(self, process_lock: Path | None = None) -> None:
        self._process_lock = process_lock
        self._handle = None
        self._lock = threading.Lock()
        self.owner = ""

    def acquire(self, owner: str) -> bool:
        if not self._lock.acquire(blocking=False):
            return False
        if self._process_lock is not None:
            try:
                if not self._acquire_process_lock():
                    self._lock.release()
                    return False
            except OSError as exc:
                self._lock.release()
                raise AppError(
                    "E010",
                    "Não foi possível bloquear o ambiente de trabalho.",
                    str(exc),
                ) from exc
        self.owner = owner
        return True

    def _acquire_process_lock(self) -> bool:
        import fcntl

        self._process_lock.parent.mkdir(parents=True, exist_ok=True)
        handle = self._process_lock.open("a")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return False
        except OSError:
            handle.close()
            raise
        self._handle = handle
        return True

    def release(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None
        self.owner = ""
        self._lock.release()

    @property
    def locked(self) -> bool:
        return self._lock.locked()
