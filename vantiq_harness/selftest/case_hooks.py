# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""The Claude Code hooks, against a fake VIA and a disposable settings folder.

Nothing here touches a real namespace. The fake records every method the
hooks use, which is how read-only is proven rather than promised: each
group that reads ends by checking that every read was a GET.
"""
import io
import json as _json
import os
import re as _re
import shutil
import sys
import tempfile

from .. import hooks
from ..client import VantiqError


SRC = "package com.acme\n\nPROCEDURE Svc.op(): Object\n\nreturn 1\n"
ERR = [{"error": {"code": "io.vantiq.vail.syntax.error", "message": "boom"},
        "location": {"startPosition": {"line": 8, "column": 42}}}]


class _Bench(object):
    """What every hook group needs: a disposable state root and project, a fake
    VIA that records every method it is sent, and the payload helpers. Each
    group makes its own, so no group depends on another having run.
    """

    def __init__(self):
        self.root = tempfile.mkdtemp()
        self.saved = hooks.STATE_ROOT
        hooks.STATE_ROOT = os.path.join(self.root, "state")
        self.methods = []
        self.env = {"CLAUDE_PROJECT_DIR": self.root}
        methods = self.methods

        class Fake(object):
            def __init__(self, errors=None, missing=(), fail=None):
                self.errors, self.missing, self.fail = errors or {}, set(missing), fail
                self.paths = []
                self.server = "https://dev.example"
                self.connection = {"name": "vantiq", "scope": "project",
                                   "host": "dev.example", "others": []}

            def raw(self, method, path, body=None, query=None, api=True):
                methods.append(method)
                self.paths.append(path)
                if self.fail:
                    raise VantiqError(self.fail)
                if path in self.missing:
                    return 400, [{"code": "io.vantiq.resource.not.found", "message": "m"}]
                return 200, {"name": path, "vailErrors": self.errors.get(path)}

        self.Fake = Fake

    @staticmethod
    def pay(tool, inp, resp=None, session="s1"):
        return {"session_id": session, "tool_name": "mcp__vantiq__" + tool,
                "tool_input": inp, "tool_response": resp}

    def run(self, fn, payload, fake=None, e=None):
        called = []

        def make(server, project):
            called.append(server)
            return fake or self.Fake()
        code, out, errtext = fn(payload, make_client=make, env=e or self.env)
        return code, out, errtext, called

    def read_only(self):
        """The group's closing check: everything it sent the fake was a GET."""
        return ("every call the hooks made here was a GET (read-only)",
                bool(self.methods) and set(self.methods) == {"GET"})

    def close(self):
        hooks.STATE_ROOT = self.saved
        shutil.rmtree(self.root, ignore_errors=True)


def hook_fire_cases():
    """What makes a hook check, and what does not."""
    b = _Bench()
    pay = b.pay
    run = b.run
    root = b.root
    src = SRC
    out = []
    try:
        # --- what fires, and what does not ---------------------------------
        c, o, e, called = run(hooks.post_tool_use,
                              pay("select", {"resource": "system.procedures"}))
        out.append(("a VIA read does not trigger a check", c == 0 and not o and not called))
        c, o, e, called = run(hooks.post_tool_use,
                              pay("upsert", {"resource": "system.types",
                                             "instance": {"name": "T"}}))
        out.append(("a write that carries no VAIL does not trigger a check",
                    c == 0 and not o and not called))
        c, o, e, called = run(hooks.post_tool_use,
                              pay("upsert", {"resource": "procedures",
                                             "instance": {"name": "Svc.op", "script": src}}),
                              e={"CLAUDE_PROJECT_DIR": root, "VQ_HOOKS": "off"})
        out.append(("VQ_HOOKS=off disables it completely", c == 0 and not o and not called))

        # A write the hook cannot check says so. It returned nothing, and that
        # silence is how script-only writes went unchecked while looking checked.
        def said(o):
            return ((_json.loads(o) if o else {}).get("hookSpecificOutput") or {}) \
                .get("additionalContext", "")
        c, o, e, called = run(hooks.post_tool_use,
                              pay("update", {"resource": "procedures", "qual": {"name": "op"},
                                             "updates": {"script": src}},
                                  session="unchecked"))
        out.append(("an update addressed by a query is reported to Claude as not checked",
                    c == 0 and "did not check this update of procedures" in said(o)
                    and "addressed by a query" in said(o) and not called))
        c, o, e, called = run(hooks.post_tool_use,
                              pay("restoreFromSnapshot", {"name": "before-demo"},
                                  session="unchecked"))
        out.append(("a restore from a snapshot is reported as not read back, with what to run",
                    c == 0 and "did not check this restoreFromSnapshot" in said(o)
                    and "vq.py health" in said(o) and not called))
        c, o, e, called = run(hooks.stop, {"session_id": "unchecked"})
        msg = (_json.loads(o) if o else {}).get("systemMessage", "")
        out.append(("and Stop counts both, instead of calling the session clean",
                    "1 VAIL write(s) could not be tied" in msg
                    and "1 restore(s) from a snapshot" in msg and "read back clean" not in msg))
        c, o, e, called = run(hooks.stop, {"session_id": "unchecked"})
        quiet = not o
        run(hooks.post_tool_use, pay("restoreFromSnapshot", {}, session="unchecked"))
        c, o, e, called = run(hooks.stop, {"session_id": "unchecked"})
        out.append(("said once, and again only when there is another",
                    quiet and "2 restore(s)" in (_json.loads(o) if o else {})
                    .get("systemMessage", "")))
        out.append(("and none of it read anything", not b.methods))
        return out
    finally:
        b.close()


def hook_namespace_cases():
    """A write to another namespace cannot be read back, and is not read in the wrong one."""
    b = _Bench()
    Fake = b.Fake
    pay = b.pay
    run = b.run
    methods = b.methods
    src = SRC
    out = []
    try:
        # --- a write to another namespace cannot be read back --------------
        # VIA tools take a `namespace` argument; REST reads the token's own
        # namespace only (AR-F09). Reading back there would read a DIFFERENT
        # resource - the installed copy, in an author/consumer pair - and call
        # it clean. A live run found exactly that pair.
        class Consumer(Fake):
            def namespace(self):
                methods.append("GET")
                return "consumer"

        fake = Consumer()
        c, o, e, called = run(hooks.post_tool_use,
                              pay("upsert", {"resource": "procedures", "namespace": "author",
                                             "instance": {"name": "Svc.op", "script": src}},
                                  session="elsewhere"), fake)
        said = (_json.loads(o) if o else {}).get("hookSpecificOutput", {}) \
            .get("additionalContext", "")
        out.append(("a write naming another namespace is not read back in the wrong one",
                    c == 0 and not fake.paths and "could not check this write" in said
                    and "`author`" in said and "`consumer`" in said))
        c, o, e, _ = run(hooks.stop, {"session_id": "elsewhere"}, Consumer())
        said = (_json.loads(o) if o else {}).get("systemMessage", "")
        out.append(("and Stop says so, instead of calling the session's writes clean",
                    "could not be checked" in said and "read back clean" not in said))
        fake = Consumer()
        c, o, e, called = run(hooks.post_tool_use,
                              pay("upsert", {"resource": "procedures", "namespace": "consumer",
                                             "instance": {"name": "Svc.op", "script": src}},
                                  session="same-ns"), fake)
        out.append(("a write naming the token's own namespace is read back as usual",
                    "procedures/com.acme.Svc.op" in fake.paths))
        # Lint needs no server, so a write that cannot be read back still gets it.
        fake = Consumer()
        looping = src.replace("return 1", "while (true) {\n    var x = 1\n}\nreturn 1")
        c, o, e, called = run(hooks.post_tool_use,
                              pay("upsert", {"resource": "procedures", "namespace": "author",
                                             "instance": {"name": "Svc.op", "script": looping}},
                                  session="elsewhere-lint"), fake)
        said = (_json.loads(o) if o else {}).get("hookSpecificOutput", {}) \
            .get("additionalContext", "")
        out.append(("and it still lints the source Claude sent",
                    "could not check this write" in said and "while-loop" in said))
        fake = Fake()       # no way to tell which namespace the token reads
        c, o, e, called = run(hooks.post_tool_use,
                              pay("upsert", {"resource": "procedures", "namespace": "author",
                                             "instance": {"name": "Svc.op", "script": src}},
                                  session="unknown-ns"), fake)
        said = (_json.loads(o) if o else {}).get("hookSpecificOutput", {}) \
            .get("additionalContext", "")
        out.append(("when the token's namespace is unknown, nothing is read back",
                    not fake.paths and "could not be determined" in said))
        out.append(b.read_only())
        return out
    finally:
        b.close()


def hook_readback_cases():
    """The resource and its service are both read back; lint is context, not an error."""
    b = _Bench()
    Fake = b.Fake
    pay = b.pay
    run = b.run
    src = SRC
    err = ERR
    out = []
    try:
        # --- the procedure and its SERVICE are both read back -------------
        fake = Fake()
        c, o, e, _ = run(hooks.post_tool_use,
                         pay("upsert", {"resource": "system.procedures",
                                        "instance": {"name": "Svc.op", "script": src}}), fake)
        out.append(("a clean write is silent and reads back procedure and service",
                    c == 0 and not o and not e and sorted(fake.paths) ==
                    ["procedures/com.acme.Svc.op", "services/com.acme.Svc"]))

        fake = Fake(errors={"procedures/com.acme.Svc.op": err})
        c, o, e, _ = run(hooks.post_tool_use,
                         pay("upsert", {"resource": "procedures",
                                        "instance": {"name": "Svc.op", "script": src}}), fake)
        out.append(("a compile error goes back to Claude (exit 2, on stderr)",
                    c == 2 and "boom" in (e or "") and "line 8" in (e or "")))

        fake = Fake(errors={"services/com.acme.Svc": err})
        c, o, e, _ = run(hooks.post_tool_use,
                         pay("upsert", {"resource": "procedures",
                                        "instance": {"name": "Svc.op", "script": src}}), fake)
        out.append(("a clean procedure in a broken service is still caught (SC-44)",
                    c == 2 and "its service" in (e or "")))

        # --- lint is context, not an error ---------------------------------
        trap = src.replace("return 1", "var i = 0\nwhile (i < 3) {\n    i = i + 1\n}\nreturn i")
        c, o, e, _ = run(hooks.post_tool_use,
                         pay("upsert", {"resource": "procedures",
                                        "instance": {"name": "Svc.op", "script": trap}}))
        ctx = (_json.loads(o).get("hookSpecificOutput") or {}).get("additionalContext", "") \
            if o else ""
        out.append(("a lint finding reaches Claude as context, cited, without blocking",
                    c == 0 and "while-loop" in ctx and "SC-A06" in ctx))
        out.append(b.read_only())
        return out
    finally:
        b.close()


def hook_name_cases():
    """Which resource a write changed, in every form VIA and a real session send it."""
    b = _Bench()
    Fake = b.Fake
    pay = b.pay
    run = b.run
    src = SRC
    err = ERR
    out = []
    try:
        # --- names arrive in every form VIA accepts -----------------------
        T = hooks.target
        out.append(("a fully qualified procedure name is used as given",
                    T("upsert", {"resource": "procedures", "instance":
                                 {"name": "com.acme.Svc.op"}}, None)[1:3]
                    == ("com.acme.Svc.op", "com.acme.Svc")))
        out.append(("serviceName in the body qualifies a short name",
                    T("insert", {"resource": "procedures", "instance":
                                 {"name": "op", "serviceName": "com.acme.Svc"}}, None)[1:3]
                    == ("com.acme.Svc.op", "com.acme.Svc")))
        blocks = [{"type": "text", "text": _json.dumps(
            {"name": "op", "serviceName": "com.acme.Svc", "vailErrors": None})}]
        out.append(("the record VIA returned is preferred, in content blocks",
                    T("upsert", {"resource": "procedures", "instance": {"name": "x"}},
                      blocks)[1] == "com.acme.Svc.op"))
        big = "Error: result (315,557 characters) exceeds maximum allowed tokens."
        out.append(("an oversized result falls back to the name in the input",
                    T("upsert", {"resource": "procedures", "instance":
                                 {"name": "Svc.op", "script": src}}, big)[1]
                    == "com.acme.Svc.op"))
        out.append(("an update addressed by id is identified",
                    T("update", {"resource": "system.procedures",
                                 "resourceId": "com.acme.Svc.op",
                                 "updates": {"script": src}}, None)[1] == "com.acme.Svc.op"))
        out.append(("an update addressed by a query is skipped, not guessed",
                    T("update", {"resource": "procedures", "qual": {"name": "op"},
                                 "updates": {"script": src}}, None) is None))

        # --- the shapes a real Claude Code session produced ------------------
        # test.vantiq.com, 1.45.0-SNAPSHOT, 2026-10-26. Claude sent the script
        # alone and the server named the procedure from it; VIA answered with
        # the record and then a REMINDER block of its own. The hook skipped
        # both writes, one of which did not compile, and called the session's
        # package a service.
        def named(*a):
            hit = T(*a)
            return hit[1:3] if hit else None

        plain = "package com.acme\n\nPROCEDURE plainOp()\nvar x = ((1)\nreturn x\n"
        script_only = {"resource": "system.procedures", "instance": {"script": plain}}
        record = {"type": "text", "text": _json.dumps(
            {"name": "com.acme.plainOp", "serviceName": None, "script": plain})}
        reminder = {"type": "text", "text": "REMINDER: Procedure or rule upserted. Before "
                    "reporting this task as complete you MUST (1) selectOne the procedure "
                    "and then its service to check vailErrors"}
        out.append(("a record followed by VIA's REMINDER block is still read",
                    named("upsert", script_only, [record, reminder])
                    == ("com.acme.plainOp", None)))
        out.append(("and so is the same text arriving as one string",
                    named("upsert", script_only, record["text"] + "\n" + reminder["text"])
                    == ("com.acme.plainOp", None)))
        out.append(("a script sent with no name is named from its header, as the server does",
                    named("upsert", script_only, None) == ("com.acme.plainOp", None)))
        out.append(("a record saying serviceName: null means no service, whatever the name",
                    named("upsert", {"resource": "procedures",
                                     "instance": {"name": "com.acme.plainOp"}},
                          [record, reminder]) == ("com.acme.plainOp", None)))
        out.append(("so does a header with no service in it, with no record",
                    named("upsert", {"resource": "procedures", "instance":
                                     {"name": "com.acme.plainOp", "script": plain}},
                          None) == ("com.acme.plainOp", None)))
        out.append(("and a service procedure's header names its service",
                    named("upsert", {"resource": "procedures", "instance": {"script": src}},
                          None) == ("com.acme.Svc.op", "com.acme.Svc")))
        fake = Fake(errors={"procedures/com.acme.plainOp": err})
        c, o, e, _ = run(hooks.post_tool_use, pay("upsert", script_only, [record, reminder],
                                                  session="live-shape"), fake)
        out.append(("that write, not compiling, goes back to Claude, and no package is "
                    "read as a service",
                    c == 2 and "boom" in (e or "")
                    and fake.paths == ["procedures/com.acme.plainOp"]))
        for name in ("com.acme.plainA", "com.acme.plainB"):
            run(hooks.post_tool_use, pay("delete", {"resource": "system.procedures",
                                                    "resourceId": name}, "1",
                                         session="deleted-plain"))
        fake = Fake(missing={"services/com.acme"})
        c, o, e, _ = run(hooks.stop, {"session_id": "deleted-plain"}, fake)
        out.append(("a session that deleted all it wrote is not called clean at Stop",
                    c == 0 and not o and fake.paths == ["services/com.acme"]))
        out.append(b.read_only())
        return out
    finally:
        b.close()


def hook_failure_cases():
    """A hook that cannot check never blocks."""
    b = _Bench()
    Fake = b.Fake
    pay = b.pay
    run = b.run
    src = SRC
    out = []
    try:
        # --- a failure of the hook never blocks ---------------------------
        fake = Fake(fail="connection refused")
        c1, o1, e1, _ = run(hooks.post_tool_use,
                            pay("upsert", {"resource": "procedures", "instance":
                                           {"name": "Svc.op", "script": src}},
                                session="infra"), fake)
        c2, o2, e2, _ = run(hooks.post_tool_use,
                            pay("upsert", {"resource": "procedures", "instance":
                                           {"name": "Svc.op", "script": src}},
                                session="infra"), fake)
        out.append(("an unreachable server is reported once, and never blocks",
                    c1 == 0 and c2 == 0 and o1 and "could not" in o1
                    and "systemMessage" in o1 and not o2))

        # The entry point Claude Code runs. A bug in a handler is exit 1, which
        # Claude Code shows and does not treat as blocking, never a wedged
        # session; and input that is not a hook payload is ignored.
        import contextlib

        def entry(argv, stdin):
            sys_in, sys_err = sys.stdin, sys.stderr
            sys.stdin = io.TextIOWrapper(io.BytesIO(stdin.encode("utf-8")), encoding="utf-8")
            sys.stderr = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
            try:
                with contextlib.redirect_stdout(io.StringIO()) as printed:
                    try:
                        code = hooks.main(argv)
                    except Exception as exc:  # what the test is about: it must not escape
                        code = "raised %r" % exc
                sys.stderr.flush()
                return code, printed.getvalue(), sys.stderr.buffer.getvalue().decode("utf-8")
            finally:
                sys.stdin, sys.stderr = sys_in, sys_err

        real_stop = hooks.stop

        def broken(payload, **kw):
            raise KeyError("a bug")
        hooks.stop = broken
        try:
            code, printed, err = entry(["hook", "stop"], '{"session_id": "crash"}')
        finally:
            hooks.stop = real_stop
        out.append(("a hook that crashes exits 1 with one line, never a traceback or a block",
                    code == 1 and "hook failed and did not check anything" in err
                    and "Traceback" not in err and not printed))
        code, printed, err = entry(["hook", "stop"], "this is not json")
        out.append(("input that is not a hook payload is ignored", code == 0 and not printed))
        code, printed, err = entry(["hook", "nonsense"], "{}")
        out.append(("an unknown mode is exit 1, with the usage", code == 1 and "usage" in err))

        # VQ_HOOKS_LOG: what each hook run received and answered, by shape only.
        log = os.path.join(b.root, "hooks.log")
        token = "Ab3-dEf_Gh1jKl2-Mn3oPq4_Rs5tUv6-Wx7yZa8bC9d" + "="     # never a literal
        script = "package com.acme\n// key %s\nPROCEDURE Svc.op(): Object\nreturn 1\n" % token
        record = _json.dumps({"name": "com.acme.Svc.op", "serviceName": "com.acme.Svc"})
        saved_env = dict((k, os.environ.get(k)) for k in ("VQ_HOOKS_LOG", "CLAUDE_PROJECT_DIR"))
        os.environ.update({"VQ_HOOKS_LOG": log, "CLAUDE_PROJECT_DIR": b.root})
        try:
            entry(["hook", "post-tool-use"], _json.dumps({
                "session_id": "logged", "tool_name": "mcp__vantiq__upsert",
                "tool_input": {"resource": "system.procedures", "instance": {"script": script}},
                "tool_response": [{"type": "text", "text": record},
                                  {"type": "text", "text": "REMINDER: check vailErrors"}]}))
            entry(["hook", "stop"], _json.dumps({"session_id": "logged"}))
            hooks.stop = broken
            try:
                entry(["hook", "stop"], _json.dumps({"session_id": "logged"}))
            finally:
                hooks.stop = real_stop
        finally:
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        text = io.open(log, encoding="utf-8").read() if os.path.exists(log) else ""
        lines = [_json.loads(ln) for ln in text.splitlines() if ln.strip()]
        first = lines[0] if lines else {}
        resp = ((first.get("payload") or {}).get("tool_response")) or []
        out.append(("VQ_HOOKS_LOG has a line per run: the tool, what it answered, the "
                    "payload's shape",
                    [ln.get("mode") for ln in lines] == ["post-tool-use", "stop", "stop"]
                    and first.get("tool") == "mcp__vantiq__upsert"
                    and first["payload"]["tool_input"]["instance"] == {
                        "script": "str(%d)" % len(script)}
                    and resp[:1] == ["list of 2"] and len(resp) == 3
                    and first.get("said") == "context"
                    and lines[-1].get("said") == "crashed: KeyError"))
        out.append(("and never a value: no source, no record, no token",
                    text and token not in text and "package com.acme" not in text
                    and "REMINDER" not in text and "com.acme.Svc" not in text))
        out.append(b.read_only())
        return out
    finally:
        b.close()


def hook_stop_cases():
    """Stop: blocking, at most twice, and its summary."""
    b = _Bench()
    Fake = b.Fake
    pay = b.pay
    run = b.run
    src = SRC
    err = ERR
    out = []
    try:
        # Every write keeps its own record, even with a clock that does not
        # move: on Windows before Python 3.13 it moves every 15.6 ms, and
        # records named by time and process alone replaced one another.
        import time as _time
        real = (_time.time, _time.time_ns)
        _time.time, _time.time_ns = (lambda: 1793000000.0), (lambda: 1793000000000000000)
        try:
            for i in range(50):
                hooks.record_write("frozen-clock", {"server": "vantiq", "kind": "procedures",
                                                    "fqn": "com.acme.Svc.op%d" % i,
                                                    "service": None, "deleted": False})
        finally:
            _time.time, _time.time_ns = real
        kept = [w["fqn"] for w in hooks.written("frozen-clock")]
        out.append(("50 writes in one tick of the clock keep 50 records, in order (%d)"
                    % len(kept), kept == ["com.acme.Svc.op%d" % i for i in range(50)]))
        hooks.record_write("frozen-clock", {"fqn": "later"})
        out.append(("and a later write is the last one",
                    hooks.written("frozen-clock")[-1].get("fqn") == "later"))

        # --- Stop ------------------------------------------------------------
        c, o, e, called = run(hooks.stop, {"session_id": "nothing-written"})
        out.append(("Stop does nothing, and calls nothing, if nothing was written",
                    c == 0 and not o and not called))

        run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance":
                                                {"name": "Svc.op", "script": src}},
                                     session="stop"))
        bad = Fake(errors={"procedures/com.acme.Svc.op": err})
        results = [run(hooks.stop, {"session_id": "stop"}, bad)[1] for _ in range(3)]
        decisions = [(_json.loads(r) if r else {}).get("decision") for r in results]
        out.append(("Stop refuses to finish on a compile error, at most twice",
                    decisions == ["block", "block", None]
                    and "Not blocking again" in (results[2] or "")))
        later = Fake(errors={"procedures/com.acme.Svc.op": err})
        c, o, e, _ = run(hooks.stop, {"session_id": "stop"}, later)
        out.append(("and once it has let the session end, says it once, not every turn",
                    not o and not later.paths))

        run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance":
                                                {"name": "Svc.op", "script": src}},
                                     session="clean"))
        c, o, e, _ = run(hooks.stop, {"session_id": "clean"}, Fake())
        said = _json.loads(o).get("systemMessage") or ""
        out.append(("Stop confirms a clean session to the user",
                    c == 0 and "read back clean" in said))
        # One procedure written is two reads: it, and its service. The message
        # used to call those "2 VIA write(s)".
        out.append(("and counts reads as reads, not as writes (%s)" % said[-30:],
                    "write(s)" not in said and "(2 reads)" in said))

        run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance":
                                                {"name": "Svc.op", "script": src}},
                                     session="deleted"))
        run(hooks.post_tool_use, pay("delete", {"resource": "procedures",
                                                "resourceId": "com.acme.Svc.op"},
                                     session="deleted"))
        fake = Fake()
        run(hooks.stop, {"session_id": "deleted"}, fake)
        out.append(("a deleted procedure is not re-read, but its service is",
                    fake.paths == ["services/com.acme.Svc"]))
        out.append(b.read_only())
        return out
    finally:
        b.close()


def hook_latency_cases():
    """Stop reads only when something changed, and in parallel; a quiet turn is cheap."""
    b = _Bench()
    Fake = b.Fake
    pay = b.pay
    run = b.run
    root = b.root
    src = SRC
    out = []
    try:
        # --- latency: Stop reads only when something changed, and in parallel
        # Measured on test.vantiq.com before this: 1.8 s after every write, and
        # at the end of EVERY turn 1.8 s to 16 s, growing with what the session
        # had written, for an answer that could not have changed.
        import threading as _threading
        import time as _time

        class Slow(Fake):
            """A Fake that takes 50 ms a read and remembers the most at once."""
            def __init__(self, **kw):
                Fake.__init__(self, **kw)
                self.inflight, self.most, self.guard = 0, 0, _threading.Lock()

            def raw(self, method, path, body=None, query=None, api=True):
                with self.guard:
                    self.inflight += 1
                    self.most = max(self.most, self.inflight)
                _time.sleep(0.05)
                try:
                    return Fake.raw(self, method, path, body, query, api)
                finally:
                    with self.guard:
                        self.inflight -= 1

        slow = Slow()
        run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance":
                                                {"name": "Svc.op", "script": src}},
                                     session="ptu-parallel"), slow)
        out.append(("a write's procedure and its service are read at the same time",
                    slow.most == 2 and len(slow.paths) == 2))
        for i in range(4):
            op = "Svc.op%d" % i
            run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance":
                                                    {"name": op,
                                                     "script": src.replace("Svc.op", op)}},
                                         session="turns"))
        slow = Slow()
        c, o, e, _ = run(hooks.stop, {"session_id": "turns"}, slow)
        out.append(("Stop reads what the session wrote in parallel (%d at once)" % slow.most,
                    slow.most >= 2 and len(slow.paths) == 5 and "read back clean" in (o or "")))
        quiet = Fake()
        c, o, e, called = run(hooks.stop, {"session_id": "turns"}, quiet)
        out.append(("a turn that wrote nothing since a clean check reads nothing, says nothing",
                    c == 0 and not o and not quiet.paths and not called))
        run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance":
                                                {"name": "Svc.op9",
                                                 "script": src.replace("Svc.op", "Svc.op9")}},
                                     session="turns"))
        again = Fake()
        run(hooks.stop, {"session_id": "turns"}, again)
        out.append(("a turn that wrote something re-checks everything the session wrote",
                    len(again.paths) == 6))

        saved_cap = hooks.MAX_TRACKED
        hooks.MAX_TRACKED = 1
        try:
            run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance":
                                                    {"name": "Svc.op", "script": src}},
                                         session="cut-short"))
            first = Fake()
            c, o, e, _ = run(hooks.stop, {"session_id": "cut-short"}, first)
            second = Fake()
            run(hooks.stop, {"session_id": "cut-short"}, second)
        finally:
            hooks.MAX_TRACKED = saved_cap
        out.append(("a check cut short says so, and is not taken as done at the next turn",
                    "1 more not checked" in (o or "") and len(second.paths) == 1))

        # Cut short, it leaves out the OLDEST writes. Oldest first, it left out
        # the newest - the likeliest to be broken - at every turn.
        hooks.MAX_TRACKED = 2
        try:
            for n in (1, 2, 3):
                run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance": {
                    "name": "Svc%d.op" % n, "script": src.replace("Svc.op", "Svc%d.op" % n)}},
                    session="newest"))
            newest = Fake()
            run(hooks.stop, {"session_id": "newest"}, newest)
        finally:
            hooks.MAX_TRACKED = saved_cap
        out.append(("cut short, Stop reads the newest write and its service first (%s)"
                    % ", ".join(sorted(newest.paths)),
                    sorted(newest.paths) == ["procedures/com.acme.Svc3.op",
                                             "services/com.acme.Svc3"]))

        # A quiet turn's Stop imports none of the network, linting or command-
        # line modules: they were most of its 0.26 s.
        import subprocess
        here = os.path.abspath(__file__)
        vq = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(here))), "vq.py")
        heavy = ["http.client", "ssl", "urllib.request", "vantiq_harness.cli",
                 "vantiq_harness.lint"]
        probe = ("import io, json, runpy, sys\n"
                 "sys.argv = [%r, 'hook', 'stop']\n"
                 "sys.stdin = io.TextIOWrapper(io.BytesIO(b'{\"session_id\": \"probe\"}'))\n"
                 "code = None\n"
                 "try:\n"
                 "    runpy.run_path(sys.argv[0], run_name='__main__')\n"
                 "except SystemExit as exc:\n"
                 "    code = exc.code\n"
                 "print(json.dumps([code, sorted(m for m in sys.modules if m in %r)]))\n"
                 % (vq, heavy + ["vantiq_harness.hooks"]))
        child_env = dict((k, v) for k, v in os.environ.items() if k != "VQ_HOOKS")
        child_env.update({"TEMP": root, "TMP": root, "TMPDIR": root})
        p = subprocess.run([sys.executable, "-c", probe], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, env=child_env)
        loaded = _json.loads(p.stdout.strip().splitlines()[-1]) if p.stdout.strip() else None
        out.append(("a quiet turn's Stop loads no network, lint or command-line module (%s)"
                    % (loaded[1] if loaded else p.stderr.strip()[-120:]),
                    os.path.exists(vq) and loaded == [0, ["vantiq_harness.hooks"]]))
        out.append(b.read_only())
        return out
    finally:
        b.close()


def hook_install_cases():
    """The real connection path, offline and leak-free, and installing the hooks."""
    b = _Bench()
    pay = b.pay
    root = b.root
    src = SRC
    out = []
    try:
        # --- the real connection path: offline, and the token never leaks ---
        proj = os.path.join(root, "proj with spaces")
        os.makedirs(proj)
        io.open(os.path.join(proj, ".mcp.json"), "w", encoding="utf-8").write(_json.dumps(
            {"mcpServers": {"vantiq": {"type": "http",
             "url": "https://127.0.0.1:9/mcp/io.vantiq.via.mcpServer",
             "headers": {"Authorization": "Bearer fake-secret-hook"}}}}))
        code, o, e = hooks.post_tool_use(
            pay("upsert", {"resource": "procedures", "instance":
                           {"name": "Svc.op", "script": src}}, session="real"),
            env={"CLAUDE_PROJECT_DIR": proj})
        out.append(("through the real client, an unreachable host does not block or leak",
                    code == 0 and o and "fake-secret-hook" not in (o or "") + (e or "")))
        # SECURITY.md promises the token is not written to the hooks' state
        # either. The state outlives the session, in the temp directory, so it
        # is the place a leak would sit unnoticed.
        state = hooks.state_dir("real")
        persisted = "".join(io.open(os.path.join(state, f), encoding="utf-8").read()
                            for f in sorted(os.listdir(state)))
        out.append(("the token is not written to the hooks' session state (%d file(s))"
                    % len(os.listdir(state)),
                    os.listdir(state) and "fake-secret-hook" not in persisted))

        # --- install ---------------------------------------------------------
        settings = os.path.join(proj, ".claude", "settings.local.json")
        os.makedirs(os.path.dirname(settings))
        mine = {"permissions": {"allow": ["Bash(npm *)"]},
                "hooks": {"PostToolUse": [{"matcher": "Write|Edit", "hooks": [
                    {"type": "command", "command": "prettier --write"}]}]}}
        io.open(settings, "w", encoding="utf-8").write(_json.dumps(mine))
        os.makedirs(os.path.join(proj, ".git"))
        hooks.install(proj, python="C:/Py/python.exe", names=["vantiq", "prod"])
        hooks.install(proj, python="C:/Py/python.exe", names=["vantiq", "prod"])
        cfg = _json.load(io.open(settings, encoding="utf-8"))
        post = cfg["hooks"]["PostToolUse"]

        # Written independently of hooks._is_ours, which is what is under test.
        def is_ours(h):
            args = [str(a).replace("\\", "/") for a in (h.get("args") or [])]
            return (len(args) >= 2 and args[0].endswith("tools/vharness/vq.py")
                    and args[1] == "hook")
        ours = [h for g in post for h in g["hooks"] if is_ours(h)]
        out.append(("install keeps the user's own hooks and settings",
                    cfg["permissions"] == mine["permissions"]
                    and any(h.get("command") == "prettier --write"
                            for g in post for h in g["hooks"])))
        out.append(("re-running install does not add a second set",
                    len(ours) == 1 and len(cfg["hooks"]["Stop"]) == 1))
        out.append(("hooks run in exec form, so no shell parses a path with spaces",
                    len(ours) == 1 and ours[0]["command"] == "C:/Py/python.exe"
                    and ours[0]["args"][0].endswith("tools/vharness/vq.py")
                    and ours[0]["args"][1:] == ["hook", "post-tool-use"]
                    and " " in ours[0]["args"][0]))
        ours_groups = [g for g in post if any(is_ours(h) for h in g["hooks"])]
        m = _re.compile(ours_groups[0]["matcher"] if ours_groups else "^$")
        out.append(("the matcher takes VIA writes on every Vantiq connection, and nothing else",
                    all(m.search(n) for n in ("mcp__vantiq__upsert", "mcp__vantiqVia__delete",
                                              "mcp__prod__update",
                                              "mcp__vantiq__restoreFromSnapshot"))
                    and not any(m.search(n) for n in ("mcp__vantiq__select",
                                                      "mcp__github__update",
                                                      "mcp__vantiq__upsert_x"))))
        gi = io.open(os.path.join(proj, ".gitignore"), encoding="utf-8").read()
        out.append(("in a git project, settings.local.json is ignored exactly once",
                    gi.count(".claude/settings.local.json") == 1))
        hooks.install(proj, remove=True)
        cfg = _json.load(io.open(settings, encoding="utf-8"))
        out.append(("removal takes out only this harness's hooks",
                    "Stop" not in cfg["hooks"] and len(cfg["hooks"]["PostToolUse"]) == 1
                    and not any(is_ours(h) for g in cfg["hooks"]["PostToolUse"]
                                for h in g["hooks"])))
        io.open(settings, "w", encoding="utf-8").write("{ not json")
        try:
            hooks.install(proj)
            refused = False
        except VantiqError:
            refused = io.open(settings, encoding="utf-8").read() == "{ not json"
        out.append(("a malformed settings file is refused and left untouched", refused))
        io.open(settings, "w", encoding="utf-8").write("[1, 2]")
        try:
            hooks.install(proj)
            said = "accepted"
        except VantiqError as exc:
            said = str(exc)
        except Exception as exc:  # what it did before: a crash, not a refusal
            said = "crashed: %r" % exc
        out.append(("settings that are JSON but not an object are refused, not a crash",
                    "not a JSON object" in said
                    and io.open(settings, encoding="utf-8").read() == "[1, 2]"))

        # An upgrade from the flat layout: its entries named hooks.py directly.
        # They have to be REPLACED, or the session runs both sets.
        legacy = {"hooks": {"Stop": [{"hooks": [{
            "type": "command", "command": "C:/Py/python.exe",
            "args": [os.path.join(proj, "tools", "vharness", "hooks.py").replace("\\", "/"),
                     "stop"]}]}]}}
        io.open(settings, "w", encoding="utf-8").write(_json.dumps(legacy))
        hooks.install(proj, python="C:/Py/python.exe", names=["vantiq"])
        cfg = _json.load(io.open(settings, encoding="utf-8"))
        stops = [h for g in cfg["hooks"]["Stop"] for h in g["hooks"]]
        out.append(("an upgrade replaces flat-layout hook entries instead of doubling them",
                    len(stops) == 1 and is_ours(stops[0])))
        return out
    finally:
        b.close()
