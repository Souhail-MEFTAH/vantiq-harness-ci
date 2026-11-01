# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""The VIA connection, the REST traps the client refuses, the client's reads,
and its kept connections.
"""
import io
import json as _json
import os
import re as _re


def client_cases():
    """The REST traps, which are knowledge rather than parsing.

    None of these needs a server. Each is a shape the platform answers
    plausibly and wrongly, so the assertion is that the harness refuses the
    call rather than that it handles the reply.
    """
    from ..client import _path_trap, strip_server_fields, is_not_found, _modal
    out = []

    # NR-30: the server adds the `system.` prefix itself.
    out.append(("a `system.` resource prefix is refused",
                bool(_path_trap("system.genaiflows", "GET"))))
    out.append(("the unprefixed path is allowed",
                not _path_trap("genaiflows", "GET")))

    # DM-16: instances live at custom/<T>. But the DEFINITION is read at
    # types/<T>, and trapping that broke reading a schema.
    out.append(("writing an instance to types/<T> is refused",
                bool(_path_trap("types/Ticket", "POST"))))
    out.append(("reading a type definition at types/<T> is allowed",
                not _path_trap("types/Ticket", "GET")))
    # PUT updates the definition and DELETE removes the type; both are right.
    # An earlier version trapped every write verb here.
    out.append(("updating or deleting a type DEFINITION at types/<T> is allowed",
                not _path_trap("types/Ticket", "PUT")
                and not _path_trap("types/Ticket", "DELETE")))
    out.append(("custom/<T> is allowed",
                not _path_trap("custom/Ticket", "POST")))

    # NR-35: the documented content sub-resource 400s on 1.44.1.
    out.append(("documents/<name>/content is refused",
                bool(_path_trap("documents/x.md/content", "GET"))))

    # NR-36: the GET-edit-PUT round trip does not work on the record you got.
    stripped = strip_server_fields(
        {"_id": "a", "ars_version": 2, "vailErrors": None,
         "currentState": {}, "name": "n", "script": "s"})
    out.append(("_id and the ars_/compiler fields are stripped before PUT",
                stripped == {"name": "n", "script": "s"}))

    # NR-33: not-found is 400 with a code.
    out.append(("a 400 carrying io.vantiq.resource.not.found reads as not-found",
                is_not_found(400, [{"code": "io.vantiq.resource.not.found",
                                    "message": "m"}])))
    out.append(("an ordinary 200 row does not",
                not is_not_found(200, [{"name": "x"}])))

    # NR-48: the listing carries inherited records.
    out.append(("the owning namespace is the modal one",
                _modal(["ours", "ours", "inherited", None]) == "ours"))

    # NC-11: system.projects has no description, and the failure cascades.
    from ..client import body_trap
    out.append(("a project created with a description is refused",
                bool(body_trap("projects", {"name": "P", "description": "x"}))))
    out.append(("a project with no description is allowed",
                not body_trap("projects", {"name": "P"})))

    # NR-29: the Secret's field is `secret`.
    out.append(("a Secret written under `value` is refused",
                bool(body_trap("secrets", {"name": "apiKey", "value": "x"}))))
    out.append(("a Secret written under `secret` is allowed",
                not body_trap("secrets", {"name": "apiKey", "secret": "x"})))

    # SC-A05: two roles, and index keys are a list.
    out.append(("a type with the role `entity` is refused",
                bool(body_trap("types", {"name": "T", "role": "entity"}))))
    out.append(("a type index keyed by a {field: direction} map is refused, "
                "on an update as on a create",
                bool(body_trap("types/T", {"name": "T",
                                           "indexes": [{"keys": {"id": 1}}]}))))
    out.append(("a schema type with a list of index keys is allowed, and so "
                "is one that names no role",
                not body_trap("types", {"name": "T", "role": "schema",
                                        "indexes": [{"keys": ["id"], "options": {}}]})
                and not body_trap("types", {"name": "T", "properties": {}})))

    # NC-06 is deliberately NOT a guard: the entry records the error but not
    # the create body, so which field holds the package would be a guess, and a
    # guessed field in raw() refuses valid writes. This asserts the silence.
    out.append(("a VEH body is not second-guessed (NC-06 recorded no body)",
                not body_trap("collaborationtypes",
                              {"name": "onReading", "isEventHandler": True,
                               "boundService": "com.example.TemperatureMonitor"})))
    return out


def connection_cases():
    """The VIA connection is found where Claude Code finds it, and nowhere else.

    Every case builds a throwaway home directory and project, so nothing here
    reads the real ~/.claude.json or the real environment.
    """
    import json as _json
    import shutil
    import tempfile
    from ..client import VantiqError, describe_connection, find_connection
    root = tempfile.mkdtemp()
    via = "https://%s/mcp/io.vantiq.via.mcpServer"

    def entry(host, token="fake-token"):
        e = {"type": "http", "url": via % host}
        if token is not None:
            e["headers"] = {"Authorization": "Bearer " + token}
        return e

    def setup(user=None, local=None, project=None, local_key=None):
        case = tempfile.mkdtemp(dir=root)
        home, proj = os.path.join(case, "home"), os.path.join(case, "proj")
        os.makedirs(home)
        os.makedirs(proj)
        cfg = {}
        if user is not None:
            cfg["mcpServers"] = user
        if local is not None:
            cfg["projects"] = {(local_key or (lambda d: d))(proj): {"mcpServers": local}}
        if cfg:
            io.open(os.path.join(home, ".claude.json"), "w",
                    encoding="utf-8").write(_json.dumps(cfg))
        if project is not None:
            io.open(os.path.join(proj, ".mcp.json"), "w",
                    encoding="utf-8").write(_json.dumps({"mcpServers": project}))
        return proj, home

    def find(proj, home, env=None):
        return find_connection(proj, home=home, env=env or {})

    def error(proj, home, env=None):
        try:
            find(proj, home, env)
        except VantiqError as exc:
            return str(exc)
        return None

    out = []
    try:
        p, h = setup(project={"vantiq": entry("dev.vantiq.com")})
        c = find(p, h)
        out.append(("a project .mcp.json connection is found",
                    c["scope"] == "project" and c["server"] == "https://dev.vantiq.com"))

        # The case that stopped every command: VIA at user scope, no .mcp.json.
        p, h = setup(user={"vantiqVia": entry("test.vantiq.com")})
        c = find(p, h)
        out.append(("a user-scope VIA connection is found with no .mcp.json",
                    c["scope"] == "user" and c["host"] == "test.vantiq.com"))

        # Local scope is keyed by path; written here with the other separator
        # and a trailing one, which must still match.
        p, h = setup(local={"vantiq": entry("local.vantiq.com")},
                     project={"vantiq": entry("dev.vantiq.com")},
                     user={"vantiqVia": entry("test.vantiq.com")},
                     local_key=lambda d: d.replace("\\", "/") + "/")
        c = find(p, h)
        out.append(("precedence is local, then project, then user",
                    c["scope"] == "local" and [o["scope"] for o in c["others"]]
                    == ["project", "user"]))

        p, h = setup(project={"vantiq": entry("dev.vantiq.com")},
                     user={"vantiqVia": entry("test.vantiq.com")})
        text = describe_connection(find(p, h))
        out.append(("a second connection to a different host is called out",
                    "note:" in text and "test.vantiq.com" in text))
        p, h = setup(project={"vantiq": entry("test.vantiq.com")},
                     user={"vantiqVia": entry("test.vantiq.com")})
        out.append(("a second connection to the same host is not",
                    "note:" not in describe_connection(find(p, h))))

        # The Vantiq plugin's own servers, and unrelated ones, are not VIA.
        p, h = setup(project={"vantiq-help": {"type": "stdio", "command": "npx"},
                              "vantiq-docs": {"type": "http",
                                              "url": "https://docs.vantiq.com/mcp"},
                              "github": {"type": "http",
                                         "url": "https://api.githubcopilot.com/mcp/",
                                         "headers": {"Authorization": "Bearer x"}}},
                     user={"vantiqVia": entry("test.vantiq.com")})
        out.append(("plugin, docs and unrelated servers do not stand in front of VIA",
                    find(p, h)["scope"] == "user"))

        p, h = setup(project={"vantiq": {
            "type": "http",
            "url": "https://${VANTIQ_HOST:-dev.vantiq.com}/mcp/io.vantiq.via.mcpServer",
            "headers": {"Authorization": "Bearer ${VANTIQ_TOKEN}"}}})
        c = find(p, h, env={"VANTIQ_TOKEN": "from-env"})
        out.append(("${VAR} and ${VAR:-default} expand as Claude Code expands them",
                    c["token"] == "from-env" and c["host"] == "dev.vantiq.com"))
        e = error(p, h, env={})
        out.append(("an unset ${VAR} is refused, never sent as a literal token",
                    bool(e) and "VANTIQ_TOKEN" in e))

        p, h = setup(project={"vantiq": entry("dev.vantiq.com", token=None)})
        e = error(p, h)
        out.append(("a VIA connection with no token is refused with the reason",
                    bool(e) and "Authorization" in e))

        p, h = setup()
        e = error(p, h)
        out.append(("with no connection anywhere, every place looked is named",
                    bool(e) and ".mcp.json" in e and ".claude.json" in e))

        p, h = setup(project={"vantiq": {
            "type": "http", "url": "not-a-url-io.vantiq.via.mcpServer",
            "headers": {"Authorization": "Bearer fake-secret-value"}}})
        e = error(p, h)
        out.append(("an error about a connection never contains its token",
                    bool(e) and "fake-secret-value" not in e))
        p, h = setup(project={"vantiq": entry("dev.vantiq.com", token="fake-secret-value")})
        out.append(("describe_connection never contains the token",
                    "fake-secret-value" not in describe_connection(find(p, h))))
        return out
    finally:
        shutil.rmtree(root, ignore_errors=True)


class _Served(object):
    """A Vantiq server as tables in memory, behind a real Client.

    It honours the parts of the query language the client sends - equality,
    null, `$regex`, `$or`, `$gt` on `_id`, `sort` by `_id`, `limit`, `props`
    - and records every request, so a test sees what reached the server.
    """

    def __init__(self, tables=None, docs=None, replies=None, drop_writes=False, refuse=()):
        from ..client import Client

        served = self
        self.tables, self.docs, self.replies = tables or {}, docs or {}, replies or {}
        self.drop_writes, self.seen, self.refuse, self.puts = drop_writes, [], refuse, []

        class Wired(Client):
            def raw(self, method, path, body=None, query=None, api=True):
                served.seen.append((method, path, dict(query or {}), api))
                return served.answer(method, path, body, query or {}, api)

        self.client = Wired(server="https://vantiq.example", token="t")

    @staticmethod
    def match(row, where):
        for k, v in (where or {}).items():
            if k == "$or":
                if not any(_Served.match(row, w) for w in v):
                    return False
                continue
            val = row.get(k)
            if isinstance(v, dict):
                if "$regex" in v and not (isinstance(val, str) and _re.search(v["$regex"], val)):
                    return False
                if "$gt" in v and not (val is not None and val > v["$gt"]):
                    return False
            elif v is None:
                if val is not None:
                    return False
            elif val != v:
                return False
        return True

    def answer(self, method, path, body, query, api):
        import urllib.parse as _up
        if not api:
            name = path.split("/", 1)[1] if "/" in path else path
            return (200, self.docs[name]) if name in self.docs else (404, "")
        resource, _sep, name = path.partition("/")
        name = _up.unquote(name)
        if resource in self.refuse:
            return 403, [{"code": "io.vantiq.authorization", "message": "not allowed"}]
        if method == "PUT" and name:
            self.puts.append((path, body))
            return 200, body
        rows = self.tables.get(resource, [])
        if method == "GET" and not name:
            where = _json.loads(query["where"]) if "where" in query else None
            hit = [r for r in rows if self.match(r, where)]
            if "sort" in query:
                hit.sort(key=lambda r: r.get("_id", ""))
            if "limit" in query:
                hit = hit[:int(query["limit"])]
            if "props" in query:
                keep = _json.loads(query["props"])
                hit = [dict((k, r[k]) for k in keep if k in r) for r in hit]
            return 200, hit
        if method == "GET":
            for r in rows:
                full = ("%s.%s" % (r["serviceName"], r["name"])) if r.get("serviceName") \
                    else r.get("name")
                if full == name:
                    return 200, dict(r)
            return 400, [{"code": "io.vantiq.resource.not.found", "message": name}]
        if method == "POST" and name:
            return self.replies.get(name, (200, {"ok": True}))
        if method == "POST":
            if not self.drop_writes:
                self.tables.setdefault(resource, []).append(dict(body, _id="w%06d" % len(rows)))
            return 200, body
        return 405, [{"code": "unexpected", "message": method}]


def read_cases():
    """The client's reads: whole resources in pages, the package filter, and
    each read that encodes a recorded trap.

    These were exercised only against live namespaces. They are what `health`,
    `check`, push's compile gate and the namespace guard stand on.
    """
    from ..client import VantiqError, looks_like_error, procedure_fqn
    out = []

    # A package bigger than the old caps, a procedure in no service, a sibling
    # package whose name starts the same way, and platform-made procedures.
    procs = [{"_id": "p%06d" % i, "name": "p%d" % i, "serviceName": "com.big.Svc",
              "ars_createdBy": "dev", "ars_namespace": "mine", "script": "return %d" % i}
             for i in range(2500)]
    procs[-1]["vailErrors"] = [{"message": "the 2,500th procedure does not compile"}]
    procs.append({"_id": "q000001", "name": "com.big.lonely", "serviceName": None,
                  "ars_createdBy": "dev", "ars_namespace": "mine", "script": "return 0",
                  "vailErrors": [{"message": "a procedure in no service does not compile"}]})
    procs.append({"_id": "q000002", "name": "x", "serviceName": "com.bigcorp.Svc",
                  "ars_createdBy": "dev", "ars_namespace": "mine",
                  "vailErrors": [{"message": "a sibling package, not this one"}]})
    procs.append({"_id": "q000003", "name": "gen", "serviceName": "com.big.Svc",
                  "ars_createdBy": "system", "ars_namespace": "mine"})
    procs.append({"_id": "q000004", "name": "inherited", "serviceName": "com.big.Svc",
                  "ars_createdBy": "dev", "ars_namespace": "parent"})
    tables = {"procedures": procs,
              "services": [{"_id": "s1", "name": "com.big.Svc",
                            "vailErrors": [{"message": "the service does not compile"}]}],
              "types": [{"_id": "t%04d" % i, "name": "com.big.T%d" % i,
                         "ars_namespace": "mine"} for i in range(1200)]
              + [{"_id": "u0001", "name": "system.Thing", "ars_namespace": "system"}]}
    srv = _Served(tables)
    c = srv.client

    errs = c.vail_errors("com.big")
    pages = [q for m, p, q, _a in srv.seen if m == "GET" and p == "procedures"]
    out.append(("every procedure in the package is read, past the old 2,000 cap (%d pages)"
                % len(pages), "procedure/Svc.p2499" in errs and len(pages) == 3))
    out.append(("a procedure in no service is read too",
                "procedure/lonely" in errs))
    out.append(("a sibling package whose name starts the same way is not",
                not any("bigcorp" in k or k.endswith("/x") for k in errs)))
    out.append(("and the service level is read as well",
                "services/com.big.Svc" in errs))
    out.append(("the package filter is sent to the server, not applied after the fact",
                all("$or" in q.get("where", "") for q in pages)))

    srv.seen[:] = []
    sources = c.procedures("com.big")
    out.append(("procedures() returns the package by full name, including no-service ones",
                "com.big.lonely" in sources and "com.big.Svc.p2499" in sources
                and sources["com.big.Svc.p0"] == "return 0"))
    out.append(("it leaves out what the platform made and what is inherited (NR-48)",
                "com.big.Svc.gen" not in sources and "com.big.Svc.inherited" not in sources))
    out.append(("the bodies come in the listing, not one GET per procedure (%d requests)"
                % len(srv.seen),
                len(srv.seen) == 3 and not any("/" in p for _m, p, _q, _a in srv.seen)))
    # Each layer on its own: the filter the server applies, and the check after.
    from ..client import belongs, in_package
    flt = in_package("com.big")
    out.append(("the server-side filter takes the package and its no-service procedures, "
                "not a sibling",
                _Served.match({"serviceName": "com.big.Svc"}, flt)
                and _Served.match({"serviceName": None, "name": "com.big.lonely"}, flt)
                and not _Served.match({"serviceName": "com.bigcorp.Svc"}, flt)
                and not _Served.match({"serviceName": None, "name": "com.bigcorp.x"}, flt)))
    out.append(("and so does the check after it",
                belongs("com.big.Svc", "com.big") and belongs("com.big", "com.big")
                and not belongs("com.bigcorp.Svc", "com.big") and not belongs("", "com.big")))
    out.append(("procedure_fqn reads both shapes",
                procedure_fqn({"name": "op", "serviceName": "a.S"}) == "a.S.op"
                and procedure_fqn({"name": "a.op", "serviceName": None}) == "a.op"))

    nope = _Served({"procedures": [{"name": "p%d" % i} for i in range(1000)]}).client
    try:
        nope.select_all("procedures")
        said = ""
    except VantiqError as exc:
        said = str(exc)
    out.append(("a full page with no `_id` is refused, not taken as everything",
                "without `_id`" in said))

    srv.seen[:] = []
    out.append(("the namespace is read off the server's own types, past one page (%s)"
                % c.namespace(), c.namespace() == "mine"
                and len([1 for m, p, _q, _a in srv.seen if p == "types"]) == 2))
    try:
        c.assert_namespace("elsewhere")
        refused = False
    except VantiqError as exc:
        refused = "`mine`" in str(exc) and "`elsewhere`" in str(exc)
    out.append(("assert_namespace refuses a namespace the token is not in", refused))
    empty = _Served({"types": [{"_id": "1", "name": "system.X", "ars_namespace": "system"}]})
    try:
        empty.client.namespace()
        guessed = True
    except VantiqError:
        guessed = False
    out.append(("with no types of its own, the namespace is refused, not guessed",
                not guessed))

    # An error can arrive inside a 200, shaped like a result set.
    shaped = [{"code": "io.vantiq.x", "message": "no"}]
    out.append(("an error list inside a 200 is recognised as an error",
                looks_like_error(shaped) and not looks_like_error([{"name": "a", "x": 1}])))
    lying = _Served({"procedures": shaped})
    try:
        lying.client.call("GET", "procedures")
        caught = False
    except VantiqError as exc:
        caught = "200 carrying an error" in str(exc)
    out.append(("call() raises on it rather than returning it as rows", caught))
    broken = _Served()
    broken.answer = lambda *a: (500, [{"code": "boom", "message": "m"}])
    try:
        broken.client.select("procedures")
        raised = False
    except VantiqError as exc:
        raised = "500" in str(exc)
    out.append(("a failed select raises; an empty list always means nothing matched", raised))

    ex = _Served(replies={"com.big.Svc.fail": (400, [{"code": "c", "message": "m"}])})
    try:
        ex.client.execute("com.big.Svc.fail")
        msg = ""
    except VantiqError as exc:
        msg = str(exc)
    out.append(("execute raises on a refusal, naming the procedure",
                "com.big.Svc.fail -> 400" in msg
                and ex.client.execute("com.big.Svc.ok") == {"ok": True}))

    d = _Served(docs={"guide.md": "# served"})
    body = d.client.document("guide.md")
    out.append(("document() reads the served bytes at /docs/, not the metadata record",
                body == "# served" and d.seen[-1][1:] == ("docs/guide.md", {}, False)))

    w = _Served({"procedures": []})
    row = w.client.upsert("procedures", {"name": "op", "serviceName": "com.a.S", "script": "x"})
    sent = [q for m, p, q, _a in w.seen if m == "GET"][-1]
    out.append(("upsert proves the write by reading it back, keyed by service and name",
                row.get("name") == "op"
                and _json.loads(sent["where"]) == {"name": "op", "serviceName": "com.a.S"}))
    lost = _Served({"procedures": []}, drop_writes=True)
    try:
        lost.client.upsert("procedures", {"name": "op", "script": "x"})
        missing = ""
    except VantiqError as exc:
        missing = str(exc)
    out.append(("a write that answered 200 and is not there is an error",
                "is not there" in missing))

    # put: the GET-change-PUT round trip, with the server's own fields out (NR-36).
    from ..client import diff_snapshot
    p = _Served()
    status, _b = p.client.put("genaiflows", "com.acme.flow", {
        "_id": "x", "name": "com.acme.flow", "ars_version": 3, "ars_modifiedBy": "me",
        "vailErrors": None, "currentState": "bound", "steps": [1]})
    out.append(("put sends the record back without the fields the server manages (NR-36)",
                status == 200 and p.puts == [("genaiflows/com.acme.flow",
                                              {"name": "com.acme.flow", "steps": [1]})]))
    # A PUT body meets the same traps as a POST (SC-A05), and is never sent.
    # _Served replaces raw(), where the traps are; this client has the real
    # one, and a port nothing listens on, so a request that got out would
    # come back as status 0 rather than be refused.
    from ..client import Client
    try:
        Client(server="http://127.0.0.1:9", token="t").put(
            "types", "com.acme.T", {"name": "com.acme.T", "indexes": [{"keys": {"id": 1}}]})
        refused = False
    except VantiqError as exc:
        refused = "list of field names" in str(exc)
    out.append(("a type update with an index keyed by a map is refused before it is sent",
                refused))

    # snapshot and diff_snapshot: what a push says it changed.
    tables = {
        "procedures": [{"_id": "1", "name": "op", "serviceName": "com.acme.Svc", "ars_version": 1},
                       {"_id": "2", "name": "com.acme.lonely", "serviceName": None,
                        "ars_version": 1},
                       {"_id": "3", "name": "x", "serviceName": "com.acmecorp.Svc",
                        "ars_version": 1}],
        "services": [{"_id": "s", "name": "com.acme.Svc", "ars_version": 2}]}
    s = _Served(tables, refuse=("types",))
    before = s.client.snapshot("com.acme", resources=("procedures", "services", "types"))
    out.append(("snapshot covers the package, its no-service procedures, not a sibling, "
                "and skips what it cannot read",
                before == {"procedures/com.acme.Svc.op": 1, "procedures/com.acme.lonely": 1,
                           "services/com.acme.Svc": 2}))
    tables["procedures"][0]["ars_version"] = 2
    del tables["procedures"][1]
    tables["procedures"].append({"_id": "4", "name": "new", "serviceName": "com.acme.Svc",
                                 "ars_version": 1})
    after = s.client.snapshot("com.acme", resources=("procedures", "services", "types"))
    out.append(("and diff_snapshot says what was added, removed and changed",
                diff_snapshot(before, after) == (["procedures/com.acme.Svc.new"],
                                                 ["procedures/com.acme.lonely"],
                                                 ["procedures/com.acme.Svc.op"])))
    return out


def transport_cases():
    """The client's connections, against a stand-in server on this machine.

    Opening a connection was most of the hooks' time, so connections are kept
    and reused. These hold that one is reused; that a dead one is replaced,
    and a READ sent again; that a WRITE is never sent twice; and that a proxy
    and a redirect are honoured as urllib honoured them.
    """
    import contextlib
    import http.server
    import json as _json
    import threading
    import time as _time
    from ..client import Client

    seen = {"connections": 0, "requests": []}
    mode = {}
    lock = threading.Lock()

    class StandIn(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self):
            with lock:
                seen["connections"] += 1
            http.server.BaseHTTPRequestHandler.setup(self)

        def log_message(self, *args):
            pass

        def reply(self, status, body, headers=()):
            data = b"" if body is None else _json.dumps(body).encode("utf-8")
            self.send_response(status)
            for k, v in headers:
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            if mode.pop("close_after", False):
                self.close_connection = True    # as a server closing an idle connection

        def answer(self, method):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            seen["requests"].append((method, self.path, self.headers.get("Authorization")))
            if mode.get("hang_up") == method:
                mode.pop("hang_up")
                self.close_connection = True    # read the request, then hang up unanswered
                return
            if self.path.endswith("/missing"):
                return self.reply(400, [{"code": "io.vantiq.resource.not.found",
                                         "message": "m"}])
            if self.path.startswith("http://"):
                return self.reply(200, {"via": "proxy"})
            if self.path.endswith("/moved"):
                return self.reply(302, None, [("Location", "/api/v1/resources/procedures/x")])
            return self.reply(200, {"name": self.path.rsplit("/", 1)[-1]})

        def do_GET(self):
            self.answer("GET")

        def do_POST(self):
            self.answer("POST")

    @contextlib.contextmanager
    def proxies(**values):
        """The *_proxy environment, replaced for the duration. With any of them
        set, urllib reads only the environment - not the Windows registry - so
        the result does not depend on the machine running the test. urllib
        reads it once, into the opener it builds on first use, so that opener
        is dropped on the way in and out."""
        import urllib.request

        def ours():
            return [k for k in os.environ if k.lower().endswith("_proxy")]
        saved = dict((k, os.environ[k]) for k in ours())
        for k in ours():
            del os.environ[k]
        os.environ.update(values)
        urllib.request.install_opener(None)
        try:
            yield
        finally:
            for k in ours():
                del os.environ[k]
            os.environ.update(saved)
            urllib.request.install_opener(None)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    here = "http://127.0.0.1:%d" % server.server_address[1]
    out = []

    def posts():
        return len([r for r in seen["requests"] if r[0] == "POST"])

    try:
        with proxies(NO_PROXY="127.0.0.1,localhost"):
            c = Client(server=here, token="t", timeout=5)
            got = [c.raw("GET", "procedures/p%d" % i) for i in range(10)]
            gone = c.raw("GET", "procedures/missing")
            out.append(("ten reads share one connection (%d opened)" % seen["connections"],
                        seen["connections"] == 1
                        and all(s == 200 and b["name"] == "p%d" % i
                                for i, (s, b) in enumerate(got))))
            out.append(("an error status and its body come back as before",
                        gone[0] == 400 and gone[1][0]["code"] == "io.vantiq.resource.not.found"
                        and seen["requests"][0][2] == "Bearer t"))

            mode["hang_up"] = "GET"
            before = seen["connections"]
            s, b = c.raw("GET", "procedures/again")
            out.append(("a read the server hung up on is sent again, on a new connection",
                        s == 200 and b["name"] == "again" and seen["connections"] == before + 1))

            mode["hang_up"] = "POST"
            sent = posts()
            s, b = c.raw("POST", "procedures", {"name": "p"})
            out.append(("a write that got no answer is not sent again (status %s)" % s,
                        s == 0 and posts() == sent + 1))

            mode["close_after"] = True
            c.raw("GET", "procedures/then-closed")
            _time.sleep(0.2)
            sent = posts()
            s, b = c.raw("POST", "procedures", {"name": "p"})
            out.append(("a connection the server closed while idle is replaced before a write",
                        s == 200 and posts() == sent + 1))

            s, b = c.raw("GET", "procedures/moved")
            out.append(("a redirect on a read is followed, as urllib followed it",
                        s == 200 and b == {"name": "x"}))
            c.close()

            s, b = Client(server="http://127.0.0.1:1", token="t", timeout=5).raw("GET", "x")
            out.append(("no server at all is status 0, with the reason",
                        s == 0 and isinstance(b, str) and len(b) > 5))

            # Two mistakes type-checking found, each now a clear refusal: a
            # token with no server failed later on `None + str`, and an address
            # with no host inside http.client.
            from ..client import VantiqError as _VE
            said = []
            for make in (lambda: Client(token="t"),
                         lambda: Client(server="http://", token="t").raw("GET", "x")):
                try:
                    make()
                    said.append("accepted")
                except _VE as exc:
                    said.append(str(exc))
                except Exception as exc:  # what each did before: a crash
                    said.append("crashed: %r" % exc)
            out.append(("a token with no server, or a server with no host, is refused clearly",
                        "needs the server" in said[0] and "has no host" in said[1]))

        with proxies(HTTP_PROXY=here, NO_PROXY="127.0.0.1,localhost"):
            s, b = Client(server="http://vantiq.invalid", token="t", timeout=5).raw("GET", "x")
            out.append(("a proxy set in the environment is used, as urllib used it",
                        s == 200 and b == {"via": "proxy"}))
            s, b = Client(server="http://vantiq.invalid", token="t", timeout=5).raw(
                "GET", "procedures/missing")
            out.append(("through the proxy, an error status comes back with its body",
                        s == 400 and b[0]["code"] == "io.vantiq.resource.not.found"))
        with proxies(HTTP_PROXY="http://127.0.0.1:1", NO_PROXY="127.0.0.1,localhost"):
            s, b = Client(server="http://vantiq.invalid", token="t", timeout=5).raw("GET", "x")
            out.append(("a proxy that does not answer is status 0, with the reason",
                        s == 0 and isinstance(b, str) and len(b) > 5))
    finally:
        server.shutdown()
        server.server_close()
    return out
