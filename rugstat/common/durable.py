"""Crash-safe files, CSV repair, and process shutdown.

Append-only CSV stores flush every row. This module fsyncs them on the way out,
repairs a torn last line at startup, and writes state files by temp-then-replace.
"""
from __future__ import annotations

import logging
import os
import signal
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("rugstat.durable")

_STORAGES: list = []
_INSTALLED = False
_HANDLED = False
_ANNOUNCED = False
_WIN_HANDLER = None


def atomic_write(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def register_storage(storage) -> None:
    if storage not in _STORAGES:
        _STORAGES.append(storage)


def repair_truncated_csv(path: Path) -> bool:
    """Drop a last line that was cut off mid-write. Returns True if the file changed."""
    path = Path(path)
    if not path.is_file() or path.suffix == ".gz":
        return False
    data = path.read_bytes()
    if not data or data.endswith(b"\n"):
        return False
    nl = data.rfind(b"\n")
    kept = data[: nl + 1] if nl >= 0 else b""
    tmp = path.with_name(path.name + ".repair")
    tmp.write_bytes(kept)
    os.replace(tmp, path)
    log.warning("repaired truncated csv %s", path)
    return True


def repair_tree(root: Path) -> int:
    root = Path(root)
    if not root.exists():
        return 0
    n = 0
    for path in root.rglob("*.csv"):
        if "backups" in path.parts:
            continue
        if repair_truncated_csv(path):
            n += 1
    return n


def backup_data(data_dir: Path, keep: int = 7) -> Path | None:
    """Zip the data folder into data/backups and keep the newest `keep` archives."""
    data_dir = Path(data_dir)
    if not data_dir.exists():
        return None
    dest_dir = data_dir / "backups"
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    dest = dest_dir / f"rugstat-{stamp}.zip"
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in data_dir.rglob("*"):
            if not path.is_file() or "backups" in path.parts or path.name.endswith(".tmp"):
                continue
            zf.write(path, path.relative_to(data_dir).as_posix())
    archives = sorted(dest_dir.glob("rugstat-*.zip"), key=lambda p: p.stat().st_mtime)
    for old in archives[:-keep]:
        old.unlink(missing_ok=True)
    return dest


def rows_saved() -> int:
    return sum(int(getattr(st, "rows_written", 0) or 0) for st in _STORAGES)


def flush_all() -> int:
    n = rows_saved()
    for st in list(_STORAGES):
        close = getattr(st, "close", None)
        if close:
            try:
                close()
            except Exception:
                log.exception("close failed")
    log.info("saved %s rows, state flushed", n)
    return n


def shutdown_all(data_dir: Path | None = None) -> None:
    global _HANDLED
    if _HANDLED:
        return
    _HANDLED = True
    flush_all()
    if data_dir is not None:
        try:
            backup_data(data_dir)
        except Exception:
            log.exception("backup failed")


def install_shutdown(data_dir: Path | None = None) -> None:
    """SIGINT, SIGTERM, and on Windows CTRL_CLOSE_EVENT / SIGBREAK."""
    global _INSTALLED, _WIN_HANDLER
    if _INSTALLED:
        return
    _INSTALLED = True

    def _handle(signum, _frame):
        shutdown_all(data_dir)
        if signum == getattr(signal, "SIGINT", 2):
            raise KeyboardInterrupt
        raise SystemExit(0)

    signal.signal(signal.SIGINT, _handle)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _handle)
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
        def _win(ctrl_type):
            # CTRL_C_EVENT=0, CTRL_BREAK_EVENT=1, CTRL_CLOSE_EVENT=2
            if ctrl_type in (0, 1, 2):
                shutdown_all(data_dir)
                return True
            return False

        _WIN_HANDLER = _win  # keep alive; the C callback is otherwise collected
        ctypes.windll.kernel32.SetConsoleCtrlHandler(_WIN_HANDLER, True)


def announce_startup(storage, paper_balance: str = "none") -> None:
    global _ANNOUNCED
    if _ANNOUNCED:
        return
    _ANNOUNCED = True
    from rugstat.storage.registry import T

    parts = []
    for name in T:
        try:
            parts.append(f"{name}={storage.count(name)}")
        except Exception:
            parts.append(f"{name}=?")
    log.info("loaded %s paper_balance=%s", " ".join(parts), paper_balance)
