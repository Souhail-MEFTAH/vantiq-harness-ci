# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Settle recorded claims against a real namespace, by experiment.

    python maintainers/probes.py --project <folder> --write
                                 [--expect-namespace NS] [--lock DIR] [--only ID ...]

Several learnings were recorded from a comment, a plan or a session summary,
and nobody watched them happen. Each probe here writes the smallest thing that
decides one of them, in a scratch package - by default
com.vantiq.harness.scratch, refused if anything is already in it - reads what
the platform did, and deletes everything it wrote, whatever happened in
between. It prints what it observed and whether the entry holds, does not
hold, or could not be decided on this server; the learning's evidence can
then cite the run, with the build it ran on.

`<folder>` is a project whose Claude Code configuration holds a VIA
connection, as for every command. --write is required: every probe writes.
"""
import argparse
import os
import sys
import time
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from live_check import lock  # noqa: E402

from vantiq_harness.client import (Client, VantiqError, error_text,  # noqa: E402
                                   in_package, named_in, procedure_fqn)

HOLDS, FAILS, UNDECIDED = "holds", "does not hold", "undecided"


def _procedure(c, pkg, name, body):
    """Write a procedure in no service; (its compile errors, its fqn)."""
    script = ("package %s\n\n// Scratch procedure from maintainers/probes.py; deleted "
              "when it finishes.\nPROCEDURE %s()\n\n%s\n" % (pkg, name, body))
    status, out = c.raw("POST", "procedures", {"script": script})
    if status not in (200, 201):
        raise VantiqError("writing %s: HTTP %s %s" % (name, status, error_text(out)))
    fqn = "%s.%s" % (pkg, name)
    # A service procedure's errors can sit on the procedure or on its service.
    owner = name.split(".")[0]
    errors = [v for k, v in c.vail_errors(pkg).items()
              if k.endswith("/" + name) or k.endswith("/%s.%s" % (pkg, owner))]
    return errors, fqn


def _run(c, fqn):
    """(result, None) or (None, the server's reason)."""
    try:
        return c.execute(fqn), None
    except VantiqError as exc:
        return None, str(exc)


def _rule(pkg, name, when, body):
    return ("package %s\n\n// Scratch rule from maintainers/probes.py; deleted when it "
            "finishes.\nRULE %s\nWHEN EVENT OCCURS ON \"%s\" AS event\n\n%s\n"
            % (pkg, name, when, body))


def probe_short_circuit(c, pkg):
    """DM-07: VAIL does not guarantee short-circuit evaluation of `||`."""
    errors, fqn = _procedure(c, pkg, "probeShortCircuit",
                             "var x = null\n"
                             "var orGuard = (x == null || x.trim() == \"\")\n"
                             "var andGuard = (x != null && x.trim() == \"\")\n"
                             "return {orGuard: orGuard, andGuard: andGuard}")
    if errors:
        return UNDECIDED, "the probe did not compile: %s" % errors
    result, why = _run(c, fqn)
    if why:
        return HOLDS, "a null guard did not protect the call behind it: %s" % why
    if result == {"orGuard": True, "andGuard": False}:
        return FAILS, ("`x == null || x.trim()` and `x != null && x.trim()` with x "
                       "null returned %s: both operators short-circuit" % result)
    return UNDECIDED, "unexpected result %r" % (result,)


def probe_sleep(c, pkg):
    """PS-07: `sleep()` does not exist."""
    errors, fqn = _procedure(c, pkg, "probeSleep", "sleep(10)\nreturn true")
    if errors:
        return HOLDS, "it does not compile: %s" % errors
    result, why = _run(c, fqn)
    if why:
        return HOLDS, "it compiles and fails when run: %s" % why
    return FAILS, "it compiles and runs, returning %r" % (result,)


def probe_remove_head(c, pkg):
    """PS-07: `array.remove(0)` is rejected."""
    errors, fqn = _procedure(c, pkg, "probeRemoveHead",
                             "var a = [\"x\", \"y\", \"z\"]\na.remove(0)\nreturn a")
    if errors:
        return HOLDS, "it does not compile: %s" % errors
    result, why = _run(c, fqn)
    if why:
        return HOLDS, "it compiles and fails when run: %s" % why
    if result == ["y", "z"]:
        return FAILS, "it compiles and removes the head: %r" % (result,)
    return UNDECIDED, "it ran and returned %r" % (result,)


def probe_random(c, pkg):
    """PS-03: a bare `random()` compiles and throws when it runs."""
    errors, fqn = _procedure(c, pkg, "probeRandom", "var r = random(10)\nreturn r")
    if errors:
        return HOLDS, "it does not compile: %s" % errors
    result, why = _run(c, fqn)
    if why:
        return HOLDS, "it compiles and fails when run: %s" % why
    return FAILS, "it compiles and runs, returning %r" % (result,)


def probe_where_ternary(c, pkg):
    """DF-02: a `?:` inside a WHERE clause stops a service procedure generating."""
    errors, fqn = _procedure(c, pkg, "ProbeWhere.lookup",
                             "var x = null\n"
                             "var row = SELECT ONE username FROM system.users "
                             "WHERE username == (x != null ? x : \"nobody.at.all\")\n"
                             "return {ran: true}")
    if errors:
        return HOLDS, "it does not compile: %s" % errors
    result, why = _run(c, fqn)
    if why:
        return HOLDS, "it saved with no vailErrors and fails when run: %s" % why
    return FAILS, "it saved, compiles and runs, returning %r" % (result,)


def probe_replace_regex(c, pkg):
    """DF-08: VAIL's `replace()` takes a regex, as `replaceAll` does."""
    errors, fqn = _procedure(c, pkg, "probeReplace",
                             "var dot = \"a.b\".replace(\".\", \"_\")\n"
                             "var cls = \"x[T]y\".replace(\"[T]\", \"\")\n"
                             "return {dot: dot, cls: cls}")
    if errors:
        return UNDECIDED, "the probe did not compile: %s" % errors
    result, why = _run(c, fqn)
    if why:
        return UNDECIDED, "it failed when run: %s" % why
    if result == {"dot": "___", "cls": "x[]y"}:
        return HOLDS, ("`\"a.b\".replace(\".\", \"_\")` gave %r and `\"x[T]y\".replace(\"[T]\", "
                       "\"\")` gave %r: both read as a regex" % (result["dot"], result["cls"]))
    if result == {"dot": "a_b", "cls": "xy"}:
        return FAILS, "both replaced the literal text: %r" % (result,)
    return UNDECIDED, "unexpected result %r" % (result,)


def probe_replace_brace(c, pkg):
    """DF-08: so `replace("{", ...)`, an invalid regex, fails when it runs."""
    errors, fqn = _procedure(c, pkg, "probeReplaceBrace",
                             "return \"a{b\".replace(\"{\", \"(\")")
    if errors:
        return HOLDS, "it does not compile: %s" % errors
    result, why = _run(c, fqn)
    if why:
        return HOLDS, "it compiles and fails when run: %s" % why
    return FAILS, "it ran and returned %r" % (result,)


def probe_rule_name_dot(c, pkg):
    """PS-01: a rule whose name contains a `.` will not save."""
    when = "/topics/%s/never" % pkg
    control = c.raw("POST", "rules", {"ruleText": _rule(pkg, "probeNameControl", when,
                                                        "var x = 1")})
    if control[0] not in (200, 201):
        return UNDECIDED, ("the control rule, with no dot, did not save either: HTTP %s %s"
                           % (control[0], error_text(control[1])))
    dotted = c.raw("POST", "rules", {"ruleText": _rule(pkg, "Probe.onThing", when,
                                                       "var x = 1")})
    if dotted[0] in (200, 201):
        # A procedure that does not compile still saves with 200 (DM-06).
        errors = [v for k, v in c.vail_errors(pkg).items() if k.startswith("rules/")]
        if errors:
            return HOLDS, "it saved with HTTP %s, and does not compile: %s" % (dotted[0],
                                                                              errors)
        return FAILS, "a rule named `Probe.onThing` saved and compiles (HTTP %s)" % dotted[0]
    return HOLDS, ("the control saved; `RULE Probe.onThing` was refused: HTTP %s %s"
                   % (dotted[0], error_text(dotted[1])))


def probe_topic_event(c, pkg, wait=20):
    """NR-19: a topic event carries `value`, and no `newValue`."""
    kind = "%s.ProbeEvent" % pkg
    status, out = c.raw("POST", "types", {
        "name": kind, "properties": {"hasNewValue": {"type": "Boolean"},
                                     "payload": {"type": "Object"}}})
    if status not in (200, 201):
        return UNDECIDED, "could not create the type: HTTP %s %s" % (status, error_text(out))
    # A dotted topic is not moved by the package line (AR-N22).
    topic = "/%s/probe" % pkg
    status, out = c.raw("POST", "rules", {"ruleText": _rule(
        pkg, "probeTopicEvent", "/topics" + topic,
        "INSERT ProbeEvent(hasNewValue: event.newValue != null, payload: event.value)")})
    if status not in (200, 201):
        return UNDECIDED, "could not save the rule: HTTP %s %s" % (status, error_text(out))
    status, out = c.raw("POST", "topics/" + topic, {"probe": 1})
    if status not in (200, 201):
        return UNDECIDED, "could not publish: HTTP %s %s" % (status, error_text(out))
    rows = []
    for _i in range(wait):
        rows = c.select("custom/" + kind, props=["hasNewValue", "payload"])
        if rows:
            break
        time.sleep(1)
    if not rows:
        return UNDECIDED, "the rule recorded nothing within %d s" % wait
    row = rows[0]
    if row.get("hasNewValue") is False and row.get("payload") == {"probe": 1}:
        return HOLDS, ("published {probe: 1}; the rule saw `event.value` = %r and "
                       "`event.newValue` null" % (row.get("payload"),))
    return FAILS if row.get("hasNewValue") else UNDECIDED, "the rule recorded %r" % (row,)


def probe_date_one_argument(c, pkg):
    """SC-A09: `date()` with one argument parses nothing, a literal or a variable."""
    iso = "\"2026-08-12T06:00:00Z\""

    def read_as_date(name, setup):
        errors, fqn = _procedure(c, pkg, name, setup + "\nreturn d.toEpochMilli()")
        return (None, "does not compile: %s" % errors) if errors else _run(c, fqn)

    millis, why = read_as_date("probeDateControl", "var s = %s\nvar d = toDate(s)" % iso)
    if why or not millis:
        return UNDECIDED, "the control, `toDate(s)`, gave no date: %s" % (why or millis)
    literal = read_as_date("probeDateLiteral", "var d = date(%s)" % iso)
    variable = read_as_date("probeDateVariable", "var s = %s\nvar d = date(s)" % iso)
    # Reported, not judged: a date passed through unchanged parses nothing either.
    held = read_as_date("probeDateOfDate", "var n = now()\nvar d = date(n)")
    empty = read_as_date("probeDateEmpty", "var d = date()")
    said = "; ".join("%s: %s" % (form, reason or "a date, %r" % (result,))
                     for form, (result, reason) in (("date(\"...\")", literal),
                                                    ("date(aString)", variable),
                                                    ("date(aDate)", held), ("date()", empty)))
    if literal[1] and variable[1]:
        return HOLDS, said
    return FAILS, said


PROBES = [("DM-07", probe_short_circuit), ("PS-07", probe_sleep),
          ("PS-07", probe_remove_head), ("PS-03", probe_random),
          ("DF-02", probe_where_ternary),
          ("DF-08", probe_replace_regex), ("DF-08", probe_replace_brace),
          ("PS-01", probe_rule_name_dot), ("NR-19", probe_topic_event),
          ("SC-A09", probe_date_one_argument)]


def clean(c, pkg):
    """Delete everything in the package; what is left, from a fresh snapshot."""
    for r in c.select_all("procedures", where=in_package(pkg), props=["name", "serviceName"]):
        c.raw("DELETE", "procedures/" + urllib.parse.quote(procedure_fqn(r)))
    for res in ("services", "rules", "types"):
        for r in c.select_all(res, where=named_in(pkg), props=["name"]):
            c.raw("DELETE", "%s/%s" % (res, urllib.parse.quote(r["name"])))
    return c.snapshot(pkg)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--project", required=True,
                    help="a folder whose Claude Code configuration has a VIA connection")
    ap.add_argument("--write", action="store_true",
                    help="required: every probe writes to the scratch package")
    ap.add_argument("--scratch", default="com.vantiq.harness.scratch",
                    help="the package the probes write; refused if not empty")
    ap.add_argument("--expect-namespace", help="refuse to write anywhere else")
    ap.add_argument("--lock", help="a lock directory to hold while writing")
    ap.add_argument("--only", nargs="+", metavar="ID", help="run only these learnings")
    args = ap.parse_args(argv)
    if not args.write:
        raise SystemExit("every probe writes to %s; pass --write to run them" % args.scratch)

    try:
        c = Client(repo=args.project)
        if args.expect_namespace:
            c.assert_namespace(args.expect_namespace)
        build = c.build() or {}
        print("namespace %s, Vantiq %s, commit %s"
              % (c.namespace(), build.get("buildVersion"),
                 (build.get("buildCommit") or "")[:7]))
        occupied = c.snapshot(args.scratch)
    except VantiqError as exc:
        raise SystemExit("stopping before any write: %s" % exc)
    if occupied:
        raise SystemExit("%s is not empty; refusing to write there" % args.scratch)
    chosen = [(i, p) for i, p in PROBES if not args.only or i in args.only]
    undecided = 0
    with lock(args.lock):
        try:
            for ident, probe in chosen:
                try:
                    verdict, observed = probe(c, args.scratch)
                except VantiqError as exc:
                    verdict, observed = UNDECIDED, str(exc)
                undecided += verdict == UNDECIDED
                print("\n%s  %s\n  %s\n  %s" % (ident, (probe.__doc__ or "").strip(),
                                                verdict.upper(), observed))
        finally:
            # The server going away mid-run must not hide what it wrote.
            try:
                left = clean(c, args.scratch)
            except VantiqError as exc:
                left = "could not be cleaned or read: %s" % exc
            print("\n%s" % ("nothing is left in %s" % args.scratch if not left
                            else "LEFT BEHIND in %s: %s" % (args.scratch, left)))
    return 1 if left or undecided else 0


if __name__ == "__main__":
    sys.exit(main())
