# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""The hooks inside a real Claude Code session, end to end. This WRITES.

    python maintainers/hook_trial.py --project <folder> --write [--lock DIR]
                                     [--claude PATH]

A Claude Code session is started headless (`claude -p`) in a new project set
up by `vq.py init`, with `<folder>`'s .mcp.json copied in. Claude is asked to
write, through VIA, a procedure that does not compile - the script alone,
the way a session usually writes, which the server names from its header -
and then to delete it. The trial checks:

  - the PostToolUse hook told Claude it does not compile, with where;
  - the hook's saved state recorded the write;
  - no credential reached the session's transcript or the hooks' state;
  - the procedure is gone afterwards.

The first such trial found that the hooks skipped exactly this write, which
every test against a stand-in server had passed.

Requirements: the Claude Code CLI, signed in. The copy of .mcp.json holds the
connection's token; it lives in a temporary folder that is deleted at the end,
whatever happened. The session's transcript stays in ~/.claude/projects, as
every session's does, and is checked for credentials before the trial ends.
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from live_check import Run, lock  # noqa: E402
from vantiq_harness.cli import _force_remove  # noqa: E402
from vantiq_harness.client import Client, find_connection, is_not_found  # noqa: E402
from vantiq_harness.credentials import TOKEN_SHAPE  # noqa: E402

PROMPT = """Using the `%(server)s` VIA server, without passing a namespace argument (load its tools with ToolSearch if they are deferred):
1. Upsert a procedure into system.procedures whose instance has ONLY a `script` field - no `name` - so the server names it from the script: package %(package)s, procedure %(name)s with no parameters, whose body is `var x = ((1)` followed by `return x`. It is meant not to compile: do not fix it.
2. Quote me, word for word, anything the vantiq-harness hooks said after that write.
3. Delete %(package)s.%(name)s, and quote what the hooks said.
"""

TOLD = "vantiq-harness: the VIA upsert reported success, and it does not compile."


def clean_env():
    """This process's environment without Claude Code's own variables.

    Run from inside a Claude Code session, they leak into the child and change
    it: CLAUDE_AGENT_SDK_MCP_NO_PREFIX strips the `mcp__` prefix from tool
    names, and the hooks' matcher then matches nothing.
    """
    return dict((k, v) for k, v in os.environ.items()
                if not k.startswith("CLAUDE") and k != "VQ_HOOKS")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--project", required=True, help="a folder with a .mcp.json VIA connection")
    ap.add_argument("--write", action="store_true",
                    help="required: the trial writes a procedure and deletes it")
    ap.add_argument("--lock", help="a lock directory to hold while writing")
    ap.add_argument("--claude", default="claude", help="the Claude Code CLI")
    ap.add_argument("--package", default="com.vantiq.harness.scratch")
    args = ap.parse_args(argv)
    if not args.write:
        raise SystemExit("the trial writes to the namespace; pass --write to run it")
    source = os.path.join(args.project, ".mcp.json")
    if not os.path.exists(source):
        raise SystemExit("no .mcp.json in %s to copy into the trial" % args.project)
    claude = shutil.which(args.claude)
    if not claude:
        raise SystemExit("no Claude Code CLI at %r; pass --claude" % args.claude)
    conn = find_connection(args.project)
    server, name = conn["name"], "hookTrial%d" % os.getpid()
    fqn = "%s.%s" % (args.package, name)
    c = Client(repo=args.project)

    run = Run()
    trial = tempfile.mkdtemp(prefix="vh-trial-")
    stream = os.path.join(trial, "stream.jsonl")
    project = os.path.join(trial, "project")
    os.makedirs(project)
    try:
        run.section("set up")
        p = subprocess.run([sys.executable, os.path.join(ROOT, "vq.py"), "init", project],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True)
        run.check("vq.py init set the project up", p.returncode == 0, p.stdout[-600:])
        shutil.copyfile(source, os.path.join(project, ".mcp.json"))
        control = bool(TOKEN_SHAPE.search(open(source, encoding="utf-8").read()))

        with lock(args.lock):
            run.section("a Claude Code session")
            tools = ["ToolSearch"] + ["mcp__%s__%s" % (server, t)
                                      for t in ("upsert", "delete", "select", "selectOne")]
            # The prompt goes on stdin. As an argument it was cut at its first
            # line break: on Windows the CLI is a .cmd file, and the shell that
            # runs it ends an argument there.
            with open(stream, "w", encoding="utf-8") as out:
                p = subprocess.run(
                    [claude, "-p", "--allowedTools"] + tools
                    + ["--max-turns", "20", "--output-format", "stream-json", "--verbose"],
                    input=PROMPT % {"server": server, "package": args.package, "name": name},
                    cwd=project, env=clean_env(), stdout=out, stderr=subprocess.STDOUT,
                    universal_newlines=True, encoding="utf-8", timeout=900)
            records = []
            for line in open(stream, encoding="utf-8", errors="replace"):
                try:
                    records.append(json.loads(line))
                except ValueError:
                    continue
            result = [r for r in records if r.get("type") == "result"]
            session = next((r.get("session_id") for r in reversed(records)
                            if r.get("session_id")), None)
            run.check("the session ran (exit %s, session %s)" % (p.returncode, session),
                      p.returncode == 0 and session,
                      result[-1].get("result") if result else open(stream).read()[-600:])
            status, body = c.raw("GET", "procedures/" + urllib.parse.quote(fqn))
            if not is_not_found(status, body):
                c.raw("DELETE", "procedures/" + urllib.parse.quote(fqn))
            run.check("the procedure is gone afterwards", is_not_found(status, body),
                      "it was still there; deleted it")

        if not session:
            return 1
        run.section("what the hooks did")
        upserts = [b.get("input") for r in records
                   for b in ((r.get("message") or {}).get("content") or [])
                   if isinstance(b, dict) and b.get("type") == "tool_use"
                   and b.get("name") == "mcp__%s__upsert" % server]
        inst = [(u or {}).get("instance") or {} for u in upserts]
        run.check("Claude wrote the script alone, the shape under test",
                  any("script" in i and "name" not in i for i in inst), upserts)
        transcripts = glob.glob(os.path.join(os.path.expanduser("~"), ".claude", "projects",
                                             "*", session + ".jsonl"))
        transcript = open(transcripts[0], encoding="utf-8", errors="replace").read() \
            if transcripts else ""
        run.check("the hook told Claude it does not compile, with where",
                  TOLD in transcript and re.search(r"\(line \d+, column \d+\)", transcript),
                  "no hook message in %s" % (transcripts or "any transcript"))
        state = os.path.join(tempfile.gettempdir(), "vharness-hooks",
                             re.sub(r"[^A-Za-z0-9_-]", "", session))
        records_w = [json.load(open(os.path.join(state, f), encoding="utf-8"))
                     for f in sorted(os.listdir(state))
                     if f.startswith("w-")] if os.path.isdir(state) else []
        run.check("its state recorded the write (%d record(s))" % len(records_w),
                  any(w.get("fqn") == fqn and not w.get("deleted") for w in records_w),
                  records_w)

        run.section("credentials")
        saved = "".join(open(os.path.join(state, f), encoding="utf-8").read()
                        for f in os.listdir(state)) if os.path.isdir(state) else ""
        run.check("the scanner recognises the connection's token (the control)", control,
                  "it does not, so the next check proves nothing")
        run.check("no credential in the transcript, the stream or the hooks' state",
                  not TOKEN_SHAPE.search(transcript + saved
                                         + open(stream, encoding="utf-8",
                                                errors="replace").read()))
    finally:
        # `init` copied files that carry the checkout's read-only attribute,
        # and a quiet rmtree left the folder - with the token's copy - behind.
        if sys.version_info >= (3, 12):
            shutil.rmtree(trial, onexc=_force_remove)
        else:
            shutil.rmtree(trial, onerror=_force_remove)
        if os.path.exists(trial):
            run.check("the trial folder, with its copy of the token, is removed", False,
                      "REMOVE IT BY HAND: %s" % trial)
        else:
            print("\nremoved the trial folder, and the copy of .mcp.json in it")
    print("\n%d check(s), %d failed" % (len(run.results), run.failed()))
    return 1 if run.failed() else 0


if __name__ == "__main__":
    sys.exit(main())
