# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""What the hooks cost, measured against a real namespace. Reads only.

    python maintainers/bench_hooks.py --project <folder> [--runs 5]

Each hook is timed as Claude Code runs it: a fresh `python vq.py hook <mode>`
process, the payload on stdin, reading real procedures. Medians, after one
warm-up run. The figures in docs/hooks.md come from this.

The hooks' state goes to a temporary folder, removed at the end.
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vantiq_harness import client as client_mod, hooks  # noqa: E402
from vantiq_harness.client import Client  # noqa: E402

VQ = os.path.join(ROOT, "vq.py")


def ms(t0):
    return (time.perf_counter() - t0) * 1000


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--project", required=True,
                    help="a folder whose Claude Code configuration has a VIA connection")
    ap.add_argument("--runs", type=int, default=5, help="timed runs per figure")
    args = ap.parse_args(argv)

    state = tempfile.mkdtemp(prefix="vh-bench-")
    env = dict(os.environ, CLAUDE_PROJECT_DIR=args.project, TEMP=state, TMP=state,
               TMPDIR=state)
    env.pop("VQ_HOOKS", None)
    hooks.STATE_ROOT = os.path.join(state, "vharness-hooks")
    sessions = [0]

    def session():
        sessions[0] += 1
        return "bench-%d" % sessions[0]

    def median(fn, runs=args.runs):
        fn()
        return statistics.median(fn() for _ in range(runs))

    def hook(mode, payload):
        t0 = time.perf_counter()
        p = subprocess.run([sys.executable, VQ, "hook", mode], input=json.dumps(payload),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, env=env, cwd=args.project)
        took = ms(t0)
        if p.returncode not in (0, 2):
            raise SystemExit("the %s hook failed: %s" % (mode, p.stderr[-500:]))
        return took

    def bare(code):
        t0 = time.perf_counter()
        subprocess.run([sys.executable, "-c", code], cwd=ROOT)
        return ms(t0)

    try:
        c = Client(repo=args.project)
        rows = c.select_all("procedures", props=["name", "serviceName"])
        procs = sorted({"%s.%s" % (r["serviceName"], r["name"]): r["serviceName"]
                        for r in rows if r.get("serviceName")}.items())
        if len(procs) < 20:
            raise SystemExit("the namespace needs 20 procedures in services to measure; "
                             "it has %d" % len(procs))
        fqn, svc = procs[0]
        status, rec = c.call("GET", "procedures/" + urllib.parse.quote(fqn, safe=""))
        script = rec.get("script") or ""
        build = (c.build() or {}).get("buildVersion")
        print("against %s, build %s; sample %s\n" % (c.server, build, fqn))

        print("process start-up, the floor every hook pays")
        print("  python, nothing imported              %6.0f ms" % median(lambda: bare("pass")))
        print("  python + the hooks module             %6.0f ms"
              % median(lambda: bare("import vantiq_harness.hooks")))

        print("\nStop at the end of a turn, nothing written")
        print("  %6.0f ms" % median(lambda: hook("stop", {"session_id": session()})))

        print("\nPostToolUse, after one VIA write")
        print("  %6.0f ms" % median(lambda: hook("post-tool-use", {
            "session_id": session(), "tool_name": "mcp__vantiq__upsert",
            "tool_input": {"resource": "system.procedures",
                           "instance": {"name": fqn, "script": script}}})))

        opened = [0]
        real_open = client_mod._open

        def counting(parts, timeout):
            opened[0] += 1
            return real_open(parts, timeout)
        client_mod._open = counting
        try:
            fresh = hooks.client_for("vantiq", args.project)
            t0 = time.perf_counter()
            for f, _s in procs[:10]:
                fresh.raw("GET", "procedures/" + urllib.parse.quote(f, safe=""))
            took = ms(t0)
        finally:
            client_mod._open = real_open
        print("\n10 GETs through the client: %.0f ms, %.0f each, %d connection(s) opened%s"
              % (took, took / 10, opened[0],
                 " (through a proxy: not kept)" if fresh._proxied else ""))

        print("\nStop at the end of a turn that wrote N procedures")
        for n in (1, 5, 10, 20):
            def stop_n(n=n):
                s = session()
                for f, sv in procs[:n]:
                    hooks.record_write(s, {"server": "vantiq", "kind": "procedures",
                                           "fqn": f, "service": sv, "deleted": False})
                return hook("stop", {"session_id": s})
            print("  %2d procedures                        %6.0f ms"
                  % (n, median(stop_n, runs=max(3, args.runs // 2))))

        def quiet_turn():
            s = session()
            for f, sv in procs[:20]:
                hooks.record_write(s, {"server": "vantiq", "kind": "procedures", "fqn": f,
                                       "service": sv, "deleted": False})
            hook("stop", {"session_id": s})
            return hook("stop", {"session_id": s})
        print("\nStop at the end of a later turn that wrote nothing new (20 written)")
        print("  %6.0f ms" % median(quiet_turn, runs=max(3, args.runs // 2)))
    finally:
        shutil.rmtree(state, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
