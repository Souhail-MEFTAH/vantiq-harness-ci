# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Prove every rule catches its trap, and does not fire on the innocent case.

A linter whose rules are untested is worse than no linter: it reports
confidently and gets trusted. Each case is the real code that cost us
something, paired with the near-miss that must stay quiet.

Standard library only, because that is what a vendored copy has. One module
per area; GROUPS, below, is the run order.

Run: python vq.py selftest
"""
import os
import sys

from .case_assets import asset_cases
from .case_commands import cli_cases, command_cases, copy_cases
from .case_connections import client_cases, connection_cases, read_cases, transport_cases
from .case_console import ui_cases
from .case_hooks import (hook_failure_cases, hook_fire_cases, hook_install_cases,
                         hook_latency_cases, hook_name_cases, hook_namespace_cases,
                         hook_readback_cases, hook_stop_cases)
from .case_push import push_cases
from .case_rules import (_rule_results, blanking_cases, citation_cases, cross_file_case,
                         tree_cases)
from .case_schedules import ops_cases


# Every group, in run order. tests/test_selftest.py parametrizes over this, so a
# group added here is picked up by pytest and CI with no second list to update.
GROUPS = (
    ("rule cases", _rule_results),
    ("blanking", blanking_cases),
    ("cross-file", cross_file_case),
    ("citations", citation_cases),
    ("tree layouts", tree_cases),
    ("VIA connection", connection_cases),
    ("hooks: what fires", hook_fire_cases),
    ("hooks: another namespace", hook_namespace_cases),
    ("hooks: read-back", hook_readback_cases),
    ("hooks: names", hook_name_cases),
    ("hooks: failures", hook_failure_cases),
    ("hooks: Stop", hook_stop_cases),
    ("hooks: latency", hook_latency_cases),
    ("hooks: real client and install", hook_install_cases),
    ("push", push_cases),
    ("assets", asset_cases),
    ("copies", copy_cases),
    ("command line", cli_cases),
    ("commands", command_cases),
    ("REST traps", client_cases),
    ("client reads", read_cases),
    ("kept connections", transport_cases),
    ("scheduled events", ops_cases),
    ("console", ui_cases),
)


HOME_VARS = ("HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH")


def run_group(fn):
    """[(name, ok)] for one group. A group that raises is one failure.

    Without this, one group raising - a fixture that no longer matches, a
    regression that crashes instead of failing - aborted the whole run, and
    every group after it reported nothing at all.

    Each group runs with an empty home folder. The harness reads Claude Code's
    user configuration from there, and the tests of `init` and the hooks read
    the real one: on one machine they found the developer's own VIA servers,
    on CI none, and a test's result depended on whose machine it ran on.
    """
    import shutil
    import tempfile
    home = tempfile.mkdtemp(prefix="vh-home-")
    saved = dict((k, os.environ.get(k)) for k in HOME_VARS)
    os.environ.update({"HOME": home, "USERPROFILE": home})
    for k in ("HOMEDRIVE", "HOMEPATH"):
        os.environ.pop(k, None)
    try:
        return list(fn())
    except Exception as exc:  # reported, never swallowed
        return [("the group itself raised %s: %s" % (type(exc).__name__, exc), False)]
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(home, ignore_errors=True)


def main():
    """Run every group and print the results. Returns 1 if anything failed."""
    failures = 0
    for i, (label, fn) in enumerate(GROUPS):
        print("%s%s" % ("\n" if i else "", label))
        for name, ok in run_group(fn):
            if not ok:
                failures += 1
            print("  %s %s" % ("ok  " if ok else "FAIL", name))
    print("\n%d failure(s)" % failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
