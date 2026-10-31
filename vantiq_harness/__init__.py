# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Vantiq Harness: make Claude Code verify what it builds on Vantiq through VIA.

Run it as `python vq.py <command>` from a checkout or a vendored copy, or as
`python -m vantiq_harness <command>` when the package is installed.
"""

__version__ = "1.0.0.dev0"

# The oldest Python the harness is tested on. CI runs every supported version
# from this one up; the documentation claims nothing CI does not run.
MIN_PYTHON = (3, 10)
