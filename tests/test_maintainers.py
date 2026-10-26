# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""The maintainer tools, and the repository-wide properties they protect.

`mine_sessions.py` scrubs credentials out of the transcripts contributors draft
learnings from, and `notes_index.py` generates NOTES.md. Neither ships in a
vendored copy, so neither is in the self-test; both are tested here.
"""
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "maintainers"))

import claims_audit  # noqa: E402
import mine_sessions  # noqa: E402
import notes_index  # noqa: E402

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


def test_every_learning_id_is_unique_and_citable():
    rows = notes_index.collect_pooled()
    ids = [r[1] for r in rows]
    assert len(ids) == len(set(ids)), sorted(i for i in ids if ids.count(i) > 1)
    # The shape the self-test's citation check and NOTES.md both rely on.
    bad = [i for i in ids if not re.match(r"^[A-Z]{2}-[A-Z]?\d{2}$", i)]
    assert not bad, bad


def test_coverage_names_only_learnings_that_exist():
    ids = set(r[1] for r in notes_index.collect_pooled())
    orphans = sorted(k for k in notes_index.POOLED_COVERAGE if k not in ids)
    assert not orphans, "POOLED_COVERAGE maps ids no learnings file has: %s" % orphans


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


def test_the_claims_audit_lists_every_learning_exactly_once():
    ids = [r[1] for r in notes_index.collect_pooled()]
    text = claims_audit.render(claims_audit.audit())
    listed = re.findall(r"(?m)^\| ([A-Z]{2}-[A-Z]?\d{2}) \|", text)
    assert sorted(listed) == sorted(ids)


def test_notes_md_is_regenerated():
    text, _counts = notes_index.render()
    with io.open(os.path.join(ROOT, "NOTES.md"), encoding="utf-8") as fh:
        shipped = fh.read().replace("\r\n", "\n")
    assert text == shipped, "NOTES.md is stale: run python maintainers/notes_index.py"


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
