# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Install an assembly from its catalog into a consumer namespace, and prove it works.

    python maintainers/install_check.py --consumer <folder> --assembly NAME
        --catalog CATALOG --write [--config FILE] [--expect-consumer NS]
        [--lock DIR] [--health Service.healthCheck ...]
        [--publish --author <folder> --change-log TEXT]
        [--consumer-connection NAME] [--author-connection NAME]

`vq.py asset` proves that what is known to break an install is absent. This is
the gate that proves an install works, as the asset standards define it:
publish from the author namespace, `Subscriber.installAssembly` in a consumer,
then every visible service's `healthCheck()` returns `healthy: true`. Exit 0
only then.

`<folder>` is a project whose Claude Code configuration holds the connection;
`--*-connection` picks one by name where a folder holds two. Before writing
anything it refuses:

  - a consumer that is the author namespace, which an install would overwrite,
    or that holds the assembly's source project (`importedProject`, AR-F18);
  - a platform whose `installAssembly` or `publishAssembly` does not declare
    the parameters this tool sends. Both were read from 1.45.0-SNAPSHOT
    (commit 59dfc4d): `installAssembly(assemblyName, catalogName,
    configuration)` and `publishAssembly(assemblyName, catalogName, changeLog,
    group)`.

Not yet run end to end against a real author and consumer pair. It is tested
against a fake server (tests/test_maintainers.py); until it has run for real
it stays here rather than in `vq.py asset`.
"""
import argparse
import json
import os
import sys
import time
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from live_check import lock  # noqa: E402

from vantiq_harness.assetcheck import _kind, _ref  # noqa: E402
from vantiq_harness.client import (Client, VantiqError, error_text,  # noqa: E402
                                   find_connection_named)

INSTALL = "Subscriber.installAssembly"
PUBLISH = "Publisher.publishAssembly"


def connect(folder, name=None):
    """A client on the folder's connection, or on the one called `name`."""
    if not name:
        return Client(repo=folder)
    conn = find_connection_named(name, folder)
    c = Client(server=conn["server"], token=conn["token"])
    c.connection = dict((k, v) for k, v in conn.items() if k != "token")
    return c


def signature_problem(c, fqn, sent):
    """None, or why `fqn` on this server does not take the parameters `sent`."""
    status, body = c.raw("GET", "procedures/" + fqn)
    if status != 200 or not isinstance(body, dict):
        return "could not read %s: HTTP %s %s" % (fqn, status, error_text(body))
    declared = dict((p.get("name"), p) for p in body.get("parameters") or []
                    if isinstance(p, dict))
    unknown = [n for n in sent if n not in declared]
    missing = [n for n, p in declared.items() if p.get("required") and n not in sent]
    if unknown or missing:
        return ("%s declares %s; this tool sends %s. The signature has changed: "
                "update this tool before trusting it." % (fqn, sorted(declared), sorted(sent)))
    return None


def source_problem(c, assembly):
    """None, or why the consumer must not be installed into."""
    status, proj = c.raw("GET", "projects/" + urllib.parse.quote(assembly))
    if status == 200 and isinstance(proj, dict) and \
            (proj.get("ars_properties") or {}).get("importedProject"):
        return ("%s holds the source project of %s (`importedProject`): this is an "
                "author namespace, and an install would overwrite it" % (c.namespace(), assembly))
    return None


def health_checks(c, assembly):
    """Every `<visible service>.healthCheck` of the installed assembly."""
    status, proj = c.raw("GET", "projects/" + urllib.parse.quote(assembly))
    if status != 200 or not isinstance(proj, dict):
        raise VantiqError("could not read the installed project %s: HTTP %s %s; name "
                          "its healthCheck with --health" % (assembly, status, error_text(proj)))
    out = []
    for entry in proj.get("visibleResources") or []:
        ref = _ref(entry)
        if _kind(ref) != "services":
            continue
        svc = [p for p in ref.split("/") if p][1]
        fqn = "%s.healthCheck" % svc
        if c.raw("GET", "procedures/" + urllib.parse.quote(fqn))[0] == 200:
            out.append(fqn)
    return out


def run(consumer, author, args, out=print):
    """The install check, on clients already made. Returns the exit status."""
    ns = consumer.namespace()
    if args.expect_consumer:
        consumer.assert_namespace(args.expect_consumer)
    out("consumer: namespace %s" % ns)
    problems = [source_problem(consumer, args.assembly),
                signature_problem(consumer, INSTALL,
                                  ("assemblyName", "catalogName", "configuration"))]
    if author is not None:
        if author.namespace() == ns:
            problems.append("the author and the consumer are the same namespace, %s: "
                            "an install there overwrites the source" % ns)
        out("author:   namespace %s" % author.namespace())
        problems.append(signature_problem(author, PUBLISH,
                                          ("assemblyName", "catalogName", "changeLog")))
    problems = [p for p in problems if p]
    if problems:
        raise SystemExit("refusing to write:\n  " + "\n  ".join(problems))

    config = {}
    if args.config:
        with open(args.config, encoding="utf-8") as fh:
            config = json.load(fh)
    with lock(args.lock):
        if author is not None:
            author.execute(PUBLISH, {"assemblyName": args.assembly,
                                     "catalogName": args.catalog,
                                     "changeLog": args.change_log})
            out("published %s to %s" % (args.assembly, args.catalog))
        started = time.time()
        consumer.execute(INSTALL, {"assemblyName": args.assembly,
                                   "catalogName": args.catalog,
                                   "configuration": config})
        out("installed %s in %s, %.1f s" % (args.assembly, ns, time.time() - started))
        checks = args.health or health_checks(consumer, args.assembly)
        if not checks:
            out("FAIL no visible service has a healthCheck (asset standards 3.3)")
            return 1
        failed = 0
        for fqn in checks:
            try:
                result = consumer.execute(fqn)
            except VantiqError as exc:
                result = None
                out("FAIL %s could not be called: %s" % (fqn, exc))
            else:
                ok = isinstance(result, dict) and result.get("healthy") is True
                out("%s %s -> %s" % ("ok  " if ok else "FAIL", fqn, json.dumps(result)[:600]))
            failed += not (isinstance(result, dict) and result.get("healthy") is True)
    return 1 if failed else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--consumer", required=True, help="a folder connected to the consumer")
    ap.add_argument("--consumer-connection", help="the connection's name, if it has several")
    ap.add_argument("--assembly", required=True)
    ap.add_argument("--catalog", required=True)
    ap.add_argument("--config", help="a JSON file: the configuration to install with")
    ap.add_argument("--health", nargs="+", metavar="FQN",
                    help="the healthCheck procedures to call; found from the project if omitted")
    ap.add_argument("--expect-consumer", help="refuse to install anywhere else")
    ap.add_argument("--lock", help="a lock directory to hold while writing")
    ap.add_argument("--publish", action="store_true", help="publish from --author first")
    ap.add_argument("--author", help="a folder connected to the author namespace")
    ap.add_argument("--author-connection", help="the connection's name, if it has several")
    ap.add_argument("--change-log", help="what changed, for the catalog")
    ap.add_argument("--write", action="store_true",
                    help="required: this installs, and with --publish publishes")
    args = ap.parse_args(argv)
    if not args.write:
        raise SystemExit("this installs %s into a namespace; pass --write to run it"
                         % args.assembly)
    if args.publish and not (args.author and args.change_log):
        raise SystemExit("--publish needs --author and a --change-log")
    try:
        consumer = connect(args.consumer, args.consumer_connection)
        author = connect(args.author, args.author_connection) if args.publish else None
        return run(consumer, author, args)
    except VantiqError as exc:
        # Past the refusals this may be after a publish or an install landed,
        # so it does not claim that nothing was written.
        raise SystemExit("stopped: %s" % exc)


if __name__ == "__main__":
    sys.exit(main())
