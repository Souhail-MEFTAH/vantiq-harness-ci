# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""`python -m vantiq_harness <command>`."""
import sys

from .cli import main

sys.exit(main(sys.argv[1:]))
