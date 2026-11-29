# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""The command line, and what a copy of the harness contains.
"""
import io
import os
import sys


def _dead_links(root):
    """(dead, checked): the relative Markdown links under `root`, and those whose
    target is not there. Code spans and fences hold examples, not links."""
    import re
    dead, checked = [], 0
    for folder, _dirs, files in os.walk(root):
        for fn in files:
            if not fn.endswith(".md"):
                continue
            path = os.path.join(folder, fn)
            text = io.open(path, encoding="utf-8").read()
            prose = re.sub(r"`[^`\n]*`", "", re.sub(r"(?ms)^```.*?^```", "", text))
            for target in re.findall(r"\[[^\]]*\]\(([^)\s]+)\)", prose):
                target = target.partition("#")[0]
                if not target or re.match(r"[a-z]+:", target):
                    continue
                checked += 1
                if not os.path.exists(os.path.normpath(os.path.join(folder, target))):
                    dead.append("%s -> %s" % (os.path.relpath(path, root).replace(os.sep, "/"),
                                              target))
    return dead, checked


def copy_cases():
    """What a copy of the harness contains, and what it must not.

    Apache-2.0 requires LICENSE and NOTICE in every redistribution. The vendored
    copy must expose exactly one importable name, `vantiq_harness`: the flat
    layout put twelve generic module names on the project's sys.path. And
    `package` writes wherever it is told, so it must never delete there.
    """
    import contextlib
    import shutil
    import subprocess
    import tempfile
    from .. import cli as vq
    root = tempfile.mkdtemp()
    try:
        pkg = os.path.join(root, "pkg")
        os.makedirs(pkg)
        io.open(os.path.join(pkg, "README.md"), "w", encoding="utf-8").write("theirs")
        io.open(os.path.join(pkg, "client.py"), "w", encoding="utf-8").write("# theirs")
        proj = os.path.join(root, "proj")
        vendored = os.path.join(proj, "tools", "vharness")
        os.makedirs(vendored)
        # what a flat-layout copy left behind
        for stale in ("client.py", "lint.py", "hooks.py"):
            io.open(os.path.join(vendored, stale), "w", encoding="utf-8").write("# old")
        # what a copy carried before the learnings stopped being distributed
        os.makedirs(os.path.join(vendored, "learnings"))
        io.open(os.path.join(vendored, "learnings", "VANTIQ-LEARNINGS-XX.md"), "w",
                encoding="utf-8").write("# old")
        with contextlib.redirect_stdout(io.StringIO()):
            vq.cmd_package(pkg)
            vq.cmd_install(proj)
        # An upgrade installs over the previous copy. On Windows a checkout in
        # OneDrive passes the read-only attribute on to every copied folder,
        # and removing the old copy failed with "Access is denied". Make the
        # copy's folder read-only the way that happens, and install again.
        import stat
        os.chmod(os.path.join(vendored, "vantiq_harness"), stat.S_IREAD | stat.S_IEXEC)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                vq.cmd_install(proj)
            reinstalled = os.path.exists(os.path.join(vendored, "vantiq_harness", "cli.py"))
        except (OSError, SystemExit):
            reinstalled = False
        top = sorted(n for n in os.listdir(vendored) if n.endswith(".py"))
        run = subprocess.run([sys.executable, os.path.join(vendored, "vq.py"), "--version"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             universal_newlines=True)
        # `package` into the directory it runs from deleted its own package.
        # Run it from the disposable vendored copy, never from this checkout.
        selfpack = subprocess.run([sys.executable, os.path.join(vendored, "vq.py"),
                                   "package", vendored],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  universal_newlines=True)
        survived = os.path.exists(os.path.join(vendored, "vantiq_harness", "cli.py"))
        # Every link, not a list of files: the list named four, while the README
        # linked to four more that a copy did not carry.
        dead, checked = _dead_links(pkg)
        from_checkout = os.path.isdir(os.path.join(vq.ROOT, "docs"))
        return [
            ("a `package` copy carries LICENSE and NOTICE",
             all(os.path.exists(os.path.join(pkg, f)) for f in ("LICENSE", "NOTICE"))),
            ("an `install` copy carries LICENSE and NOTICE",
             all(os.path.exists(os.path.join(vendored, f)) for f in ("LICENSE", "NOTICE"))),
            ("the vendored copy exposes no generic top-level module (found: %s)"
             % (", ".join(top) or "none"), top == ["vq.py"]),
            ("an upgrade removes what a flat-layout copy left behind",
             not os.path.exists(os.path.join(vendored, "client.py"))),
            # The learnings were pooled inside the company; no copy carries them.
            ("a `package` copy carries no learnings",
             not os.path.exists(os.path.join(pkg, "learnings"))),
            ("an upgrade takes out the learnings an older copy carried",
             not os.path.exists(os.path.join(vendored, "learnings"))),
            ("an upgrade installs over a previous copy whose folder is read-only",
             reinstalled),
            ("`package` never deletes in a directory it does not own",
             io.open(os.path.join(pkg, "client.py"), encoding="utf-8").read() == "# theirs"),
            ("a `package` copy from a checkout has no dead link in its documents (%d checked%s)"
             % (checked, "; dead: " + ", ".join(dead[:3]) if dead else ""),
             not from_checkout or (checked > 0 and not dead)),
            ("the vendored copy runs on its own (%s)" % run.stdout.strip()[:40],
             run.returncode == 0 and run.stdout.startswith("vantiq-harness ")),
            ("`package` refuses to copy into itself, and deletes nothing",
             selfpack.returncode != 0 and "into itself" in selfpack.stdout and survived),
        ]
    finally:
        # The copies carry read-only folders on some machines (see above), and
        # ignore_errors alone would leave them in the temp directory every run.
        if sys.version_info >= (3, 12):
            shutil.rmtree(root, onexc=vq._force_remove)
        else:
            shutil.rmtree(root, onerror=vq._force_remove)


def cli_cases():
    """The command line's own handling of what a user types."""
    import contextlib
    import shutil
    import tempfile
    from .. import cli
    out = []
    root = tempfile.mkdtemp()
    try:
        big = "<html>" + "x" * 5000 + "</html>"
        for name in ("admin.html", "terminal.js", "app.min.js", "vendor-min.js", "tiny.html"):
            io.open(os.path.join(root, name), "w", encoding="utf-8").write(
                "<p>small</p>" if name == "tiny.html" else big)
        seen = sorted(os.path.basename(p) for p in cli.console_files(root))
        out.append(("`ui` lints admin.html and terminal.js (it skipped anything with `min.`)",
                    seen == ["admin.html", "terminal.js"]))
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                cli.main(["asset", os.path.join(root, "no such folder")])
            said = ""
        except SystemExit as exc:
            said = str(exc)
        out.append(("`asset` on a missing path is a message, not a traceback",
                    said.startswith("no such directory")))
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            code = cli.main(["check"])
        out.append(("wrong arguments are reported as such, with exit status 2",
                    code == 2 and "wrong arguments" in buf.getvalue()))

        # The banner names the build, from Context.buildInfo, and says so when
        # the server will not tell it.
        from ..client import Client as _Client

        class BuildClient(_Client):
            def __init__(self, reply):
                self._build, self.reply, self.calls = None, reply, []

            def raw(self, method, path, body=None, query=None, api=True):
                self.calls.append((method, path))
                return self.reply

        bc = BuildClient((200, {"buildVersion": "1.45.0-SNAPSHOT",
                                "buildCommit": "59dfc4dd6ff1745730e593a1453fa5070bf0c306",
                                "buildDate": "Thu Oct 22 22:27:13 UTC 2026"}))
        line = cli.build_line(bc)
        cli.build_line(bc)
        out.append(("the banner names the build and its commit (%s)" % line.strip()[:40],
                    "1.45.0-SNAPSHOT" in line and "59dfc4d" in line
                    and bc.calls == [("POST", "procedures/Context.buildInfo")]))
        refused = cli.build_line(BuildClient((403, [{"code": "io.vantiq.authorization"}])))
        out.append(("a server that will not say gives an honest banner, not a guess",
                    "could not be determined" in refused))

        # The drift gate tells the user to re-run with --allow-drift. Until it
        # was a flag, nothing on the command line could pass it.
        from .. import push
        seen = {}

        def record(project, package, allow_drift=False, **kw):
            seen["allow_drift"] = allow_drift
            return 0

        real_run, push.run = push.run, record
        try:
            cli.main(["push", root, "com.acme", "--allow-drift"])
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                refused = cli.main(["push", root, "com.acme", "--force"])
        finally:
            push.run = real_run
        out.append(("`push --allow-drift` reaches the drift gate",
                    seen.get("allow_drift") is True))
        out.append(("an unknown flag is refused, against the command's own usage",
                    refused == 2 and "unrecognized arguments: --force" in buf.getvalue()
                    and "usage: vq.py push" in buf.getvalue()))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return out


def command_cases():
    """Each command as a user runs it, through `main`, against an in-memory
    namespace: check, health, ui, asset and their --json, init, and hooks.

    Until these, the commands themselves were exercised only by hand.
    """
    import contextlib
    import json
    import shutil
    import tempfile
    from .. import cli
    from .case_connections import _Served

    def run(argv):
        """(exit status, what it printed). A SystemExit's message is the output."""
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            try:
                code = cli.main(argv)
            except SystemExit as exc:
                return "exit", str(exc)
        return code, buf.getvalue()

    head = "package com.acme.app\n\nPROCEDURE Svc.%s(): Object\n\n"
    loop = "var i = 0\nwhile (i < 3) {\n    i = i + 1\n}\nreturn i\n"
    build = {"buildVersion": "1.45.0-SNAPSHOT", "buildCommit": "59dfc4d", "buildDate": "d"}

    def namespace(procs, services=("com.acme.app.Svc",)):
        c = _Served({
            "services": [{"_id": "s%d" % i, "name": n} for i, n in
                         enumerate(list(services) + ["io.vantiq.Platform"])],
            "procedures": [dict(p, _id="p%03d" % i, ars_createdBy="dev",
                                ars_namespace="mine") for i, p in enumerate(procs)],
            "types": [{"_id": "t1", "name": "com.acme.app.T", "ars_namespace": "mine"}]},
            replies={"Context.buildInfo": (200, build)}).client
        c.connection = {"name": "vantiq", "scope": "project", "host": "vantiq.example",
                        "others": []}
        return c

    linted = namespace([
        {"name": "ok", "serviceName": "com.acme.app.Svc", "script": head % "ok" + "return 1\n"},
        {"name": "loop", "serviceName": "com.acme.app.Svc", "script": head % "loop" + loop}])
    out = []
    root = tempfile.mkdtemp()
    served = {"client": linted}
    # The Client class is replaced, not _client, so the real banner code runs:
    # --json has to keep it off stdout, and only this can show it does.
    real_client = cli.Client
    cli.Client = lambda repo=None: served["client"]
    try:
        bare = os.path.join(root, "bare")
        os.makedirs(bare)

        code, text = run(["check", bare])
        out.append(("check names the connection, discovers the package, and lints what is "
                    "deployed, saying how much",
                    code == 1 and "VIA connection 'vantiq'" in text and "com.acme.app" in text
                    and "while-loop" in text and "2 procedures linted" in text))
        code, text = run(["check", bare, "--json"])
        try:
            doc = json.loads(text)
        except ValueError:
            doc = {}
        out.append(("check --json prints one JSON document, and only that",
                    doc.get("command") == "check" and doc.get("linted") == 2
                    and doc.get("clean") is False and doc.get("source") == "deployed"))
        out.append(("with the finding, the namespace and the build inside it",
                    [f.get("rule") for f in doc.get("findings", [])] == ["while-loop"]
                    and doc.get("namespace") == "mine"
                    and (doc.get("build") or {}).get("buildVersion") == "1.45.0-SNAPSHOT"
                    and code == 1))

        code, text = run(["check", bare, "com.nothing"])
        out.append(("a package with nothing in it is exit 1, not a clean result",
                    code == 1 and "nothing to lint" in text and "clean" not in text))
        code, text = run(["check", bare, "com.nothing", "--json"])
        doc = json.loads(text) if text.strip().startswith("{") else {}
        out.append(("and in JSON, linted 0 and not clean",
                    doc.get("linted") == 0 and doc.get("clean") is False))

        tree = os.path.join(root, "tree")
        os.makedirs(os.path.join(tree, "src", "procedures", "Svc"))
        io.open(os.path.join(tree, "src", "procedures", "Svc", "ok.vail"), "w",
                encoding="utf-8").write(head % "ok" + "return 1\n")
        code, text = run(["check", tree])
        out.append(("with a source tree, check lints that, and counts the files",
                    code == 0 and "1 .vail file linted; clean" in text))

        served["client"] = namespace([
            {"name": "ok", "serviceName": "com.acme.app.Svc", "script": "x",
             "vailErrors": [{"message": "does not compile"}]}])
        code, text = run(["health", bare])
        out.append(("health reports what will not compile, exit 1",
                    code == 1 and "procedure/Svc.ok" in text))
        code, text = run(["health", bare, "--json"])
        doc = json.loads(text) if text.strip().startswith("{") else {}
        out.append(("health --json carries the errors",
                    doc.get("command") == "health" and doc.get("clean") is False
                    and "procedure/Svc.ok" in doc.get("errors", {})))
        served["client"] = linted
        code, text = run(["health", bare])
        out.append(("and is exit 0 on a package that compiles", code == 0))

        # Piped on Windows, output is cp1252, and a compile error quoting a
        # character outside it crashed the command.
        served["client"] = namespace([
            {"name": "ok", "serviceName": "com.acme.app.Svc", "script": "x",
             "vailErrors": [{"message": "unexpected token near \"Température ✓\""}]}])
        real_out = sys.stdout
        sys.stdout = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        try:
            try:
                code = cli.main(["health", bare])
            except UnicodeEncodeError as exc:
                code = "crashed: %s" % exc
            sys.stdout.flush()
            printed = sys.stdout.buffer.getvalue().decode("cp1252")
        finally:
            sys.stdout = real_out
        out.append(("output a pipe cannot encode is escaped, not a crash (%s)" % code,
                    code == 1 and "\\u2713" in printed and "Température" in printed))
        served["client"] = linted

        console = os.path.join(root, "console")
        os.makedirs(console)
        io.open(os.path.join(console, "app.js"), "w", encoding="utf-8").write(
            "x" * 4000 + "\nconst ws = new WebSocket(u);\nws.send(JSON.stringify("
            "{op: \"subscribe\", resourceId: \"/topics/triage/escalations\"}))\n")
        code, text = run(["ui", console, "--json"])
        doc = json.loads(text) if text.strip().startswith("{") else {}
        out.append(("ui --json carries its findings, by file",
                    code == 1 and doc.get("linted") == 1 and any(
                        f.get("rule") == "topic-subscription" and f.get("file") == "app.js"
                        for f in doc.get("findings", []))))

        asset = os.path.join(root, "asset")
        os.makedirs(os.path.join(asset, "projects"))
        io.open(os.path.join(asset, "projects", "thing.json"), "w", encoding="utf-8").write(
            json.dumps({"name": "com.acme.Thing", "isAssembly": True}))
        code, text = run(["asset", asset, "--json"])
        doc = json.loads(text) if text.strip().startswith("{") else {}
        out.append(("asset --json carries its findings (%d)" % len(doc.get("findings", [])),
                    doc.get("command") == "asset" and doc.get("checked") == 1
                    and doc.get("clean") is False and doc.get("findings")
                    and all("rule" in f and "message" in f for f in doc["findings"])))

        # init: the command the README says to start with.
        proj = os.path.join(root, "proj")
        os.makedirs(proj)
        io.open(os.path.join(proj, "CLAUDE.md"), "w", encoding="utf-8").write(
            "# Mine\n\nmy own notes\n")
        code, text = run(["init", proj])
        code2, _text2 = run(["init", proj])
        # The self-test gives every group an empty home folder, so `init` finds
        # no connection at user scope: not the developer's, and not CI's.
        out.append(("these run with an empty home folder, not the developer's",
                    os.path.expanduser("~").startswith(tempfile.gettempdir())
                    and not os.listdir(os.path.expanduser("~"))
                    and "warning:" in text))
        md = io.open(os.path.join(proj, "CLAUDE.md"), encoding="utf-8").read()
        settings = os.path.join(proj, ".claude", "settings.local.json")
        vendored = os.path.join(proj, "tools", "vharness")
        out.append(("init vendors the harness, self-test included, and its licence",
                    code == 0 and os.path.exists(os.path.join(vendored, "vq.py"))
                    and os.path.exists(os.path.join(vendored, "vantiq_harness", "selftest",
                                                    "__init__.py"))
                    and all(os.path.exists(os.path.join(vendored, f))
                            for f in ("LICENSE", "NOTICE", "NOTES.md"))))
        out.append(("it keeps the project's CLAUDE.md, and a re-run does not add a second section",
                    code2 == 0 and md.startswith("# Mine\n\nmy own notes")
                    and md.count(cli.MARK_BEGIN) == 1 and md.count(cli.MARK_END) == 1))
        ours = json.load(io.open(settings, encoding="utf-8")) if os.path.exists(settings) else {}
        out.append(("and installs both hooks",
                    sorted((ours.get("hooks") or {})) == ["PostToolUse", "Stop"]))

        quiet = os.path.join(root, "nohooks")
        os.makedirs(quiet)
        code, text = run(["init", quiet, "--no-hooks"])
        out.append(("init --no-hooks leaves the hooks out",
                    code == 0 and not os.path.exists(
                        os.path.join(quiet, ".claude", "settings.local.json"))))

        code, text = run(["hooks", proj, "off"])
        off = json.load(io.open(settings, encoding="utf-8"))
        code_on, _t = run(["hooks", proj, "on"])
        on = json.load(io.open(settings, encoding="utf-8"))
        out.append(("hooks off removes them, hooks on puts them back",
                    code == 0 and not off.get("hooks") and code_on == 0
                    and sorted(on.get("hooks", {})) == ["PostToolUse", "Stop"]))
        code, text = run(["hooks", bare, "on"])
        out.append(("hooks on in a project without the harness says to run init",
                    code == "exit" and "vq.py init" in text))

        # The --json shape: versioned, and exactly what docs/commands.md documents,
        # so a pipeline built on it is not broken by a field nobody announced.
        import re as _re
        served["client"] = linted
        emitted = {}
        for argv in (["check", bare, "--json"], ["health", bare, "--json"],
                     ["ui", console, "--json"], ["asset", asset, "--json"]):
            code, text = run(argv)
            d = json.loads(text) if text.strip().startswith("{") else {}
            each = set()
            for f in d.get("findings") or []:
                each |= set(f)
            emitted[argv[0]] = (d.get("schema"), set(d), each)
        out.append(("every --json document says its schema version (%s)"
                    % sorted(set(v[0] for v in emitted.values()), key=str),
                    all(v[0] == cli.JSON_SCHEMA == 1 for v in emitted.values())))
        reference = os.path.join(cli.ROOT, "docs", "commands.md")
        if os.path.exists(reference):
            table = io.open(reference, encoding="utf-8").read().split("Schema 1:", 1)[-1]
            documented = {}
            for row in table.strip().split("\n\n")[0].splitlines()[2:]:
                cells = [c.strip() for c in row.strip().strip("|").split("|")]
                fields = set(_re.findall(r"`(\w+)`", cells[1])) - {"tree", "deployed"}
                documented[cells[0].strip("`")] = (fields, set(_re.findall(r"`(\w+)`", cells[2])))
            drift = sorted(k for k in emitted if k not in documented
                           or emitted[k][1] != documented[k][0]
                           or (emitted[k][2] and emitted[k][2] != documented[k][1]))
            out.append(("each document has exactly the fields docs/commands.md lists (drift: %s)"
                        % (", ".join(drift) or "none"),
                        not drift and set(documented) == set(emitted)))
        else:
            out.append(("(docs/commands.md is not in this copy; its field list is checked in "
                        "the checkout)", True))

        # With no application package in the namespace, every command that
        # needs one says so. `ops` went on with None, and the package filter
        # raised a TypeError; typing cli.py found it.
        served["client"] = namespace([], services=())
        said = []
        for cmd in ("check", "health", "ops"):
            try:
                code, text = run([cmd, bare])
            except Exception as exc:  # what ops did: a traceback, not a message
                code, text = "crashed", repr(exc)
            said.append(code == "exit" and "could not find an application package" in text)
        served["client"] = linted
        out.append(("with no application package, check, health and ops each say so (%s)"
                    % said, all(said)))

        import subprocess
        p = subprocess.run([sys.executable, "-m", "vantiq_harness", "--version"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True, cwd=cli.ROOT)
        out.append(("`python -m vantiq_harness` runs the same command line",
                    p.returncode == 0 and p.stdout.startswith("vantiq-harness ")))

        code, text = run(["check", "-h"])
        out.append(("every command has its own help",
                    code == 0 and "usage: vq.py check" in text and "--json" in text))
    finally:
        cli.Client = real_client
        shutil.rmtree(root, ignore_errors=True)
    return out
