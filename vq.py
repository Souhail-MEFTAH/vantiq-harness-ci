#!/usr/bin/env python3
# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Run the Vantiq harness from a checkout or a vendored copy.

    python vq.py <command> [args]        `python vq.py help` lists them

Only the `vantiq_harness` package is importable from here, so nothing in a
vendored copy can shadow a module in the project it sits in.
"""
import os
import sys

if sys.version_info < (3, 9):
    sys.exit("vantiq-harness needs Python 3.9 or later; this is Python %d.%d"
             % sys.version_info[:2])

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from vantiq_harness.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
