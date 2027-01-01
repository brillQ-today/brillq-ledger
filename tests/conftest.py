"""Where the tests keep their ledgers.

Set BRILLQ_LEDGER_POSTGRES to the address of a PostgreSQL database, for example postgresql://postgres@localhost/postgres,
and the modules in BOTH run once more with their ledgers there, each in a schema of its own. Only the tests that look into
the SQLite file do not.
"""

import hashlib
import os
import uuid

import pytest

from brillq_ledger import cli, ledger, store

SERVER = os.environ.get("BRILLQ_LEDGER_POSTGRES", "")
BOTH = {"test_budgets", "test_edges", "test_key_conflicts", "test_ledger", "test_outcomes", "test_readme", "test_repetitions", "test_visual"}


def pytest_configure(config):
    config.addinivalue_line("markers", "sqlite: looks into the SQLite file, so it does not run with PostgreSQL")


def pytest_generate_tests(metafunc):
    if SERVER and metafunc.module.__name__ in BOTH and not metafunc.definition.get_closest_marker("sqlite"):
        metafunc.parametrize("kept_in", ["SQLite", "PostgreSQL"], indirect=True)


@pytest.fixture(autouse=True)
def kept_in(request, monkeypatch):
    """Nobody waits in these tests. With PostgreSQL the path of a file stands for a schema."""
    monkeypatch.setattr(ledger, "PATIENCE", 0)
    monkeypatch.setattr(ledger, "PAUSES", (0, 0))
    if getattr(request, "param", "SQLite") == "SQLite":
        yield str
        return
    schemas, stores = set(), []

    def address(path):
        name = uuid.uuid4().hex if str(path) == ":memory:" else hashlib.sha256(str(path).encode()).hexdigest()
        schemas.add(schema := f"t_{name[:24]}")
        return f"{SERVER}{'&' if '?' in SERVER else '?'}schema={schema}"

    def open_store(path, create=True):
        stores.append(store.open_store(path if path.startswith("postgresql://") else address(path), create))
        return stores[-1]

    monkeypatch.setattr(ledger, "open_store", open_store)
    monkeypatch.setattr(cli, "open_store", open_store)
    yield address
    for each in stores:
        each.close()
    import psycopg

    with psycopg.connect(SERVER, autocommit=True) as server:
        for schema in schemas:
            server.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")


@pytest.fixture
def place(kept_in, tmp_path):
    """The file or the address of one ledger, also for the processes that a test starts."""
    return kept_in(tmp_path / "ledger.db")
