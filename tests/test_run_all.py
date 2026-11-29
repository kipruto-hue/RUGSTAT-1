"""run-all keeps the collector up when the dashboard port is taken, and does not restart it."""
import rugstat.ops.run_all as run_all_mod
from rugstat.common.config import DASHBOARD_PORT_IN_USE_EXIT, load_config
from rugstat.ops.run_all import run_all


class _Proc:
    def __init__(self, code):
        self.returncode = code
        self.pid = 1000 + (code or 0)
        self.signals = []

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def terminate(self):
        self.signals.append("terminate")

    def kill(self):
        self.signals.append("kill")

    def send_signal(self, sig):
        self.signals.append(sig)


def _drive(monkeypatch, codes, sleeps=8):
    starts = []
    seen_env = {}

    def popen(args, env=None, **kwargs):
        name = args[-1]
        starts.append(name)
        seen_env[name] = env
        return _Proc(codes[name])

    clock = {"t": 1000.0, "n": 0}

    def time():
        return clock["t"]

    def sleep(seconds):
        clock["n"] += 1
        clock["t"] += seconds
        if clock["n"] >= sleeps:
            raise KeyboardInterrupt

    monkeypatch.setattr(run_all_mod.subprocess, "Popen", popen)
    monkeypatch.setattr(run_all_mod.time, "time", time)
    monkeypatch.setattr(run_all_mod.time, "sleep", sleep)
    code = run_all(only=["collector", "dashboard"])
    return code, starts, seen_env


def test_busy_dashboard_port_is_logged_once_and_collector_stays_up(monkeypatch, capsys):
    monkeypatch.delenv("RUGSTAT_DASHBOARD_PORT", raising=False)
    code, starts, seen_env = _drive(
        monkeypatch, {"collector": None, "dashboard": DASHBOARD_PORT_IN_USE_EXIT}
    )
    assert code == 0
    assert starts == ["collector", "dashboard"]
    assert seen_env["dashboard"]["RUGSTAT_SUPERVISED"] == "1"
    assert seen_env["collector"]["RUGSTAT_SUPERVISED"] == "1"
    out = capsys.readouterr().out
    port = load_config().dashboard_port
    assert out.count("will not be restarted") == 1
    assert f"port {port} is already in use" in out
    assert "RUGSTAT_DASHBOARD_PORT" in out
    assert "config/config.yaml" in out
    assert "will not be restarted" in out
    assert "collector" in out
    assert "restarting" not in out


def test_other_dashboard_crashes_still_restart(monkeypatch, capsys):
    code, starts, _env = _drive(monkeypatch, {"collector": None, "dashboard": 1}, sleeps=8)
    assert code == 0
    assert starts[0] == "collector"
    assert starts.count("collector") == 1
    assert starts.count("dashboard") >= 2
    out = capsys.readouterr().out
    assert "dashboard exited (1); restarting" in out
    assert "already in use" not in out
