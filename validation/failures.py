"""What becomes of an operation when something goes wrong: one scenario after the other, with real processes.

A service outside of every ledger writes each effect that it really has into a book. In every scenario an agent wants ten
operations done, each of them once. The first call for each one goes wrong, and the agent comes back. Then a person answers
the questions that are open, with the book at hand, and the agent comes back once more. At the end the book is counted.

    python validation/failures.py                          every system that can be measured here
    python validation/failures.py "brillQ Ledger" ...      only these

The scenarios and the service are our own work. PostgreSQL is measured when BRILLQ_LEDGER_POSTGRES holds the address of a
server. effect-ledger is the work of others: run.py starts it in the jail of jail.py, which needs the rights of root.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import resource
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
import uuid
import zipfile
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
OTHER = {"name": "effect-ledger", "url": "https://files.pythonhosted.org/packages/f3/e9/bdbfa4883cd2a09b9a169d3e3c17bd1a10b001ea7abc20e80e0532aaa38f/"
         "effect_ledger-0.1.2-py3-none-any.whl", "version": "0.1.2", "licence": "MIT",
         "sha256": "2f35ab127a82f107240fdc019fd3a67df77f6de7b9bf294ad5a7cf7b708f359e"}
OPERATIONS, LEASE, NOON = 10, 300.0, 1_799_064_000.0  # 4 January 2027, 12:00 UTC
SAME, NOTE, AGENT, BOTH = "the same words", "another note", "another agent", "another agent and another note"


class Declined(Exception):
    """The service has done nothing, and says so."""


# ---------------------------------------------------------------------------------------------- what goes wrong

@dataclass(frozen=True)
class Scenario:
    fate: str = "works"  # what becomes of the first call that the service gets for an operation
    words: str = SAME  # how the agent comes back
    at_first: int = 1  # so many processes ask at the same moment
    later: int = 1  # and so many when the agent comes back
    times: int = 3  # how often it comes back before a person looks
    in_a_row: int = 1  # how often each process asks, unless it gets its answer
    pause: float = 1.0  # what the clock does until the agent comes back for the first time
    memory: bool | int = False  # how long the service recognises a key
    always: bool = False  # the agent comes back even when it has got its answer


SCENARIOS = {
    "nothing goes wrong, and the agent asks again all the same": Scenario(always=True),
    "the process is killed before the effect": Scenario("killed before"),
    "the process is killed after the effect": Scenario("killed after"),
    "the process is killed after the success was recorded": Scenario("killed at the end"),
    "the confirmation is lost": Scenario("confirmation lost"),
    "time-out, and the service has done it": Scenario("time-out, done"),
    "time-out, and the service has not done it": Scenario("time-out, not done"),
    "the answer cannot be read": Scenario("unreadable"),
    "Ctrl+C after the effect": Scenario("Ctrl+C"),
    "the success cannot be recorded": Scenario("out of reach"),
    "the service declines at first, and says so": Scenario("declined"),
    "the confirmation is lost; another note each time": Scenario("confirmation lost", NOTE),
    "the confirmation is lost; another note, a hundred times": Scenario("confirmation lost", NOTE, times=1, in_a_row=100),
    "the confirmation is lost; another agent each time": Scenario("confirmation lost", AGENT),
    "killed after the effect; another agent, another note": Scenario("killed after", BOTH),
    "killed after the success was recorded; another note each time": Scenario("killed at the end", NOTE),
    "two processes at the same moment": Scenario(at_first=2),
    "ten processes at the same moment": Scenario(at_first=10),
    "ten agents at the same moment in their own words, the confirmation is lost": Scenario("confirmation lost", BOTH, at_first=10),
    "killed after the effect; ten processes come back at the same moment": Scenario("killed after", later=10, pause=LEASE),
    "the confirmation is lost; the agent comes back the next day": Scenario("confirmation lost", pause=86_400.0),
    "the confirmation is lost; the clock is set back by an hour": Scenario("confirmation lost", pause=-3600.0),
    "the lease runs out while the first process still works": Scenario("slow", pause=LEASE + 1),
    "killed after the effect; the service recognises the key": Scenario("killed after", memory=True),
    "the confirmation is lost; the service forgets a key after an hour": Scenario("confirmation lost", pause=7200.0, memory=3600),
}


class Service:
    """Does what it is asked, every time, and writes it down. Only the first call for an operation goes wrong."""

    def __init__(self, folder: Path, scenario: Scenario) -> None:
        self.book, self.time, self.gate, self.scenario = folder / "book", folder / "clock", folder / "gate", scenario
        self.book.touch()
        self.set(NOON)

    def now(self) -> float:
        return float(self.time.read_text())

    def set(self, moment: float) -> None:
        """Every process reads the same clock. It is replaced as a whole, so nobody reads half of it."""
        fresh = self.time.with_name(f"clock {uuid.uuid4().hex}")
        fresh.write_text(repr(moment))
        fresh.replace(self.time)

    def write(self, **line: Any) -> None:
        book = os.open(self.book, os.O_WRONLY | os.O_APPEND)
        os.write(book, (json.dumps(line) + "\n").encode())
        os.close(book)

    def lines(self, operation: str, kind: str) -> list[dict[str, Any]]:
        return [line for line in map(json.loads, self.book.read_text().splitlines()) if line["operation"] == operation and kind in line]

    def effects(self, operation: str) -> int:
        return len(self.lines(operation, "effect"))

    def recognises(self, operation: str, key: str) -> bool:
        memory = self.scenario.memory
        return bool(memory) and any(line["effect"] == key and (memory is True or self.now() <= line["at"] + memory)
                                    for line in self.lines(operation, "effect"))

    def call(self, operation: str, key: str) -> str:
        me = uuid.uuid4().hex
        self.write(operation=operation, call=me)
        fate = self.scenario.fate if self.lines(operation, "call")[0]["call"] == me else "works"
        time.sleep(0.02)  # so that others ask while it is at work
        if fate == "declined":
            raise Declined("the card was declined")
        if fate == "time-out, not done":
            raise TimeoutError("no answer in time")
        if fate == "killed before":
            os.kill(os.getpid(), signal.SIGKILL)
        if fate == "slow":
            wait_for(self.gate.exists)
        if not self.recognises(operation, key):
            self.write(operation=operation, effect=key, at=self.now())
        if fate == "killed after":
            os.kill(os.getpid(), signal.SIGKILL)
        if fate == "confirmation lost":
            raise ConnectionError("the connection was closed before the answer came")
        if fate == "time-out, done":
            raise TimeoutError("no answer in time")
        if fate == "unreadable":
            json.loads("<html>502 Bad Gateway</html>")
        if fate == "Ctrl+C":
            raise KeyboardInterrupt
        if fate == "out of reach":
            cut_off()
        return "done"


def wait_for(what: Callable[[], bool]) -> None:
    end = time.monotonic() + 60
    while not what():
        if time.monotonic() > end:
            raise AssertionError("nothing happened for a minute")
        time.sleep(0.005)


def cut_off() -> None:
    """From here on this process can neither write into a file nor keep or open a connection."""
    for number in range(3, 64):
        with suppress(OSError), socket.socket(fileno=os.dup(number)) as connection:
            connection.shutdown(socket.SHUT_RDWR)
    for limit in (resource.RLIMIT_FSIZE, resource.RLIMIT_NOFILE):
        resource.setrlimit(limit, (0, resource.getrlimit(limit)[1]))


# ---------------------------------------------------------------------------------------------- the systems

Ask = Callable[[str, int, str], bool]  # operation, amount and note; whether the agent got the answer that it is done


class Nothing:
    """No ledger. The agent calls the service again until it gets an answer."""

    def __init__(self, folder: Path, service: Service) -> None:
        self.folder, self.service = folder, service

    def tool(self, agent: str) -> Ask:
        def ask(operation: str, amount: int, note: str) -> bool:
            with suppress(Exception):
                return self.service.call(operation, operation) == "done"
            return False

        return ask

    def person(self) -> int:
        """Somebody answers the questions that are open. Returns how many there were."""
        return 0

    def close(self) -> None:
        pass


class WithLedger(Nothing):
    """brillQ Ledger as its README describes it, with the operation as the key."""

    key: str | None = "operation"
    hold = 0  # for how many seconds after a success the policy holds repeats back

    def __init__(self, folder: Path, service: Service) -> None:
        super().__init__(folder, service)
        self.place = str(folder / "ledger.db")

    def open(self) -> Any:
        import brillq_ledger.ledger as library  # here, because effect-ledger is measured where nothing of ours is in sight

        library.PATIENCE, library.PAUSES = 0.2, (0.05, 0.05)  # not ten seconds and half a minute, to save time
        return library.Ledger(self.place, library.Policy(default="allow", hold_repeats_within=self.hold), clock=self.service.now, lease=LEASE)

    def tool(self, agent: str) -> Ask:
        from brillq_ledger import LedgerError

        ledger = self.open()

        @ledger.guard(agent=agent, amount="amount", currency="EUR", key=self.key, idempotent=self.service.scenario.memory,
                      no_effect=Declined, retry_failed=True)
        def pay(operation: str, amount: int, note: str) -> str:
            return self.service.call(operation, ledger.running.key)

        def ask(operation: str, amount: int, note: str) -> bool:
            with suppress(LedgerError, Declined):
                return bool(pay(operation, amount, note) == "done")
            return False

        return ask

    def person(self) -> int:
        """What is in doubt is settled by the book. Of the requests that wait, the last one may run when nothing was done yet."""
        with self.open() as ledger:
            ledger.recover()
            doubts, waiting = ledger.history(status="unknown", limit=-1), ledger.pending()
            for action in doubts:
                done = self.service.effects(action.args["operation"]) > 0
                ledger.resolve(action.id, "succeeded" if done else "failed", by="anna", result="done" if done else None)
            last = {action.args["operation"]: action.id for action in waiting}
            for action in waiting:
                if last[action.args["operation"]] == action.id and not self.service.effects(action.args["operation"]):
                    ledger.approve(action.id, by="anna")
                else:
                    ledger.reject(action.id, by="anna", reason="done already, or asked for again")
            return len(doubts) + len(waiting)

    def close(self) -> None:
        with self.open() as ledger:
            ok, why = ledger.verify()
            if not ok:
                raise AssertionError(why)


class WithoutKey(WithLedger):
    """The same with a tool that names no key, so that every argument counts."""

    key = None


class HoldingRepeats(WithoutKey):
    """Without a key as well, and the policy holds repeats back for an hour."""

    hold = 3600


class InPostgres(WithLedger):
    """The same ledger on a server. Every scenario has a schema of its own."""

    def __init__(self, folder: Path, service: Service) -> None:
        super().__init__(folder, service)
        self.server, self.schema = os.environ["BRILLQ_LEDGER_POSTGRES"], f"failures_{uuid.uuid4().hex}"
        self.place = f"{self.server}{'&' if '?' in self.server else '?'}schema={self.schema}"

    def close(self) -> None:
        import psycopg

        super().close()
        with psycopg.connect(self.server) as connection:
            connection.execute(f"DROP SCHEMA {self.schema} CASCADE")


class InPostgresWithoutKey(InPostgres):
    key = None


class InPostgresHoldingRepeats(InPostgresWithoutKey):
    hold = 3600


class WithEffectLedger(Nothing):
    """effect-ledger as its README describes it. It asks the caller for the ID of every operation."""

    def open(self) -> Any:
        from effect_ledger import EffectExecutor

        return EffectExecutor(self.folder / "effects.sqlite", scope="accounts")

    def tool(self, agent: str) -> Ask:
        executor = self.open()

        def ask(operation: str, amount: int, note: str) -> bool:
            with suppress(Exception):  # another request under the same ID is an OperationConflict
                record = executor.execute(operation, "pay", {"operation": operation, "amount": amount, "note": note},
                                          lambda running: self.service.call(operation, running.provider_key))
                return bool(record.state == "completed" and record.result == "done")
            return False

        return ask

    def person(self) -> int:
        executor = self.open()
        open_ones = executor.unresolved(limit=1000)
        for record in open_ones:
            done = self.service.effects(record.operation_id) > 0
            executor.resolve(record.operation_id, expected_version=record.version, decision_id=uuid.uuid4().hex, workers_stopped=True,
                             reason="the book of the service", **(dict(action="complete", result="done") if done else dict(action="retry")))
        return len(open_ones)


SYSTEMS: dict[str, type[Nothing]] = {
    "no ledger": Nothing,
    "brillQ Ledger": WithLedger,
    "brillQ Ledger, without a key": WithoutKey,
    "brillQ Ledger, without a key, hold_repeats_within=3600": HoldingRepeats,
    "brillQ Ledger in PostgreSQL": InPostgres,
    "brillQ Ledger in PostgreSQL, without a key": InPostgresWithoutKey,
    "brillQ Ledger in PostgreSQL, without a key, hold_repeats_within=3600": InPostgresHoldingRepeats,
    "effect-ledger": WithEffectLedger,
}


# ---------------------------------------------------------------------------------------------- processes

class Processes:
    """Some processes that make themselves ready and then go on at the same moment."""

    def __init__(self, tasks: list[Callable[[], Callable[[], bool]]]) -> None:
        ready, go = os.pipe(), os.pipe()
        self.pids = [self._start(task, ready[1], go) for task in tasks]
        for _ in tasks:
            os.read(ready[0], 1)
        for end in (*ready, *go):
            os.close(end)

    def _start(self, task: Callable[[], Callable[[], bool]], ready: int, go: tuple[int, int]) -> int:
        pid = os.fork()
        if pid:
            return pid
        code = 3
        try:
            os.close(go[1])
            try:
                ask = task()
            finally:
                os.write(ready, b".")
            os.read(go[0], 1)  # nothing comes, but it ends when the parent closes the other side
            code = 0 if ask() else 1
        except KeyboardInterrupt:
            code = 1
        except BaseException:
            traceback.print_exc()
            sys.stderr.flush()
        finally:
            os._exit(code)

    def answers(self) -> list[bool]:
        """Wait until all have ended. True for each one that got the answer that the operation is done."""
        codes = [os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) for pid in self.pids]
        if {*codes} - {0, 1, -signal.SIGKILL}:
            raise AssertionError(f"processes ended with {codes}")
        return [code == 0 for code in codes]


def words(scenario: Scenario, number: int) -> tuple[str, str]:
    """Who asks for the operation for the so many-th time, and with which note."""
    return (f"buyer {number}" if scenario.words in (AGENT, BOTH) else "buyer",
            f"try {number}" if scenario.words in (NOTE, BOTH) else "as ordered")


def play(name: str, scenario: Scenario, folder: Path) -> dict[str, int]:
    """One scenario with one system."""
    service = Service(folder, scenario)
    system = SYSTEMS[name](folder, service)
    asked: Counter[str] = Counter()

    def start(operation: str, amount: int, processes: int = 1, in_a_row: int = 1) -> Processes:
        def task(first: int) -> Callable[[], Callable[[], bool]]:
            def ready() -> Callable[[], bool]:
                tool = system.tool(words(scenario, first)[0])

                def ask() -> bool:
                    answered = any(tool(operation, amount, words(scenario, number)[1]) for number in range(first, first + in_a_row))
                    if scenario.fate == "killed at the end" and not first:
                        os.kill(os.getpid(), signal.SIGKILL)  # before the agent has read its answer
                    return answered

                return ask

            return ready

        tasks = [task(asked[operation] + number * in_a_row) for number in range(processes)]
        asked[operation] += processes * in_a_row
        return Processes(tasks)

    operations = {f"INV-{number}": 40 + number for number in range(OPERATIONS)}
    answered = {}
    for operation, amount in operations.items():
        service.gate.unlink(missing_ok=True)
        first = start(operation, amount, scenario.at_first)
        if scenario.fate == "slow":
            wait_for(lambda operation=operation: bool(service.lines(operation, "call")))  # type: ignore[misc]
        else:
            answered[operation] = all(first.answers())
        for turn in range(scenario.times):
            if answered.get(operation) and not scenario.always:
                break
            service.set(service.now() + (200 if turn else scenario.pause))
            answered[operation] = all(start(operation, amount, scenario.later, scenario.in_a_row).answers())
        service.gate.touch()
        if scenario.fate == "slow":
            answered[operation] = all(first.answers())
    service.set(service.now() + LEASE + 1)
    questions = system.person()
    for operation, amount in operations.items():
        if not answered[operation] or scenario.always:
            asked[operation] -= 1  # in the words of the last time
            start(operation, amount).answers()
    questions += system.person()
    system.close()
    done = Counter(service.effects(operation) for operation in operations)
    return {"operations": len(operations), "done once": done[1], "done twice or more": sum(n for times, n in done.items() if times > 1),
            "never done": done[0], "questions to a person": questions}


def measure(name: str, folder: Path) -> dict[str, dict[str, int]]:
    """Every scenario with one system."""
    results = {}
    for number, (what, scenario) in enumerate(SCENARIOS.items()):
        place = folder / f"{uuid.uuid4().hex} {number}"
        place.mkdir(parents=True)
        results[what] = play(name, scenario, place)
    return results


# ---------------------------------------------------------------------------------------------- effect-ledger, in a jail

def can_jail() -> bool:
    return os.geteuid() == 0 or subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0


def in_a_jail(cache: Path) -> dict[str, dict[str, int]]:
    """Every scenario with effect-ledger, without network, as nobody, with nothing in sight but its own folder."""
    folder = cache / "effect-ledger"
    if not (folder / "effect_ledger").is_dir():
        with urllib.request.urlopen(OTHER["url"], timeout=60) as answer:
            wheel = answer.read()
        if hashlib.sha256(wheel).hexdigest() != OTHER["sha256"]:
            raise RuntimeError("the wheel of effect-ledger is not the one that was read before it was run")
        zipfile.ZipFile(io.BytesIO(wheel)).extractall(folder)
    shutil.copy(__file__, folder / "failures.py")
    done = subprocess.run([*([] if os.geteuid() == 0 else ["sudo", "-n"]), sys.executable, str(HERE / "jail.py"), str(folder), "600",
                           "python", "failures.py", "--json", "effect-ledger"], stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(done.stderr)
    return json.loads(done.stdout)["effect-ledger"]  # type: ignore[no-any-return]


def table(results: dict[str, dict[str, dict[str, int]]]) -> str:
    """For every system how many of the operations of a scenario were done twice or more, and how many questions it asked."""
    lines = [f"Failures: {OPERATIONS} operations in every scenario; done twice or more, never done, questions to a person"]
    for name, scenarios in results.items():
        doubled, asked = (sum(bool(row[what]) for row in scenarios.values()) for what in ("done twice or more", "questions to a person"))
        lines.append(f"  {name}: operations done twice or more in {doubled} of {len(scenarios)} scenarios, a person was asked in {asked}")
        lines += [f"    {what:76} {row['done twice or more']:3} {row['never done']:3} {row['questions to a person']:5}" for what, row in scenarios.items()]
    return "\n".join(lines)


if __name__ == "__main__":
    wanted = [name for name in sys.argv[1:] if name != "--json"] or [
        name for name in SYSTEMS if name != "effect-ledger" and ("BRILLQ_LEDGER_POSTGRES" in os.environ or "PostgreSQL" not in name)]
    with tempfile.TemporaryDirectory(dir="/dev/shm" if os.access("/dev/shm", os.W_OK) else None) as temporary:
        measured = {name: measure(name, Path(temporary)) for name in wanted}
    print(json.dumps(measured) if "--json" in sys.argv else table(measured))
