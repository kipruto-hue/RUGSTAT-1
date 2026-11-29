import os
import uuid

import pytest

from rugstat.storage.csv_backend import CsvStorage


@pytest.fixture(autouse=True)
def _fresh_csv_reads(monkeypatch):
    monkeypatch.setattr(CsvStorage, "REFRESH_S", 0.0)


@pytest.fixture
def csv_root(tmp_path):
    return tmp_path / "csv"


@pytest.fixture
def make_csv(csv_root):
    made = []

    def f(writer):
        s = CsvStorage(writer, csv_root)
        made.append(s)
        return s
    yield f
    for s in made:
        s.close()


PG_DSN = os.environ.get("RUGSTAT_TEST_PG_DSN", "")


@pytest.fixture
def pg_dsn():
    if not PG_DSN:
        pytest.skip("RUGSTAT_TEST_PG_DSN not set (Postgres tests skipped)")
    import psycopg

    from rugstat.db.migrate import migrate
    from rugstat.storage.registry import T

    name = "rs_test_" + uuid.uuid4().hex[:8]
    with psycopg.connect(PG_DSN, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")
    dsn = PG_DSN.rsplit("/", 1)[0] + "/" + name
    migrate(dsn, roles=False)
    yield dsn
    with psycopg.connect(PG_DSN, autocommit=True) as c:
        c.execute(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def make_pg(pg_dsn):
    from rugstat.storage.pg_backend import PgStorage
    made = []

    def f(writer):
        s = PgStorage(writer, pg_dsn)
        made.append(s)
        return s
    yield f
    for s in made:
        s.close()


@pytest.fixture(params=["csv", "pg"])
def make_any(request, csv_root):
    if request.param == "csv":
        made = []

        def f(writer):
            s = CsvStorage(writer, csv_root)
            made.append(s)
            return s
        yield f
        for s in made:
            s.close()
    else:
        yield request.getfixturevalue("make_pg")
