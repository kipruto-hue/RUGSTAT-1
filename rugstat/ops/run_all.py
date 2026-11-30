"""Start every service as its own process (isolation: the Test Engine is a separate process).
Restarts a crashed service after 10 s. Ctrl+C stops everything.

A dashboard that cannot bind its port is not restarted. The collector and the
other services keep running, and the busy-port error is logged once.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

from rugstat.common.config import DASHBOARD_PORT_IN_USE_EXIT, dashboard_port_busy_message, load_config
from rugstat.common.durable import shutdown_all
from rugstat.common.lock import INSTANCE_LOCK_EXIT, InstanceLock

DEFAULT = ["collector", "ingest", "scorer", "paper", "exits", "grader", "profiler", "dashboard", "gatekeeper",
           "wallet-tracker", "backfill-worker", "ml"]


def run_all(only: list[str] | None = None) -> int:
    cfg = load_config()
    lock = InstanceLock("run-all", cfg.data_dir)
    if not lock.acquire():
        print(lock.message(), flush=True)
        return INSTANCE_LOCK_EXIT
    names = only or DEFAULT
    procs: dict[str, subprocess.Popen] = {}
    started: dict[str, float] = {}
    # Dashboard names we have already reported as port-in-use. Never restart these.
    port_busy: set[str] = set()
    env = dict(os.environ)
    env["RUGSTAT_SUPERVISED"] = "1"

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
                if n in port_busy:
                    continue
                code = p.poll()
                if code is None:
                    continue
                if code == INSTANCE_LOCK_EXIT:
                    print(f"{n} is already running and will not be restarted", flush=True)
                    port_busy.add(n)
                    continue
                if n == "dashboard" and code == DASHBOARD_PORT_IN_USE_EXIT:
                    port = load_config().dashboard_port
                    print(dashboard_port_busy_message(port), flush=True)
                    port_busy.add(n)
                    continue
                if time.time() - started[n] > 10:
                    print(f"{n} exited ({code}); restarting", flush=True)
                    start(n)
    except KeyboardInterrupt:
        pass
    finally:
        shutdown_all(load_config().data_dir)
        lock.release()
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
