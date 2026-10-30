# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""The command line, and what a copy of the harness contains.
"""
import io
import os
import sys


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
        return [
            ("a `package` copy carries LICENSE and NOTICE",
             all(os.path.exists(os.path.join(pkg, f)) for f in ("LICENSE", "NOTICE"))),
            ("an `install` copy carries LICENSE and NOTICE",
             all(os.path.exists(os.path.join(vendored, f)) for f in ("LICENSE", "NOTICE"))),
            ("the vendored copy exposes no generic top-level module (found: %s)"
             % (", ".join(top) or "none"), top == ["vq.py"]),
            ("an upgrade removes what a flat-layout copy left behind",
             not os.path.exists(os.path.join(vendored, "client.py"))),
            ("an upgrade installs over a previous copy whose folder is read-only",
             reinstalled),
            ("`package` never deletes in a directory it does not own",
             io.open(os.path.join(pkg, "client.py"), encoding="utf-8").read() == "# theirs"),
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
            try:
                cli.main(["push", root, "com.acme", "--force"])
                refused = ""
            except SystemExit as exc:
                refused = str(exc)
        finally:
            push.run = real_run
        out.append(("`push --allow-drift` reaches the drift gate",
                    seen.get("allow_drift") is True))
        out.append(("an unknown push flag is refused rather than ignored",
                    refused.startswith("push takes one flag")))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return out
