#!/usr/bin/env python3
"""invoice-helper の入口。使い方: python3 invoice.py --help"""
import sys

if sys.version_info < (3, 11):
    sys.exit("Python 3.11 以上が必要です")

sys.dont_write_bytecode = True

from receipts.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
