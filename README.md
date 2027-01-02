# Test coverage of brillQ Ledger

**100.0% of all lines and branches are run by the tests**: 2,296 of 2,296 lines and 716 of 716 branches.

- Commit: [`f0c42fa`](https://github.com/brillQ-today/brillq-ledger/commit/f0c42fa8bc35b571e2861ca6f3a9f36e18bfc26e)
- Test run: [number 53327194732](https://github.com/brillQ-today/brillq-ledger/actions/runs/53327194732)
- 10 runs counted together: Linux with Python 3.10 to 3.15 · Windows with Python 3.13 · macOS with Python 3.13

| File | Covered | Lines | Branches | Not reached |
|---|--:|--:|--:|---|
| [`brillq_ledger/__init__.py`](https://github.com/brillQ-today/brillq-ledger/blob/f0c42fa8bc35b571e2861ca6f3a9f36e18bfc26e/src/brillq_ledger/__init__.py) | 100.0% | 6 of 6 | 0 of 0 |  |
| [`brillq_ledger/__main__.py`](https://github.com/brillQ-today/brillq-ledger/blob/f0c42fa8bc35b571e2861ca6f3a9f36e18bfc26e/src/brillq_ledger/__main__.py) | 100.0% | 4 of 4 | 2 of 2 |  |
| [`brillq_ledger/_console.py`](https://github.com/brillQ-today/brillq-ledger/blob/f0c42fa8bc35b571e2861ca6f3a9f36e18bfc26e/src/brillq_ledger/_console.py) | 100.0% | 243 of 243 | 68 of 68 |  |
| [`brillq_ledger/_stage.py`](https://github.com/brillQ-today/brillq-ledger/blob/f0c42fa8bc35b571e2861ca6f3a9f36e18bfc26e/src/brillq_ledger/_stage.py) | 100.0% | 254 of 254 | 68 of 68 |  |
| [`brillq_ledger/cli.py`](https://github.com/brillQ-today/brillq-ledger/blob/f0c42fa8bc35b571e2861ca6f3a9f36e18bfc26e/src/brillq_ledger/cli.py) | 100.0% | 172 of 172 | 70 of 70 |  |
| [`brillq_ledger/demo.py`](https://github.com/brillQ-today/brillq-ledger/blob/f0c42fa8bc35b571e2861ca6f3a9f36e18bfc26e/src/brillq_ledger/demo.py) | 100.0% | 87 of 87 | 8 of 8 |  |
| [`brillq_ledger/ledger.py`](https://github.com/brillQ-today/brillq-ledger/blob/f0c42fa8bc35b571e2861ca6f3a9f36e18bfc26e/src/brillq_ledger/ledger.py) | 100.0% | 892 of 892 | 296 of 296 |  |
| [`brillq_ledger/policy.py`](https://github.com/brillQ-today/brillq-ledger/blob/f0c42fa8bc35b571e2861ca6f3a9f36e18bfc26e/src/brillq_ledger/policy.py) | 100.0% | 257 of 257 | 104 of 104 |  |
| [`brillq_ledger/store.py`](https://github.com/brillQ-today/brillq-ledger/blob/f0c42fa8bc35b571e2861ca6f3a9f36e18bfc26e/src/brillq_ledger/store.py) | 100.0% | 263 of 263 | 62 of 62 |  |
| [`brillq_ledger/visual.py`](https://github.com/brillQ-today/brillq-ledger/blob/f0c42fa8bc35b571e2861ca6f3a9f36e18bfc26e/src/brillq_ledger/visual.py) | 100.0% | 118 of 118 | 38 of 38 |  |

A branch is each way that a condition or a loop can go. The page is written by the [test workflow](https://github.com/brillQ-today/brillq-ledger/actions/workflows/ci.yml) after every push to `main`. The same measurement on your machine:

```bash
git clone https://github.com/brillQ-today/brillq-ledger && cd brillq-ledger
python -m pip install -e . --group test
python -m coverage run -m pytest
python -m coverage combine
python -m coverage report
```
