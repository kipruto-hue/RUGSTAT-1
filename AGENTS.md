# Notes for coding agents

* Python 3.11+, package `rugstat/`; one process per service (`python -m rugstat <service>`), all talking only through storage.
* Schema lives in ONE place: `rugstat/storage/registry.py` (drives Postgres DDL and CSV headers). Add columns there.
* Each service may only write the tables listed in `rugstat/storage/writers.py`; tests enforce this.
* Every row: `ts_utc_ms` + `local_ts` (Africa/Nairobi) are filled by `complete_row`.
* Run `python -m pytest -q` (set `RUGSTAT_TEST_PG_DSN` for Postgres tests) and `cd trader && cargo test`.
* Never: scrape pump.fun pages, add paid sources by default, commit keys/.env/data, or loosen the live lock
  (`rugstat/gatekeeper/gatekeeper.py::live_lock` and `trader/src/lock.rs` must stay in sync).
* Message contracts: `contracts/*.json`.
