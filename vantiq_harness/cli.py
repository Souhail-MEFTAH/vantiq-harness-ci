# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""vq: one entry point for the Vantiq harness.

    python vq.py check   <project> [package]   lint what is deployed
    python vq.py asset   <asset|workspace>     lint an assembly before publishing
    python vq.py ui      <project> [--house]   lint the console(s)
    python vq.py push    <project> <package> [--allow-drift]   the full pipeline, with gates
    python vq.py ops     <project> [package] [ReadModel ...]
    python vq.py health  <project> [package]   compile state, both levels
    python vq.py selftest                      prove the rules still hold
    python vq.py init    <project> [--no-hooks]  START HERE on a new project
    python vq.py hooks   <project> [on|off]    the Claude Code hooks on their own
    python vq.py install <project>             copy the files only, no CLAUDE.md
    python vq.py package <dest>                a clean copy to hand to someone else
    python vq.py --version                     the version of this copy

`<project>` is the folder you run Claude Code in, connected to Vantiq VIA at any
scope: local, the project's .mcp.json, or user. The package is discovered from the
namespace when omitted, because on a project you did not set up you will not
know it, and guessing wrong reports a clean sweep of nothing.
"""
import inspect
import os
import sys

from . import MIN_PYTHON, __version__
from .client import (Client, VantiqError, describe_connection,
                     find_connection)

PKG = os.path.dirname(os.path.abspath(__file__))
# The directory holding the package: a checkout, or a project's vendored
# tools/vharness. NOTES.md, learnings/, LICENSE and NOTICE live beside it.
ROOT = os.path.dirname(PKG)


def discover_package(client):
    """The package prefix this namespace's own services share.

    Everything under io.vantiq.* is platform infrastructure and is excluded, or
    a namespace with one app looks like it has two.
    """
    names = [s.get("name", "") for s in client.select("services", limit=500,
                                                      props=["name"])]
    pkgs = {}
    for n in names:
        if not n or n.startswith("io.vantiq."):
            continue
        parts = n.split(".")
        if len(parts) >= 3:
            pkgs.setdefault(".".join(parts[:3]), 0)
            pkgs[".".join(parts[:3])] += 1
    if not pkgs:
        return None
    return max(pkgs.items(), key=lambda kv: kv[1])[0]


def _client(project):
    """A client on the VIA connection Claude Code uses in `project`, announced.

    It always says which connection, because writes land in whatever namespace
    the token belongs to (DM-21, NR-51), and a clean result read from one
    namespace says nothing about another.
    """
    try:
        c = Client(repo=project)
    except VantiqError as exc:
        raise SystemExit(str(exc))
    print(describe_connection(c.connection))
    print(namespace_line(c))
    return c


def namespace_line(client):
    """Which namespace a command reads, as the server says, for its banner.

    The host alone is not enough. A live run named only test.vantiq.com, and the
    token turned out to read the consumer namespace of an author/consumer pair,
    where the installed copies live - nothing on screen said so.
    """
    try:
        return "  namespace %s (read off the server: the token decides it)" % client.namespace()
    except VantiqError as exc:
        return "  namespace could not be determined: %s" % exc


def cmd_check(project, package=None):
    """Lint the VAIL: the local src/procedures tree if there is one, otherwise
    what is deployed under the package. Returns 1 if anything is found.
    """
    import collections
    from .lint import check_namespace, check_tree
    c = _client(project)
    package = package or discover_package(c)
    if not package:
        raise SystemExit("could not find an application package in this namespace")
    tree = os.path.join(project, "src", "procedures")
    if os.path.isdir(tree):
        print("linting the source tree at src/procedures")
        res = check_tree(tree)

        def label(key):
            return os.path.basename(key)
    else:
        print("no src/procedures; linting what is DEPLOYED in %s" % package)
        res = check_namespace(c, package)

        def label(key):
            return key.split(".", 3)[-1]
    counts = collections.Counter(f.rule for fs in res.values() for f in fs)
    for key, fs in sorted(res.items()):
        for f in fs:
            note = (" [note %s]" % f.note) if f.note else ""
            print("  %-46s:%-5d %s%s\n      %s"
                  % (label(key)[:46], f.line, f.rule, note, f.message))
    print("\n%s" % (dict(counts) if counts else "clean"))
    return 1 if counts else 0


def cmd_ui(project, *flags):
    """Lint the hosted console files under `project`: .html and .js over 4 KB,
    minified bundles skipped. `--house` adds the house-style rules.
    """
    import collections
    from .uilint import check_file
    house = "--house" in flags
    found = []
    for p in console_files(project):
        fs = check_file(p, house_style=house)
        if fs:
            found.append((os.path.relpath(p, project), fs))
    total = collections.Counter()
    for rel, fs in found:
        print("  %s" % rel)
        for f in fs:
            total[f.rule] += 1
            note = (" [note %s]" % f.note) if f.note else ""
            print("      :%-5d %-20s %s%s" % (f.line, f.rule, f.message[:80], note))
    print("\n%s" % (dict(total) if total else "clean"))
    return 1 if total else 0


def console_files(project):
    """The .html and .js files `ui` lints: 4 KB or more, minified bundles skipped.

    A bundle is `*.min.js` or `*-min.js`. The test used to be `"min." in name`,
    which also skipped admin.html and terminal.js without saying so.
    """
    import re
    out = []
    for dirpath, dirs, files in os.walk(project):
        dirs[:] = [d for d in dirs if d not in
                   ("node_modules", ".git", "export", "archive", "__pycache__")]
        for fn in sorted(files):
            if not fn.endswith((".html", ".js")) or re.search(r"[.-]min\.(?:js|html)$", fn):
                continue
            path = os.path.join(dirpath, fn)
            if os.path.getsize(path) >= 4000:
                out.append(path)
    return out


def cmd_push(project, package, *flags):
    """Push src/procedures to the namespace through every gate in push.run.

    `--allow-drift` lets a push change a signature on a service that declares
    its interface; the interface is rebuilt from the pushed procedures in the
    same run. The drift gate's message names this flag, which until now
    existed only as a keyword argument nobody on the command line could pass.
    """
    from . import push
    unknown = [f for f in flags if f != "--allow-drift"]
    if unknown:
        raise SystemExit("push takes one flag, --allow-drift; not %s" % ", ".join(unknown))
    return push.run(project, package, allow_drift="--allow-drift" in flags)


def cmd_ops(project, package=None, *models):
    """What the named read models cost per day when a screen polls them.

    With none named, guesses from the package's `get*` procedures.
    """
    from . import opscheck
    c = _client(project)
    package = package or discover_package(c)
    models = list(models) or [m for m in _guess_read_models(c, package)]
    if not models:
        raise SystemExit("name at least one read model, e.g. ApiGateway.getRunState")
    opscheck.report(project, package, models)
    return 0


def _guess_read_models(client, package):
    """Procedures that look like a screen would poll them."""
    rows = client.select("procedures", limit=2000,
                         props=["name", "serviceName", "ars_createdBy"])
    out = []
    for r in rows:
        svc = r.get("serviceName") or ""
        if not svc.startswith(package) or r.get("ars_createdBy") == "system":
            continue
        if r["name"].startswith("get"):
            out.append(svc.split(".")[-1] + "." + r["name"])
    return sorted(out)[:8]


def cmd_health(project, package=None):
    """Compile state of the package, at procedure AND service level.

    Returns 1 if anything will not compile. A clean result is not proof that
    the services assemble; only executing one is (see push.smoke).
    """
    c = _client(project)
    package = package or discover_package(c)
    errs = c.vail_errors(package)
    print("package: %s on %s" % (package, c.server))
    if errs:
        for k, v in errs.items():
            print("  %s: %s" % (k, str(v)[:300]))
        print("\n%d resource(s) will not compile" % len(errs))
        return 1
    print("  vailErrors: none, at procedure and service level")
    print("  note: this is NOT proof the services assemble. Use `push` for that,")
    print("  or call one procedure per service yourself.")
    return 0


def cmd_selftest():
    """Run every assertion the harness carries, in this process."""
    from . import selftest
    return selftest.main()


# What a copy of the harness is, wherever it goes. Everything else in a checkout
# - the README, contributor docs, maintainer tools, CI - is for people working
# ON the harness, not for a project using it. LICENSE and NOTICE are in the set
# because Apache-2.0 section 4 requires both in every redistribution, vendored
# copies included.
SHIPPED_FILES = ("vq.py", "NOTES.md", "LICENSE", "NOTICE")

# What the flat layout used to vendor into tools/vharness. Left behind after an
# upgrade, these sit on sys.path beside the package under generic names -
# client.py, lint.py - which is the shadowing the package layout exists to end.
LEGACY_FILES = ("assetcheck.py", "client.py", "hooks.py", "lint.py", "opscheck.py",
                "push.py", "source.py", "uilint.py", "selftest.py", "notes_index.py",
                "mine_sessions.py", "README.md", "EXTRACT-LEARNINGS.md")


def _force_remove(func, path, _exc):
    """shutil.rmtree's error handler: make the path and its parent writable, retry.

    copytree copies each directory's attributes, and on Windows a folder in a
    synced location such as OneDrive carries the read-only attribute, which
    directory removal honours. So the second `init` on a project - every
    upgrade - failed with "Access is denied" removing its own previous copy. On
    POSIX the equivalent is a parent without its write bit.
    """
    import stat
    for p in (os.path.dirname(path), path):
        try:
            os.chmod(p, stat.S_IRWXU)
        except OSError:
            pass
    func(path)


def _refuse_self_copy(dest):
    """Stop a copy into the harness's own directory, before anything is deleted.

    A copy first removes `<dest>/vantiq_harness`. With `dest` the directory the
    harness runs from, that is the source itself: `vq.py package .` from a
    checkout deleted the package, untracked files included, and then failed to
    copy from it. `install` had its own guard; `package` had none.
    """
    here = os.path.normcase(os.path.realpath(ROOT))
    there = os.path.normcase(os.path.realpath(dest))
    if there == here or there.startswith(os.path.normcase(os.path.realpath(PKG)) + os.sep):
        raise SystemExit("refusing to copy the harness into itself (%s)" % dest)


def _copy_harness(dest, clean_legacy=False):
    """Copy the shipped harness into `dest`. Returns (files copied, files removed).

    `clean_legacy` removes what an older flat-layout copy left in `dest`. Only
    `install` asks for it: its destination, tools/vharness, belongs to the
    harness. `package` writes wherever it is told and must never delete there.
    """
    import shutil
    # Refuse to make a copy that could not be redistributed or used. Apache-2.0
    # requires LICENSE and NOTICE in every copy, and every rule cites an id in
    # NOTES.md. A copy missing them - the package alone, lifted out of a
    # checkout - is refused here rather than multiplied.
    absent = [fn for fn in ("LICENSE", "NOTICE", "NOTES.md")
              if not os.path.exists(os.path.join(ROOT, fn))]
    if absent:
        raise SystemExit("this copy of the harness is incomplete (no %s beside %s);\n"
                         "copy from a checkout or a release archive instead"
                         % (", ".join(absent), PKG))
    _refuse_self_copy(dest)
    os.makedirs(dest, exist_ok=True)
    removed = 0
    if clean_legacy:
        for fn in LEGACY_FILES:
            path = os.path.join(dest, fn)
            if os.path.isfile(path):
                os.remove(path)
                removed += 1
    target = os.path.join(dest, "vantiq_harness")
    if os.path.isdir(target):
        if sys.version_info >= (3, 12):
            shutil.rmtree(target, onexc=_force_remove)
        else:
            shutil.rmtree(target, onerror=_force_remove)
    shutil.copytree(PKG, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    copied = sum(len(files) for _dir, _sub, files in os.walk(target))
    for fn in SHIPPED_FILES:
        src = os.path.join(ROOT, fn)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(dest, fn))
            copied += 1
    learnings = os.path.join(ROOT, "learnings")
    if os.path.isdir(learnings):
        out = os.path.join(dest, "learnings")
        os.makedirs(out, exist_ok=True)
        for fn in sorted(os.listdir(learnings)):
            if fn.endswith(".md"):
                shutil.copy2(os.path.join(learnings, fn), os.path.join(out, fn))
                copied += 1
    return copied, removed


# What a Vantiq project's CLAUDE.md needs to say. Written into the project by
# `vq.py init`, between markers so a re-run replaces it instead of stacking.
#
# Deliberately SHORT. A CLAUDE.md that lists every trap gets skimmed and then
# ignored, and the traps are in NOTES.md where they belong, each with the error
# text that earned it. What has to be in context from the first turn is the
# doctrine, because it is the thing that changes how you work rather than
# something you look up once you are already stuck.
MARK_BEGIN = "<!-- vantiq-harness:begin -->"
MARK_END = "<!-- vantiq-harness:end -->"

CLAUDE_SECTION = """%(begin)s
## Working on this Vantiq project

You build here through Vantiq VIA, and VIA reporting success is not evidence
that what you built works. There is a build harness at `tools/vharness`; use it
rather than rebuilding its checks:

```
python tools/vharness/vq.py check  .            lint what is deployed (read-only)
python tools/vharness/vq.py health .            compile state, procedure AND service
python tools/vharness/vq.py ops    .            what a screen costs per day
python tools/vharness/vq.py push   . <package>  push with every gate
```

Hooks in `.claude/settings.local.json` read back every VIA write of VAIL as it
happens, and check that this session's writes still compile before it ends. When
one reports a compile error, fix the error. Do not work around the hook.

`tools/vharness/NOTES.md` records %(behaviours)s, each with the error
text that earned it. Read it before debugging something that "should work":
most of them are not things a linter can catch, and roughly two thirds have no
check at all.

**The one thing to carry into any Vantiq work:** a write through VIA succeeds and
the thing can still be broken, somewhere else or later. A clean push does not
mean the service compiles; `vailErrors: null` on a procedure does not mean its
service is healthy; and only calling a procedure proves the class assembled.
Verify by read-back and by execution, never by a status code.
%(end)s
"""


def _behaviour_count():
    """How many behaviours NOTES.md actually records, so the text cannot drift."""
    notes = os.path.join(ROOT, "NOTES.md")
    if not os.path.exists(notes):
        return None
    import io as _io
    import re as _re
    text = _io.open(notes, encoding="utf-8", errors="replace").read()
    m = _re.search(r"^\| recorded learnings \|(.+)\|\s*$", text, _re.M)
    if not m:
        return None
    cells = [c.strip() for c in m.group(1).split("|") if c.strip().isdigit()]
    return int(cells[-1]) if cells else None


def cmd_init(project, *flags):
    """Set a project up so Claude knows the harness exists. Start here.

    `install` copies the files; that is necessary and not sufficient. A harness
    Claude has not been told about does not get used - it re-derives the same
    checks badly, or trusts a 200. This writes the CLAUDE.md section that puts
    the doctrine in context from the first turn, and is idempotent so it can be
    re-run after an upgrade.
    """
    import io as _io
    try:
        print(describe_connection(find_connection(project)))
    except VantiqError as exc:
        print("warning: %s" % exc)
        print("  init will still set the project up, but `check`, `health`, `ops`")
        print("  and `push` need that connection to read anything back.")
    print("")

    cmd_install(project)

    count = _behaviour_count()
    section = CLAUDE_SECTION % {
        "begin": MARK_BEGIN, "end": MARK_END,
        "behaviours": ("%d platform behaviours" % count) if count
        else "the platform behaviours this harness knows"}

    path = os.path.join(project, "CLAUDE.md")
    existing = ""
    if os.path.exists(path):
        existing = _io.open(path, encoding="utf-8", errors="replace").read()

    if MARK_BEGIN in existing and MARK_END in existing:
        head = existing[:existing.index(MARK_BEGIN)]
        tail = existing[existing.index(MARK_END) + len(MARK_END):].lstrip("\n")
        merged = head + section + ("\n" + tail if tail else "")
        verb = "updated the harness section in"
    elif existing.strip():
        merged = existing.rstrip("\n") + "\n\n" + section
        verb = "appended a harness section to"
    else:
        merged = "# %s\n\n%s" % (os.path.basename(os.path.abspath(project)), section)
        verb = "created"
    _io.open(path, "w", encoding="utf-8", newline="\n").write(merged)
    print("%s CLAUDE.md" % verb)

    hooked = False
    if "--no-hooks" not in flags:
        hooked = _install_hooks(project)

    print("")
    print("next, in this order:")
    print("  1. read tools/vharness/NOTES.md            (install nothing, costs a tab)")
    print("  2. python tools/vharness/vq.py check .     (read-only, writes nothing)")
    print("  3. start Claude Code here; the CLAUDE.md is picked up automatically")
    if hooked:
        print("  4. every VIA write of VAIL is now read back as it happens. To switch the")
        print("     hooks off: set VQ_HOOKS=off, or run  vq.py hooks . off")
    return 0


def _install_hooks(project, remove=False):
    """Install or remove the Claude Code hooks; report, never crash init over them."""
    from . import hooks
    try:
        path = hooks.install(project, remove=remove)
    except VantiqError as exc:
        print("hooks not %s: %s" % ("removed" if remove else "installed", exc))
        return False
    rel = os.path.relpath(path, project)
    if remove:
        print("removed the harness hooks from %s" % rel)
        return False
    names = hooks.vantiq_connection_names(project)
    print("installed Claude Code hooks in %s, checking VIA writes through: %s"
          % (rel, ", ".join(names) if names else "any server named like Vantiq"))
    return True


def cmd_hooks(project, state="on"):
    """The hooks on their own: `on` installs or refreshes them, `off` removes them.

    Only this harness's entries are touched; anything else in the settings file,
    including other hooks, is kept.
    """
    if state not in ("on", "off"):
        raise SystemExit("hooks takes `on` or `off`, not %r" % state)
    if state == "on" and not os.path.exists(
            os.path.join(project, "tools", "vharness", "vq.py")):
        raise SystemExit("no tools/vharness in %s; run `vq.py init` there first" % project)
    ok = _install_hooks(project, remove=(state == "off"))
    return 0 if (ok or state == "off") else 1


def cmd_asset(path, *flags):
    """Lint a reusable asset - an assembly - in export form, before publishing.

    This is the install-time half. `check` asks whether the VAIL compiles;
    this asks whether the assembly installs into somebody else's namespace and
    can be configured once it is there. Every rule comes from a failure
    observed on 1.45 while publishing five assets through a catalog, and none
    of them needs a connection: the export form on disk is enough, which means
    it runs in review and in CI as well as in a session.
    """
    import collections
    from .assetcheck import check_asset, check_workspace, find_project

    if not os.path.isdir(path):
        raise SystemExit("no such directory: %s" % path)
    if find_project(path)[1] is not None:
        name = os.path.basename(os.path.abspath(path))
        res = {name: check_asset(path)[1]}
        res = {k: v for k, v in res.items() if v}
        scanned = 1
    else:
        res = check_workspace(path)
        scanned = sum(1 for d in sorted(os.listdir(path))
                      if os.path.isdir(os.path.join(path, d))
                      and not d.startswith(".")
                      and find_project(os.path.join(path, d))[1] is not None)
        if not scanned:
            raise SystemExit("no assembly definition under %s; expected an export "
                             "tree with projects/<name>.json" % path)
    counts = collections.Counter(f.rule for fs in res.values() for f in fs)
    for asset, fs in sorted(res.items()):
        print("  %s" % asset)
        for f in fs:
            note = (" [note %s]" % f.note) if f.note else ""
            print("    %-24s%s\n      %s" % (f.rule, note, f.message))
            if f.snippet:
                print("      %s" % f.snippet[:110])
    print("\n%d assembl%s checked; %s"
          % (scanned, "y" if scanned == 1 else "ies",
             dict(counts) if counts else "clean"))
    return 1 if counts else 0


def cmd_install(project):
    """Copy the harness into <project>/tools/vharness, replacing any older copy."""
    dest = os.path.join(project, "tools", "vharness")
    # Re-running init from the project's own vendored copy would copy each file
    # onto itself. Nothing to copy.
    if os.path.abspath(dest) == os.path.abspath(ROOT):
        print("already running from %s; files left as they are"
              % os.path.relpath(dest, project))
        return 0
    copied, removed = _copy_harness(dest, clean_legacy=True)
    print("installed %d files into %s" % (copied, os.path.relpath(dest, project)))
    if removed:
        print("removed %d file(s) an older version of the harness left there" % removed)
    print("run:  python tools/vharness/vq.py check .")
    return 0


def cmd_package(dest):
    """A standalone copy for someone without git: the shipped files and the README.

    The maintainer tools stay behind. `notes_index.py` rebuilds NOTES.md and
    `mine_sessions.py` drafts learnings from a contributor's own transcripts;
    neither is something a project using the harness runs.
    """
    import shutil
    copied, _removed = _copy_harness(dest)
    readme = os.path.join(ROOT, "README.md")
    if os.path.exists(readme):
        shutil.copy2(readme, os.path.join(dest, "README.md"))
        copied += 1
    print("packaged %d files into %s" % (copied, dest))
    print("")
    print("for the recipient:")
    print("  python vq.py selftest              # proves the rules hold on their machine")
    print("  python vq.py check <project>       # a folder where Claude Code uses VIA")
    print("")
    print("Requires Python %d.%d or later and nothing else." % MIN_PYTHON)
    return 0


def cmd_hook(mode=""):
    """Entry point for the installed Claude Code hooks. Reads hook JSON on stdin."""
    from . import hooks
    return hooks.main(["hook", mode])


COMMANDS = {"package": cmd_package, "check": cmd_check, "ui": cmd_ui, "push": cmd_push, "ops": cmd_ops,
            "health": cmd_health, "selftest": cmd_selftest, "install": cmd_install,
            "init": cmd_init, "hooks": cmd_hooks, "asset": cmd_asset,
            "hook": cmd_hook}


def main(argv):
    """Run one command. Returns the process exit status."""
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if argv[0] in ("-V", "--version", "version"):
        print("vantiq-harness %s" % __version__)
        return 0
    cmd = argv[0]
    fn = COMMANDS.get(cmd)
    if fn is None:
        print("unknown command %r\n" % cmd)
        print(__doc__)
        return 2
    # Check the arguments BEFORE calling. Catching TypeError around the call
    # reported every TypeError raised anywhere inside a command - a bug - as
    # "wrong arguments", which sent the user hunting for a typo that was not
    # theirs.
    try:
        inspect.signature(fn).bind(*argv[1:])
    except TypeError as exc:
        print("wrong arguments for %s: %s\n" % (cmd, exc))
        print(__doc__)
        return 2
    try:
        return fn(*argv[1:]) or 0
    except VantiqError as exc:
        print("vantiq: %s" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
