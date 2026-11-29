from rugstat.common.config import load_config


def band_of(mcap_usd: float | None) -> str | None:
    if mcap_usd is None:
        return None
    for b in load_config().get("bands.bands", []):
        if mcap_usd < float(b["max_usd"]):
            return b["name"]
    return ">2M"


def band_names() -> list[str]:
    return [b["name"] for b in load_config().get("bands.bands", [])]
