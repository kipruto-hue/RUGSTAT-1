"""Start every service as its own process (isolation: the Test Engine is a separate process).
Restarts a crashed service after 10 s. Ctrl+C stops everything."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

DEFAULT = ["collector", "ingest", "scorer", "paper", "exits", "grader", "profiler", "dashboard", "gatekeeper"]


def run_all(only: list[str] | None = None) -> int:
    names = only or DEFAULT
    procs: dict[str, subprocess.Popen] = {}
    started: dict[str, float] = {}
    env = dict(os.environ)

    def start(n):
        procs[n] = subprocess.Popen([sys.executable, "-m", "rugstat", n], env=env)
        started[n] = time.time()
        print(f"started {n} pid={procs[n].pid}", flush=True)

    for n in names:
        start(n)
    try:
        while True:
            time.sleep(2)
            for n, p in list(procs.items()):
                if p.poll() is not None and time.time() - started[n] > 10:
                    print(f"{n} exited ({p.returncode}); restarting", flush=True)
                    start(n)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs.values():
            if p.poll() is None:
                if os.name == "nt":
                    p.terminate()
                else:
                    p.send_signal(signal.SIGINT)
        deadline = time.time() + 10
        for p in procs.values():
            try:
                p.wait(timeout=max(0.1, deadline - time.time()))
            except subprocess.TimeoutExpired:
                p.kill()
    return 0
