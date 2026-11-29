"""Configuration: config/*.yaml + .env + environment variables."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]


def extract_helius_key(raw: str | None) -> str:
    """Accept a bare key or a URL that contains api-key=."""
    text = (raw or "").strip().strip('"').strip("'")
    if "api-key=" not in text:
        return text
    part = text.split("api-key=", 1)[1]
    return part.split("&", 1)[0].split("#", 1)[0].strip()

DEFAULT_DASHBOARD_PORT = 8790
# Exit code the dashboard uses when the listen port is already taken.
# run-all treats this as fatal for the dashboard only (no restart loop).
DASHBOARD_PORT_IN_USE_EXIT = 48


def dashboard_port_busy_message(port: int) -> str:
    return (
        f"dashboard: port {port} is already in use (address already in use / WinError 10048). "
        f"Set RUGSTAT_DASHBOARD_PORT to a free port. That variable overrides dashboard.port in "
        f"config/config.yaml. Or change dashboard.port there, then restart. "
        f"The dashboard will not be restarted. The collector and the other services keep running."
    )


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        os.environ.setdefault(k, v)


def _yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def deep_merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class Config:
    def __init__(self, data: dict):
        self.data = data

    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.data
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def __getitem__(self, k: str) -> Any:
        return self.data[k]

    # convenience -------------------------------------------------------
    @property
    def storage(self) -> str:
        return os.environ.get("STORAGE", self.get("storage.backend", "csv")).lower()

    @property
    def data_dir(self) -> Path:
        d = os.environ.get("DATA_DIR") or self.get("storage.data_dir", "data")
        p = Path(d)
        return p if p.is_absolute() else ROOT / p

    @property
    def database_url(self) -> str:
        return os.environ.get("DATABASE_URL", self.get("storage.database_url", ""))

    @property
    def helius_api_key(self) -> str:
        """Bare key, or the api-key query value if the user pasted a full Helius URL."""
        return extract_helius_key(os.environ.get("HELIUS_API_KEY", ""))

    @property
    def rpc_url(self) -> str:
        if os.environ.get("SOLANA_RPC_URL"):
            return os.environ["SOLANA_RPC_URL"]
        key = self.helius_api_key
        if key:
            return f"https://mainnet.helius-rpc.com/?api-key={key}"
        return self.get("sources.solana_rpc.public_url", "https://api.mainnet.solana.com")

    @property
    def rpc_provider(self) -> str:
        if os.environ.get("SOLANA_RPC_URL"):
            return "custom_rpc"
        return "helius" if self.helius_api_key else "public_rpc"

    @property
    def helius_rps(self) -> float:
        raw = os.environ.get("HELIUS_RPS", "").strip()
        if raw:
            return float(raw)
        return float(self.get("helius_backfill.rps", 5))

    @property
    def dashboard_port(self) -> int:
        """Listen port. RUGSTAT_DASHBOARD_PORT wins over config/config.yaml dashboard.port."""
        raw = os.environ.get("RUGSTAT_DASHBOARD_PORT", "").strip()
        if raw:
            return int(raw)
        return int(self.get("dashboard.port", DEFAULT_DASHBOARD_PORT))


@lru_cache(maxsize=1)
def load_config(root: str | None = None) -> Config:
    base = Path(root) if root else ROOT
    _load_env_file(base / ".env")
    data = _yaml(base / "config" / "config.yaml")
    for name in ("gates", "exits", "fees", "bands", "budget"):
        data[name] = deep_merge(data.get(name, {}), _yaml(base / "config" / f"{name}.yaml"))
    w = _yaml(base / "config" / "weights" / "w-0001.yaml")
    data["default_weights"] = w
    tz = data.get("timezone") or os.environ.get("RUGSTAT_TZ")
    if tz:
        from rugstat.common.time import set_timezone

        set_timezone(tz)
    return Config(data)
