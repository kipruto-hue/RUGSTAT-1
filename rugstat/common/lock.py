"""One process per service. A second start exits instead of writing duplicate rows.

Uses fcntl on macOS and Linux, and msvcrt on Windows. The lock file lives under data/locks/.
"""
from __future__ import annotations

import os
from pathlib import Path

INSTANCE_LOCK_EXIT = 49


class InstanceLock:
    def __init__(self, name: str, directory: Path):
        self.name = name
        self.path = Path(directory) / "locks" / f"{name}.lock"
        self._fh = None

    def message(self) -> str:
        return (
            f"Another RUGSTAT {self.name} is already running (lock {self.path}). "
            f"Stop that process before starting a second one. Exit {INSTANCE_LOCK_EXIT}."
        )

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                fh.write(b"\0")
                fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        fh.seek(0)
        fh.truncate()
        fh.write(f"{os.getpid()}\n".encode())
        fh.flush()
        self._fh = fh
        return True

    def release(self) -> None:
        fh = self._fh
        self._fh = None
        if fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        fh.close()
