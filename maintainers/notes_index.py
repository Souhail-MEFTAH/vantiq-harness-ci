# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Build NOTES.md, and the full index of every recorded learning.

Every entry lives in `learnings/VANTIQ-LEARNINGS-<prefix>.md`, where its
evidence is. Those files were pooled inside the company and are not
distributed: they are gitignored, and stay with the maintainers and Vantiq
engineering. So this writes two files. `learnings/INDEX.md`, beside them, indexes
every entry by id and says what enforces it; a learning added to any file shows
up there as not yet triaged, instead of being silently forgotten. `NOTES.md`,
which ships, lists only the entries a check enforces: what a finding's
`[note ID]` points at, and what the rules already say.

POOLED_COVERAGE is the only hand-maintained part, and it is deliberately honest:
most learnings are NOT enforceable, and saying so is more useful than implying
the harness has them covered.

Maintainer tool. Run it from a checkout after merging a learnings file:

    python maintainers/notes_index.py
"""
import io
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)          # this file lives in <repo>/maintainers
POOLED_DIR = os.path.join(REPO, "learnings")

# Where each prefix came from, for the table at the top of NOTES.md. A prefix
# not listed here is a contributed file, which is the default and the common
# case.
SOURCE = {
    "SC": "platform notes from building the Supply Chain flagship demo",
    "DF": "the Defense flagship demo's defect log",
    "AR": "publishing five reusable assets through a catalog, on 1.45",
}
CONTRIBUTED = "one developer's own Claude Code history, via EXTRACT-LEARNINGS.md"

# learning id -> (what enforces it, the check)
POOLED_COVERAGE = {
    # --- the demo series: SC- (Supply Chain platform notes) and DF- (Defense
    # defect log, section 13). Keyed by id now that the notes ship in
    # learnings/; before that they were matched by a phrase from the title,
    # which is how a title edit silently moved a note out of coverage.
    # "convention" means it cannot be checked and lives in the scaffold or
    # a review. "operations" means it is about running the platform - a
    # deployment, a connector, a backup, the tools around it - which no check
    # of a project or a namespace can see.
    "SC-A01":  ("lint", "indented-return"),
    "SC-A02":  ("lint", "reserved-var"),
    "SC-A03":  ("lint", "reserved-var"),
    "SC-A04":  ("client", "vail_errors, both levels"),
    "SC-A06":  ("lint", "while-loop"),
    "SC-A07":  ("convention", "guard every sort and slice"),
    "SC-A08":  ("lint", "delete-no-where"),
    "SC-A09":  ("lint", "date-call"),
    "SC-A10":  ("convention", "positional signature"),
    "SC-A11":  ("convention", "retrieval needs a floor"),
    "SC-A12":  ("publish", "export policy follows the credential"),
    "SC-A13":  ("convention", "state, not animation"),
    "SC-A14":  ("convention", "reset must clear derived state"),
    "SC-A16":  ("opscheck", "required fields, interval in ms"),
    "SC-18":   ("lint", "sort-closure"),
    "SC-19":   ("lint", "map-keys"),
    "SC-20":   ("lint", "indented-return"),
    "SC-23":   ("uilint", "grid-min-width"),
    "SC-24":   ("convention", "validate contrast, do not eyeball"),
    "SC-25":   ("convention", "svg needs display:none"),
    "SC-26":   ("push", "smoke"),
    "SC-27":   ("convention", "a unique index, not a read"),
    "SC-28":   ("convention", "cache and diff before painting"),
    "SC-29":   ("convention", "serialise mutations"),
    "SC-30":   ("opscheck", "idle cost per day"),
    "SC-31":   ("opscheck", "polled procedure cost"),
    "SC-32":   ("opscheck", "handler fan-out"),
    "SC-33":   ("opscheck", "load, not activity"),
    "SC-35":   ("opscheck", "schedulers while stopped"),
    "SC-37":   ("convention", "watchdog sized to the slowest heartbeat"),
    "SC-38":   ("convention", "do not let the checker be the top error"),
    "SC-40":   ("opscheck", "per-node multiplication"),
    "SC-42":   ("client", "procedures() filters on serviceName"),
    "SC-43":   ("publish", "verify by read-back"),
    "SC-44":   ("push", "drift + vailErrors, both levels"),
    "SC-45":   ("convention", "replace, never update"),
    "SC-46":   ("uilint", "setHTML guard, see the console"),
    "SC-47":   ("push", "drift + smoke"),
    "DF-03":   ("uilint", "hardcoded-endpoint"),
    "DF-09":   ("uilint", "swallowed-refusal"),
    "DF-13":   ("convention", "a race that survives its own fix"),
    "DF-15":   ("convention", "replay must not reproduce uuid()"),
    "DF-19":   ("uilint", "grid-min-width"),
    "DF-20":   ("convention", "a derived measure must not go negative"),
    "DF-22":   ("lint + uilint", "mojibake"),
    # --- assetcheck: the 1.45 asset-reusability corpus ----------------------
    # Pooled from a parallel test of five assets published through a catalog on
    # 1.45.0-SNAPSHOT. `assetcheck` is the install-time layer: these are
    # failures that reach a CONSUMER's namespace, where the author cannot look.
    "AR-B03": ("assetcheck", "mcpserver-in-assembly"),
    "AR-F07": ("assetcheck", "mapping-orphan"),
    "AR-F15": ("assetcheck", "healthCheck, never a plain select"),
    "AR-F16": ("assetcheck", "visible-kind"),
    "AR-F18": ("assetcheck", "imported-project"),
    "AR-A04": ("assetcheck", "generated-listed"),
    "AR-N01": ("assetcheck", "secret-to-source"),
    "AR-N13": ("assetcheck", "config-shape + healthcheck"),
    "AR-S03": ("assetcheck", "procedure-listed + readme-visible"),
    "AR-S08": ("assetcheck", "accel-version"),
    "AR-B05": ("lint", "mcpserver-null"),
    "AR-B07": ("lint", "nested-private-call"),
    "AR-F08": ("lint", "unqualified-system-resource"),
    "AR-F09": ("hooks", "a write to another namespace is reported unchecked"),
    "AR-N08": ("lint", "rule-topic-package, refining PS-02"),
    "AR-N22": ("lint", "rule-topic-package: what is never moved"),
    # --- lint ---------------------------------------------------------------
    "NR-03": ("lint", "chained-procedure-call"),
    "NR-05": ("lint", "reserved-var"),
    "NR-06": ("lint", "reserved-var"),
    "NR-07": ("lint", "bare-array-type"),
    "NR-08": ("lint", "modifier-on-standalone"),
    "NR-09": ("lint", "instant-method"),
    "NR-12": ("lint", "where-method-call"),
    "NR-17": ("lint", "unimported-system-service"),
    "NR-18": ("lint", "unimported-topic"),
    "NR-22": ("lint", "dollar-operator-collapse"),
    "PS-02": ("lint", "rule-topic-package"),
    "PS-04": ("lint", "instant-method + missing-builtin"),
    "PS-13": ("lint", "private-cross-service"),
    "DM-01": ("lint", "dynamic-source"),
    "DM-04": ("lint", "exception-placeholder"),
    "DM-05": ("lint", "missing-builtin"),
    # --- client -------------------------------------------------------------
    "NR-30": ("client", "_path_trap, system. prefix"),
    "NR-33": ("client", "is_not_found"),
    "NR-35": ("client", "document() uses /docs/"),
    "NR-36": ("client", "strip_server_fields"),
    "NR-48": ("client", "procedures() filters ars_namespace"),
    "NR-51": ("client", "namespace() / assert_namespace"),
    "DM-16": ("client", "_path_trap, custom/ not types/"),
    "DM-21": ("client", "namespace() / assert_namespace"),
    "DM-18": ("client", "procedures() reads `script`"),
    "NR-01": ("client", "vail_errors, both levels"),
    "DM-06": ("client", "vail_errors, both levels"),
    # --- opscheck -----------------------------------------------------------
    "NR-38": ("opscheck", "scheduled_faults"),
    "PS-14": ("opscheck", "scheduled_faults"),
    "PS-15": ("opscheck", "service_schedule_faults"),
    "PS-16": ("opscheck", "dead_schedules"),
    "NC-01": ("lint", "missing-return-colon + end-terminator"),
    "NC-02": ("lint", "public-modifier"),
    "PS-05": ("lint", "reserved-var"),
    "DM-03": ("disproved", ""),
    "NC-04": ("lint", "bare-array-type"),
    "NC-05": ("lint", "when-alias"),
    "NC-07": ("lint", "insert-object-literal"),
    "NC-08": ("client", "strip_server_fields"),
    "NC-11": ("client", "body_trap"),
    "NC-09": ("push", "vailErrors is the gate, not validateVAIL"),
    # --- uilint -------------------------------------------------------------
    "NR-20": ("uilint", "topic-subscription"),
    "PS-22": ("uilint", "topic-subscription"),
    # --- push ---------------------------------------------------------------
    "NR-02": ("push", "vailErrors is the gate, not validateVAIL"),
    "NR-23": ("push", "drift + vailErrors, both levels"),
    "NR-24": ("push", "drift + vailErrors, both levels"),
    "DM-08": ("push", "drift + vailErrors, both levels"),
    "PS-09": ("push", "drift + vailErrors, both levels"),
    "PS-10": ("push", "vailErrors, service level; drift does not compare Required"),
    # --- convention: real, and no check can see it --------------------------
    "NR-13": ("convention", "alias a parameter before using it in WHERE"),
    "NR-14": ("convention", "gate on a flag; return does not exit"),
    "NR-15": ("convention", "SELECT ONE throws on 2+; use LIMIT = 1"),
    "NR-26": ("convention", "an encrypted property cannot be queried at all"),
    "NR-27": ("convention", "mint a token at the point of use"),
    "NR-41": ("convention", "pass the correlation id in; do not reply"),
    "NR-42": ("convention", "run a GenAI flow once before calling it done"),
    "NR-43": ("convention", "export a live instance; do not extrapolate"),
    "NR-49": ("convention", "quotas are per Manager"),
    "NR-50": ("convention", "copy quota keys from the default JSON exactly"),
    "PS-06": ("convention", "the platform lint gate has known false positives"),
    "PS-12": ("convention", "fan out on a Topic, not an outbound service event"),
    "PS-17": ("convention", "address records by _id, not your natural key"),
    "PS-18": ("convention", "no data-generator sourceimpl; fake the feed"),
    "PS-20": ("convention", "never pass an empty `service` to executeProcedure"),
    "PS-23": ("convention", "call the GenAI procedure directly or lose streaming"),
    "DM-02": ("convention", "a SELECT of count() is a one-row list"),
    "DM-10": ("convention", "confirm the version before using Concurrent.*"),
    "DM-11": ("convention", "initialise service state; wrap the tick in try/catch"),
    "DM-14": ("convention", "unwrap pythonCallResults"),
    "DM-35": ("convention", "a deploy deletes what the target has and the source does not"),
    "DM-36": ("convention", "the connector script is a document, not a file on the host"),
    "DM-37": ("convention", "client event subscriptions are IDE-only"),
    "NC-03": ("convention", "retry a PROCEDURE header with the short service name"),
    "NC-10": ("convention", "restart before trusting a subagent's MCP tool list"),
    "NR-31": ("convention", "POST, then PUT the identical body, to compile it"),
    "NC-06": ("convention", "a Visual Event Handler's package must be compound"),
    # --- triaged for the first release, each against 2,123 VAIL files and 293
    # rules from the demos and assets: a rule is added only where shipping
    # code never does the thing it flags.
    "SC-A05": ("client", "body_trap: a type's role, an index's keys"),
    "SC-A18": ("lint", "instant-method + missing-builtin"),
    "SC-22":  ("opscheck", "three warm-up calls before timing"),
    "DF-02":  ("lint", "where-ternary"),
    "NR-19":  ("lint", "topic-new-value"),
    "NR-29":  ("client", "body_trap: `secret`, not `value`"),
    "NR-40":  ("client", "namespace() / assert_namespace"),
    "PS-01":  ("lint", "rule-name-dot"),
    "PS-03":  ("lint", "missing-builtin"),
    "PS-08":  ("lint", "indented-return"),
    "PS-11":  ("push", "vailErrors, service level"),
    "SC-A15": ("convention", "order a severity ladder so every rung can be reached"),
    "SC-A17": ("convention", "Math.exp, log, pow and sqrt are exact; use them"),
    "SC-21":  ("convention", "key an approval on its subject, not on the pass that raised it"),
    "SC-34":  ("convention", "tell a log from a fixture by creation-time spread, not row count"),
    "SC-36":  ("convention", "a refreshInterval is a cache TTL; read the code before tuning it"),
    "SC-39":  ("convention", "port a fix only where its symptom is"),
    "SC-41":  ("convention", "gating a scheduler stops its work, not its dispatches"),
    "DF-01":  ("convention", "a query on a property the type lacks throws only on the path "
                             "that runs it; run every path"),
    "DF-04":  ("convention", "carry the risk basis onto the approval"),
    "DF-05":  ("convention", "add a field; never repurpose one"),
    "DF-06":  ("convention", "write a link only when there is one to write"),
    "DF-07":  ("convention", "an escalation must not feed its own acknowledgment window"),
    "DF-08":  ("convention", "`replace()` takes a regex; strip a literal by position"),
    "DF-10":  ("convention", "bound every list that is appended to"),
    "DF-11":  ("convention", "a placeholder element needs its own id, and removing"),
    "DF-14":  ("convention", "seed what the code looks up"),
    "DF-16":  ("convention", "size an acknowledgment window to the slowest answer"),
    "DF-17":  ("convention", "a scenario's event types must be ones an agent handles"),
    "DF-18":  ("convention", "check-then-insert is not atomic; catch the duplicate as well"),
    "DF-21":  ("convention", "an agent must not repeat an identical message"),
    "DF-23":  ("convention", "a test that skips a case hides it"),
    "DF-24":  ("convention", "an expiry is time until, not time since"),
    "DM-07":  ("disproved", ""),
    "DM-09":  ("convention", "a called procedure sees its caller's Context"),
    "DM-12":  ("convention", "resolve people by preferredUsername(); key on system.users._id"),
    "DM-13":  ("convention", "no account can be deactivated from VAIL"),
    "NR-04":  ("convention", "split a chained call out of a compound condition"),
    "NR-10":  ("convention", "pass a `$regex` value straight from a String parameter"),
    "NR-11":  ("convention", "substring search is `WITH where` and `$regex`; "
                             "where-method-call's finding says so"),
    "NR-16":  ("convention", "a DELETE that may match nothing throws; catch it"),
    "NR-21":  ("convention", "a VAIL collaborations insert needs results and collaborators"),
    "NR-25":  ("convention", "a Visual Event Handler takes POST, PUT, a service edit, PUT"),
    "NR-28":  ("convention", "a token's expiresAt is not honoured; revoke it"),
    "NR-32":  ("convention", "update an MCP server with PUT; a second POST changes nothing"),
    "NR-34":  ("convention", "a document's name comes from the multipart filename"),
    "NR-37":  ("convention", "copy an MCP server's shape from a working one"),
    "NR-39":  ("convention", "PUT on an LLM merges `config`; remove a key explicitly"),
    "NR-44":  ("convention", "always send `subassemblies` on those three components"),
    "NR-45":  ("convention", "some GenAI properties cannot be exposed or targeted"),
    "NR-46":  ("convention", "a VEH VAIL task needs `VAIL` and useEventValue: true"),
    "NR-47":  ("convention", "write the Procedure component's shape by hand"),
    "NR-52":  ("convention", "normalise serverUri() before joining a path to it"),
    "NR-54":  ("convention", "delete in the namespace before deleting in the export"),
    "PS-07":  ("convention", "poll with a bounded loop; rebuild an array rather than "
                             "`remove(0)`, which removes nothing"),
    "PS-19":  ("convention", "set rulesSuppressed: false on a type a rule or screen watches"),
    "PS-24":  ("convention", "the A2A checkbox creates an LLM and an empty secret; "
                             "configure both"),
    # --- operations: the platform's deployment, connectors, backups and tools
    "DF-12":  ("operations", "runtime errors are in `logs`; `audits` holds CRUD and quota"),
    "DM-15":  ("operations", "Python connector"),
    "DM-17":  ("operations", "REST errors"),
    "DM-19":  ("operations", "Python connector"),
    "DM-20":  ("operations", "Python connector, tokens"),
    "DM-22":  ("operations", "curl"),
    "DM-23":  ("operations", "the MCP servers"),
    "DM-24":  ("operations", "the MCP servers"),
    "DM-25":  ("operations", "the MCP servers"),
    "DM-26":  ("operations", "Python connector"),
    "DM-27":  ("operations", "Python connector"),
    "DM-28":  ("operations", "Python connector, tokens"),
    "DM-29":  ("operations", "Python connector"),
    "DM-30":  ("operations", "Python connector"),
    "DM-31":  ("operations", "Python connector"),
    "DM-32":  ("operations", "Python connector"),
    "DM-33":  ("operations", "namespace invites"),
    "DM-34":  ("operations", "Python connector"),
    "DM-38":  ("operations", "Kubernetes deployment"),
    "DM-39":  ("operations", "Kubernetes deployment"),
    "DM-40":  ("operations", "Kubernetes deployment"),
    "DM-41":  ("operations", "Kubernetes deployment"),
    "DM-42":  ("operations", "Kubernetes deployment"),
    "DM-43":  ("operations", "Kubernetes deployment"),
    "DM-44":  ("operations", "Kubernetes deployment"),
    "DM-45":  ("operations", "Kubernetes deployment"),
    "DM-46":  ("operations", "Kubernetes deployment"),
    "DM-47":  ("operations", "Kubernetes deployment, licence"),
    "DM-48":  ("operations", "Kubernetes deployment"),
    "DM-49":  ("operations", "Kubernetes deployment"),
    "DM-50":  ("operations", "Kubernetes deployment"),
    "DM-51":  ("operations", "upgrades"),
    "DM-52":  ("operations", "Kubernetes deployment"),
    "DM-53":  ("operations", "Kubernetes deployment"),
    "DM-54":  ("operations", "Kubernetes deployment"),
    "DM-55":  ("operations", "Kubernetes deployment"),
    "DM-56":  ("operations", "Python connector, export"),
    "DM-57":  ("operations", "Python connector"),
    "DM-58":  ("operations", "Python connector"),
    "DM-59":  ("operations", "Python connector"),
    "DM-60":  ("operations", "Python connector"),
    "DM-61":  ("operations", "backups"),
    "DM-62":  ("operations", "backups"),
    "NR-53":  ("operations", "Deployments"),
    "PS-21":  ("operations", "the MCP servers"),
}


REDACTIONS = [
    ("dev.US", "<deployment>"),
]


def redact(title):
    """Apply REDACTIONS to a title before it is printed in NOTES.md."""
    for needle, replacement in REDACTIONS:
        title = title.replace(needle, replacement)
    return title


def id_key(ident):
    """Sort order: SC then DF then the pooled prefixes; within SC the unnumbered
    additions first, as they come first in their document; then by number."""
    prefix, _, rest = ident.partition("-")
    order = {"SC": 0, "DF": 1}.get(prefix, 2)
    batch = 0 if rest[:1].isalpha() else 1
    return (order, prefix, batch, int(re.sub(r"\D", "", rest) or 0))


def collect_pooled():
    """Every entry in learnings/, as (author, id, title, status, where, what).

    Parses the format EXTRACT-LEARNINGS.md asks for, so a colleague who runs
    that prompt and drops their file in learnings/ appears in the next NOTES.md
    as uncovered, which is the point.
    """
    rows = []
    if not os.path.isdir(POOLED_DIR):
        return rows
    for fn in sorted(os.listdir(POOLED_DIR)):
        if not fn.startswith("VANTIQ-LEARNINGS-") or not fn.endswith(".md"):
            continue
        author = fn[len("VANTIQ-LEARNINGS-"):-len(".md")]
        text = io.open(os.path.join(POOLED_DIR, fn),
                       encoding="utf-8", errors="replace").read()
        title = None
        for line in text.splitlines():
            head = re.match(r"^###\s+(.+?)\s*$", line)
            if head:
                title = head.group(1)
                continue
            ident = re.match(r"^-\s+\*\*id\*\*:\s*([\w-]+)", line)
            if ident and title:
                where, what = POOLED_COVERAGE.get(ident.group(1), (None, None))
                rows.append((author, ident.group(1), redact(title), where, what))
                title = None
    return rows


def cell(title, limit, table):
    """One title as a table cell or list item.

    Two defects this replaces. Titles were cut at a fixed width with no
    ellipsis - 82 of them, 55 mid-word - and `|` was rewritten to `/` so it could not
    break a table, which turned DM-07's `||` into `//` and changed what the
    entry says. A cut now lands on a word, never inside inline code, and says
    so; a pipe is escaped only in a table, since a list item needs no escaping
    and GitHub would print the backslash.
    """
    title = " ".join(title.split())
    if len(title) > limit:
        cut = title[:limit].rsplit(" ", 1)[0]
        if cut.count("`") % 2:
            cut = cut[:cut.rfind("`")]
        title = cut.rstrip(" ,;:-") + "\u2026"
    return title.replace("|", "\\|") if table else title


# Entries whose claim the evidence did not bear out, in whole or in part. They
# keep their ids - rules and other entries cite them - and NOTES.md says what
# the evidence showed, so nobody reads a title the harness knows to be wrong as
# a fact. Each was found one of three ways: a rule written from the entry fired
# on working code, a sweep counted the construct in code that ships, or a probe
# in maintainers/probes.py watched the platform do otherwise.
CORRECTIONS = {
    "DM-03": ("disproved",
              "The failing call was to `updateAndGet`, which did not exist on that "
              "instance (DM-10); the arrow was never tested on its own, and `->` "
              "closures compile in shipping code. SC-18's parse error is `sort()` "
              "refusing any closure, not the arrow."),
    "DM-07": ("disproved",
              "Probed: with `x` null, `x == null || x.trim()` and `x != null && "
              "x.trim()` both stopped before `x.trim()`. A null guard either way is safe."),
    "PS-07": ("in part",
              "Probed: `sleep()` does not compile. `array.remove(0)` is not rejected; "
              "it runs and removes nothing, so the head stays."),
    "PS-05": ("in part",
              "`rule` is reserved, and is enforced (SC-A02). `state` is not: it is "
              "used 70 times in working code across two demos."),
    "NC-02": ("in part",
              "`PUBLIC` fails, isolated cleanly, and is enforced. `PRIVATE` is valid: "
              "820 uses in shipping code."),
    "DM-10": ("in part",
              "Version-dependent: `updateAndGet` runs in another namespace (SC-39), "
              "so confirm the version rather than avoiding the API outright."),
}

# The same finding, recorded more than once. Across sources that is
# corroboration - two people hitting one trap independently - and is the
# strongest evidence the index has. Within one source it is redundancy, kept
# because both ids are cited.
SAME_AS = [
    (("SC-A02", "SC-A03"), "`update` is a reserved word (one document, twice)"),
    (("SC-A01", "PS-08", "NR-14"),
     "a `return` inside a block, a `catch` included, does not stop the procedure"),
    (("DM-06", "NR-01"), "a procedure that does not compile still saves with HTTP 200"),
    (("NC-09", "NR-02"), "the offline `validateVAIL` check passes code the compiler rejects"),
    (("SC-44", "SC-47", "DM-08", "NR-23", "NR-24", "PS-09", "PS-10"),
     "an explicit service interface does not follow its procedures, and a mismatch "
     "breaks the whole service"),
    (("NR-20", "PS-22"), "`PUBLISH ... TO TOPIC` is not delivered to WebSocket subscribers"),
    (("DM-20", "NR-40", "DM-21", "NR-51"),
     "a token belongs to one namespace, and everything done with it lands there"),
    (("NC-08", "NR-36"), "server-managed fields have to be stripped before a record "
                         "is sent back"),
]


# Everything else in POOLED_COVERAGE names the layer that enforces the entry.
NOT_ENFORCED = ("convention", "operations", "disproved")


def _free(text):
    """Any table cell but a title: a `|` in it, even in code, would end the cell."""
    return text.replace("|", "\\|")


def _summary(rows, enforced, convention, operations, untriaged, disproved):
    return ("| | total |\n|---|---|\n"
            "| recorded learnings | %d |\n"
            "| enforced by a check | %d |\n"
            "| convention only, cannot be checked | %d |\n"
            "| operations: deployment, connectors, backups, tools | %d |\n"
            "| not yet triaged | %d |\n"
            "| disproved by later evidence | %d |\n"
            % (len(rows), len(enforced), len(convention), len(operations),
               len(untriaged), len(disproved)))


def _groups():
    rows = collect_pooled()
    if not rows:
        raise SystemExit("no learnings files in %s" % POOLED_DIR)

    def key(row):
        return id_key(row[1])

    return (rows,
            sorted((r for r in rows if r[3] and r[3] not in NOT_ENFORCED), key=key),
            sorted((r for r in rows if r[3] == "convention"), key=key),
            sorted((r for r in rows if r[3] == "operations"), key=key),
            sorted((r for r in rows if not r[3]), key=key),
            sorted((r for r in rows if r[3] == "disproved"), key=key))


def _enforced_table(enforced):
    out = ["\n## Enforced by a check\n\n",
           "| id | Learning | Layer | Check |\n|---|---|---|---|\n"]
    for _f, ident, title, where, what in enforced:
        out.append("| %s | %s | `%s` | `%s` |\n"
                   % (ident, cell(title, 100, True), where, _free(what)))
    return out


def _corrections(ids, titles):
    out = ["\n## Corrections\n\n",
           "Entries whose claim the evidence did not bear out, in whole or in "
           "part. They keep their ids, because rules and other entries cite "
           "them. Read this before trusting the title.\n\n",
           "| id | Learning | | What the evidence showed |\n|---|---|---|---|\n"]
    for ident in sorted(ids, key=id_key):
        status, showed = CORRECTIONS[ident]
        out.append("| %s | %s | %s | %s |\n"
                   % (ident, cell(titles[ident], 90, True), status, _free(showed)))
    return out


def render():
    """(NOTES.md text, (recorded, enforced, convention, operations, untriaged,
    disproved)).

    NOTES.md is what ships: in the repository and in every copy of the harness.
    It lists only the entries a check enforces, which is what a finding's
    `[note ID]` needs and what the rules already say. The learnings themselves,
    and the conventions and operations no check can see, were pooled inside the
    company and stay out of the repository; render_full() indexes those, for
    the maintainers.
    """
    rows, enforced, convention, operations, untriaged, disproved = _groups()
    titles = dict((r[1], r[2]) for r in rows)
    enforced_ids = set(r[1] for r in enforced)
    out = []
    # Blank lines around every block. GitHub renders a table that sits directly
    # under a paragraph, but that is GitHub being lenient; other Markdown
    # renderers need the blank line.
    out.append("# Recorded platform behaviours\n\n")
    out.append("The platform behaviours the harness's checks enforce, under the id a "
               "finding prints: `[note SC-A01]` beside a finding is the row `SC-A01` "
               "below. Generated by `maintainers/notes_index.py`. Do not edit by "
               "hand.\n\n")
    out.append(_summary(rows, enforced, convention, operations, untriaged, disproved))
    out.append("\nThis file lists the %d a check enforces. The learnings themselves, "
               "with their evidence and where each came from, and the conventions "
               "and operations no check can see, stay with the harness's maintainers "
               "and Vantiq engineering: they were pooled inside the company, and are "
               "not distributed.\n" % len(enforced))
    out.extend(_enforced_table(enforced))
    corrected = [i for i in CORRECTIONS if i in enforced_ids]
    if corrected:
        out.extend(_corrections(corrected, titles))
    return "".join(out), (len(rows), len(enforced), len(convention), len(operations),
                          len(untriaged), len(disproved))


def render_full():
    """The whole index, for `learnings/INDEX.md`, which stays with the learnings."""
    rows, enforced, convention, operations, untriaged, disproved = _groups()
    free = _free
    files = sorted(set(r[0] for r in rows), key=lambda f: id_key(f + "-00"))

    out = []
    out.append("# Recorded platform behaviours: the full index\n\n")
    out.append("Every recorded learning, each with the evidence that earned it in its "
               "file here. For the maintainers and Vantiq engineering: like the "
               "learnings, this index is not distributed, and `../NOTES.md` ships "
               "only the entries a check enforces. Generated by "
               "`maintainers/notes_index.py`. Do not edit by hand: correct or add the "
               "entry in its learnings file and re-run.\n\n")
    out.append(_summary(rows, enforced, convention, operations, untriaged, disproved))
    out.append("\nEvery row has an id, and every id is an entry in a file here, "
               "where its evidence and provenance are. Some titles claim more than "
               "the evidence bore out; [Corrections](#corrections) lists them, and "
               "[Recorded more than once](#recorded-more-than-once) groups the "
               "findings several sources reached independently.\n\n")
    out.append("| prefix | from | entries | enforced |\n|---|---|---|---|\n")
    enforced_ids = set(r[1] for r in enforced)
    for f in files:
        mine = [r for r in rows if r[0] == f]
        out.append("| [`%s-`](VANTIQ-LEARNINGS-%s.md) | %s | %d | %d |\n"
                   % (f, f, SOURCE.get(f, CONTRIBUTED), len(mine),
                      sum(1 for r in mine if r[1] in enforced_ids)))

    out.extend(_enforced_table(enforced))

    out.append("\n## Convention only\n\n")
    out.append("These cannot be detected statically. They belong in the scaffold, "
               "in review, or in a comment next to the code they govern.\n\n")
    out.append("| id | Learning | What to do |\n|---|---|---|\n")
    for _f, ident, title, _w, what in convention:
        out.append("| %s | %s | %s |\n" % (ident, cell(title, 100, True), free(what)))

    out.append("\n## Operations\n\n")
    out.append("How the platform behaves when it is deployed, connected, backed up "
               "or driven by its tools. Real, and recorded with evidence, but "
               "nothing in a project or a namespace shows it, so no check of "
               "either can. Read these before doing the thing they name.\n\n")
    out.append("| id | Learning | Area |\n|---|---|---|\n")
    for _f, ident, title, _w, what in operations:
        out.append("| %s | %s | %s |\n" % (ident, cell(title, 100, True), free(what)))

    if untriaged:
        out.append("\n## Not yet triaged\n\n")
        out.append("Recorded, but nobody has decided whether it is checkable. This "
                   "list existing is the point: it shrinks or it explains itself.\n\n")
        for _f, ident, title, _w, _x in untriaged:
            out.append("- %s %s\n" % (ident, cell(title, 110, False)))

    titles = dict((r[1], r[2]) for r in rows)
    out.extend(_corrections(list(CORRECTIONS), titles))

    out.append("\n## Recorded more than once\n\n")
    out.append("The same finding, reached by more than one source. Across sources "
               "it is corroboration, the strongest evidence this index has.\n\n")
    for ids, finding in SAME_AS:
        out.append("- %s: %s\n" % (", ".join(ids), finding))

    return "".join(out)


def build():
    """Write NOTES.md, and the full index beside the learnings. Returns the
    counts render() does."""
    text, counts = render()
    io.open(os.path.join(REPO, "NOTES.md"), "w", encoding="utf-8",
            newline="\n").write(text)
    io.open(os.path.join(POOLED_DIR, "INDEX.md"), "w", encoding="utf-8",
            newline="\n").write(render_full())
    return counts


if __name__ == "__main__":
    print("NOTES.md: %d learnings, %d enforced, %d convention, %d operations, "
          "%d untriaged, %d disproved" % build())
