# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Claude Code hooks: check what Claude writes through Vantiq VIA, as it writes it.

The doctrine of this harness is that a write reporting success proves nothing.
For a long time the only thing enforcing that was a paragraph in CLAUDE.md
asking Claude to check its work - an instruction, which Claude can skip. These
hooks make the check happen whether Claude remembers or not.

  post-tool-use   After every VIA upsert, insert, update or delete of VAIL: lint
                  the source Claude sent, read the resource back, and read back
                  the SERVICE it belongs to as well, because a procedure can
                  report clean while its service has stopped compiling (SC-44).
                  A compile error goes straight back to Claude. Lint findings go
                  back as context Claude can weigh, not as errors, because a
                  linter can be wrong and the compiler cannot.

  stop            At the end of a turn, re-check everything written in the
                  session, and refuse to finish while any of it does not
                  compile - twice at most, so a problem Claude cannot fix never
                  traps a session. Claude Code runs Stop at the end of EVERY
                  turn, so it re-reads only when something was written since
                  the last check that let the session end, and then in parallel.

READ-ONLY BY CONSTRUCTION. Nothing here writes to, deletes from or executes
anything in the namespace: it issues GETs, and tells Claude what it found. A
self-test holds that.

A failure of the hook itself - no connection, a rejected token, a timeout, a
bug - never blocks Claude. It is reported once per session as something that
could not be verified, which is the truth, and the session carries on.

Installed by `vq.py init` into the project's .claude/settings.local.json, as
`<python> tools/vharness/vq.py hook post-tool-use|stop`.
Disable without editing anything: set VQ_HOOKS=off.
"""
from __future__ import annotations

import functools
import io
import itertools
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.parse
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .client import (Client, VantiqError, describe_connection,
                    find_connection, find_connection_named, is_not_found,
                    vantiq_connection_names)

# A hook's answer: its exit status, what goes to stdout, what to stderr.
Result = Tuple[int, Optional[str], Optional[str]]
# What a VAIL write changed: kind, full name, its service, the source sent.
Target = Tuple[str, str, Optional[str], Optional[str]]
# How a hook gets a client: from the server's name and the project.
MakeClient = Callable[[Optional[str], str], Any]

# The linter is imported where a script is linted. Stop runs at the end of
# every turn, and most turns have nothing for it to do.

# VIA exposes generic tools rather than one per resource. Of 461 local
# sessions, every VAIL write went through one of these four, with the resource
# type in `resource` and the source in `instance.script` or `updates.script`.
WRITE_TOOLS = ("upsert", "insert", "update", "delete")
VAIL_KINDS = ("procedures", "rules", "services")

# VIA tools that change resources without naming them, so nothing can be read
# back. They are watched only to say so: silence after them read as "checked".
UNNAMED_TOOLS = ("restoreFromSnapshot",)

# The same rules check_namespace() skips for deployed source: there is no file
# path for a name to disagree with, and the package can live in serviceName.
SKIP_LINT = ("no-package", "name-mismatch", "no-signature")

READ_TIMEOUT = 10          # seconds per GET; the hook itself is allowed 30
MAX_STOP_BLOCKS = 2        # then report and let the session end
MAX_TRACKED = 60           # reads at Stop: each resource written, and each service
STOP_WORKERS = 6           # reads at once at Stop, each on its own kept connection
STOP_BUDGET = 80           # seconds; the Stop hook itself is allowed 120
STALE_DAYS = 7

STATE_ROOT = None          # tests point this somewhere disposable


# --------------------------------------------------------------- reading ---

def disabled(env: Mapping[str, str]) -> bool:
    """True when VQ_HOOKS turns the hooks off: off, 0, false or no."""
    return str(env.get("VQ_HOOKS", "")).strip().lower() in ("off", "0", "false", "no")


def parse_tool(tool_name: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """(server, tool) from mcp__<server>__<tool>, or (None, None)."""
    m = re.match(r"^mcp__(.+?)__(.+)$", tool_name or "")
    return (m.group(1), m.group(2)) if m else (None, None)


def kind_of(resource: Any) -> str:
    """VIA accepts `system.procedures` and `procedures` alike; REST wants the latter."""
    r = (resource or "").strip() if isinstance(resource, str) else ""
    return r[len("system."):] if r.startswith("system.") else r


def _json(text: Any) -> Any:
    """The JSON value text STARTS with, ignoring anything after it.

    VIA follows the record of an upsert with text of its own - "REMINDER:
    Procedure or rule upserted..." - as a second content block. Joined, the two
    are not JSON, and parsing them whole lost the record on every upsert in a
    live session (2026-10-26, test.vantiq.com 1.45.0-SNAPSHOT).
    """
    if not isinstance(text, str):
        return None
    try:
        return json.JSONDecoder().raw_decode(text.lstrip())[0]
    except ValueError:
        return None


def _record(response: Any) -> Optional[Dict[str, Any]]:
    """The stored record VIA returned, when there is one to read a name from.

    The shape reaching a hook is not pinned down anywhere, so every plausible
    one is handled: the record itself, its JSON text, MCP content blocks, or a
    wrapper holding those blocks. Anything else - including the "result exceeds
    maximum allowed tokens" text large writes come back as - yields None, and
    the name is taken from the tool input instead.
    """
    cand = response
    for _ in range(3):
        if isinstance(cand, str):
            cand = _json(cand)
        elif isinstance(cand, list):
            cand = _json("".join(b.get("text", "") for b in cand if isinstance(b, dict)))
        elif isinstance(cand, dict) and "name" not in cand and isinstance(cand.get("content"), list):
            cand = cand["content"]
        else:
            break
    return cand if isinstance(cand, dict) and isinstance(cand.get("name"), str) else None


def _package(script: Optional[str]) -> Optional[str]:
    m = re.search(r"^\s*package\s+([\w.]+)", script or "", re.M | re.I)
    return m.group(1) if m else None


_RULE = re.compile(r"^[ \t]*RULE\s+([\w.]+)", re.M | re.I)


def _declared(kind: str, script: Optional[str]) -> Optional[str]:
    """The name a script declares: `Svc.op` or `op` for a procedure, a rule's name."""
    from .lint import SIG
    pat = SIG if kind == "procedures" else _RULE if kind == "rules" else None
    m = pat.search(script or "") if pat else None
    return m.group(1) if m else None


def target(tool: str, tool_input: Dict[str, Any], tool_response: Any) -> Optional[Target]:
    """(kind, fqn, service, script) for a VAIL write this hook can identify, or None.

    Procedure names arrive in every form VIA accepts - `Service.op`, fully
    qualified, bare with the service in `serviceName`, or not at all, the
    server naming it from the script - so the qualified name is rebuilt from
    whatever is present, preferring the record VIA returned. An update
    addressed by a query rather than a name is not identifiable, and is
    skipped rather than guessed at.

    A procedure need not belong to a service. Its service is taken from the
    record, the input, or the script's header (`PROCEDURE Svc.op` is in one,
    `PROCEDURE op` is not), and guessed from the name only when none of those
    is there.
    """
    kind = kind_of(tool_input.get("resource"))
    if kind not in VAIL_KINDS:
        return None
    body = tool_input.get("instance") or tool_input.get("updates") or tool_input.get("object")
    body = body if isinstance(body, dict) else {}
    script = body.get("script") if isinstance(body.get("script"), str) else None
    rec = _record(tool_response) or {}
    package = _package(script)
    declared = _declared(kind, script)
    name = rec.get("name") or body.get("name") or tool_input.get("resourceId")
    if not name and declared and tool in ("upsert", "insert"):
        # The usual VIA write sends the script alone, and the server names the
        # resource from its header. A live session wrote two procedures this
        # way, and with the record lost too, the hook skipped both - one of
        # them a procedure that did not compile.
        name = declared
    if not isinstance(name, str) or not name.strip():
        return None
    name = name.strip()

    if kind != "procedures":
        if "." not in name and package:
            name = "%s.%s" % (package, name)
        return kind, name, None, script

    if "serviceName" in rec:
        service = rec.get("serviceName")
        if service:
            return kind, "%s.%s" % (service, name.split(".")[-1]), service, script
        return kind, ("%s.%s" % (package, name)) if package and "." not in name else name, \
            None, script
    service = body.get("serviceName")
    if service:
        return kind, "%s.%s" % (service, name.split(".")[-1]), service, script
    if declared and "." not in declared:
        short = name.split(".")[-1]
        return kind, ("%s.%s" % (package, short)) if package else name, None, script
    dots = name.count(".")
    if dots >= 2:
        return kind, name, name.rsplit(".", 1)[0], script
    if dots == 1:
        svc, op = name.split(".")
        if package:
            return kind, "%s.%s.%s" % (package, svc, op), "%s.%s" % (package, svc), script
        return kind, name, svc, script
    return kind, ("%s.%s" % (package, name)) if package else name, None, script


def read_errors(client: Client, kind: str, fqn: str) -> Optional[List[Any]]:
    """vailErrors on one resource: a list (empty when clean), or None if not found.

    GET only. Anything but a readable 200 or a not-found is a VantiqError, so
    the caller reports "could not verify" rather than "clean".
    """
    path = "%s/%s" % (kind, urllib.parse.quote(fqn, safe=""))
    status, body = client.raw("GET", path)
    if is_not_found(status, body):
        return None
    if status != 200 or not isinstance(body, dict):
        raise VantiqError("GET %s answered %s" % (path, status or "nothing"))
    errs = body.get("vailErrors")
    return errs if errs else []


def in_parallel(jobs: Sequence[Callable[[], Any]],
                workers: int) -> List[Tuple[bool, Any]]:
    """Run the callables, at most `workers` at once: [(ok, result or exception)], in order.

    Threads, because each job waits on the network; the client gives each
    thread its own kept connection. An exception is handed back, not raised,
    so the caller decides what a failure means.
    """
    def one(job: Callable[[], Any]) -> Tuple[bool, Any]:
        try:
            return True, job()
        except Exception as exc:  # returned to the caller, which re-raises what it must
            return False, exc

    if workers <= 1 or len(jobs) <= 1:
        return [one(j) for j in jobs]
    import threading
    out: List[Any] = [None] * len(jobs)
    todo, lock = list(enumerate(jobs)), threading.Lock()

    def work() -> None:
        while True:
            with lock:
                if not todo:
                    return
                i, job = todo.pop(0)
            out[i] = one(job)

    threads = [threading.Thread(target=work, daemon=True)
               for _ in range(min(workers, len(jobs)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def describe_errors(errs: Any, limit: int = 5) -> List[str]:
    """Up to `limit` vailErrors as readable lines, with the line and column
    when the compiler reported one.
    """
    items = errs if isinstance(errs, list) else [errs]
    out = []
    for e in items[:limit]:
        if isinstance(e, dict):
            inner: Dict[str, Any] = e["error"] if isinstance(e.get("error"), dict) else e
            msg = inner.get("message") or json.dumps(inner)[:200]
            pos = (e.get("location") or {}).get("startPosition") or {}
            where = " (line %s, column %s)" % (pos.get("line"), pos.get("column")) \
                if pos.get("line") else ""
            code = " [%s]" % inner["code"] if inner.get("code") else ""
            out.append("%s%s%s" % (msg, where, code))
        else:
            out.append(str(e)[:300])
    if len(items) > limit:
        out.append("... and %d more" % (len(items) - limit))
    return out


def client_for(server: Optional[str], project: str) -> Client:
    """A short-timeout client on the connection Claude actually wrote through."""
    try:
        conn = find_connection_named(server or "", project)
    except VantiqError:
        conn = find_connection(project)
    c = Client(server=conn["server"], token=conn["token"], timeout=READ_TIMEOUT)
    c.connection = dict((k, v) for k, v in conn.items() if k != "token")
    return c


# ----------------------------------------------------------------- state ---

def state_dir(session_id: Optional[str]) -> str:
    """This session's state directory, created on first use.

    The session id is reduced to letters, digits, `-` and `_`, so it cannot
    name a path outside the state root.
    """
    root = STATE_ROOT or os.path.join(tempfile.gettempdir(), "vharness-hooks")
    safe = re.sub(r"[^A-Za-z0-9_-]", "", session_id or "")[:80] or "no-session"
    path = os.path.join(root, safe)
    os.makedirs(path, exist_ok=True)
    return path


_WRITES = itertools.count()


def record_write(session_id: Optional[str], entry: Dict[str, Any]) -> None:
    """One file per write, so parallel tool calls never race on a shared file.

    Named by the time, the process and a count within the process. Time and
    process alone collided: on Windows before Python 3.13 the clock moves
    every 15.6 ms, two writes recorded by one process in the same tick took
    the same name, and the second replaced the first - a write dropped out of
    Stop's check. CI found it, on Windows with Python 3.10. Names still sort
    in the order the writes were made, and after those of the old form.
    """
    d = state_dir(session_id)
    name = "w-%d-%d-%06d.json" % (time.time_ns(), os.getpid(), next(_WRITES))
    tmp = os.path.join(d, name + ".tmp")
    with io.open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(entry))
    os.replace(tmp, os.path.join(d, name))


def written(session_id: Optional[str]) -> List[Dict[str, Any]]:
    """Every write this session recorded, for the Stop hook to re-check.
    An unreadable record is skipped rather than failing the hook.
    """
    d = state_dir(session_id)
    out = []
    for fn in sorted(os.listdir(d)):
        if fn.startswith("w-") and fn.endswith(".json"):
            try:
                with io.open(os.path.join(d, fn), encoding="utf-8") as fh:
                    out.append(json.load(fh))
            except (OSError, ValueError):
                continue
    return out


def token_namespace(session_id: Optional[str], server: Optional[str], project: str,
                    make_client: Optional[MakeClient] = None) -> Optional[str]:
    """The namespace a read-back reaches - the token's own - or None.

    Read off the server once per session (Client.namespace, one GET) and kept
    in the session's state, so a session of many writes pays for it once.
    """
    path = os.path.join(state_dir(session_id),
                        "ns-" + (re.sub(r"[^A-Za-z0-9_-]", "", server or "")[:40] or "default"))
    try:
        with io.open(path, encoding="utf-8") as fh:
            cached = fh.read().strip()
        if cached:
            return cached
    except OSError:
        pass
    try:
        ns = (make_client or client_for)(server, project).namespace()
    except (VantiqError, AttributeError):
        return None
    with io.open(path, "w", encoding="utf-8") as fh:
        fh.write(ns)
    return ns


def counter(session_id: Optional[str], name: str, bump: bool = False) -> int:
    """A per-session counter, read and optionally incremented.

    Used to report an infrastructure problem once per session rather than
    on every write, and to cap how many times Stop may block.
    """
    path = os.path.join(state_dir(session_id), name)
    try:
        with io.open(path, encoding="utf-8") as fh:
            n = int(fh.read().strip() or 0)
    except (OSError, ValueError):
        n = 0
    if bump:
        with io.open(path, "w", encoding="utf-8") as fh:
            fh.write(str(n + 1))
    return n


def sweep_stale() -> None:
    """Session folders older than STALE_DAYS are left by sessions long over."""
    root = STATE_ROOT or os.path.join(tempfile.gettempdir(), "vharness-hooks")
    if not os.path.isdir(root):
        return
    cutoff = time.time() - STALE_DAYS * 86400
    for fn in os.listdir(root):
        path = os.path.join(root, fn)
        try:
            if os.path.isdir(path) and os.path.getmtime(path) < cutoff:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            continue


# ----------------------------------------------------------------- hooks ---

def _context(text: str, user: Optional[str] = None) -> str:
    out: Dict[str, Any] = {"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                                  "additionalContext": text}}
    if user:
        out["systemMessage"] = user
    return json.dumps(out)


def post_tool_use(payload: Dict[str, Any], make_client: Optional[MakeClient] = None,
                  env: Optional[Mapping[str, str]] = None) -> Result:
    """Returns (exit_code, stdout, stderr)."""
    env = os.environ if env is None else env
    if disabled(env):
        return 0, None, None
    server, tool = parse_tool(payload.get("tool_name"))
    session = payload.get("session_id")
    if tool in UNNAMED_TOOLS:
        counter(session, "unnamed", bump=True)
        return 0, _context(
            "vantiq-harness did not check this %s: it changes resources without naming "
            "them, so nothing could be read back. Before building on it, run `python "
            "tools/vharness/vq.py health .` for the package's compile state at procedure "
            "and service level." % tool), None
    if tool not in WRITE_TOOLS:
        return 0, None, None
    tool_input = payload.get("tool_input") or {}
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    t = target(tool, tool_input, payload.get("tool_response"))
    if not t:
        kind = kind_of(tool_input.get("resource"))
        if kind not in VAIL_KINDS:
            return 0, None, None
        # A VAIL write this hook cannot tie to a resource. It returned nothing
        # here, and that silence is how a whole class of writes - the script
        # alone, named by the server - went unchecked in a real session while
        # looking checked.
        counter(session, "unidentified", bump=True)
        why = ("it was addressed by a query, not a name" if tool_input.get("qual")
               or tool_input.get("where") else "the hook could not tell which one it changed")
        return 0, _context(
            "vantiq-harness did not check this %s of %s: %s, so nothing was read back. "
            "Read what it changed back yourself - VIA's selectOne, looking at `vailErrors` "
            "on the resource and its service - before building on it." % (tool, kind, why)), None
    kind, fqn, service, script = t
    project = env.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd()

    # A VIA tool takes a `namespace` argument; REST reads only the namespace the
    # token belongs to, and rejects `?namespace=` (AR-F09). A write naming
    # another namespace cannot be read back. Reading the token's namespace instead would read a DIFFERENT
    # resource - in an author/consumer pair, the installed copy of the same name
    # - and report it clean while the write itself may be broken. A live run
    # found the token in one such workspace reading the consumer namespace.
    # Lint first: it needs no server, so it is worth reporting even for a
    # write that cannot be read back.
    lint_notes = []
    if script and tool != "delete":
        from .lint import check_text
        for f in check_text(script):
            if f.rule in SKIP_LINT:
                continue
            note = " [note %s]" % f.note if f.note else ""
            lint_notes.append("line %d, %s%s: %s" % (f.line, f.rule, note, f.message))

    named = tool_input.get("namespace")
    if isinstance(named, str) and named.strip():
        reachable = token_namespace(session, server, project, make_client=make_client)
        if reachable != named.strip():
            counter(session, "elsewhere", bump=True)
            why = ("a read-back only reaches `%s`, the namespace its token belongs to"
                   % reachable) if reachable else \
                "the namespace its token reads could not be determined"
            first = counter(session, "elsewhere") == 1
            text = ("vantiq-harness could not check this write: it named namespace `%s`, "
                    "and %s. Nothing was read back. Read %s back yourself in `%s` - VIA's "
                    "selectOne with the same namespace argument - before building on it."
                    % (named.strip(), why, fqn, named.strip()))
            if lint_notes:
                text += "\nLint on the source you sent:\n  " + "\n  ".join(lint_notes)
            return 0, _context(
                text, user=("vantiq-harness cannot check VIA writes to another namespace "
                            "(reported once per session)") if first else None), None

    record_write(session, {"server": server, "kind": kind, "fqn": fqn,
                           "service": service, "deleted": tool == "delete"})

    problems, unverified, via = [], [], "?"
    try:
        client = (make_client or client_for)(server, project)
        conn = getattr(client, "connection", None)
        via = describe_connection(conn).split("\n")[0] if conn else client.server
        # The resource and its service are read at the same time. One after the
        # other, each on a new connection, they were 1.5 s of the 1.8 s this
        # hook added to every write.
        reads = ([("written", kind, fqn)] if tool != "delete" else []) + \
                ([("its service", "services", service)]
                 if service and kind == "procedures" else [])
        found = in_parallel([functools.partial(read_errors, client, r[1], r[2])
                             for r in reads], len(reads))
        for (role, _k, _name), (ok, errs) in zip(reads, found):
            if not ok:
                raise errs      # a VantiqError is handled below; anything else is a bug
            if role == "its service":
                if errs:
                    problems.append(("its service %s" % service, errs))
            elif errs is None:
                unverified.append("%s %s was not found on read-back, so it could not be "
                                  "checked; if it was written under another name, check "
                                  "that one yourself" % (kind[:-1], fqn))
            elif errs:
                problems.append(("%s %s" % (kind[:-1], fqn), errs))
    except VantiqError as exc:
        reason = str(exc)
        if counter(session, "infra-warned"):
            if lint_notes:
                return 0, _context("vantiq-harness lint on %s:\n  %s"
                                   % (fqn, "\n  ".join(lint_notes))), None
            return 0, None, None
        counter(session, "infra-warned", bump=True)
        text = ("vantiq-harness could not read back %s to check that it compiles: %s. "
                "The write was not verified - check it yourself before building on it."
                % (fqn, reason))
        if lint_notes:
            text += "\nLint on the source you sent:\n  " + "\n  ".join(lint_notes)
        return 0, _context(text, user="vantiq-harness could not verify VIA writes: %s "
                                      "(reported once per session)" % reason), None

    if problems:
        lines = ["vantiq-harness: the VIA %s reported success, and it does not compile."
                 % tool]
        for label, errs in problems:
            lines.append("  %s:" % label)
            lines.extend("    - %s" % m for m in describe_errors(errs))
        if any(label.startswith("its service") for label, _e in problems):
            lines.append("  A procedure can read clean while its service is broken - an "
                         "interface out of step with the procedures is the usual cause.")
        if lint_notes:
            lines.append("  Lint on the source you sent, which may explain it:")
            lines.extend("    - %s" % n for n in lint_notes)
        lines.append("  Fix this before building on it. Read back through %s." % via)
        return 2, None, "\n".join(lines) + "\n"

    notes = []
    if lint_notes:
        notes.append("vantiq-harness lint on %s - these compiled, but each is a trap that "
                     "has cost someone time; weigh them:\n  %s"
                     % (fqn, "\n  ".join(lint_notes)))
    notes.extend(unverified)
    if notes:
        return 0, _context("\n".join(notes)), None
    return 0, None, None


def last_write(session_id: Optional[str]) -> str:
    """The newest write record's file name, or "". Names sort by when they were made."""
    names = [fn for fn in os.listdir(state_dir(session_id))
             if fn.startswith("w-") and fn.endswith(".json")]
    return max(names) if names else ""


def _mark(session_id: Optional[str], value: Optional[str] = None) -> Optional[str]:
    """Read, or with `value` set, the point a check that let the session end reached."""
    path = os.path.join(state_dir(session_id), "checked-through")
    if value is not None:
        with io.open(path, "w", encoding="utf-8") as fh:
            fh.write(value)
        return value
    try:
        with io.open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None


def stop(payload: Dict[str, Any], make_client: Optional[MakeClient] = None,
         env: Optional[Mapping[str, str]] = None) -> Result:
    """Returns (exit_code, stdout, stderr)."""
    env = os.environ if env is None else env
    if disabled(env):
        return 0, None, None
    session = payload.get("session_id")
    # Writes that could not be read back were never recorded: to another
    # namespace, not tied to a resource, or by a tool that names nothing. The
    # summary must not call the session's writes clean without saying so.
    elsewhere = counter(session, "elsewhere")
    unidentified = counter(session, "unidentified")
    unnamed = counter(session, "unnamed")
    reached = "%s|%d|%d|%d" % (last_write(session), elsewhere, unidentified, unnamed)
    if _mark(session) == reached:
        # Nothing written since a check that let the session end, so the answer
        # cannot have changed. Stop runs at the end of every turn, and
        # re-reading everything each time cost 16 s a turn once a session had
        # written twenty procedures.
        return 0, None, None
    entries = written(session)
    sweep_stale()
    notes = []
    if elsewhere:
        notes.append("%d write(s) named another namespace and could not be checked."
                     % elsewhere)
    if unidentified:
        notes.append("%d VAIL write(s) could not be tied to a resource and were not checked."
                     % unidentified)
    if unnamed:
        notes.append("%d restore(s) from a snapshot changed resources that could not be "
                     "listed, and were not read back." % unnamed)
    unreached = (" " + " ".join(notes)) if notes else ""
    if not entries:
        if notes:
            _mark(session, reached)
            return 0, json.dumps({"systemMessage": "vantiq-harness: nothing this session "
                                  "wrote through VIA could be read back." + unreached}), None
        return 0, None, None
    project = env.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd()

    # What is still there: a write, unless a later delete removed it.
    live = {}
    for e in entries:
        live[(e.get("server"), e.get("kind"), e.get("fqn"))] = not e.get("deleted")
    # Newest first, each resource followed by its service. When the cap cuts
    # the check short, what it leaves out is the oldest. It read oldest first,
    # so the writes it left out were the newest - the likeliest to be broken -
    # and, the order being fixed, the same ones at every turn.
    order, seen = [], set()
    for e in reversed(entries):
        key = (e.get("server"), e.get("kind"), e.get("fqn"))
        svc = (e.get("server"), "services", e.get("service"))
        for k, wanted in ((key, live.get(key)), (svc, bool(e.get("service")))):
            if wanted and k not in seen:
                seen.add(k)
                order.append(k)

    deadline, checked, problems = time.time() + STOP_BUDGET, 0, []
    late = object()

    def read(client: Client, kind: str, fqn: str) -> Any:
        return late if time.time() > deadline else read_errors(client, kind, fqn)

    try:
        clients = {}
        for server, _kind, _fqn in order:
            if server not in clients:
                clients[server] = (make_client or client_for)(server, project)
        todo = [(clients[server], kind, fqn) for server, kind, fqn in order]
        skipped = max(0, len(todo) - MAX_TRACKED)
        todo = todo[:MAX_TRACKED]
        # In parallel: one after the other, on a new connection each, twenty
        # procedures took 16 s.
        found = in_parallel([functools.partial(read, *t) for t in todo], STOP_WORKERS)
        for (_client, kind, fqn), (ok, errs) in zip(todo, found):
            if not ok:
                raise errs      # a VantiqError is handled below; anything else is a bug
            if errs is late:
                skipped += 1
                continue
            if errs is None and kind == "services":
                # A name taken for a service that is not one - a deleted
                # procedure's package, say. Nothing was read, so nothing is
                # reported clean on its account.
                continue
            checked += 1
            if errs:
                problems.append(("%s %s" % (kind[:-1], fqn), errs))
    except VantiqError as exc:
        return 0, json.dumps({"systemMessage":
                              "vantiq-harness could not check this session's VIA writes "
                              "before it ended: %s" % exc}), None

    tail = (" (%d more not checked this time)" % skipped) if skipped else ""
    # `checked` counts READS: each resource written, and each service it
    # belongs to. Reporting it as a number of writes said "2 VIA write(s)" for
    # a session that wrote one procedure, which a live run against
    # test.vantiq.com showed.
    if problems:
        if counter(session, "stop-blocks") >= MAX_STOP_BLOCKS:
            _mark(session, reached)
            return 0, json.dumps({"systemMessage":
                                  "vantiq-harness: %d of the resources this session wrote "
                                  "through VIA, or their services, still do not compile%s. "
                                  "Not blocking again.%s"
                                  % (len(problems), tail, unreached)}), None
        counter(session, "stop-blocks", bump=True)
        lines = ["vantiq-harness: before finishing, %d of the resources this session wrote "
                 "through VIA, or their services, do not compile:" % len(problems)]
        for label, errs in problems:
            lines.append("  %s:" % label)
            lines.extend("    - %s" % m for m in describe_errors(errs))
        lines.append("Fix them, or if an error was already there before this session and is "
                     "out of scope, say so plainly to the user and finish.")
        return 0, json.dumps({"decision": "block", "reason": "\n".join(lines)}), None

    if not checked and not skipped:
        # Everything written was deleted again, and none of it was in a
        # service: nothing is left to read, which is not the same as clean.
        _mark(session, reached)
        if notes:
            return 0, json.dumps({"systemMessage": "vantiq-harness: nothing this session "
                                  "wrote through VIA could be read back." + unreached}), None
        return 0, None, None
    if not skipped:
        # Only a COMPLETE check lets a later turn skip; one cut short is
        # repeated at the end of the next turn, and says what it left out.
        _mark(session, reached)
    whose = ("the VIA writes this session could read back"
             if notes else "this session's VIA writes")
    return 0, json.dumps({"systemMessage":
                          "vantiq-harness: %s and their services read back clean "
                          "(%d read%s)%s.%s"
                          % (whose, checked, "" if checked == 1 else "s", tail, unreached)}), None


# --------------------------------------------------------------- install ---

def _js_escape(name: str) -> str:
    return re.sub(r"([.^$*+?()\[\]{}|\\/])", r"\\\1", name)


def matcher(names: Optional[Iterable[str]] = None) -> str:
    """Anchored, for the VIA write tools on every Vantiq connection known here.

    Named connections are listed so a VIA server called something without
    "vantiq" in it still matches; the pattern also covers any server that does
    have it, so a connection added later is caught without re-running init.
    The hook re-checks the server itself, so a loose match costs a no-op.
    """
    alts = sorted(set(_js_escape(n) for n in (names or []) if n)) + [".*[Vv]antiq.*"]
    return "^mcp__(?:%s)__(?:%s)$" % ("|".join(alts), "|".join(WRITE_TOOLS + UNNAMED_TOOLS))


def _is_ours(hook: Dict[str, Any]) -> bool:
    """True for an entry this harness installed, in either form it has used.

    Current: `<python> .../tools/vharness/vq.py hook <mode>`. Before the package
    layout: `<python> .../tools/vharness/hooks.py <mode>`. Recognising both is
    what lets an upgrade REPLACE the old entries instead of running two sets.
    """
    args = [str(a).replace("\\", "/") for a in (hook.get("args") or [])]
    if any(a.endswith("vharness/hooks.py") for a in args):
        return True
    return len(args) >= 2 and args[0].endswith("vharness/vq.py") and args[1] == "hook"


def install(project: str, remove: bool = False, python: Optional[str] = None,
            names: Optional[Iterable[str]] = None) -> str:
    """Merge the hooks into <project>/.claude/settings.local.json. Returns the path.

    settings.local.json, not settings.json: the command is this machine's
    Python by absolute path, which means nothing on a colleague's machine, and
    it is the per-developer file Claude Code keeps out of version control.

    Exec form - `command` plus `args` - so no shell parses the paths. A OneDrive
    folder has spaces in it, and the same command string is read by bash,
    PowerShell or cmd depending on the machine. With `args` it is none of them.

    Merges: everything else in the file, including other hooks, is kept.
    Re-running replaces this harness's entries rather than adding a second set.
    A file that is not valid JSON is refused, never overwritten.
    """
    project = os.path.abspath(project)
    path = os.path.join(project, ".claude", "settings.local.json")
    settings: Dict[str, Any] = {}
    if os.path.exists(path):
        with io.open(path, encoding="utf-8") as fh:
            raw = fh.read()
        if raw.strip():
            try:
                loaded = json.loads(raw)
            except ValueError as exc:
                raise VantiqError("%s is not valid JSON (%s); not touching it" % (path, exc))
            # Valid JSON that is not an object - a list - crashed `init` with an
            # AttributeError. Found by type-checking this function.
            if not isinstance(loaded, dict):
                raise VantiqError("%s is not a JSON object; not touching it" % path)
            settings = loaded
    hooks: Dict[str, Any] = settings["hooks"] if isinstance(settings.get("hooks"), dict) else {}

    for event in ("PostToolUse", "Stop"):
        kept = []
        for group in hooks.get(event) or []:
            rest = [h for h in (group.get("hooks") or []) if not _is_ours(h)]
            if rest:
                kept.append(dict(group, hooks=rest))
        hooks[event] = kept

    if not remove:
        py = (python or sys.executable).replace("\\", "/")
        script = os.path.join(project, "tools", "vharness", "vq.py").replace("\\", "/")
        if names is None:
            names = vantiq_connection_names(project)
        hooks["PostToolUse"].append({
            "matcher": matcher(names),
            "hooks": [{"type": "command", "command": py,
                       "args": [script, "hook", "post-tool-use"], "timeout": 30,
                       "statusMessage": "vantiq-harness: reading back the VIA write"}]})
        hooks["Stop"].append({
            "hooks": [{"type": "command", "command": py,
                       "args": [script, "hook", "stop"], "timeout": 120,
                       "statusMessage": "vantiq-harness: checking this session's VIA "
                                        "writes compile"}]})

    hooks = dict((k, v) for k, v in hooks.items() if v)
    if hooks:
        settings["hooks"] = hooks
    else:
        settings.pop("hooks", None)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(settings, indent=2) + "\n")

    if os.path.isdir(os.path.join(project, ".git")):
        ignore = os.path.join(project, ".gitignore")
        entry = ".claude/settings.local.json"
        current = io.open(ignore, encoding="utf-8").read() if os.path.exists(ignore) else ""
        if entry not in current.split("\n"):
            with io.open(ignore, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(("" if not current or current.endswith("\n") else "\n") + entry + "\n")
    return path


# ------------------------------------------------------------------ main ---

def shape(value: Any, depth: int = 0) -> Any:
    """What a value is made of, never what it says: field names, types, lengths.

    A hook that says nothing is hard to diagnose from outside. The first real
    session's skipped writes took a full transcript to explain; the shape of
    the payload - a script and no name, a record followed by a second text
    block - says it in one line, with nothing in it worth redacting.
    """
    if depth > 8:
        return "..."
    if isinstance(value, dict):
        return dict((str(k)[:40], shape(v, depth + 1)) for k, v in sorted(value.items())[:40])
    if isinstance(value, list):
        return ["list of %d" % len(value)] + [shape(v, depth + 1) for v in value[:5]]
    if isinstance(value, str):
        return "str(%d)" % len(value)
    return None if value is None else type(value).__name__


def _log(mode: str, payload: Dict[str, Any], code: int, out: Optional[str],
         err: Optional[str], started: float, crashed: Optional[str] = None) -> None:
    """One line per hook run in VQ_HOOKS_LOG, if it is set. Never a value.

    The tool name is kept - it says which tool fired - and nothing else is: a
    payload carries source code, records and, in a tool's response, whatever
    the server sent back.
    """
    path = os.environ.get("VQ_HOOKS_LOG")
    if not path:
        return
    try:
        said = "nothing"
        if crashed:
            said = "crashed: %s" % crashed
        elif out:
            doc = _json(out) or {}
            said = "block" if doc.get("decision") == "block" else \
                "context" if (doc.get("hookSpecificOutput") or {}).get("additionalContext") \
                else "systemMessage" if doc.get("systemMessage") else "output"
        elif err:
            said = "stderr"
        rest = dict((k, v) for k, v in payload.items() if k not in ("tool_name", "session_id"))
        line = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "mode": mode,
                "tool": payload.get("tool_name"), "exit": code, "said": said,
                "ms": int((time.time() - started) * 1000), "payload": shape(rest)}
        with io.open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, sort_keys=True) + "\n")
    except Exception:  # a log must never be why a hook failed
        pass


def main(argv: Sequence[str]) -> int:
    """Entry point for `vq.py hook <mode>`: hook JSON on stdin, the handler's
    output on stdout and stderr, its exit code returned.

    A failure of the hook itself exits 1, which Claude Code shows and does
    not treat as blocking: a broken hook must never wedge a session.
    """
    mode = argv[1] if len(argv) > 1 else ""
    handler = {"post-tool-use": post_tool_use, "stop": stop}.get(mode)
    if handler is None:
        sys.stderr.write("usage: vq.py hook post-tool-use|stop  (reads the hook JSON on stdin)\n")
        return 1
    raw = sys.stdin.buffer.read() if hasattr(sys.stdin, "buffer") else sys.stdin.read()
    payload = _json(raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw)
    if not isinstance(payload, dict):
        return 0
    started = time.time()
    try:
        code, out, err = handler(payload)
    except Exception as exc:  # a bug in a hook must never wedge a session
        _log(mode, payload, 1, None, None, started, crashed=type(exc).__name__)
        err_text = "vantiq-harness hook failed and did not check anything: %s\n" % exc
        sys.stderr.buffer.write(err_text.encode("utf-8", "replace")) \
            if hasattr(sys.stderr, "buffer") else sys.stderr.write(err_text)
        return 1
    _log(mode, payload, code, out, err, started)
    if out:
        sys.stdout.write(out)
    if err:
        if hasattr(sys.stderr, "buffer"):
            sys.stderr.buffer.write(err.encode("utf-8", "replace"))
        else:
            sys.stderr.write(err)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
