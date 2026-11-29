# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Undo each fix on a copy of the checkout, and prove the tests notice.

    python maintainers/mutate.py               every mutation, after a control
    python maintainers/mutate.py names reads   only those groups
    python maintainers/mutate.py --check       each pattern is in the code, once
    python maintainers/mutate.py --list        the groups

A test that passes whether or not the fix is there proves nothing. Each entry
below is one fix this release made, written as the code it replaced: the copy
gets the old code back, and the self-test - or, for the maintainer tools,
pytest - must fail, on an assertion and not on a crash. A control run with no
mutation must pass first, or nothing after it means anything.

Commit messages that say "each change, reverted on a copy, fails the
self-test" are claims this reproduces. tests/test_maintainers.py runs --check,
so an entry whose code has since changed is caught the same day.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
C, H, CLI, OPS = ("vantiq_harness/client.py", "vantiq_harness/hooks.py",
                  "vantiq_harness/cli.py", "vantiq_harness/opscheck.py")
MINE = "maintainers/mine_sessions.py"
INSTALL_CHECK = "maintainers/install_check.py"

# group -> [(what the mutation undoes, file, the fixed code, the code it replaced)]
CATALOGUE = {
    "ops": [
        ("ops drops the reason a call failed", OPS,
         'return {"error": str(exc)}\n    times, size', 'return {"error": ""}\n    times, size'),
        ("ops projects the day regardless", OPS, '    if cost["failed"]:\n', "    if False:\n"),
        ("ops says median of 3", OPS, 'median of 5" % WARMUPS', 'median of 3" % WARMUPS'),
        ("ops always exits 0", CLI, 'return 1 if cost["failed"] else 0', "return 0"),
        ("ops warms up once", OPS, "WARMUPS = 3", "WARMUPS = 1"),
    ],
    "names": [
        ("the VIA record is parsed whole", H,
         "return json.JSONDecoder().raw_decode(text.lstrip())[0]", "return json.loads(text)"),
        ("a script-only write is not named from its header", H,
         "        name = declared\n", "        pass\n"),
        ("the record's serviceName: null is ignored", H,
         '    if "serviceName" in rec:\n', "    if False:\n"),
        ("a header without a service is ignored", H,
         '    if declared and "." not in declared:\n', "    if False:\n"),
        ("a service that is not found counts as read", H,
         '            if errs is None and kind == "services":\n', "            if False:\n"),
        ("nothing left to read is called clean", H,
         "    if not checked and not skipped:\n", "    if False:\n"),
        ("the header names an update too", H,
         'tool in ("upsert", "insert"):', 'tool in ("upsert", "insert", "update"):'),
    ],
    "latency": [
        ("connections are not kept", C,
         "        if resp.will_close:\n            conn.close()\n            return\n",
         "        conn.close()\n        return\n"),
        ("a read on a dead connection is not sent again", C,
         'if reused and method == "GET" and attempt == 1:', "if False:"),
        ("a write is sent again too", C,
         'if reused and method == "GET" and attempt == 1:', "if reused and attempt == 1:"),
        ("a connection closed while idle is not noticed", C,
         "if old or _dropped(conn):", "if old:"),
        ("the proxy is ignored", C, "if self._through_proxy(url):", "if False:"),
        ("redirects are not followed", C,
         'if status in (301, 302, 303, 307, 308) and method == "GET":', "if False:"),
        ("the client imports the network up front", C,
         "import time\nimport urllib.parse\n",
         "import time\nimport urllib.parse\nimport urllib.request  # noqa: F401\n"),
        ("PostToolUse reads one at a time", H,
         "for r in reads], len(reads))", "for r in reads], 1)"),
        ("Stop reads one at a time", H, "STOP_WORKERS = 6", "STOP_WORKERS = 1"),
        ("Stop re-reads at the end of every turn", H,
         "    if _mark(session) == reached:", "    if False:"),
        ("Stop skips after a block too", H,
         '        counter(session, "stop-blocks", bump=True)\n',
         '        counter(session, "stop-blocks", bump=True)\n        _mark(session, reached)\n'),
        ("Stop repeats its give-up every turn", H,
         "            _mark(session, reached)\n            return 0, json.dumps({\"systemMessage\":\n"
         "                                  \"vantiq-harness: %d of the resources",
         "            return 0, json.dumps({\"systemMessage\":\n"
         "                                  \"vantiq-harness: %d of the resources"),
        ("a check cut short is taken as done", H,
         "    if not skipped:\n        # Only a COMPLETE", "    if True:\n        # Only a COMPLETE"),
        ("the linter is imported up front", H,
         "# The linter is imported where a script is linted.",
         "from .lint import check_text  # noqa: F401,E402\n"
         "# The linter is imported where a script is linted."),
        ("the hooks go through the command line", "vq.py",
         'if sys.argv[1:2] == ["hook"]:', "if False:"),
    ],
    "reads": [
        ("vail_errors reads one capped select", C,
         '        for r in self.select_all("procedures", where=in_package(package),\n'
         '                                 props=["name", "serviceName", "vailErrors"]):',
         '        for r in self.select("procedures", limit=2000,\n'
         '                             props=["name", "serviceName", "vailErrors"]):'),
        ("select_all stops after one page", C,
         "            if len(rows) < page:\n                return out",
         "            if True:\n                return out"),
        ("a full page without _id is taken as everything", C,
         "            if last is None:\n                raise VantiqError(",
         "            if last is None:\n                return out\n                raise VantiqError("),
        ("the package filter drops procedures in no service", C,
         '                    {"serviceName": None, "name": {"$regex": "^%s\\\\." % esc}}]}',
         "                    ]}"),
        ("the package filter loses its boundary", C,
         '{"$regex": "^%s(\\\\.|$)" % esc}},', '{"$regex": "^%s" % esc}},'),
        ("belongs loses its boundary", C,
         '    return name == package or name.startswith(package + ".")',
         "    return name.startswith(package)"),
        ("procedure_fqn ignores procedures in no service", C,
         'return "%s.%s" % (svc, row.get("name")) if svc else (row.get("name") or "")',
         'return "%s.%s" % (svc, row.get("name"))'),
        ("procedures() GETs each body", C, '            if "script" in r:\n',
         "            if False:\n"),
        ("namespace() reads one page of types", C,
         'rows = self.select_all("types", props=["name", "ars_namespace"])',
         'rows = self.select("types", limit=1000, props=["name", "ars_namespace"])'),
    ],
    "unchecked": [
        ("an unidentifiable VAIL write is silent", H,
         '        counter(session, "unidentified", bump=True)\n', "        return 0, None, None\n"),
        ("restoreFromSnapshot is ignored", H, "    if tool in UNNAMED_TOOLS:\n",
         "    if False:\n"),
        ("restoreFromSnapshot is not in the matcher", H,
         '"|".join(WRITE_TOOLS + UNNAMED_TOOLS)', '"|".join(WRITE_TOOLS)'),
        ("Stop does not count unidentified writes", H,
         "    if unidentified:\n        notes.append(", "    if False:\n        notes.append("),
        ("Stop's mark ignores those counts", H,
         "% (last_write(session), elsewhere, unidentified, unnamed)",
         "% (last_write(session), elsewhere, 0, 0)"),
        ("Stop reads the oldest first", H, "    for e in reversed(entries):\n",
         "    for e in entries:\n"),
        ("a crashing hook escapes", H,
         "        return 1\n    _log(mode, payload, code, out, err, started)\n",
         "        raise\n    _log(mode, payload, code, out, err, started)\n"),
    ],
    "robustness": [
        ("output a pipe cannot encode crashes again", CLI,
         "    _printable_output()\n    if not argv", "    if not argv"),
        ("the self-test reads the real home folder", "vantiq_harness/selftest/__init__.py",
         '    os.environ.update({"HOME": home, "USERPROFILE": home})\n', ""),
        ("VQ_HOOKS_LOG writes nothing", H,
         "        return 1\n    _log(mode, payload, code, out, err, started)\n",
         "        return 1\n"),
        ("VQ_HOOKS_LOG writes the values", H,
         '        return "str(%d)" % len(value)', "        return value"),
        ("a token without a server is accepted", C,
         '        if not server:\n            raise VantiqError("a token needs the server it '
         'belongs to")\n', ""),
        ("an address with no host reaches http.client", C,
         "    if not parts.hostname:\n        raise VantiqError(",
         "    if False:\n        raise VantiqError("),
        ("settings that are not a JSON object crash install", H,
         "            if not isinstance(loaded, dict):\n", "            if False:\n"),
        ("two writes in one clock tick share a record", H,
         'name = "w-%d-%d-%06d.json" % (time.time_ns(), os.getpid(), next(_WRITES))',
         'name = "w-%d-%d.json" % (time.time_ns(), os.getpid())'),
    ],
    "push": [
        ("push does not read the errors before writing", "vantiq_harness/push.py",
         "    errs_before = client.vail_errors(package)", "    errs_before = {}"),
        ("push takes a write as landed without reading it", "vantiq_harness/push.py",
         '            there = set((r.get("serviceName"), r.get("name")) for r in rows)',
         "            there = set(written)"),
        ("push's lint gate lets a finding through", "vantiq_harness/push.py",
         "    findings = check_tree(proc_dir)\n    if findings:",
         "    findings = check_tree(proc_dir)\n    if False:"),
        ("the rebuilt interface includes private procedures", "vantiq_harness/push.py",
         '            if r.get("isPrivate"):\n                continue\n            entry', "            entry"),
        ("the rebuilt interface drops parameters", "vantiq_harness/push.py",
         '                entry["parameters"] = r["parameters"]', "                pass"),
    ],
    "reports": [
        ("asset counts hidden folders in a workspace", "vantiq_harness/assetcheck.py",
         'if not os.path.isdir(folder) or name.startswith("."):',
         "if not os.path.isdir(folder):"),
        ("asset ignores the exported service interfaces", "vantiq_harness/assetcheck.py",
         '            out[body["name"]] = [o for o in ops if o]', "            pass"),
        ("ops leaves out events nobody subscribes to", OPS, "        elif dead:\n",
         "        elif False:\n"),
        ("ops counts a scheduled event once, not per node", OPS,
         '("{:,.0f}/day".format(e["per_day"] * nodes))', '("{:,.0f}/day".format(e["per_day"]))'),
    ],
    "commands": [
        ("check calls nothing linted clean", CLI, "    if not linted:\n", "    if False:\n"),
        ("check --json prints the banner too", CLI,
         "    c = _client(project, quiet=as_json)\n    package = package or discover_package(c)\n"
         "    if not package:\n        raise SystemExit(\"could not find an application package in "
         "this namespace\")\n    tree",
         "    c = _client(project, quiet=False)\n    package = package or discover_package(c)\n"
         "    if not package:\n        raise SystemExit(\"could not find an application package in "
         "this namespace\")\n    tree"),
        ("unknown flags are ignored", CLI, "        if extra:\n", "        if False:\n"),
        ("init --no-hooks is ignored", CLI, "    if not no_hooks:\n", "    if True:\n"),
        ("init stacks a second CLAUDE.md section", CLI,
         "    if MARK_BEGIN in existing and MARK_END in existing:", "    if False:"),
        ("ops goes on with no package", CLI,
         "    if not package:\n        # It went on with None, and the package filter raised a TypeError.\n",
         "    if False:\n        # It went on with None, and the package filter raised a TypeError.\n"),
        ("a --json document has no schema version", CLI,
         "json.dumps(dict(doc, schema=JSON_SCHEMA),", "json.dumps(dict(doc),"),
        ("a package copy leaves the documents behind", CLI,
         '    docs = os.path.join(ROOT, "docs")\n    if os.path.isdir(docs):\n',
         '    docs = os.path.join(ROOT, "docs")\n    if False:\n'),
        ("a copy carries the learnings, which are not distributed", CLI,
         "    # No learnings/: those were pooled inside the company and stay with the\n",
         '    shutil.copytree(os.path.join(ROOT, "learnings"), os.path.join(dest, "learnings"),'
         " dirs_exist_ok=True)\n"
         "    # No learnings/: those were pooled inside the company and stay with the\n"),
        ("an upgrade leaves the learnings an older copy carried", CLI,
         '        old = os.path.join(dest, "learnings")\n        if os.path.isdir(old):\n',
         '        old = os.path.join(dest, "learnings")\n        if False:\n'),
        ("a package copy leaves out a document its README links to", CLI,
         '               "CODE_OF_CONDUCT.md", "EXTRACT-LEARNINGS.md"):',
         '               "CODE_OF_CONDUCT.md"):'),
        ("date(x) is flagged only for a literal", "vantiq_harness/lint.py",
         "        if not _one_argument_at_most(code, m.end()):\n",
         '        if not _one_argument_at_most(code, m.end())'
         ' or code[m.end():].split(")")[0].strip():\n'),
        ("date() in a comment is reported", "vantiq_harness/lint.py",
         'for m in re.finditer(r"(?<![\\w.])date\\s*\\(", code):',
         'for m in re.finditer(r"(?<![\\w.])date\\s*\\(", text):'),
        ("a comma in date()'s string counts as an argument", "vantiq_harness/lint.py",
         "        if not _one_argument_at_most(code, m.end()):\n",
         "        if not _one_argument_at_most(text, m.end()):\n"),
        ("a comma in a nested call counts as date()'s argument", "vantiq_harness/lint.py",
         '        elif c == "," and depth == 1:\n            return False\n',
         '        elif c == ",":\n            return False\n'),
        ("a comma in a list or a map counts as date()'s argument", "vantiq_harness/lint.py",
         '        if c in "([{":\n            depth += 1\n        elif c in ")]}":\n',
         '        if c == "(":\n            depth += 1\n        elif c == ")":\n'),
        ("a procedure named date is reported as a call", "vantiq_harness/lint.py",
         "        if header and header.end() == m.end():\n", "        if False:\n"),
        ("check --json gains a field the documentation does not list", CLI,
         "linted=len(linted), clean=bool(linted) and not counts,",
         "linted=len(linted), clean=bool(linted) and not counts, extra=1,"),
        ("health --json leaves out the errors", CLI,
         "command=\"health\", package=package, clean=not errs,\n                   errors=errs))",
         "command=\"health\", package=package, clean=not errs,\n                   errors={}))"),
    ],
    "blanking": [
        ("block comments are not blanked", "vantiq_harness/source.py",
         '        if c == "/" and nxt == "*":\n', "        if False:\n"),
        ("a block comment's line breaks are lost", "vantiq_harness/source.py",
         '            while i < n and not (text[i] == "*" and i + 1 < n and text[i + 1] == "/"):\n'
         '                out.append("\\n" if text[i] == "\\n" else " ")',
         '            while i < n and not (text[i] == "*" and i + 1 < n and text[i + 1] == "/"):\n'
         '                out.append(" ")'),
    ],
    "learnings": [
        ("a rule named Service.handler is not flagged (PS-01)", "vantiq_harness/lint.py",
         "         rule_rule_name_dot, rule_topic_new_value,\n",
         "         rule_topic_new_value,\n"),
        ("event.newValue on a topic is not flagged (NR-19)", "vantiq_harness/lint.py",
         "         rule_rule_name_dot, rule_topic_new_value,\n",
         "         rule_rule_name_dot,\n"),
        ("Object.keys() is not flagged (SC-A18)", "vantiq_harness/lint.py",
         '    for m in re.finditer(r"(?<![\\w.])Object\\s*\\.\\s*keys\\s*\\(", code):',
         '    for m in re.finditer(r"(?!x)x", code):'),
        ("a bare random() is not flagged (PS-03)", "vantiq_harness/lint.py",
         '    for m in re.finditer(r"(?<![\\w.])random\\s*\\(", code):',
         '    for m in re.finditer(r"(?!x)x", code):'),
        ("a ternary in WHERE is not flagged (DF-02)", "vantiq_harness/lint.py",
         "rule_where_method_call, rule_where_ternary, rule_dollar_operator_collapse,",
         "rule_where_method_call, rule_dollar_operator_collapse,"),
        ("newValue is flagged on a type's events too", "vantiq_harness/lint.py",
         "        if not topic or not alias:\n", "        if not alias:\n"),
        ("newValue is flagged after the alias is reassigned", "vantiq_harness/lint.py",
         '        if not use or re.search(r"(?<![\\w.])%s\\s*=(?!=)" % name, body[:use.start()]):',
         "        if not use:"),
        ("a Secret written under `value` is sent (NR-29)", C,
         '    if head == "secrets" and "value" in body:\n', "    if False:\n"),
        ("a type role that does not exist is sent (SC-A05)", C,
         "    if role is not None and role not in TYPE_ROLES:\n", "    if False:\n"),
        ("index keys as a map are sent (SC-A05)", C,
         '        if isinstance(index, dict) and isinstance(index.get("keys"), dict):\n',
         "        if False:\n"),
        ("a PUT body meets no trap", C,
         '            if method in ("POST", "PUT"):\n', '            if method == "POST":\n'),
    ],
    "maintainers": [
        ("transcript excerpts are scrubbed after the cut", MINE,
         "            body = scrub(body)\n", ""),
        ("the lock does not say who holds it", "maintainers/live_check.py",
         '    io.open(owner, "w", encoding="utf-8").write(\n', "    str(\n"),
        ("a held lock's holder is not named", "maintainers/live_check.py",
         '                    holder = io.open(owner, encoding="utf-8").read().strip()',
         '                    holder = "nobody says"'),
        ("a README link points at a heading that moved", "README.md",
         "(docs/hooks.md#what-the-hooks-cannot-check)", "(docs/hooks.md#gone)"),
        ("a README link points at a page that moved", "README.md",
         "[Command reference](docs/commands.md) |", "[Command reference](docs/gone.md) |"),
        ("a command falls out of the README", "README.md",
         "| `selftest` | Runs every assertion the harness carries. | nothing |\n", ""),
        ("the README's quote drifts from the hook's words", "README.md",
         "vantiq-harness: the VIA upsert reported success, and it does not compile.",
         "vantiq-harness: the VIA upsert said so, and it does not compile."),
        ("a pipe in a NOTES.md cell splits it", "maintainers/notes_index.py",
         '    return text.replace("|", "\\\\|")\n', "    return text\n"),
        ("the probes crash when the server does not answer", "maintainers/probes.py",
         '        raise SystemExit("stopping before any write: %s" % exc)', "        raise"),
        ("a failed clean-up hides what the probes wrote", "maintainers/probes.py",
         '                left = "could not be cleaned or read: %s" % exc',
         "                left = {}"),
        ("a probe's verdict is the wrong way round", "maintainers/probes.py",
         '        return HOLDS, "a null guard did not protect the call behind it: %s" % why',
         '        return FAILS, "a null guard did not protect the call behind it: %s" % why'),
        ("the date probe holds if either form fails to parse", "maintainers/probes.py",
         "    if literal[1] and variable[1]:\n", "    if literal[1] or variable[1]:\n"),
        ("the date probe decides without its control", "maintainers/probes.py",
         "    if why or not millis:\n", "    if False:\n"),
        ("the install check crashes when the server does not answer", INSTALL_CHECK,
         '        raise SystemExit("stopped: %s" % exc)', "        raise"),
        ("an install into the author namespace goes ahead", INSTALL_CHECK,
         "        if author.namespace() == ns:\n", "        if False:\n"),
        ("a changed platform signature goes unnoticed", INSTALL_CHECK,
         "    if unknown or missing:\n", "    if False:\n"),
        ("an unhealthy healthCheck passes the install", INSTALL_CHECK,
         '            failed += not (isinstance(result, dict) and result.get("healthy") is True)',
         "            failed += 0"),
    ],
}

# Mutations whose tests are in pytest rather than the self-test.
PYTEST = {"maintainers"}
# The pytest test that runs check_patterns; see _verdict.
SELF_CHECK = "test_every_mutation_still_names_code_that_is_there"


def check_patterns(root=ROOT):
    """[(group, label, count)] for every entry whose fixed code is not there once."""
    out = []
    for group, entries in CATALOGUE.items():
        for label, rel, old, _new in entries:
            path = os.path.join(root, *rel.split("/"))
            text = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
            if text.count(old) != 1:
                out.append((group, label, text.count(old)))
    return out


def _copy():
    base = tempfile.mkdtemp(prefix="vh-mut-")
    root = os.path.join(base, "repo")
    shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns(
        ".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".venv", "venv"))
    return base, root


def _remove(path):
    """Remove a copy. A checkout in a synced folder is read-only-attributed, the
    copy inherits it, and a quiet rmtree left 129 copies behind on the first
    full run."""
    sys.path.insert(0, ROOT)
    from vantiq_harness.cli import _force_remove
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_force_remove)
    else:
        shutil.rmtree(path, onerror=_force_remove)


def _verdict(root, use_pytest):
    """(failed cleanly, failures) for the tests of one copy."""
    if use_pytest:
        # Not the test that runs --check: on a mutated copy the fixed code is
        # gone by design, so it failed first, -x stopped there, and every
        # mutation counted as caught whatever the other tests did.
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "tests", "--deselect",
                            "tests/test_maintainers.py::" + SELF_CHECK],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True, cwd=root, timeout=900)
        lines = [ln for ln in p.stdout.splitlines() if ln.startswith(("FAILED", "ERROR"))]
        return p.returncode, lines
    p = subprocess.run([sys.executable, os.path.join(root, "vq.py"), "selftest"],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       universal_newlines=True, cwd=root, timeout=900)
    return p.returncode, [ln.strip() for ln in p.stdout.splitlines()
                          if ln.startswith("  FAIL")]


def run(groups):
    bad = 0
    base, root = _copy()
    try:
        code, fails = _verdict(root, False)
        print("%-52s %s" % ("control: no mutation", "passes" if code == 0 and not fails
                            else "FAILS: %s" % fails[:3]))
        if code != 0 or fails:
            return 1
    finally:
        _remove(base)
    for group in groups:
        for label, rel, old, new in CATALOGUE[group]:
            base, root = _copy()
            try:
                path = os.path.join(root, *rel.split("/"))
                text = open(path, encoding="utf-8").read()
                if text.count(old) != 1:
                    print("%-52s PATTERN FOUND %d TIMES" % (label, text.count(old)))
                    bad += 1
                    continue
                open(path, "w", encoding="utf-8").write(text.replace(old, new))
                code, fails = _verdict(root, group in PYTEST)
                crashed = [f for f in fails if "group itself raised" in f]
                ok = code != 0 and fails and not crashed
                print("%-52s %s" % (label[:52], "caught" if ok else
                                    "NOT CAUGHT" if code == 0 else "only by a crash"))
                for f in fails[:2]:
                    print("      " + f[:118])
                bad += not ok
            finally:
                _remove(base)
    print("\nall caught" if not bad else "\n%d not caught" % bad)
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("groups", nargs="*", help="groups to run; all if none")
    ap.add_argument("--check", action="store_true", help="only check the patterns")
    ap.add_argument("--list", action="store_true", help="list the groups")
    args = ap.parse_args(argv)
    if args.list:
        for g, entries in CATALOGUE.items():
            print("%-12s %d mutation(s)" % (g, len(entries)))
        return 0
    if args.check:
        stale = check_patterns()
        for group, label, n in stale:
            print("%s: %s - the fixed code is there %d times, not once" % (group, label, n))
        print("%d of %d patterns in place" % (sum(len(e) for e in CATALOGUE.values())
                                              - len(stale), sum(len(e) for e in CATALOGUE.values())))
        return 1 if stale else 0
    unknown = [g for g in args.groups if g not in CATALOGUE]
    if unknown:
        raise SystemExit("no such group: %s (see --list)" % ", ".join(unknown))
    return run(args.groups or list(CATALOGUE))


if __name__ == "__main__":
    sys.exit(main())
