"""Where a ledger is kept: a file that processes share, also after a fork, and PostgreSQL with connections that break."""

import contextlib
import itertools
import os
import sqlite3
import subprocess
import sys
import threading
import time
import types
import uuid

import pytest
from conftest import SERVER
from test_key_conflicts import Clock, fails

from brillq_ledger import (
    APPROVED,
    PENDING,
    SUCCEEDED,
    ApprovalRequired,
    Budget,
    InDoubt,
    KeyConflict,
    Ledger,
    LedgerError,
    NoEffect,
    Policy,
    Rule,
    store,
)
from brillq_ledger import ledger as module
from brillq_ledger.cli import main

ALLOW = Policy(default="allow")
needs_fork = pytest.mark.skipif(not hasattr(os, "fork"), reason="Windows starts processes without a fork")
needs_server = pytest.mark.skipif(not SERVER, reason="no PostgreSQL server in BRILLQ_LEDGER_POSTGRES")


# ---------------------------------------------------------------------------------------------- processes that are forked

@pytest.fixture(params=["SQLite", pytest.param("PostgreSQL", marks=needs_server)])
def shared(request, tmp_path):
    """The file or the address of one ledger for several processes."""
    if request.param == "SQLite":
        yield str(tmp_path / "ledger.db")
        return
    with schema_of_its_own() as place:
        yield place


@contextlib.contextmanager
def schema_of_its_own():
    import psycopg

    name = f"t_{uuid.uuid4().hex[:24]}"
    try:
        yield f"{SERVER}{'&' if '?' in SERVER else '?'}schema={name}"
    finally:
        with psycopg.connect(SERVER, autocommit=True) as server:
            server.execute(f"DROP SCHEMA IF EXISTS {name} CASCADE")


def python(program, *arguments):
    done = subprocess.run([sys.executable, "-c", program, *map(str, arguments)], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return done.stdout


@needs_fork
def test_what_a_forked_process_records_is_kept(shared, tmp_path):
    """A server opens the ledger and then forks its workers. They use it, or open their own, while the server closes its one.

    SQLite keeps its locks per process, so a connection that is open during the fork leads the workers to believe that they
    hold them. They would write to a file that the server has just removed, and the next one would pay again."""
    python("""
import contextlib, multiprocessing, sys
from brillq_ledger import Ledger, LedgerError, Policy
place, bank = sys.argv[1:]
ledger = Ledger(place, Policy(default="allow"))
ledger.propose("note")
fork = multiprocessing.get_context("fork")
go = fork.Event()

def pay(act):
    with open(bank, "a") as file:
        file.write(f"{act.args['invoice']}\\n")

def worker():
    go.wait()
    with contextlib.suppress(LedgerError):
        ledger.run("pay", {"invoice": 1}, pay)
    with contextlib.suppress(LedgerError):
        Ledger(place).run("pay", {"invoice": 2}, pay)

workers = [fork.Process(target=worker) for _ in range(3)]
for each in workers:
    each.start()
ledger.close()
go.set()
for each in workers:
    each.join()
    assert each.exitcode == 0
""", shared, tmp_path / "bank.txt")
    with Ledger(shared) as ledger:
        assert [action.status for action in ledger.history(oldest_first=True)] == [APPROVED, SUCCEEDED, SUCCEEDED] and ledger.verify()[0]
        for invoice in (1, 2):
            ledger.run("pay", {"invoice": invoice}, lambda act: pytest.fail("paid again"))
    assert sorted((tmp_path / "bank.txt").read_text().split()) == ["1", "2"]


@needs_fork
def test_a_fork_waits_for_the_transactions_of_other_threads(shared):
    """Nothing is cut in the middle, and no process waits for a lock that nobody will give back."""
    python("""
import multiprocessing, sys, threading
from brillq_ledger import Ledger, Policy
ledger, stop = Ledger(sys.argv[1], Policy(default="allow")), threading.Event()

def write():
    number = 0
    while not stop.is_set():
        number += 1
        ledger.propose("note", {"thread": number})

thread = threading.Thread(target=write)
thread.start()
fork = multiprocessing.get_context("fork")
workers = [fork.Process(target=ledger.propose, args=("note", {"worker": number})) for number in range(12)]
for each in workers:
    each.start()
for each in workers:
    each.join(60)
    assert each.exitcode == 0
stop.set()
thread.join()
assert ledger.verify()[0], ledger.verify()[1]
assert sum("worker" in action.args for action in ledger.history(limit=-1)) == 12
""", shared)


@needs_fork
def test_a_fork_gives_way_to_a_rule_that_uses_another_ledger(tmp_path):
    """The fork waits for the decision of one ledger, and the rule that decides it waits for another one, which the fork holds."""
    assert python("""
import multiprocessing, sys, threading
from brillq_ledger import Ledger, Policy, Rule, store

deciding = threading.Event()
other = Ledger(sys.argv[1])

def rule(request):
    if threading.current_thread() is thread:
        deciding.set()
        while not store._fork.locked():
            pass
        other.history()
        Ledger(":memory:").close()
    return True

ledger = Ledger(sys.argv[2], Policy([Rule("allow", when=rule)]))
thread = threading.Thread(target=ledger.propose, args=("note",))
thread.start()
deciding.wait()
worker = multiprocessing.get_context("fork").Process(target=ledger.propose, args=("note", {"of": "the worker"}))
worker.start()
worker.join()
thread.join()
print(worker.exitcode, *[action.status for action in ledger.history()], ledger.verify()[0])
""", tmp_path / "other.db", tmp_path / "ledger.db").split() == ["0", "approved", "approved", "True"]


@needs_fork
def test_a_ledger_in_memory_goes_its_own_way_after_a_fork():
    said = python("""
import os
from brillq_ledger import Ledger
ledger = Ledger()
ledger.propose("before")
if (child := os.fork()) == 0:
    ledger.propose("in the child")
    print(len(ledger.history()), flush=True)
    os._exit(0)
os.waitpid(child, 0)
print(len(ledger.history()))
""")
    assert said.split() == ["2", "1"]


def test_a_fork_that_python_did_not_hear_of_is_noticed(tmp_path, monkeypatch):
    """Some servers fork in C. A connection that came along is not used: what it writes could be lost."""
    with Ledger(tmp_path / "ledger.db", ALLOW) as ledger:
        with monkeypatch.context() as patch:
            patch.setattr(store.os, "getpid", lambda: 1)
            with pytest.raises(LedgerError, match="the process was forked while the ledger was open"):
                ledger.run("pay", {}, lambda act: pytest.fail("paid without a record"))
        assert ledger.history() == []


# ---------------------------------------------------------------------------------------------- the file

def test_a_file_that_is_missing_is_only_made_when_it_may_be(tmp_path):
    missing = tmp_path / "typo.db"
    with pytest.raises(FileNotFoundError, match=r"typo\.db"):
        store.open_store(str(missing), create=False)
    assert not missing.exists()
    store.open_store(str(missing)).close()
    store.open_store(str(missing), create=False).close()


def test_a_ledger_without_a_name_is_refused(capsys):
    """SQLite takes an empty name for a file that it deletes at the end, and nobody would hear of it."""
    for name in ("", " "):
        with pytest.raises(ValueError, match="a ledger needs a name"):
            Ledger(name)
        assert main(["--db", name, "pending"]) == 2 and "a ledger needs a name" in capsys.readouterr().err


def test_a_ledger_that_was_closed_stays_closed(tmp_path):
    ledger = Ledger(tmp_path / "ledger.db")
    ledger.close()
    ledger.close()
    for attempt in (ledger.history, ledger.budgets, lambda: ledger.propose("note")):
        with pytest.raises(LedgerError, match="the ledger is closed"):
            attempt()


def test_every_transaction_waits_for_the_disk(tmp_path):
    with Ledger(tmp_path / "ledger.db") as ledger:
        asked = [ledger._store._conn.execute(f"PRAGMA {name}").fetchone()[0] for name in ("journal_mode", "synchronous")]
    assert asked == ["wal", 2]  # 2 is FULL: what was recorded survives a power failure


@pytest.mark.parametrize("hold", [0, 3600])
def test_a_request_reads_an_index_and_not_the_whole_ledger(tmp_path, hold):
    """A ledger grows for years. What a request costs must not grow with it."""
    with Ledger(tmp_path / "ledger.db", Policy([Rule("allow")], [Budget(5, "day", "EUR")], hold_repeats_within=hold)) as ledger:
        ledger.run("pay", {"to": "acme", "n": 1}, lambda act: "paid", amount=1)
        asked = []
        ledger._store._conn.set_trace_callback(asked.append)
        with pytest.raises(ApprovalRequired) if hold else contextlib.nullcontext():
            ledger.run("pay", {"to": "acme", "n": 2}, lambda act: "paid", amount=1)
        ledger._store._conn.set_trace_callback(None)
        plans = [step["detail"] for text in asked if text.startswith("SELECT") for step in ledger._store._conn.execute(f"EXPLAIN QUERY PLAN {text}")]
    assert len(plans) > 10 and not [plan for plan in plans if plan.startswith("SCAN actions")]


# ---------------------------------------------------------------------------------------------- PostgreSQL, with a stand-in

class Answer(list):
    """Rows, and what the server says to a statement."""

    def __init__(self, rows, statusmessage):
        super().__init__(rows)
        self.statusmessage = statusmessage

    def fetchall(self):
        return list(self)

    def fetchone(self):
        return self[0] if self else None


class Server(types.ModuleType):
    """A stand-in for a PostgreSQL server and its driver psycopg, with SQLite behind it. So the ways in which a connection
    breaks can be tried on every machine. The last part of this file asks a real server.

    ``plan`` says what goes wrong: at which statement, and how."""

    class Error(Exception):
        pass

    encoding = "UTF8"

    def __init__(self, path):
        super().__init__("psycopg")
        self.path, self.plan, self.said, self.connected = path, [], [], []

    def connect(self, address, **options):
        if self.plan and self.plan[0][0] == "connect":
            self.plan.pop(0)
            raise self.Error("connection refused\nIs the server running?")
        self.connected.append((address, options))
        return Connection(self)


class Connection:
    def __init__(self, server):
        self.server, self.closed = server, False
        self.db = sqlite3.connect(server.path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = lambda cursor, row: {column[0]: value for column, value in zip(cursor.description, row)}

    def close(self):
        self.closed = True
        self.db.close()

    def execute(self, statement, values=None):
        server = self.server
        server.said.append(statement)
        how = server.plan.pop(0)[1] if server.plan and statement.startswith(server.plan[0][0]) else ""
        if self.closed or how == "cut":
            self.close()
            raise server.Error("server closed the connection unexpectedly\nThis probably means the server terminated abnormally")
        if how == "refused":
            raise server.Error("canceling statement due to lock timeout")
        rows = []
        for part in self.translated("ROLLBACK" if how == "not stored" else statement):
            rows = self.db.execute(part, values or ()).fetchall()
        if how == "cut after it":
            self.close()
            raise server.Error("server closed the connection unexpectedly")
        return Answer(rows, "ROLLBACK" if how == "not stored" else statement.split()[0])

    def translated(self, statement):
        if statement.startswith("BEGIN"):
            return ["BEGIN" if "READ ONLY" in statement else "BEGIN IMMEDIATE"]
        if statement == "SHOW server_encoding":
            return [f"SELECT '{self.server.encoding}' AS server_encoding"]
        if "to_regclass" in statement:
            return ["SELECT (SELECT name FROM sqlite_master WHERE name = 'meta') AS found"]
        if statement.startswith("CREATE SCHEMA"):
            return [part for part in statement.replace(", rowid BIGINT GENERATED ALWAYS AS IDENTITY", "").split(";")[1:] if part.strip()]
        return [statement.replace("%s", "?")]


@pytest.fixture
def server(tmp_path, monkeypatch):
    stand_in = Server(tmp_path / "server.db")
    monkeypatch.setitem(sys.modules, "psycopg", stand_in)
    monkeypatch.setitem(sys.modules, "psycopg.rows", types.SimpleNamespace(dict_row="dict_row"))
    return stand_in


PLACE = "postgresql://ledger:secret@db.example/work"


def story(place, monkeypatch):
    """A bit of everything, with a clock and with ids that are the same every time."""
    numbers = itertools.count(1)
    monkeypatch.setattr(module, "uuid", types.SimpleNamespace(uuid4=lambda: uuid.UUID(int=next(numbers))))
    clock = Clock()
    policy = Policy([Rule("allow", "pay", max_amount=100), Rule("approve", "pay"), Rule("deny", "drop"), Rule("allow")],
                    [Budget(150, currency="EUR", action="pay"), Budget(max_count=9, period="month", on_exceed="approve")])
    with Ledger(place, policy, clock=clock) as ledger:
        def tick(seconds=0.1):
            clock.now += seconds

        assert ledger.run("pay", {"to": "żółw 漢", "lines": [1, 2.5]}, lambda act: {"id": "a\0b"}, amount="40.10", currency="EUR", key="INV-1") == {"id": "a\0b"}
        tick()
        with pytest.raises(KeyConflict):
            ledger.run("pay", {"to": "globex"}, lambda act: "paid", amount="40.10", currency="EUR", key="INV-1", must_match="*")
        with pytest.raises(ApprovalRequired) as waiting:
            ledger.run("pay", {"to": "initech"}, lambda act: "paid", amount=101, currency="EUR")
        tick(1 / 3)
        ledger.approve(waiting.value.action.id, by="anna", note="it's fine")
        with pytest.raises(NoEffect):
            ledger.execute(waiting.value.action.id, lambda act: fails(NoEffect("closed"))())
        tick()
        with pytest.raises(InDoubt):
            ledger.execute(waiting.value.action.id, lambda act: fails(TimeoutError("no answer"))(), retry_failed=True)
        assert ledger.propose("pay", {"to": "initech", "again": True}, amount=101, currency="EUR").status == PENDING
        assert ledger.propose("drop", {"table": "x'; --"}, agent="intern").status == "rejected"
        tick(90_000)
        assert len(ledger.expire()) == 1
        ledger.resolve(waiting.value.action.id, "succeeded", by="anna", result=[1, None])
        ledger.reject(ledger.propose("send", {"to": "bob"}, idempotent=600).id, by="anna")
        ok, message = ledger.verify()
        assert ok
        return message, ledger.events(), [action.to_dict() for action in ledger.history(limit=-1)], ledger.budgets()


def test_the_history_in_postgresql_is_the_same_to_the_last_hash(server, tmp_path, monkeypatch):
    assert story(tmp_path / "ledger.db", monkeypatch) == story(PLACE, monkeypatch)
    created = [statement for statement in server.said if "CREATE" in statement]
    assert len(created) == 1 and created[0].startswith("CREATE SCHEMA IF NOT EXISTS brillq_ledger;")
    assert "BIGINT GENERATED ALWAYS AS IDENTITY" in created[0] and "DOUBLE PRECISION" in created[0] and "AUTOINCREMENT" not in created[0]


def test_an_address_keeps_its_settings_and_its_password(server):
    ledger = Ledger(f"{PLACE}?sslmode=require&schema=agents_2&connect_timeout=3")
    assert ledger.path == "postgresql://ledger@db.example/work?schema=agents_2"
    address, options = server.connected[0]
    assert address == f"{PLACE}?sslmode=require&connect_timeout=3" and "connect_timeout" not in options  # what the address says counts
    assert options["autocommit"] and options["row_factory"] == "dict_row" and options["keepalives_idle"] == 20
    assert all("search_path = agents_2" in statement for statement in server.said if statement.startswith("BEGIN"))
    assert Ledger("postgres:///work").path == "postgres:///work?schema=brillq_ledger"
    for name in ("Agents", "a-b", "x;drop schema y", "1a", "", "a" * 64):
        with pytest.raises(ValueError, match="the schema of a ledger is a word of small letters"):
            Ledger(f"{PLACE}?schema={name}")


def test_a_database_that_does_not_hold_every_letter_is_refused(server):
    """A result with a letter that is missing there could not be recorded, and the payment would be in doubt."""
    server.encoding = "LATIN2"
    with pytest.raises(LedgerError, match=r"db\.example/work\?schema=brillq_ledger is in LATIN2, and a ledger needs one in UTF8"):
        Ledger(PLACE)
    assert not [statement for statement in server.said if "CREATE" in statement]


def test_two_programs_that_open_a_ledger_at_the_same_moment_create_it_once(server, monkeypatch):
    writing = store.PostgresStore.writing

    def after_another_program(self):  # it has seen no tables, and before it may write the other one has created them
        monkeypatch.setattr(store.PostgresStore, "writing", writing)
        Ledger(PLACE, ALLOW).close()
        return writing(self)

    monkeypatch.setattr(store.PostgresStore, "writing", after_another_program)
    assert Ledger(PLACE).policy.default == "allow" and len([statement for statement in server.said if "CREATE" in statement]) == 1


def test_two_schemas_do_not_wait_for_each_other(server):
    locks = {statement.rpartition("pg_advisory_xact_lock")[2] for name in ("a", "b", "a")
             for statement in [Ledger(f"{PLACE}?schema={name}")._store._write]}
    assert len(locks) == 2


def test_a_server_that_cannot_be_reached_is_named_without_the_password(server, capsys):
    server.plan = [("connect", "")]
    with pytest.raises(ConnectionError) as error:
        Ledger(PLACE)
    assert str(error.value) == "the ledger at postgresql://ledger@db.example/work?schema=brillq_ledger cannot be reached: connection refused"
    server.plan = [("connect", "")]
    assert main(["--db", PLACE, "pending"]) == 2
    said = capsys.readouterr()
    assert said.out == "" and "cannot be reached: connection refused" in said.err and "secret" not in said.err


def test_the_command_line_works_with_an_address_and_makes_no_ledger_by_mistake(server, capsys, tmp_path):
    assert main(["--db", PLACE, "pending"]) == 2
    assert "there is no ledger at postgresql://ledger@db.example/work?schema=brillq_ledger" in capsys.readouterr().err
    assert not [statement for statement in server.said if "CREATE" in statement]
    policy = tmp_path / "policy.json"
    policy.write_text('{"rules": [{"decision": "allow", "action": "pay"}]}', encoding="utf-8")
    assert main(["--db", PLACE, "set-policy", str(policy)]) == 0
    with Ledger(PLACE) as ledger:
        ledger.propose("send", {"to": "anna"})
    assert main(["--db", PLACE, "pending"]) == 0
    assert "agent: send" in capsys.readouterr().out
    assert main(["--db", PLACE, "verify"]) == 0


def test_without_the_driver_it_says_what_to_install(monkeypatch, capsys):
    with monkeypatch.context() as patch:  # the driver alone, without the library of PostgreSQL
        patch.setattr(store.importlib, "import_module", lambda name: fails(ImportError("no pq wrapper available"))())
        with pytest.raises(LedgerError, match="needs psycopg"):
            Ledger(PLACE)
    monkeypatch.setitem(sys.modules, "psycopg", None)
    with pytest.raises(LedgerError, match=r"needs psycopg: pip install 'brillq-ledger\[postgres\]'"):
        Ledger(PLACE)
    assert main(["--db", PLACE, "pending"]) == 2
    assert "pip install 'brillq-ledger[postgres]'" in capsys.readouterr().err


def pays(ledger, number, during=lambda: None):
    return ledger.run("pay", {"invoice": number}, lambda act: during() or "paid", amount=number)


def test_a_connection_that_died_while_it_lay_idle_is_opened_again(server):
    ledger = Ledger(PLACE, ALLOW)
    server.plan = [("BEGIN", "cut")]
    assert pays(ledger, 1) == "paid" and len(server.connected) == 2
    ledger._store._conn.close()
    assert pays(ledger, 2) == "paid" and len(server.connected) == 3 and ledger.verify()[0]


def test_what_was_not_decided_to_the_end_was_not_decided(server):
    ledger, paid = Ledger(PLACE, ALLOW), []
    server.plan = [("INSERT INTO events", "cut")]
    with pytest.raises(ConnectionError, match="cannot be reached: server closed the connection unexpectedly"):
        pays(ledger, 1, lambda: paid.append(1))
    assert paid == [] and ledger.history() == [] and pays(ledger, 1) == "paid"


@pytest.mark.parametrize(("how", "left"), [("cut", 0), ("cut after it", 1), ("not stored", 0)])
def test_nothing_runs_when_the_answer_to_the_start_is_lost(server, how, left):
    ledger, paid = Ledger(PLACE, ALLOW), []
    server.plan = [("COMMIT", how)]
    with pytest.raises(OSError, match=r"cannot be reached|has not stored a transaction: ROLLBACK"):
        pays(ledger, 1, lambda: paid.append(1))
    assert paid == [] and len(ledger.history()) == left
    with pytest.raises(InDoubt) if left else contextlib.nullcontext():
        pays(ledger, 1, lambda: paid.append(1))
    assert len(paid) == 1 - left and ledger.verify()[0]


@pytest.mark.parametrize("how", ["cut", "cut after it", "not stored"])
def test_a_success_is_recorded_once_when_the_answer_to_it_is_lost(server, how):
    ledger = Ledger(PLACE, ALLOW)

    def during():
        server.plan = [("COMMIT", how), ("COMMIT", how)]

    assert pays(ledger, 1, during) == "paid"
    assert [event["event"] for event in ledger.events()] == ["proposed", "started", "succeeded"] and ledger.verify()[0]


def test_a_server_that_is_busy_for_too_long_is_an_error_and_no_lost_connection(server):
    ledger = Ledger(PLACE, ALLOW)
    server.plan = [("BEGIN", "refused")]
    with pytest.raises(server.Error, match="lock timeout"):
        pays(ledger, 1)
    assert len(server.connected) == 1 and pays(ledger, 1) == "paid"


# ---------------------------------------------------------------------------------------------- PostgreSQL itself

@pytest.fixture
def place_there():
    with schema_of_its_own() as place:
        yield place


def cut(ledger):
    """The server ends the connection of a ledger, as it does when it is restarted."""
    import psycopg

    with psycopg.connect(SERVER, autocommit=True) as server:
        process = ledger._store._conn.info.backend_pid
        server.execute("SELECT pg_terminate_backend(%s)", (process,))
        while server.execute("SELECT 1 FROM pg_stat_activity WHERE pid = %s", (process,)).fetchone():
            pass


@needs_server
def test_a_real_server_holds_the_same_history(place_there, tmp_path, monkeypatch):
    assert story(tmp_path / "ledger.db", monkeypatch) == story(place_there, monkeypatch)


@needs_server
@pytest.mark.parametrize(("name", "value"), [("PGCLIENTENCODING", "SQL_ASCII"), ("PGOPTIONS", "-c extra_float_digits=0")])
def test_settings_of_the_machine_or_the_server_change_nothing_in_the_history(place_there, tmp_path, monkeypatch, name, value):
    """With the first one the driver would read bytes instead of texts. With the second one the server would round the
    times, and verify() would take that for an edit."""
    monkeypatch.setenv(name, value)
    assert story(tmp_path / "ledger.db", monkeypatch) == story(place_there, monkeypatch)


@needs_server
def test_a_real_connection_is_cut_before_during_and_after_a_decision(place_there):
    ledger = Ledger(place_there, ALLOW)
    cut(ledger)
    assert pays(ledger, 1) == "paid"
    assert pays(ledger, 2, lambda: cut(ledger)) == "paid"
    ledger.policy = Policy([Rule("allow", when=lambda req: cut(ledger) is None)])
    with pytest.raises(ConnectionError, match="cannot be reached"):
        pays(ledger, 3)
    ledger.policy = ALLOW
    assert [action.status for action in ledger.history()] == [SUCCEEDED] * 2 and pays(ledger, 3) == "paid" and ledger.verify()[0]
    ledger.close()


@needs_server
def test_a_real_server_lets_one_transaction_at_a_time_decide(place_there):
    """A budget of ten payments, and twelve threads with connections of their own that all want five."""
    policy = Policy([Rule("allow")], [Budget(max_count=10, period="total")])
    Ledger(place_there, policy).close()
    barrier, paid = threading.Barrier(12), []

    def ask(number):
        with Ledger(place_there) as ledger:
            barrier.wait()
            for invoice in range(5):
                with contextlib.suppress(LedgerError):
                    ledger.run("pay", {"invoice": invoice}, lambda act: paid.append(act.args["invoice"]), key=f"{number % 6}-{invoice}")

    threads = [threading.Thread(target=ask, args=(number,)) for number in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    with Ledger(place_there) as ledger:
        assert len(paid) == 10 == len(ledger.history(status=SUCCEEDED)) and ledger.verify()[0]


@needs_server
def test_a_real_server_ends_the_wait_for_a_lock(place_there):
    import psycopg

    ledger = Ledger(place_there, ALLOW)
    ledger._store._write = ledger._store._write.replace("'30s'", "'50ms'")
    with psycopg.connect(SERVER) as other:
        other.execute(ledger._store._write.rpartition("; ")[2])
        with pytest.raises(psycopg.errors.LockNotAvailable):
            pays(ledger, 1)
        assert ledger.history() == []  # those who only read do not wait
    assert pays(ledger, 1) == "paid"
    ledger.close()


@needs_server
def test_a_real_server_ends_the_wait_of_a_hurried_transaction_at_its_deadline(place_there):
    import psycopg

    ledger = Ledger(place_there, ALLOW)
    with psycopg.connect(SERVER) as other:
        other.execute(ledger._store._write.rpartition("; ")[2])
        with pytest.raises(psycopg.errors.LockNotAvailable), ledger._store.hurried(time.monotonic() + 0.05):  # without it, half a minute
            pays(ledger, 1)
    assert pays(ledger, 1) == "paid" and "lock_timeout = '30s'" in ledger._store._write
    ledger.close()


@needs_server
def test_who_may_use_a_ledger_need_not_be_allowed_to_create_one(place_there):
    import psycopg

    Ledger(place_there, ALLOW).close()
    schema = place_there.rpartition("=")[2]
    role = f"{schema}_agent"
    with psycopg.connect(SERVER, autocommit=True) as server:
        server.execute(f"CREATE ROLE {role} LOGIN PASSWORD 'made-up'; GRANT USAGE ON SCHEMA {schema} TO {role}; "
                       f"GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA {schema} TO {role}")
        start, _, rest = place_there.partition("://")
        try:
            with Ledger(f"{start}://{role}:made-up@{rest.rpartition('@')[2]}") as ledger:
                assert pays(ledger, 1) == "paid" and ledger.verify()[0]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                Ledger(f"{start}://{role}:made-up@{rest.rpartition('@')[2]}_2")
        finally:
            server.execute(f"DROP OWNED BY {role}; DROP ROLE {role}")
