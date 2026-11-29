# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""The maintainer tools, and the repository-wide properties they protect.

`mine_sessions.py` scrubs credentials out of the transcripts contributors draft
learnings from, and `notes_index.py` generates NOTES.md. Neither ships in a
vendored copy, so neither is in the self-test; both are tested here.
"""
import argparse
import io
import json
import os
import re
import sys
import urllib.parse

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "maintainers"))

import claims_audit  # noqa: E402
import live_check  # noqa: E402
import mine_sessions  # noqa: E402
import mutate  # noqa: E402
import notes_index  # noqa: E402

from vantiq_harness.client import VantiqError  # noqa: E402

# The learnings files are gitignored: they were pooled inside the company and
# stay with the maintainers and Vantiq engineering. A checkout without them -
# CI, or anyone else's - skips what reads them. NOTES.md, which ships, is
# checked either way.
HAVE_LEARNINGS = (os.path.isdir(notes_index.POOLED_DIR)
                  and bool(notes_index.collect_pooled()))
needs_learnings = pytest.mark.skipif(
    not HAVE_LEARNINGS, reason="the learnings are not in this checkout; they are not distributed")

# Built at run time so this file never contains a token-shaped literal, which
# test_no_credential_shaped_string_in_the_repository would rightly flag.
URL_SAFE = "Ab3-dEf_Gh1jKl2-Mn3oPq4_Rs5tUv6-Wx7yZa8bC9d" + "="
STANDARD = URL_SAFE.replace("-", "+").replace("_", "/")

# The scrubber's high-precision patterns. The two keyword patterns - an
# Authorization header, a `password:` field - are left out of the repository
# scan: documentation names those fields in prose.
PRECISE = [pat for label, pat, _r in mine_sessions.SECRETS
           if label not in ("auth header", "named secret")]


def test_scrub_redacts_a_token_in_either_base64_alphabet():
    for token in (URL_SAFE, STANDARD):
        for text in ("t=%s;" % token, 'token: "%s"' % token, "bare %s here" % token):
            assert token not in mine_sessions.scrub(text), text


def test_scrub_leaves_a_base64_data_uri_alone():
    blob = "data:image/png;base64," + "QUJD" * 40 + "=="
    assert mine_sessions.scrub(blob) == blob


def test_scrub_redacts_a_named_secret():
    assert "hunter22" not in mine_sessions.scrub('"password": "hunter22"')


def _history(root, records, where=("proj", "session.jsonl")):
    path = root.joinpath(*where)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


def _turn(kind, text, **extra):
    rec = {"type": kind, "timestamp": "2026-10-27T00:00:00Z",
           "message": {"role": kind, "content": text}}
    rec.update(extra)
    return rec


def test_the_report_never_carries_a_credential_or_a_piece_of_one(tmp_path):
    """The whole path, from transcripts to the file a contributor forwards.

    Each excerpt is cut to a width, and each cut can fall inside a secret.
    Scrubbed after the cut, the piece left no longer has a credential's shape
    and went into the report as it was.
    """
    jwt = "eyJhbGciOiJIUzI1NiJ9" + "." + "eyJzdWIiOiJhYmMxMjMifQ" + "." + "c2lnbmF0dXJlLXZhbHVl"
    secrets = [URL_SAFE, STANDARD, jwt]
    history = tmp_path / "projects"
    # A correction whose excerpt, the first 1,400 characters, ends 20 characters
    # into a token, and the answer before it.
    said = "no, that is wrong. "
    pad = "x" * (1400 - 20 - len(said) - 1)
    _history(history, [
        _turn("assistant", "The procedure compiled. key " + URL_SAFE),
        _turn("user", said + pad + " " + STANDARD + " more"),
        _turn("assistant", "You are right; it silently fails when " + jwt + " expires."),
        # A tool result is not a person speaking, and carries a token too.
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "content": "no, wrong " + URL_SAFE}]}},
    ])
    # A marker excerpt is a window from 700 characters before the match: here
    # it starts 14 characters into the token.
    _history(history, [_turn("assistant", "key " + URL_SAFE + " " + "z" * 669
                             + " vailErrors " + "z" * 900)],
             where=("proj", "two.jsonl"))
    # A subagent's `user` records are prompts from its parent, not corrections.
    _history(history, [_turn("user", "no, that is wrong " + jwt)],
             where=("proj", "session", "subagents", "agent.jsonl"))

    out = tmp_path / "candidates.md"
    assert mine_sessions.main(["--root", str(history), "--out", str(out)]) == 0
    report = out.read_text(encoding="utf-8")

    assert "## User corrections" in report and "### C001" in report
    assert "### C002" not in report, "a subagent prompt or a tool result was read as a person"
    assert "### M0001" in report
    for secret in secrets:
        for i in range(0, len(secret) - 12):
            assert secret[i:i + 12] not in report, \
                "12 characters of a credential reached the report (offset %d)" % i


def test_every_mutation_still_names_code_that_is_there():
    """maintainers/mutate.py reproduces the claim that each fix has a test that
    fails without it. An entry whose code has since changed would quietly stop
    checking anything; this catches it the day it happens."""
    stale = mutate.check_patterns()
    assert not stale, "stale entries in maintainers/mutate.py: %s" % stale
    # mutate.py leaves this test out of its own runs, by name.
    assert mutate.SELF_CHECK == sys._getframe().f_code.co_name


def test_the_live_lock_is_taken_and_released(tmp_path):
    path = str(tmp_path / "lock")
    with live_check.lock(path):
        assert os.path.isdir(path)
        owner = tmp_path / "lock" / "owner.txt"
        assert owner.exists() and "vantiq-harness" in owner.read_text()
        # A synced folder marks a new directory read-only, and removal honours
        # it: the first live run left the lock held.
        os.chmod(path, 0o555)
    assert not os.path.exists(path)


def test_a_held_lock_is_waited_for_and_its_holder_named(tmp_path, capsys):
    path = tmp_path / "lock"
    path.mkdir()
    (path / "owner.txt").write_text("another session\nsince noon\n")
    try:
        with live_check.lock(str(path), wait=0):
            raise AssertionError("took a lock somebody holds")
    except SystemExit as exc:
        assert "could not take" in str(exc)
    assert "held by: another session / since noon" in capsys.readouterr().out
    assert (path / "owner.txt").exists(), "the holder's lock was touched"


def test_the_probes_refuse_to_run_without_write(tmp_path):
    import probes
    try:
        probes.main(["--project", str(tmp_path)])
        said = ""
    except SystemExit as exc:
        said = str(exc)
    assert "--write" in said


class _Unavailable(object):
    """What test.vantiq.com was on 2026-11-02: every request answered 503."""

    def __init__(self, *a, **kw):
        pass

    def __getattr__(self, _name):
        def fails(*_a, **_kw):
            raise VantiqError("select types -> 503: No server is available")
        return fails


def test_the_probes_stop_cleanly_when_the_server_does_not_answer(tmp_path, monkeypatch):
    import probes
    monkeypatch.setattr(probes, "Client", _Unavailable)
    lock = tmp_path / "lock"
    try:
        probes.main(["--project", ".", "--write", "--lock", str(lock)])
        said = ""
    except SystemExit as exc:
        said = str(exc)
    assert "before any write" in said and "503" in said
    assert not lock.exists(), "took the lock with nothing to do"


def test_the_probes_report_what_they_could_not_clean_up(capsys, monkeypatch):
    import probes

    class GoesAway(object):
        def __init__(self, *a, **kw):
            pass

        def build(self):
            return {}

        def namespace(self):
            return "Scratch"

        def snapshot(self, _package):
            return {}

        def select_all(self, *_a, **_kw):
            raise VantiqError("select procedures -> 503")

    monkeypatch.setattr(probes, "Client", GoesAway)
    monkeypatch.setattr(probes, "PROBES", [])
    assert probes.main(["--project", ".", "--write"]) == 1
    assert "LEFT BEHIND" in capsys.readouterr().out


def test_each_probe_reads_the_platform_the_right_way_round():
    """A verdict the wrong way round would record the opposite of what happened."""
    import probes

    class Answers(object):
        def __init__(self, result):
            self.result = result

        def raw(self, *_a, **_kw):
            return 200, {}

        def vail_errors(self, _package):
            return {}

        def execute(self, _fqn):
            if isinstance(self.result, Exception):
                raise self.result
            return self.result

    failed = VantiqError("-> 400: Cannot invoke method trim() on null object")
    for probe, result, verdict in [
            (probes.probe_short_circuit, {"orGuard": True, "andGuard": False}, probes.FAILS),
            (probes.probe_short_circuit, failed, probes.HOLDS),
            (probes.probe_sleep, True, probes.FAILS),
            (probes.probe_sleep, failed, probes.HOLDS),
            (probes.probe_remove_head, ["y", "z"], probes.FAILS),
            (probes.probe_remove_head, ["x", "y", "z"], probes.UNDECIDED),
            (probes.probe_random, 7, probes.FAILS),
            (probes.probe_random, failed, probes.HOLDS),
            (probes.probe_where_ternary, {"ran": True}, probes.FAILS),
            (probes.probe_where_ternary, failed, probes.HOLDS),
            (probes.probe_replace_regex, {"dot": "___", "cls": "x[]y"}, probes.HOLDS),
            (probes.probe_replace_regex, {"dot": "a_b", "cls": "xy"}, probes.FAILS),
            (probes.probe_replace_brace, "a(b", probes.FAILS),
            (probes.probe_replace_brace, failed, probes.HOLDS)]:
        assert probe(Answers(result), "com.scratch")[0] == verdict, (probe.__name__, result)


def test_the_date_probe_tells_a_parser_from_a_mistake():
    """Its verdict decides what `date-call` may flag, so each form is read on its own."""
    import probes
    millis = 1786514400000
    string = VantiqError("-> 400: No signature of method: java.lang.String.toEpochMilli()")

    class ByProcedure(object):
        def __init__(self, errors=None, **answers):
            self.errors, self.answers = errors or {}, answers

        def raw(self, *_a, **_kw):
            return 200, {}

        def vail_errors(self, _package):
            return self.errors

        def execute(self, fqn):
            answer = self.answers.get(fqn.rsplit(".", 1)[1], string)
            if isinstance(answer, Exception):
                raise answer
            return answer

    def verdict(**kw):
        return probes.probe_date_one_argument(ByProcedure(**kw), "com.scratch")

    assert verdict(probeDateControl=millis)[0] == probes.HOLDS
    assert "java.lang.String" in verdict(probeDateControl=millis)[1]
    # A string came back a date, so `date(x)` is a parser and flagging it would be wrong.
    assert verdict(probeDateControl=millis, probeDateVariable=millis)[0] == probes.FAILS
    assert verdict(probeDateControl=millis, probeDateLiteral=millis)[0] == probes.FAILS
    # A date passed through is reported, and parses nothing.
    passed = verdict(probeDateControl=millis, probeDateOfDate=millis)
    assert passed[0] == probes.HOLDS and "date(aDate): a date" in passed[1]
    # Nothing can be concluded if the control cannot read a date either.
    assert verdict()[0] == probes.UNDECIDED
    assert verdict(probeDateControl=None)[0] == probes.UNDECIDED
    # The platform refusing the form settles it just as well.
    refused = verdict(probeDateControl=millis,
                      errors={"procedures/com.scratch.probeDateVariable": ["no such signature"]})
    assert refused[0] == probes.HOLDS and "date(aString): does not compile" in refused[1]


def test_the_install_check_stops_cleanly_when_the_server_does_not_answer(monkeypatch):
    import install_check
    monkeypatch.setattr(install_check, "connect", _Unavailable)
    try:
        install_check.main(["--consumer", ".", "--assembly", "a", "--catalog", "c", "--write"])
        said = ""
    except SystemExit as exc:
        said = str(exc)
    assert "stopped" in said and "503" in said


def test_the_hook_trial_refuses_to_run_without_write(tmp_path):
    import hook_trial
    try:
        hook_trial.main(["--project", str(tmp_path)])
        said = ""
    except SystemExit as exc:
        said = str(exc)
    assert "--write" in said


def test_the_python_floor_is_stated_once_everywhere():
    """vq.py, MIN_PYTHON, the CI matrix and the README each state the minimum
    Python. The README once claimed 3.6, which nothing tested."""
    sys.path.insert(0, ROOT)
    from vantiq_harness import MIN_PYTHON
    floor = "%d.%d" % MIN_PYTHON
    read = lambda rel: io.open(os.path.join(ROOT, rel), encoding="utf-8").read()  # noqa: E731
    assert "sys.version_info < (%d, %d)" % MIN_PYTHON in read("vq.py")
    matrix = re.search(r'python: \[([^\]]+)\]', read(".github/workflows/ci.yml")).group(1)
    assert matrix.split(",")[0].strip().strip('"') == floor, matrix
    assert "Python %s or later" % floor in read("README.md")
    assert 'target-version = "py%s"' % floor.replace(".", "") in read("pyproject.toml")


def _read(rel):
    with io.open(os.path.join(ROOT, *rel.split("/")), encoding="utf-8") as fh:
        return fh.read()


# Every document a reader is sent to, and each other's links.
DOCUMENTS = ("README.md", "CHANGELOG.md", "CONTRIBUTING.md", "HANDOVER.md", "SECURITY.md",
             "docs/commands.md", "docs/hooks.md", "docs/verification.md", "learnings/README.md")


def _anchors(text):
    """The anchors GitHub makes from a document's headings."""
    prose = re.sub(r"(?ms)^```.*?^```", "", text)
    return set(re.sub(r"[^\w\- ]", "", h.strip().lower()).replace(" ", "-")
               for h in re.findall(r"(?m)^#{1,6}\s+(.+)$", prose))


def test_every_relative_link_in_the_documentation_resolves():
    """The README sends its reader to other pages; a moved heading breaks that
    with nothing to say so."""
    broken = []
    for rel in DOCUMENTS:
        text = _read(rel)
        prose = re.sub(r"`[^`\n]*`", "", re.sub(r"(?ms)^```.*?^```", "", text))
        for target in re.findall(r"\[[^\]]*\]\(([^)\s]+)\)", prose):
            if re.match(r"[a-z]+:", target):
                continue
            path, _hash, anchor = target.partition("#")
            base = os.path.dirname(os.path.join(ROOT, *rel.split("/")))
            full = os.path.normpath(os.path.join(base, path)) if path else \
                os.path.join(ROOT, *rel.split("/"))
            if not os.path.exists(full):
                broken.append("%s: %s" % (rel, target))
            elif anchor and anchor not in _anchors(io.open(full, encoding="utf-8").read()):
                broken.append("%s: %s (no such heading)" % (rel, target))
    assert not broken, broken


def _notes_counts():
    """The totals at the top of NOTES.md, which ships, so this runs without the
    learnings."""
    text = _read("NOTES.md")
    labels = ("recorded learnings", "enforced by a check",
              "convention only, cannot be checked",
              "operations: deployment, connectors, backups, tools")
    return tuple(int(re.search(r"(?m)^\| %s \| (\d+) \|$" % re.escape(label), text).group(1))
                 for label in labels)


def test_the_readme_states_the_counts_notes_md_does():
    recorded, enforced, convention, operations = _notes_counts()
    readme = " ".join(_read("README.md").split())
    said = re.search(r"Of the (\d+) recorded behaviours, (\d+) have a check, (\d+) are "
                     r"conventions[^,]*, and (\d+) are about operating", readme)
    assert said, "the README no longer states the counts in the form this test reads"
    assert tuple(int(n) for n in said.groups()) == (recorded, enforced, convention, operations)


def test_the_readme_quotes_what_the_hook_actually_says():
    """Its example is from a real session. If the hook's words change, so must it."""
    hooks_source, readme = _read("vantiq_harness/hooks.py"), _read("README.md")
    for template, quoted in [
            ("vantiq-harness: the VIA %s reported success, and it does not compile.",
             "vantiq-harness: the VIA upsert reported success, and it does not compile."),
            ("  Fix this before building on it. Read back through %s.",
             "  Fix this before building on it. Read back through VIA connection 'vantiq'")]:
        assert template in hooks_source, template
        assert quoted in readme, quoted


def test_the_documentation_lists_every_command():
    sys.path.insert(0, ROOT)
    from vantiq_harness.cli import parser
    commands = set(parser().commands)
    reference = _read("docs/commands.md").split("\n## Commands\n", 1)[1].split("\n## ", 1)[0]
    assert set(re.findall(r"(?m)^### `(\w+)`$", reference)) == commands
    table = _read("README.md").split("\n## Commands\n", 1)[1].split("\n## ", 1)[0]
    listed = set()
    for row in re.findall(r"(?m)^\| (`.*?) \|", table):
        listed.update(re.findall(r"(?:^|, )`(\w+)", row))
    # `hook` is what the installed hooks run; nobody types it.
    assert listed == commands - {"hook"}


def test_every_placeholder_is_listed_in_the_handover():
    """A placeholder that nobody lists is one nobody fills in. Each file that
    carries one of the forms used for them must be named in HANDOVER.md."""
    forms = ("<repository-url>", "<!-- Vantiq: add", "added once the repository's final")
    handover = io.open(os.path.join(ROOT, "HANDOVER.md"), encoding="utf-8").read()
    unlisted = []
    for path in _repository_files(ROOT):
        rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
        if rel in ("HANDOVER.md", "tests/test_maintainers.py") or rel.startswith("learnings/"):
            continue
        try:
            text = io.open(path, encoding="utf-8").read()
        except (UnicodeDecodeError, OSError):
            continue
        if any(f in text for f in forms) and "`%s`" % rel not in handover:
            unlisted.append(rel)
    assert not unlisted, "placeholders not listed in HANDOVER.md: %s" % unlisted


def test_every_action_is_pinned_by_commit():
    """A tag can be moved to other code; a commit cannot."""
    loose, seen = [], 0
    for fn in os.listdir(os.path.join(ROOT, ".github", "workflows")):
        text = io.open(os.path.join(ROOT, ".github", "workflows", fn), encoding="utf-8").read()
        for m in re.finditer(r"uses:\s*([^\s#]+)", text):
            seen += 1
            if not re.search(r"@[0-9a-f]{40}$", m.group(1)):
                loose.append("%s: %s" % (fn, m.group(1)))
    assert seen and not loose, loose


class _Namespace(object):
    """A namespace for install_check: the two system procedures as 1.45 declares
    them, the installed project, and every call made."""

    SIGNATURES = {
        "Subscriber.installAssembly": ["assemblyName", "catalogName", "configuration"],
        "Publisher.publishAssembly": ["assemblyName", "catalogName", "changeLog", "group"],
    }

    def __init__(self, name, project=None, health=None):
        self.name, self.project, self.health = name, project, health or {}
        self.executed = []

    def namespace(self):
        return self.name

    def assert_namespace(self, expected):
        if expected != self.name:
            raise SystemExit("namespace %s, not %s" % (self.name, expected))

    def raw(self, method, path, body=None, query=None, api=True):
        name = urllib.parse.unquote(path.split("/", 1)[1])
        if path.startswith("procedures/") and name in self.SIGNATURES:
            return 200, {"parameters": [{"name": n, "required": i < 2}
                                        for i, n in enumerate(self.SIGNATURES[name])]}
        if path.startswith("procedures/") and name in self.health:
            return 200, {"name": name}
        if path.startswith("projects/") and self.project is not None:
            return 200, self.project
        return 400, [{"code": "io.vantiq.resource.not.found", "message": name}]

    def execute(self, fqn, params=None):
        self.executed.append((fqn, params))
        if fqn == "Subscriber.installAssembly" and self.project is None:
            self.project = {"visibleResources": [{"resourceReference": "/services/com.a.Iface"},
                                                 {"resourceReference": "/documents/README.md"}]}
        return self.health.get(fqn, {})


def _install_args(**kw):
    args = dict(assembly="com.a.Asset", catalog="Cat", config=None, health=None,
                expect_consumer=None, lock=None, change_log="1.0.1: fixes")
    args.update(kw)
    return argparse.Namespace(**args)


def test_the_install_check_installs_then_calls_every_visible_healthcheck():
    import install_check
    healthy = {"com.a.Iface.healthCheck": {"healthy": True}}
    consumer = _Namespace("Consumer", health=healthy)
    author = _Namespace("Author")
    said = []
    assert install_check.run(consumer, author, _install_args(), said.append) == 0
    assert author.executed == [("Publisher.publishAssembly", {
        "assemblyName": "com.a.Asset", "catalogName": "Cat", "changeLog": "1.0.1: fixes"})]
    assert [f for f, _p in consumer.executed] == ["Subscriber.installAssembly",
                                                  "com.a.Iface.healthCheck"]
    unwell = _Namespace("Consumer", health={"com.a.Iface.healthCheck": {"healthy": False}})
    assert install_check.run(unwell, None, _install_args(), said.append) == 1


def test_the_install_check_refuses_before_writing():
    import install_check
    cases = [
        (_Namespace("Same"), _Namespace("Same"), "same namespace"),
        (_Namespace("Consumer", project={"ars_properties": {"importedProject": True}}),
         None, "source project"),
    ]
    moved = _Namespace("Consumer")
    moved.SIGNATURES = {"Subscriber.installAssembly": ["name", "catalog", "config"]}
    cases.append((moved, None, "signature has changed"))
    for consumer, author, why in cases:
        try:
            install_check.run(consumer, author, _install_args(), lambda _s: None)
            said = ""
        except SystemExit as exc:
            said = str(exc)
        assert why in said, (why, said)
        assert not consumer.executed and not (author and author.executed), why


def test_the_install_check_fails_an_assembly_with_no_healthcheck():
    import install_check
    said = []
    assert install_check.run(_Namespace("Consumer"), None, _install_args(), said.append) == 1
    assert any("no visible service has a healthCheck" in s for s in said)


def test_the_install_check_refuses_to_run_without_write():
    import install_check
    try:
        install_check.main(["--consumer", ".", "--assembly", "a", "--catalog", "c"])
        said = ""
    except SystemExit as exc:
        said = str(exc)
    assert "--write" in said


@needs_learnings
def test_every_learning_id_is_unique_and_citable():
    rows = notes_index.collect_pooled()
    ids = [r[1] for r in rows]
    assert len(ids) == len(set(ids)), sorted(i for i in ids if ids.count(i) > 1)
    # The shape the self-test's citation check and NOTES.md both rely on.
    bad = [i for i in ids if not re.match(r"^[A-Z]{2}-[A-Z]?\d{2}$", i)]
    assert not bad, bad


@needs_learnings
def test_coverage_names_only_learnings_that_exist():
    ids = set(r[1] for r in notes_index.collect_pooled())
    orphans = sorted(k for k in notes_index.POOLED_COVERAGE if k not in ids)
    assert not orphans, "POOLED_COVERAGE maps ids no learnings file has: %s" % orphans


def test_every_coverage_entry_names_a_layer_or_says_why_not():
    """Anything not in NOT_ENFORCED counts as enforced, so a misspelt
    `convetion` would have claimed a check that does not exist."""
    layers = {"lint", "client", "push", "opscheck", "assetcheck", "uilint", "publish",
              "hooks", "lint + uilint"} | set(notes_index.NOT_ENFORCED)
    odd = sorted((k, w) for k, (w, _what) in notes_index.POOLED_COVERAGE.items()
                 if w not in layers)
    assert not odd, odd


@needs_learnings
def test_corrections_and_groups_name_real_entries():
    ids = set(r[1] for r in notes_index.collect_pooled())
    corrected = set(notes_index.CORRECTIONS)
    assert corrected <= ids, sorted(corrected - ids)
    grouped = [i for group, _finding in notes_index.SAME_AS for i in group]
    assert set(grouped) <= ids, sorted(set(grouped) - ids)
    assert len(grouped) == len(set(grouped)), "an id is in two groups"
    # Anything the coverage map calls disproved has to say what disproved it.
    disproved = [k for k, (where, _w) in notes_index.POOLED_COVERAGE.items()
                 if where == "disproved"]
    assert set(disproved) <= corrected, sorted(set(disproved) - corrected)


@needs_learnings
def test_the_claims_audit_lists_every_learning_exactly_once():
    ids = [r[1] for r in notes_index.collect_pooled()]
    text = claims_audit.render(claims_audit.audit())
    listed = re.findall(r"(?m)^\| ([A-Z]{2}-[A-Z]?\d{2}) \|", text)
    assert sorted(listed) == sorted(ids)


def _ragged_rows(text):
    """Table rows with more or fewer cells than their header: an unescaped pipe."""
    width, short = None, []
    for line in text.splitlines():
        if not line.startswith("|"):
            width = None
            continue
        cells = len(re.findall(r"(?<!\\)\|", line)) - 1
        if width is None:
            width = cells
        elif cells != width:
            short.append(line[:80])
    return short


def test_every_notes_md_table_row_has_its_headers_cells():
    assert not _ragged_rows(_read("NOTES.md"))


@needs_learnings
def test_every_index_table_row_has_its_headers_cells():
    """DM-07's correction quotes `||`, and an unescaped pipe splits a cell."""
    assert not _ragged_rows(notes_index.render_full())


@needs_learnings
def test_notes_md_is_regenerated():
    text, _counts = notes_index.render()
    with io.open(os.path.join(ROOT, "NOTES.md"), encoding="utf-8") as fh:
        shipped = fh.read().replace("\r\n", "\n")
    assert text == shipped, "NOTES.md is stale: run python maintainers/notes_index.py"


def test_notes_md_ships_only_what_the_checks_enforce():
    """The learnings were pooled inside the company and are not distributed.
    NOTES.md ships, in the repository and in every copy, so it carries the
    entries a check enforces, which the rules already say, and nothing else."""
    text = _read("NOTES.md")
    headings = re.findall(r"(?m)^## (.+)$", text)
    assert headings and headings[0] == "Enforced by a check", headings
    assert set(headings) <= {"Enforced by a check", "Corrections"}, headings
    assert "VANTIQ-LEARNINGS-" not in text and "learnings/" not in text


def test_no_learnings_file_is_tracked():
    """They stay with the maintainers: gitignored, so a commit cannot carry one."""
    if not os.path.isdir(os.path.join(ROOT, ".git")):
        pytest.skip("not a git checkout")
    import subprocess

    def git(*args):
        return subprocess.run(("git",) + args, cwd=ROOT, stdout=subprocess.PIPE,
                              universal_newlines=True)
    tracked = git("ls-files", "learnings").stdout.split()
    assert tracked == ["learnings/README.md"], tracked
    for name in ("learnings/VANTIQ-LEARNINGS-ZZ.md", "learnings/INDEX.md"):
        assert git("check-ignore", "-q", name).returncode == 0, "%s is not ignored" % name


def _repository_files(root):
    """Every file the repository scan reads."""
    for dirpath, dirs, files in os.walk(root):
        # Not the repository: caches, build output, and any virtual environment
        # a contributor made in the checkout, whose installed packages carry
        # credential-shaped test fixtures of their own.
        dirs[:] = [d for d in dirs
                   if d not in (".git", "__pycache__", ".pytest_cache", ".ruff_cache",
                                "node_modules", "build", "dist", ".tox", ".venv", "venv")
                   and not os.path.exists(os.path.join(dirpath, d, "pyvenv.cfg"))]
        for fn in files:
            yield os.path.join(dirpath, fn)


def test_the_scan_skips_a_virtual_environment_in_the_checkout(tmp_path):
    (tmp_path / "learnings").mkdir()
    (tmp_path / "learnings" / "x.md").write_text("ours")
    for venv in ("env-anything", ".venv"):
        (tmp_path / venv / "lib").mkdir(parents=True)
        (tmp_path / venv / "pyvenv.cfg").write_text("home = x")
        (tmp_path / venv / "lib" / "fixture.py").write_text("theirs")
    seen = sorted(os.path.relpath(p, str(tmp_path)) for p in _repository_files(str(tmp_path)))
    assert seen == [os.path.join("learnings", "x.md")], seen


def test_no_credential_shaped_string_in_the_repository():
    hits = []
    for path in _repository_files(ROOT):
        try:
            with io.open(path, encoding="utf-8") as fh:
                text = fh.read()
        except (UnicodeDecodeError, OSError):
            continue
        for pat in PRECISE:
            for m in pat.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                # The value is never printed: a failing test log is a place
                # a credential would otherwise be copied to.
                hits.append("%s:%d" % (os.path.relpath(path, ROOT), line))
    assert not hits, "credential-shaped strings at: %s" % ", ".join(hits)
