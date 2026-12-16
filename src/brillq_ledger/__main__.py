"""`python -m brillq_ledger` runs the same command line tool as `brillq-ledger`."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
