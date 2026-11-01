# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Check the harness against a real namespace: what the self-test cannot.

    python maintainers/live_check.py --project <folder>
    python maintainers/live_check.py --project <folder> --write [--package P]
                                     [--expect-namespace NS] [--lock DIR]

`<folder>` is a project whose Claude Code configuration holds a VIA connection;
the harness reads it as every command does. Each check prints ok or FAIL, and
the exit status is 1 if any failed.

Without --write it only reads, apart from the builtin `Context.buildInfo`
every command executes to name the build:

  - the connection, the namespace the token reads, and the build;
  - paging: every procedure read in pages equals one read of them all;
  - the package filter on the server equals the same filter applied locally;
  - procedure bodies from the listing equal their single GETs;
  - `check --json` and `health --json` parse, and carry no credential;
  - the hooks read a real procedure and its service back with GETs only;
  - not-found is HTTP 400, `io.vantiq.resource.not.found` (NR-33).

With --write it also writes a scratch package - by default
com.vantiq.harness.scratch, refused if anything is already in it - and
exercises push, ops, and a procedure in no service, then deletes everything
it wrote and checks that it is gone, whatever happened in between. It writes
in the namespace the token belongs to; --expect-namespace refuses any other.
--lock takes a lock directory first, for namespaces several people share.
"""
import argparse
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vantiq_harness import hooks, push  # noqa: E402
from vantiq_harness.cli import discover_package  # noqa: E402
from vantiq_harness.client import (Client, VantiqError, belongs, in_package,  # noqa: E402
                                   is_not_found, named_in, procedure_fqn)
from vantiq_harness.credentials import TOKEN_SHAPE  # noqa: E402

VQ = os.path.join(ROOT, "vq.py")


class Run(object):
    """The checks so far, printed as they happen."""

    def __init__(self):
        self.results = []

    def section(self, title):
        print("\n=== %s" % title)

    def check(self, label, ok, detail=""):
        self.results.append(bool(ok))
        print("  %s %s%s" % ("ok  " if ok else "FAIL", label,
                             ("\n      " + str(detail)[:900]) if not ok and detail else ""))
        return bool(ok)

    def failed(self):
        return self.results.count(False)


class Traced(Client):
    """A client that records every request it makes: method, path, status."""

    def __init__(self, *a, **kw):
        Client.__init__(self, *a, **kw)
        self.trace = []

    def raw(self, method, path, body=None, query=None, api=True):
        status, out = Client.raw(self, method, path, body, query, api)
        self.trace.append((method, path.split("?")[0], status))
        return status, out


def vq(*args):
    """Run vq.py as a user would: (exit status, stdout)."""
    p = subprocess.run([sys.executable, VQ] + list(args), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, universal_newlines=True, timeout=900)
    return p.returncode, p.stdout


@contextlib.contextmanager
def lock(path, wait=1800):
    """A directory as a lock: mkdir takes it, rmdir releases it.

    The holder writes `owner.txt` inside, saying who and since when, as the
    other sessions sharing a namespace do; a tool that waits says whom for.
    """
    if not path:
        yield
        return
    start, said = time.time(), False
    owner = os.path.join(path, "owner.txt")
    while True:
        try:
            os.mkdir(path)
            break
        except FileExistsError:
            if not said:
                try:
                    holder = io.open(owner, encoding="utf-8").read().strip()
                except OSError:
                    holder = "nobody says"
                print("waiting for the lock %s, held by: %s"
                      % (path, " / ".join(holder.splitlines())), flush=True)
                said = True
            if time.time() - start >= wait:
                raise SystemExit("could not take the lock %s in %ds" % (path, wait))
            time.sleep(5)
    io.open(owner, "w", encoding="utf-8").write(
        "vantiq-harness %s\n%s\n" % (os.path.basename(sys.argv[0]),
                                     time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
    print("took the lock %s" % path)
    try:
        yield
    finally:
        try:
            _release(path, owner)
        except PermissionError:
            # A synced folder - OneDrive - marks the new directory read-only,
            # and removal honours that: the first run of this tool left the
            # lock held. Clear the attribute and try once more.
            import stat
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
            _release(path, owner)
        print("released the lock %s" % path)


def _release(path, owner):
    if os.path.exists(owner):
        os.remove(owner)
    os.rmdir(path)


# ------------------------------------------------------------------ reads ---

def read_checks(run, project, package):
    c = Client(repo=project)
    run.section("connection")
    try:
        ns = c.namespace()
    except VantiqError as exc:
        ns = None
        run.check("the namespace the token reads", False, exc)
    else:
        run.check("the token reads namespace %s" % ns, True)
    build = c.build() or {}
    run.check("the build is %s, commit %s" % (build.get("buildVersion"),
                                              (build.get("buildCommit") or "")[:7]),
              build.get("buildVersion"))
    package = package or discover_package(c)
    run.check("the package is %s" % package, package)
    if not package:
        return None, ns

    run.section("whole reads, in pages")
    whole = c.select("procedures", props=["_id", "name", "serviceName"], limit=10000)
    if len(whole) < 10000:
        paged = c.select_all("procedures", props=["name", "serviceName"], page=100)
        run.check("%d procedures read in pages of 100 equal one read of them all"
                  % len(paged),
                  sorted(r["_id"] for r in whole) == [r["_id"] for r in paged])
    else:
        run.check("the namespace has 10,000 procedures or more; paging not compared", True)
    server_side = c.select_all("procedures", where=in_package(package),
                               props=["name", "serviceName"])
    local = [r for r in whole if belongs(procedure_fqn(r).rsplit(".", 1)[0], package)]
    run.check("the package filter on the server gives what it gives locally (%d)"
              % len(server_side),
              sorted(procedure_fqn(r) for r in server_side)
              == sorted(procedure_fqn(r) for r in local))
    listed = c.procedures(package)
    sample = sorted(listed)[:25]
    same = 0
    for fqn in sample:
        status, body = c.call("GET", "procedures/" + urllib.parse.quote(fqn))
        same += isinstance(body, dict) and (body.get("script") or "") == listed[fqn]
    run.check("bodies from the listing equal their single GETs (%d of %d sampled)"
              % (same, len(sample)), sample and same == len(sample))

    run.section("the commands, with --json")
    for cmd in ("check", "health"):
        code, out = vq(cmd, project, package, "--json")
        try:
            doc = json.loads(out)
        except ValueError:
            doc = {}
        run.check("%s --json: exit %s, one document, clean %s%s"
                  % (cmd, code, doc.get("clean"),
                     ", %s linted" % doc.get("linted") if cmd == "check" else ""),
                  code in (0, 1) and doc.get("command") == cmd
                  and (cmd != "check" or doc.get("linted")), out[-600:])
        run.check("%s --json carries no credential" % cmd,
                  not TOKEN_SHAPE.search(out) and "Bearer" not in out)

    run.section("the hooks, as Claude Code runs them, against a real procedure")
    with_svc = [r for r in server_side if r.get("serviceName")]
    if not with_svc:
        run.check("the package has a procedure in a service to read back", False)
    else:
        fqn = procedure_fqn(with_svc[0])
        status, rec = c.call("GET", "procedures/" + urllib.parse.quote(fqn))
        saved, state = hooks.STATE_ROOT, tempfile.mkdtemp(prefix="vh-live-")
        hooks.STATE_ROOT = state
        traced = []

        def make(server, proj):
            t = Traced(server=c.server, token=c._token, timeout=hooks.READ_TIMEOUT)
            t.connection = c.connection
            traced.append(t)
            return t
        try:
            payload = {"session_id": "live", "tool_name": "mcp__vantiq__upsert",
                       "tool_input": {"resource": "system.procedures",
                                      "instance": {"script": rec.get("script") or ""}},
                       "tool_response": [{"type": "text", "text": json.dumps(rec)},
                                         {"type": "text", "text": "REMINDER: ..."}]}
            env = {"CLAUDE_PROJECT_DIR": project}
            code, out, err = hooks.post_tool_use(payload, make_client=make, env=env)
            code2, out2, _e = hooks.stop({"session_id": "live"}, make_client=make, env=env)
        finally:
            hooks.STATE_ROOT = saved
            shutil.rmtree(state, ignore_errors=True)
        calls = [t for tr in traced for t in tr.trace]
        run.check("a write shaped as a real session sends it - the script, then VIA's "
                  "REMINDER - is read back, procedure and service",
                  sorted(p for _m, p, _s in calls[:2])
                  == sorted(["procedures/" + urllib.parse.quote(fqn, safe=""),
                             "services/" + urllib.parse.quote(rec.get("serviceName"),
                                                             safe="")]), calls)
        run.check("and Stop reads them again and reports (exit %s)" % code2,
                  code2 == 0 and out2 and len(calls) >= 4, out2)
        run.check("every request the hooks made was a GET (%d)" % len(calls),
                  calls and set(m for m, _p, _s in calls) == {"GET"})

    run.section("not-found (NR-33)")
    status, body = c.raw("GET", "procedures/" + package + ".NoSuchProcedureAnywhere")
    run.check("a missing procedure is HTTP %s, io.vantiq.resource.not.found" % status,
              is_not_found(status, body) and status == 400, body)
    return package, ns


# ----------------------------------------------------------------- writes ---

def write_checks(run, project, package):
    c = Traced(repo=project)
    svc = package + ".Probe"
    root = tempfile.mkdtemp(prefix="vh-push-")
    tree = os.path.join(root, "src", "procedures", "Probe")
    os.makedirs(tree)

    def proc(name, signature, body):
        io.open(os.path.join(tree, name + ".vail"), "w", encoding="utf-8").write(
            "package %s\n\n// Scratch procedure from maintainers/live_check.py; deleted "
            "when it finishes.\nSTATELESS PROCEDURE Probe.%s: Object\n\n%s\n"
            % (package, signature, body))

    def pushed(**kw):
        mark = len(c.trace)
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            code = push.run(root, package, client=c, **kw)
        writes = [t for t in c.trace[mark:] if t[0] != "GET"]
        return code, buf.getvalue(), writes

    lonely = "%s.lonelyBroken" % package
    try:
        run.section("push: a clean push, through every gate")
        proc("ping", "ping()", "return {ok: true}")
        code, out, writes = pushed()
        run.check("exit 0, verified by read-back, and executed",
                  code == 0 and "pushed: 1/1 verified by read-back" in out
                  and "smoke: 1/1 services execute" in out, out[-900:])
        status, svc_row = c.call("GET", "services/" + svc)
        explicit = isinstance(svc_row, dict) and svc_row.get("hasExplicitInterface")

        run.section("push: a changed signature")
        proc("ping", "ping(label String)", "return {ok: true, label: label}")
        code, out, writes = pushed()
        if explicit:
            run.check("the drift gate refuses it, exit 1, and names --allow-drift",
                      code == 1 and "INTERFACE DRIFT" in out and "--allow-drift" in out,
                      out[-900:])
            run.check("and nothing was written",
                      not [w for w in writes if w[1].startswith(("procedures", "services"))],
                      writes)
        else:
            run.check("no explicit interface, so no drift to refuse (exit %s)" % code,
                      code == 0, out[-900:])
        code, out, writes = pushed(allow_drift=True)
        run.check("with --allow-drift: pushed, interface rebuilt, executed",
                  code == 0, out[-900:])

        run.section("push: a procedure that does not compile")
        proc("broken", "broken()", "var x = ((1)\nreturn x")
        code, out, writes = pushed(allow_drift=True)
        run.check("the server accepted the write: %s"
                  % [w[2] for w in writes if w[:2] == ("POST", "procedures")],
                  any(w[:2] == ("POST", "procedures") and w[2] in (200, 201) for w in writes))
        run.check("and push failed anyway, at the vailErrors gate, calling the error new",
                  code == 1 and "VAIL ERRORS" in out and "(new)" in out, out[-900:])
        os.remove(os.path.join(tree, "broken.vail"))
        c.raw("DELETE", "procedures/%s.broken" % svc)

        run.section("ops")
        code, out = vq("ops", project, package, "Probe.ping")
        run.check("with the deleted procedure still in the interface, ops says why "
                  "(DM-08), exit 1", code == 1 and "could not be called: " in out
                  and "no daily figure" in out, out[-900:])
        code, out, writes = pushed(allow_drift=True)
        code, out = vq("ops", project, package, "Probe.ping")
        run.check("re-pushed, ops times the read model, exit 0",
                  code == 0 and "procedure calls per day" in out, out[-900:])
        code, out = vq("ops", project, package, "Probe.ping", "Probe.nope")
        run.check("a read model that does not exist is named, with no daily figure, exit 1",
                  code == 1 and "Probe.nope" in out and "no daily figure: 1 of 2" in out,
                  out[-900:])

        run.section("a procedure in no service")
        status, body = c.raw("POST", "procedures", {"script": "package %s\n\nPROCEDURE "
                                                              "lonelyBroken()\nvar x = ((1)"
                                                              "\nreturn x\n" % package})
        run.check("written with a package line and no service (HTTP %s)" % status,
                  status in (200, 201), body)
        code, out = vq("health", project, package, "--json")
        doc = json.loads(out) if out.strip().startswith("{") else {}
        run.check("health finds it does not compile",
                  code == 1 and "procedure/lonelyBroken" in doc.get("errors", {}), out[-900:])
    finally:
        run.section("clean up")
        c.raw("DELETE", "procedures/" + urllib.parse.quote(lonely))
        for r in c.select_all("procedures", where=in_package(package),
                              props=["name", "serviceName"]):
            c.raw("DELETE", "procedures/" + urllib.parse.quote(procedure_fqn(r)))
        for r in c.select_all("services", where=named_in(package), props=["name"]):
            c.raw("DELETE", "services/" + urllib.parse.quote(r["name"]))
        left = c.snapshot(package)
        run.check("nothing is left in %s" % package, not left, left)
        shutil.rmtree(root, ignore_errors=True)
        print("\nwrites made, in order:")
        for m, p, s in c.trace:
            if m != "GET" and p != "procedures/Context.buildInfo":
                print("   %-6s %-60s %s" % (m, p, s))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--project", required=True,
                    help="a folder whose Claude Code configuration has a VIA connection")
    ap.add_argument("--package", help="the package to read; discovered if omitted")
    ap.add_argument("--write", action="store_true",
                    help="also write, exercise and delete a scratch package")
    ap.add_argument("--scratch", default="com.vantiq.harness.scratch",
                    help="the package --write uses; refused if not empty")
    ap.add_argument("--expect-namespace", help="refuse to write anywhere else")
    ap.add_argument("--lock", help="a lock directory to hold while writing")
    args = ap.parse_args(argv)

    run = Run()
    started = time.time()
    try:
        package, ns = read_checks(run, args.project, args.package)
    except VantiqError as exc:
        raise SystemExit("cannot read the namespace: %s" % exc)
    if args.write:
        c = Client(repo=args.project)
        if args.expect_namespace:
            c.assert_namespace(args.expect_namespace)
        if c.snapshot(args.scratch):
            raise SystemExit("%s is not empty in %s; refusing to write there"
                             % (args.scratch, ns))
        with lock(args.lock):
            write_checks(run, args.project, args.scratch)
    print("\n%d check(s), %d failed, in %.0f s"
          % (len(run.results), run.failed(), time.time() - started))
    return 1 if run.failed() else 0


if __name__ == "__main__":
    sys.exit(main())
