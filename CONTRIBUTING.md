# Contributing to brillQ Ledger

Problems, ideas, measurements and pull requests are welcome, in English or Polish.

## Tell us something

- **Something is wrong?** [Open an issue](https://github.com/brillQ-today/brillq-ledger/issues/new/choose) with the smallest example that shows it. A policy and the few calls that lead to the problem are enough; the history of a test ledger helps (`brillq-ledger export`).
- **A security problem?** Not in an issue, please: [SECURITY.md](SECURITY.md) says how.
- **You measured it on your own data?** There is a form for that. Results that make us look bad are as useful as good ones.
- **A larger change?** Open an issue first, so that we agree on the direction before you spend time on it.

## Good places to start

- **Examples for agent frameworks**: how the ledger wraps the tools of the framework you use.
- **Policies for common cases**: refunds, orders, messages to customers, changes to records.
- **A failure at an awkward moment** that neither the tests nor the scenarios in [`validation/failures.py`](validation/failures.py) cover.

## Set up

You need Python 3.10 or newer and git.

```bash
git clone https://github.com/brillQ-today/brillq-ledger
cd brillq-ledger
python -m venv .venv
source .venv/bin/activate                    # on Windows: .venv\Scripts\activate
python -m pip install --upgrade pip          # dependency groups need pip 25.1 or newer
python -m pip install -e . --group dev
```

## Check your change

```bash
python -m pytest                             # about 15 seconds
ruff check .                                 # style
mypy --strict src                            # types
```

```bash
python -m coverage run -m pytest             # lines and branches that no test reaches
python -m coverage combine
python -m coverage report
```

With the address of a PostgreSQL database the tests of the ledger run a second time with their ledgers there, each in a schema of its own that is removed afterwards:

```bash
python -m pip install -e ".[postgres]"
BRILLQ_LEDGER_POSTGRES=postgresql://postgres@localhost/postgres python -m pytest
```

GitHub runs the same checks for every pull request, on Linux with Python 3.10 to 3.15 and on Windows and macOS with Python 3.13, the tests with PostgreSQL 15 and 19 on Linux, and runs the library [together with the nine others](https://github.com/brillQ-today/brillQ-today/tree/main/integration). The share of lines and branches that the tests run has to stay at 99% or more; the [coverage page](https://github.com/brillQ-today/brillq-ledger/tree/coverage) shows every file.

## What we look for

- **A test that fails without your change**, with data that you made up or that may be published.
- **No dependencies.** The library uses the standard library only; PostgreSQL is an extra that is imported when somebody uses it. Tools for tests and style belong in the `dev` group of `pyproject.toml`.
- **Messages that a person can act on.** Wrong input gets one line that says what to do and exit code 2, not a traceback.
- **Honest figures.** A number in the README comes from a run that others can repeat, and it says on which data.
- **Plain words** in names, messages and documents.

## Where things are

| | |
|---|---|
| [`cli.py`](src/brillq_ledger/cli.py) | Command line interface for people who approve and audit agent actions |
| [`ledger.py`](src/brillq_ledger/ledger.py) | The ledger: records, decides, executes and audits the actions of agents |
| [`policy.py`](src/brillq_ledger/policy.py) | Policies: which actions run on their own, which need a person, which are refused |
| [`store.py`](src/brillq_ledger/store.py) | Where a ledger is kept: SQLite or PostgreSQL, and everything that differs between the two |
| [`visual.py`](src/brillq_ledger/visual.py) | The picture and the report of a ledger: every action, who decided, what was spent, and whether the history holds |
| [`validation/`](validation) | measurements on data made by others, and our own scenarios of crashes and failures |
| [`skills/`](skills) | the skill that teaches coding agents to use the library |
| [`tests/`](tests) | the tests; `test_console.py` and `test_report.py` are the same in every brillQ library |
| `_console.py`, `_stage.py` | terminal output and drawing, the same files in all ten brillQ libraries: please open an issue before you change them |

## Licence of contributions

What you contribute is published under the [Apache License 2.0](LICENSE), like the rest of the project (section 5 of the licence). Please send only work that you may give under it.
