# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""The VIA connection, the REST traps the client refuses, and the client's
kept connections.
"""
import io
import os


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
            if self.path.startswith("http://"):
                return self.reply(200, {"via": "proxy"})
            if self.path.endswith("/moved"):
                return self.reply(302, None, [("Location", "/api/v1/resources/procedures/x")])
            if self.path.endswith("/missing"):
                return self.reply(400, [{"code": "io.vantiq.resource.not.found",
                                         "message": "m"}])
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

        with proxies(HTTP_PROXY=here, NO_PROXY="127.0.0.1,localhost"):
            s, b = Client(server="http://vantiq.invalid", token="t", timeout=5).raw("GET", "x")
            out.append(("a proxy set in the environment is used, as urllib used it",
                        s == 200 and b == {"via": "proxy"}))
    finally:
        server.shutdown()
        server.server_close()
    return out
