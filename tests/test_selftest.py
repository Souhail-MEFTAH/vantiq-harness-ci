# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Every self-test group as a pytest test.

The self-test runs on the standard library alone, because that is what a
vendored copy has: `python vq.py selftest`. This file only exposes the same
groups to pytest, so CI reports them one by one.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vantiq_harness import selftest  # noqa: E402


@pytest.mark.parametrize("label,fn", selftest.GROUPS, ids=[g[0] for g in selftest.GROUPS])
def test_group(label, fn):
    failed = [name for name, ok in selftest.run_group(fn) if not ok]
    assert not failed, "%d failing in %s:\n  %s" % (len(failed), label, "\n  ".join(failed))
