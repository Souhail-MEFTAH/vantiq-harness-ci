# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""push, the one command that writes, against a fake server.
"""
import io
import os


def push_cases():
    """The push pipeline's gates, each driven both ways against a fake server.

    `push` is the one command that WRITES, and it had no tests at all. Its
    whole design is that a gate which cannot test must not report a pass, so
    the cases that matter most are the ones where nothing ran.
    """
    import contextlib
    import shutil
    import tempfile
    import urllib.parse as _up
    from .. import push

    class FakeClient(object):
        """A server for push: what it writes, what it reads, and in what order."""
        server = "https://vantiq.example"
        connection = None

        def __init__(self, services=None, procedures=None, replies=None,
                     service_post=200, errors=None, write_status=200, drop_writes=False):
            self.services = services or {}
            self.procedures = procedures or []
            self.replies = replies or {}
            self.service_post = service_post
            self.errors = list(errors or [])       # vail_errors, call by call
            self.write_status, self.drop_writes = write_status, drop_writes
            self.upserts, self.executed, self.posted, self.requests = [], [], [], []

        def call(self, method, path, body=None, **kw):
            self.requests.append((method, path))
            name = _up.unquote(path.split("/", 1)[1]) if "/" in path else ""
            if method == "GET" and path.startswith("services/") and name in self.services:
                return 200, self.services[name]
            return 400, [{"code": "io.vantiq.resource.not.found"}]

        def select(self, resource, where=None, props=None, limit=None):
            self.requests.append(("GET", resource))
            svc = (where or {}).get("serviceName")
            return [dict(r) for r in self.procedures if r.get("serviceName") == svc]

        def select_all(self, resource, where=None, props=None):
            self.requests.append(("GET", resource))
            landed = [] if self.drop_writes else self.upserts
            return [{"name": r.get("name"), "serviceName": r.get("serviceName")}
                    for r in self.procedures + landed]

        def raw(self, method, path, body=None, **kw):
            self.requests.append((method, path))
            if path.startswith("procedures/"):
                fqn = path.split("/", 1)[1]
                self.executed.append(fqn)
                return self.replies.get(fqn, (200, {"ok": True}))
            if path == "procedures":
                if self.write_status in (200, 201):
                    self.upserts.append(body)
                return self.write_status, body
            self.posted.append(body)
            return self.service_post, {}

        def snapshot(self, package):
            return {"procedures/%s" % u["name"]: 2 for u in self.upserts}

        def vail_errors(self, package):
            return self.errors.pop(0) if self.errors else {}

    out = []

    # --- signature_of ------------------------------------------------------
    sig = push.signature_of(
        'package com.acme\n\nPROCEDURE Svc.op(a String DESCRIPTION "x (y) | z", '
        'b Integer): Object\n\nif (a) {\n    b = 1\n}\nreturn b\n')
    out.append(("signature: parentheses inside a DESCRIPTION do not end the list",
                sig == ("Svc.op", ["a", "b"], False)))
    sig = push.signature_of("package com.acme\n\nPRIVATE STATELESS PROCEDURE Svc.h(x Object)"
                            ": Object\n\nreturn x\n")
    out.append(("signature: PRIVATE at the start of a line is seen", bool(sig) and sig[2]))
    out.append(("signature: no declaration is None, not a guess",
                push.signature_of("var x = 1\nreturn x\n") is None))

    # --- interface_drift ---------------------------------------------------
    explicit = {"com.acme.Svc": {"hasExplicitInterface": True, "interface": [
        {"name": "op", "parameters": [{"name": "a"}]}]}}
    procs = [{"name": "op", "serviceName": "com.acme.Svc",
              "script": "package com.acme\n\nPROCEDURE Svc.op(a String, b String): Object\n\nreturn a\n"},
             {"name": "h", "serviceName": "com.acme.Svc",
              "script": "package com.acme\n\nPRIVATE PROCEDURE Svc.h(): Object\n\nreturn 1\n"},
             {"name": "fresh", "serviceName": "com.acme.Svc",
              "script": "package com.acme\n\nPROCEDURE Svc.fresh(): Object\n\nreturn 1\n"}]
    drift = dict(((s, n), why) for s, n, why, _d, _l in
                 push.interface_drift(FakeClient(services=explicit), procs, "com.acme"))
    out.append(("drift: a changed parameter list on an explicit interface is caught",
                drift.get(("com.acme.Svc", "op")) == "parameter list differs"))
    out.append(("drift: a new public procedure missing from the interface is caught",
                drift.get(("com.acme.Svc", "fresh")) == "not in the declared interface"))
    out.append(("drift: a PRIVATE helper is not an operation and is not drift",
                ("com.acme.Svc", "h") not in drift))
    derived = {"com.acme.Svc": {"hasExplicitInterface": False, "interface": []}}
    out.append(("drift: a service that derives its interface cannot drift",
                not push.interface_drift(FakeClient(services=derived), procs, "com.acme")))

    # --- smoke: what counts as proof that the class assembled ---------------
    def smoke_one(status, body, params=None):
        fc = FakeClient(procedures=[{"name": "op", "serviceName": "com.acme.Svc",
                                     "isPrivate": False, "parameters": params}],
                        replies={"com.acme.Svc.op": (status, body)})
        return push.smoke(fc, ["com.acme.Svc"])

    b, t, u = smoke_one(400, [{"message": "Service could not be compiled: startup failed"}])
    out.append(("smoke: a compile failure is BROKEN", b and not t))
    b, t, u = smoke_one(200, {"ok": True})
    out.append(("smoke: a 200 proves assembly", t == 1 and not b and not u))
    b, t, u = smoke_one(400, [{"message": "The parameter: x is required but has not "
                                          "been assigned a value"}], params=[{"name": "x"}])
    out.append(("smoke: an argument error proves assembly too", t == 1))
    b, t, u = smoke_one(401, {"error": "Authentication failed"})
    out.append(("smoke: a rejected token proves NOTHING ran (was counted a pass)",
                t == 0 and len(u) == 1 and "nothing ran" in u[0][1]))
    b, t, u = smoke_one(400, [{"code": "io.vantiq.resource.not.found",
                               "message": "not found"}])
    out.append(("smoke: not-found is HTTP 400 on Vantiq, and is not a pass (NR-33)",
                t == 0 and len(u) == 1 and "does not exist" in u[0][1]))
    b, t, u = smoke_one(0, None)
    out.append(("smoke: an unreachable server is unverifiable", t == 0 and len(u) == 1))
    b, t, u = smoke_one(500, [{"code": "io.vantiq.vail.runtime.error", "message": "boom"}])
    out.append(("smoke: a runtime error raised BY the class proves it assembled",
                t == 1 and not u))
    fc = FakeClient(procedures=[{"name": "h", "serviceName": "com.acme.Svc", "isPrivate": True}])
    b, t, u = push.smoke(fc, ["com.acme.Svc"])
    out.append(("smoke: a service with nothing public to call is named unverifiable",
                t == 0 and u and "no public procedure" in u[0][1]))
    fc = FakeClient(procedures=[
        {"name": "withArgs", "serviceName": "com.acme.Svc", "parameters": [{"name": "x"}]},
        {"name": "noArgs", "serviceName": "com.acme.Svc", "parameters": None}])
    push.smoke(fc, ["com.acme.Svc"])
    out.append(("smoke: a zero-argument procedure is preferred as the probe",
                fc.executed == ["com.acme.Svc.noArgs"]))

    # --- run: the pipeline end to end ---------------------------------------
    root = tempfile.mkdtemp()
    try:
        tree = os.path.join(root, "src", "procedures")
        os.makedirs(os.path.join(tree, "Svc"))
        io.open(os.path.join(tree, "Svc", "op.vail"), "w", encoding="utf-8").write(
            "package com.acme\n\nSTATELESS PROCEDURE Svc.op(): Object\n\nreturn {ok: true}\n")
        rows = [{"name": "op", "serviceName": "com.acme.Svc", "isPrivate": False}]

        def go(fc, **kw):
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                code = push.run(root, "com.acme", client=fc, **kw)
            return code, buf.getvalue()

        code, text = go(FakeClient(procedures=rows))
        out.append(("run: a clean tree pushes, executes and exits 0", code == 0))
        fc = FakeClient(procedures=rows, services={"com.acme.Svc": {
            "hasExplicitInterface": True, "interface": [{"name": "op", "parameters": [
                {"name": "a"}]}]}})
        code, text = go(fc)
        out.append(("run: interface drift stops the push before anything is written",
                    code == 1 and fc.upserts == [] and "nothing was pushed" in text))
        out.append(("run: the drift message names a flag the command line accepts",
                    "--allow-drift" in text))
        fc = FakeClient(procedures=rows, services={"com.acme.Svc": {
            "hasExplicitInterface": True, "interface": [{"name": "op", "parameters": [
                {"name": "a"}]}]}})
        code, text = go(fc, allow_drift=True)
        out.append(("run: allowed drift is pushed, and the interface rebuilt",
                    code == 0 and len(fc.upserts) == 1 and "proceeding as asked" in text))
        code, text = go(FakeClient(procedures=rows, service_post=400))
        out.append(("run: a refused interface rebuild fails the push (was ignored)",
                    code == 1 and "was refused" in text))
        code, text = go(FakeClient(procedures=rows, replies={
            "com.acme.Svc.op": (400, [{"message": "startup failed"}])}))
        out.append(("run: a service that will not assemble fails the push", code == 1))
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            code = push.run(os.path.join(root, "nowhere"), "com.acme", client=FakeClient())
        out.append(("run: a missing procedure tree is a message, not a traceback",
                    code == 1 and "no procedure tree" in buf.getvalue()))

        # Writes, then one read that proves them all: about half the requests.
        for n in ("two", "three"):
            io.open(os.path.join(tree, "Svc", n + ".vail"), "w", encoding="utf-8").write(
                "package com.acme\n\nSTATELESS PROCEDURE Svc.%s(): Object\n\nreturn 1\n" % n)
        fc = FakeClient(procedures=rows)
        code, text = go(fc)
        writes = [r for r in fc.requests if r == ("POST", "procedures")]
        reads = [r for r in fc.requests if r == ("GET", "procedures")]
        out.append(("run: three procedures are three writes and one read-back, not six requests",
                    code == 0 and len(writes) == 3 and "pushed: 3/3 verified by read-back" in text
                    and fc.requests.index(writes[-1]) < fc.requests.index(reads[0])))
        fc = FakeClient(drop_writes=True)           # nothing deployed, nothing lands
        code, text = go(fc)
        out.append(("run: a write answered 200 that is not there on read-back fails the push",
                    code == 1 and "pushed: 0/3" in text
                    and "written with status 200, and the row is not there" in text))
        fc = FakeClient(procedures=rows, write_status=400)
        code, text = go(fc)
        out.append(("run: a refused write is named with its status",
                    code == 1 and "FAILED" in text and "400" in text))
        for n in ("two", "three"):
            os.remove(os.path.join(tree, "Svc", n + ".vail"))

        # Which compile errors this push caused, and which were there before it.
        old = {"procedure/Svc.old": [{"message": "was broken before"}]}
        mine = {"procedure/Svc.op": [{"message": "broken by this push"}]}
        code, text = go(FakeClient(procedures=rows, errors=[old, dict(old, **mine)]))
        out.append(("run: each compile error says whether this push caused it",
                    code == 1 and "procedure/Svc.op (new)" in text
                    and "procedure/Svc.old (already there before this push)" in text))
        code, text = go(FakeClient(procedures=rows, errors=[old, old]))
        out.append(("run: errors that were all there before are said to be, and still stop it",
                    code == 1 and "None of these came from this push" in text))
        code, text = go(FakeClient(procedures=rows, errors=[old, {}]))
        out.append(("run: an error the push fixed is named",
                    code == 0 and "fixed by this push: procedure/Svc.old" in text))

        # The lint gate: the documentation says push refuses to write if lint fails.
        io.open(os.path.join(tree, "Svc", "loop.vail"), "w", encoding="utf-8").write(
            "package com.acme\n\nSTATELESS PROCEDURE Svc.loop(): Object\n\n"
            "var i = 0\nwhile (i < 3) {\n    i = i + 1\n}\nreturn i\n")
        fc = FakeClient(procedures=rows)
        code, text = go(fc)
        out.append(("run: a lint finding stops the push before anything is sent",
                    code == 1 and "LINT (nothing was pushed)" in text and "while-loop" in text
                    and not [r for r in fc.requests if r[0] != "GET"]))
        os.remove(os.path.join(tree, "Svc", "loop.vail"))
    finally:
        shutil.rmtree(root, ignore_errors=True)

    # --- rebuild_interfaces: what push WRITES as the service's interface -------
    fc = FakeClient(procedures=[
        {"name": "zed", "serviceName": "com.acme.Svc", "isPrivate": False},
        {"name": "op", "serviceName": "com.acme.Svc", "isPrivate": False,
         "parameters": [{"name": "a", "type": "String"}], "description": "does a"},
        {"name": "helper", "serviceName": "com.acme.Svc", "isPrivate": True,
         "parameters": [{"name": "x"}]}])
    result = push.rebuild_interfaces(fc, ["com.acme.Svc"])
    sent = fc.posted[0] if fc.posted else {}
    out.append(("rebuild: the interface is every public procedure, sorted, with its "
                "parameters and description",
                result == [("com.acme.Svc", 2, 200)] and sent.get("name") == "com.acme.Svc"
                and sent.get("interface") == [
                    {"name": "op", "parameters": [{"name": "a", "type": "String"}],
                     "description": "does a"},
                    {"name": "zed"}]))
    out.append(("rebuild: a private procedure is not an operation",
                "helper" not in [e["name"] for e in sent.get("interface", [])]))

    # --- collect: the filesystem is the manifest ----------------------------
    root = tempfile.mkdtemp()
    try:
        for rel in ("Svc/op.vail", "Other/x.vail", "_package/util.vail"):
            path = os.path.join(root, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            io.open(path, "w", encoding="utf-8").write("return 1\n")
        every = dict((p["name"], p.get("serviceName")) for p in push.collect(root, "com.acme"))
        out.append(("collect: a service procedure is short name plus serviceName",
                    every.get("op") == "com.acme.Svc"))
        out.append(("collect: _package holds standalone procedures, fully qualified",
                    "com.acme.util" in every and every["com.acme.util"] is None))
        only = [p["name"] for p in push.collect(root, "com.acme", only={"Svc"})]
        out.append(("collect: `only` limits the push to the named services", only == ["op"]))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return out
