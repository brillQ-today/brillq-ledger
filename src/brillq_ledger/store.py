"""Where a ledger is kept: in one SQLite file, or in a PostgreSQL database that several machines share.

Everything that differs between the two is in this file. Both hold the same tables with the same values, so the history
and its hashes are the same.
"""

from __future__ import annotations

import abc
import contextlib
import copyreg
import hashlib
import importlib
import os
import re
import sqlite3
import sys
import threading
import time
import weakref
from collections.abc import Iterator, Sequence
from typing import Any
from urllib.parse import urlsplit

SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
    id TEXT PRIMARY KEY,
    key TEXT UNIQUE NOT NULL,
    agent TEXT NOT NULL,
    action TEXT NOT NULL,
    args TEXT NOT NULL,
    amount TEXT,
    currency TEXT,
    category TEXT,
    idempotent INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    rule TEXT,
    reason TEXT,
    created_at REAL NOT NULL,
    decided_at REAL,
    decided_by TEXT,
    expires_at REAL,
    started_at REAL,
    finished_at REAL,
    lease_until REAL,
    attempts INTEGER NOT NULL DEFAULT 0,
    in_doubt INTEGER NOT NULL DEFAULT 0,
    result TEXT,
    error TEXT,
    budget_state TEXT NOT NULL DEFAULT 'none',
    reserved_at REAL
);
CREATE INDEX IF NOT EXISTS actions_status ON actions(status);
CREATE INDEX IF NOT EXISTS actions_budget
    ON actions(budget_state, finished_at, agent, action, category, currency, amount);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id TEXT NOT NULL,
    event TEXT NOT NULL,
    status TEXT NOT NULL,
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    data TEXT NOT NULL,
    state_hash TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_action ON events(action_id);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class LedgerError(Exception):
    """Base class for ledger errors."""

    def __reduce__(self) -> tuple[Any, ...]:
        # Most of these errors are made from an action, not from a text. Without this one of them would break a process pool.
        return copyreg.__newobj__, (type(self), *self.args), vars(self)  # type: ignore[attr-defined]


class Store(abc.ABC):
    """One connection to a ledger. The threads that share it take turns."""

    name: str  # for messages, without a password
    _write: str  # begins a transaction that nobody else can come between
    _read: str  # begins one that sees everything at the same moment
    patience = 30.0  # the seconds for which a transaction that writes waits for the others

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._inside = self._closed = False
        self._conn: Any = None
        self._process = 0
        with _fork:
            _stores.add(self)

    @abc.abstractmethod
    def _open(self) -> Any:
        """A connection, ready for the first transaction."""

    def _part(self) -> None:
        """Before the process is forked: no connection may be open then. Parent and child open their own when they need one."""
        if self._conn is not None and not self._inside:
            self._conn.close()
            self._conn = None

    @contextlib.contextmanager
    def writing(self) -> Iterator[Store]:
        """A transaction that is stored as a whole or not at all. In all processes together only one is open at a time."""
        with self._lock:
            if self._inside:
                raise LedgerError("the ledger is in the middle of a decision: a rule may read from it, but not write to it")
            with self._transaction(self._write):
                yield self

    @contextlib.contextmanager
    def hurried(self, end: float) -> Iterator[None]:
        """Inside, a transaction that writes waits for the others, threads and programs, only until this moment of
        ``time.monotonic()``, and for a tenth of a second when it has passed."""
        if not self._lock.acquire(timeout=max(end - time.monotonic(), 0.1)):
            raise TimeoutError("other threads of this program keep the ledger busy")
        try:
            self.patience = min(Store.patience, max(end - time.monotonic(), 0.1))
            yield
        finally:
            self.patience = Store.patience
            self._lock.release()

    @contextlib.contextmanager
    def reading(self) -> Iterator[Store]:
        """Several questions about the same moment, while others keep writing."""
        with self._lock:
            if self._inside:  # a rule of the policy looks into the ledger that is asking it
                yield self
            else:
                with self._transaction(self._read):
                    yield self

    @contextlib.contextmanager
    def _transaction(self, begin: str) -> Iterator[None]:
        if self._closed:
            raise LedgerError("the ledger is closed")
        if self._conn is None:
            self._conn, self._process = self._open(), os.getpid()
        elif self._process != os.getpid() and self.name != ":memory:":
            raise LedgerError("the process was forked while the ledger was open, and Python was not told: close the ledger before that")
        self._inside = True
        try:
            self._begin(begin)
            yield
            self._commit()
        except BaseException:
            with contextlib.suppress(Exception):  # the first error is the one to tell
                self._conn.execute("ROLLBACK")
            raise
        finally:
            self._inside = False

    def snapshot(self, columns: str) -> tuple[list[Any], list[Any], Any]:
        """All events, all actions and the number of the last event at one moment."""
        with self.reading():
            return (self.execute("SELECT * FROM events ORDER BY seq").fetchall(),
                    self.execute(f"SELECT {columns} FROM actions").fetchall(), self.counted())

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
            self._conn, self._closed = None, True

    @abc.abstractmethod
    def execute(self, statement: str, values: Sequence[Any] = ()) -> Any:
        """Ask one question inside a transaction. A ``?`` stands for a value."""

    @abc.abstractmethod
    def counted(self) -> Any:
        """The number of the last event. It survives deleted rows, so a removed tail leaves a gap instead of being filled again."""

    @abc.abstractmethod
    def count(self, number: int) -> None:
        """The event with this number has been written."""

    def _begin(self, begin: str) -> None:
        self._conn.execute(begin)

    def _commit(self) -> None:
        self._conn.execute("COMMIT")


class SQLiteStore(Store):
    """A file on a local disk that the processes of one machine share, or ``":memory:"``."""

    _write, _read = "BEGIN IMMEDIATE", "BEGIN"

    def __init__(self, path: str, create: bool = True) -> None:
        super().__init__()
        self.name = path
        if not create and not os.path.exists(path):
            raise FileNotFoundError(2, "No such file or directory", path)
        with self._lock:
            self._conn, self._process = self._open(), os.getpid()

    def _open(self) -> Any:
        self._waits = 30.0  # the seconds for which this connection waits for a lock that another one holds
        conn = sqlite3.connect(self.name, timeout=self._waits, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        if self.name != ":memory:":
            _enable_wal(conn)
        conn.execute("PRAGMA synchronous=FULL")  # some builds of SQLite wait for the disk only now and then
        conn.executescript(SCHEMA)
        return conn

    def _part(self) -> None:
        # A connection that is open during a fork makes SQLite believe that the child holds the locks of the parent.
        # When the parent then closes the file, everything that the child records is lost.
        if self.name != ":memory:":
            super()._part()

    def _begin(self, begin: str) -> None:
        if self._waits != self.patience:
            self._conn.execute(f"PRAGMA busy_timeout = {int(self.patience * 1000)}")
            self._waits = self.patience
        super()._begin(begin)

    def execute(self, statement: str, values: Sequence[Any] = ()) -> Any:
        return self._conn.execute(statement, values)

    def counted(self) -> Any:
        row = self.execute("SELECT seq FROM sqlite_sequence WHERE name = 'events'").fetchone()
        return row["seq"] if row else 0

    def count(self, number: int) -> None:
        pass  # AUTOINCREMENT has done it

    def snapshot(self, columns: str) -> tuple[list[Any], list[Any], Any]:
        with self.reading():
            self._conn.text_factory = _as_stored
            try:
                return super().snapshot(columns)
            finally:
                self._conn.text_factory = str


def _enable_wal(conn: sqlite3.Connection) -> None:
    # SQLite does not wait for other processes while it switches the journal mode.
    deadline = time.monotonic() + 30
    while True:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as error:
            if "locked" not in str(error) or time.monotonic() > deadline:
                raise
            time.sleep(0.01)


def _as_stored(raw: bytes) -> str | bytes:
    """A text of the file. Bytes that are no text stay bytes: the ledger never writes those."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw


class PostgresStore(Store):
    """A schema in a PostgreSQL database that any number of machines share: ``brillq_ledger``, or the one that the
    address names with ``?schema=``. So several ledgers fit into one database, and none meets the tables of others.
    """

    # What PostgreSQL calls the types of the tables. The number of a row tells which of two actions came first.
    _types = (("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGINT PRIMARY KEY"), ("INTEGER", "BIGINT"), ("REAL", "DOUBLE PRECISION"),
              (" id TEXT PRIMARY KEY", " id TEXT PRIMARY KEY, rowid BIGINT GENERATED ALWAYS AS IDENTITY"))
    # A connection that has died silently is noticed after about half a minute, unless the address says otherwise.
    _options = (("connect_timeout", 10), ("keepalives_idle", 20), ("keepalives_interval", 5), ("keepalives_count", 2),
                ("tcp_user_timeout", 30_000))

    def __init__(self, address: str, create: bool = True) -> None:
        super().__init__()
        try:
            self._driver: Any = importlib.import_module("psycopg")
        except ImportError as error:  # it is missing, or the library of PostgreSQL that it needs is
            raise LedgerError("a ledger in PostgreSQL needs psycopg: pip install 'brillq-ledger[postgres]'") from error
        start, _, query = address.partition("?")
        settings = [part for part in query.split("&") if part]
        schema = next((part[len("schema="):] for part in settings if part.startswith("schema=")), "brillq_ledger")
        if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", schema):
            raise ValueError(f"the schema of a ledger is a word of small letters, digits and _, got {schema!r}")
        settings = [part for part in settings if not part.startswith("schema=")]
        self._address = "?".join(filter(None, [start, "&".join(settings)]))
        self._given = {part.partition("=")[0] for part in settings}
        place = urlsplit(start)
        user, at, host = place.netloc.rpartition("@")
        self.name = f"{place.scheme}://{user.partition(':')[0]}{at}{host}{place.path}?schema={schema}"
        # Everything a transaction needs is set inside it, so a pool between here and the server does no harm. What is
        # read after the lock is what the last writer has left. Nobody holds the lock for long: no transaction is open
        # while an action runs, and the server ends one whose program has fallen silent.
        here = f"SET LOCAL search_path = {schema}; SET LOCAL extra_float_digits = 3"  # with less the server rounds the times
        number = int.from_bytes(hashlib.sha256(f"brillq-ledger {schema}".encode()).digest()[:8], "big", signed=True)
        self._write = (f"BEGIN ISOLATION LEVEL READ COMMITTED; {here}; SET LOCAL synchronous_commit = on; SET LOCAL lock_timeout = '30s'; "
                       f"SET LOCAL idle_in_transaction_session_timeout = '60s'; SELECT pg_advisory_xact_lock({number})")
        self._read = f"BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; {here}"
        try:
            self._create(schema, create)
        except BaseException:
            self.close()
            raise

    def _open(self) -> Any:
        rows = importlib.import_module("psycopg.rows")
        options = {name: value for name, value in self._options if name not in self._given}
        try:
            return self._driver.connect(self._address, autocommit=True, row_factory=rows.dict_row, prepare_threshold=None,
                                        client_encoding="UTF8", **options)
        except self._driver.Error as error:
            raise self._unreachable(error) from error

    def _unreachable(self, error: Exception) -> ConnectionError:
        return ConnectionError(f"the ledger at {self.name} cannot be reached: {(str(error).splitlines() or ['no answer'])[0]}")

    def _create(self, schema: str, create: bool) -> None:
        def missing() -> bool:
            return self.execute(f"SELECT to_regclass('{schema}.meta') AS found").fetchone()["found"] is None

        with self.reading():  # who may only use the tables need not be allowed to create any
            encoding = self.execute("SHOW server_encoding").fetchone()["server_encoding"]
            if encoding != "UTF8":  # a result with a letter that the database does not hold could not be recorded
                raise LedgerError(f"the database at {self.name} is in {encoding}, and a ledger needs one in UTF8")
            if not missing():
                return
        if not create:
            raise OSError(f"there is no ledger at {self.name}")
        tables = SCHEMA
        for ours, theirs in self._types:
            tables = tables.replace(ours, theirs)
        with self.writing():
            if missing():
                self.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}; {tables}")

    @contextlib.contextmanager
    def _transaction(self, begin: str) -> Iterator[None]:
        try:
            with super()._transaction(begin):
                yield
        except self._driver.Error as error:
            if self._conn.closed:
                raise self._unreachable(error) from error
            raise

    def _begin(self, begin: str) -> None:
        if self.patience != Store.patience:
            begin = begin.replace("lock_timeout = '30s'", f"lock_timeout = '{int(self.patience * 1000)}ms'")
        if not self._conn.closed:
            try:
                self._conn.execute(begin)
                return
            except self._driver.Error:
                if not self._conn.closed:
                    raise
        self._conn = self._open()  # the connection has died while it lay idle. Nothing has been asked yet, so once more
        self._conn.execute(begin)

    def _commit(self) -> None:
        # A server that could not store a transaction answers with ROLLBACK, and not with an error.
        if (answer := self._conn.execute("COMMIT").statusmessage) != "COMMIT":
            raise OSError(f"the ledger at {self.name} has not stored a transaction: {answer}")

    def execute(self, statement: str, values: Sequence[Any] = ()) -> Any:
        return self._conn.execute(statement.replace("?", "%s"), values or None)

    def counted(self) -> Any:
        row = self.execute("SELECT value FROM meta WHERE key = 'events'").fetchone()
        return int(row["value"]) if row else 0

    def count(self, number: int) -> None:
        self.execute("INSERT INTO meta(key, value) VALUES ('events', ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value", (str(number),))


def open_store(place: str, create: bool = True) -> Store:
    """The ledger in a file, or at an address that begins with ``postgresql://``. Without ``create`` it has to be there
    already, otherwise this raises an :class:`OSError`."""
    if not place.strip():
        raise ValueError("a ledger needs a name: SQLite would open a file without one and delete it at the end")
    return (PostgresStore if place.startswith(("postgresql://", "postgres://")) else SQLiteStore)(place, create)


# ---------------------------------------------------------------------- forks

_stores: weakref.WeakSet[Store] = weakref.WeakSet()
_fork = threading.Lock()
_parted: list[Store] = []


def _before_fork() -> None:
    """Let every transaction come to its end, then close the connections."""
    while not _all_held():
        time.sleep(0.001)
    for store in _parted:
        store._part()


def _all_held() -> bool:
    """Nobody else uses a ledger from here on. A rule of one ledger may look into another one, or open it. So whoever has
    to wait for long lets go of everything, otherwise the two would wait for each other."""
    _fork.acquire()
    for store in list(_stores):
        if not store._lock.acquire(timeout=1):
            _after_fork()
            return False
        _parted.append(store)
    return True


def _after_fork() -> None:
    """In the parent and in the child."""
    while _parted:
        _parted.pop()._lock.release()
    _fork.release()


if sys.platform != "win32":  # pragma: no branch  (Windows does not fork)
    os.register_at_fork(before=_before_fork, after_in_parent=_after_fork, after_in_child=_after_fork)
