# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Prove every rule catches its trap, and does not fire on the innocent case.

A linter whose rules are untested is worse than no linter: it reports confidently
and gets trusted. Each case below is the real code that cost us something, paired
with the near-miss that must stay quiet.

Run: python vq.py selftest
"""
import io
import copy
import shutil
import tempfile
import os
import sys

from .lint import check_text, cross_file
from .source import blank

HEAD = "package com.atlas.health\n\nSTATELESS PROCEDURE Svc.thing(): Object\n\n"


def case(name, body, rule, should_fire, expect="Svc.thing", head=HEAD,
         also=()):
    """One rule against one snippet, plus every OTHER rule against it.

    `also` is the set of rule ids that are allowed to fire alongside the
    subject. Anything else firing is a failure, and that is not pedantry: for a
    long time this suite collected the collateral findings and threw them away,
    so a new rule could report on all forty snippets and the run still printed
    "0 failure(s)". The first new rule added after that changed was a general
    `->` rule; it fired on the asserted-silent closure case, and going back to
    its evidence showed the entry behind it was wrong. See the recorded deletion
    in lint.py. That is the whole value of this suite and it needs the collateral
    check to work.
    """
    found = check_text(head + body, expect)
    fired = [f for f in found if f.rule == rule]
    other = sorted(set(f.rule for f in found if f.rule != rule))
    unexpected = [r for r in other if r not in also]
    ok = bool(fired) == should_fire and not unexpected
    return ok, name, rule, fired, unexpected


CASES = []

# --- indented return: the guard clause that returns success ------------------
CASES.append(("guard clause that falls through", """
if (args.profileId == null) {
    return {ok: false}
}
return {ok: true}
""", "indented-return", True))

CASES.append(("if/else with one trailing return", """
var out = {ok: true}
if (args.profileId == null) {
    out = {ok: false}
}
return out
""", "indented-return", False))

# --- Groovy `it` -------------------------------------------------------------
CASES.append(("loop variable named it", """
var rows = []
for (it in things) {
    rows = rows + [it]
}
return rows
""", "groovy-it", True))

CASES.append(("loop variable named item", """
var rows = []
for (item in things) {
    rows = rows + [item]
}
return rows
""", "groovy-it", False))

# --- the rule we deliberately do NOT have ------------------------------------
# `WHERE k == k` with a parameter named k was tested against the live namespace
# and filters correctly, 5 of 5. It appears 59 times in shipping code. Anything
# that flags it is crying wolf, so this case asserts silence.
SHADOW_HEAD = ("package com.atlas.health\n\n"
               "STATELESS PROCEDURE Svc.thing(itemId String): Object\n\n")
CASES.append(("WHERE itemId == itemId is NOT flagged (tested: it filters)", """
var rows = SELECT * FROM com.atlas.health.Item WHERE itemId == itemId
return rows
""", "param-shadow", False, "Svc.thing", SHADOW_HEAD))

# --- reserved words ----------------------------------------------------------
CASES.append(("variable named update", """
var update = {snapshotId: "S1"}
UPDATE com.atlas.health.Snapshot(update) WHERE snapshotId == "S1"
return update
""", "reserved-var", True))

CASES.append(("variable named patch", """
var patch = {snapshotId: "S1"}
UPDATE com.atlas.health.Snapshot(patch) WHERE snapshotId == "S1"
return patch
""", "reserved-var", False))

# --- no while loop -----------------------------------------------------------
CASES.append(("a while loop", """
var i = 0
while (i < 10) {
    i = i + 1
}
return i
""", "while-loop", True))

CASES.append(("a FOR loop", """
var n = 0
for (x in things) {
    n = n + 1
}
return n
""", "while-loop", False))

# --- sort takes a field name -------------------------------------------------
CASES.append(("sort with a closure", """
var s = lots.sort(entry -> entry.expiryDate)
return s
""", "sort-closure", True))

CASES.append(("sort with a field name", """
var s = lots.sort("expiryDate")
return s
""", "sort-closure", False))

# --- map is a LinkedHashMap --------------------------------------------------
CASES.append(("map.keys()", """
var ks = byLocation.keys()
return ks
""", "map-keys", True))

CASES.append(("map.keySet()", """
var ks = byLocation.keySet()
return ks
""", "map-keys", False))

# --- date() versus toDate() --------------------------------------------------
CASES.append(("date() instead of toDate()", """
var d = date("2026-08-12T06:00:00Z")
return d
""", "date-call", True))

CASES.append(("toDate()", """
var d = toDate("2026-08-12T06:00:00Z")
return d
""", "date-call", False))

# --- DELETE needs a WHERE ----------------------------------------------------
CASES.append(("DELETE with no WHERE", """
DELETE com.atlas.health.Item
return {}
""", "delete-no-where", True))

CASES.append(("DELETE with the always-true predicate", """
DELETE com.atlas.health.Item WHERE ars_createdAt != null
return {}
""", "delete-no-where", False))

# --- duplicate keys ----------------------------------------------------------
CASES.append(("cover table with a key written three times", """
var coverByItem = {
    "ITM-02": 61.0,
    "ITM-01": 520.0,
    "ITM-02": 505.0,
    "ITM-02": 698.0
}
return coverByItem
""", "duplicate-key", True))

CASES.append(("same key at different nesting depths", """
var cfg = {
    name: "outer",
    inner: {name: "inner"},
    other: {name: "another"}
}
return cfg
""", "duplicate-key", False))

# --- unquoted hyphenated key -------------------------------------------------
CASES.append(("profile id used as a bare key", """
var byProfile = {
    PRF-CLINICAL: {items: []},
    PRF-FOODBEV: {items: []}
}
return byProfile
""", "unquoted-key", True))

CASES.append(("the same keys, quoted", """
var byProfile = {
    "PRF-CLINICAL": {items: []},
    "PRF-FOODBEV": {items: []}
}
return byProfile
""", "unquoted-key", False))

# --- name and package --------------------------------------------------------
CASES.append(("declares a different name than its path", """
return {}
""", "name-mismatch", True, "Svc.other"))

CASES.append(("declares the name its path implies", """
return {}
""", "name-mismatch", False, "Svc.thing"))

CASES.append(("no package line", """
return {}
""", "no-package", True, "Svc.thing",
              "STATELESS PROCEDURE Svc.thing(): Object\n\n"))


# --- mojibake ----------------------------------------------------------------
CASES.append(("em-dash stored double-decoded", u"""
var note = "cold chain â€” excursion recorded"
return note
""", "mojibake", True))

CASES.append(("a clean string", """
var note = "cold chain excursion recorded"
return note
""", "mojibake", False))


# --- the false positives found by running against unseen codebases -----------
# Every case below is correct code from a real Vantiq project that an earlier
# version of these rules flagged. Together they were 138 findings across three
# namespaces, all wrong. They are asserted silent so they cannot come back.

CASES.append(("return inside a closure is correct, not the trap", """
var ids = things.map(t -> {
    var id = t.id
    return id
})
return ids
""", "indented-return", False))

CASES.append(("date() with three arguments is a real VAIL function", """
var elapsed = (date(now(), "date", "epochMilliseconds") - started)
return elapsed
""", "date-call", False))

CASES.append(("a ternary branch is not an object key", """
var row = {
    dealerName: dealer == null ? null : dealer.name,
    region: dealer == null ? null : dealer.region,
    score: dealer == null ? null : dealer.score
}
return row
""", "duplicate-key", False))

CASES.append(("a dotted path before a colon is not a key", """
var out = {
    claimId: claim.claimId, dealerCode: claim.dealerCode,
    dealerName: dealer == null ? claim.dealerCode : dealer.name
}
return out
""", "duplicate-key", False))

CASES.append(("a genuine duplicate key is still caught", """
var m = {
    "ITM-02": 61.0,
    "ITM-02": 698.0
}
return m
""", "duplicate-key", True))


CASES.append(("if/else inside a => closure is correct", """
var result = Checkpoint.compute(rootEventId, (id, current) => {
    var checkpoint = {}
    if (checkpoint.isEmpty()) {
        return null
    } else {
        return checkpoint
    }
})
return result
""", "indented-return", False))


# Declaration forms seen in the wild. The modifier list is OPEN, and every form
# below was reported as "no PROCEDURE declaration found" by an earlier pattern
# that enumerated modifiers: 26 findings across three projects, all of them the
# pattern's ignorance rather than a defect.
DECL_FORMS = [
    ("uppercase modifiers", """package p

PRIVATE STATELESS PROCEDURE Svc.thing(): Object

"""),
    ("lowercase modifiers", """package p

stateless private PROCEDURE Svc.thing(event) HIDDEN

"""),
    ("multi partition", """package p

PRIVATE MULTI PARTITION PROCEDURE Svc.thing()

"""),
    ("no modifiers", """package p

PROCEDURE Svc.thing(): Object

"""),
]
for _label, _head in DECL_FORMS:
    CASES.append(("declaration parsed: " + _label, """
return {}
""", "no-signature", False, "Svc.thing", _head))

# ---------------------------------------------------------------------------
# Pooled professional-services learnings, 2026-09. Each pair is the failure one
# of the three audits recorded, and the near-miss it must not be confused with.
# The near-miss is the important half: most of these traps are one character
# away from the correct form.
# ---------------------------------------------------------------------------

RULE_HEAD = ""          # rules carry no package line and no PROCEDURE
PKG_RULE_HEAD = "package demo.eda\n\n"

# --- PS-02: a package line in a topic-triggered rule kills the binding --------
CASES.append(("topic rule with a package line", """
RULE SimulatorService_onTick
WHEN EVENT OCCURS ON "/demo/eda/simTick" AS event
var x = event.value
""", "rule-topic-package", True, None, PKG_RULE_HEAD))

CASES.append(("topic rule with no package line", """
RULE SimulatorService_onTick
WHEN EVENT OCCURS ON "/demo/eda/simTick" AS event
var x = event.value
""", "rule-topic-package", False, None, RULE_HEAD))

CASES.append(("packaged rule on a SERVICE event is unaffected", """
RULE IngestService_onRaw
WHEN EVENT OCCURS ON "demo.eda.IngestService/rawReading" AS event
var x = event.value
""", "rule-topic-package", False, None, PKG_RULE_HEAD))

# AR-N22, verified on 1.45 by a shipped asset whose packaged rules bind all
# three. Each was flagged as PS-02's prepended path before.
CASES.append(("packaged rule on a /services/ event path is unaffected (AR-N22)", """
RULE onRequest
WHEN EVENT OCCURS ON "/services/demo.eda.IngestService/rawReading" AS event
var x = event.value
""", "rule-topic-package", False, None, PKG_RULE_HEAD))

CASES.append(("packaged rule on a source's events is unaffected (AR-N22)", """
RULE onMail
WHEN EVENT OCCURS ON "/sources/demo.eda.Mailbox" AS event
var x = event.value
""", "rule-topic-package", False, None, PKG_RULE_HEAD))

CASES.append(("a dotted topic is already qualified, and is not moved (AR-N22)", """
RULE onWait
WHEN EVENT OCCURS ON "/topics/io.vantiq/services/Callback/demo_waits" AS event
var x = event.value
""", "rule-topic-package", False, None, PKG_RULE_HEAD))

# --- NR-18: an unqualified topic is prefixed with the file's package ---------
CASES.append(("publish to a topic with no import", """
PUBLISH {tick: 1} TO TOPIC "/missiledefense/tick"
return true
""", "unimported-topic", True))

IMPORTED_HEAD = ("package com.atlas.health\n\n"
                 'import topic "/missiledefense/tick"\n\n'
                 "STATELESS PROCEDURE Svc.thing(): Object\n\n")
CASES.append(("publish to a topic that is imported", """
PUBLISH {tick: 1} TO TOPIC "/missiledefense/tick"
return true
""", "unimported-topic", False, "Svc.thing", IMPORTED_HEAD))

# 11 of these in the Logistics demo, shipping and working: the path already
# carries the package, so it cannot be prefixed into the wrong place.
CASES.append(("a topic path that already carries its own package", """
PUBLISH event TO TOPIC "/com.atlas.health.Agents.FleetMonitoring/tasks/x"
return true
""", "unimported-topic", False))

# --- NR-17: an unqualified system service resolves into the package ----------
CASES.append(("Notification called from a packaged file", """
Notification.sendPayloadToAll("app", {msg: "hi"})
return true
""", "unimported-system-service", True))

IMPORT_SVC_HEAD = ("package com.atlas.health\n\n"
                   "import service Notification\n\n"
                   "STATELESS PROCEDURE Svc.thing(): Object\n\n")
CASES.append(("Notification with import service", """
Notification.sendPayloadToAll("app", {msg: "hi"})
return true
""", "unimported-system-service", False, "Svc.thing", IMPORT_SVC_HEAD))

# --- NR-07: a bare Array parameter is a missing custom type ------------------
BARE_ARRAY = ("package com.atlas.health\n\n"
              "STATELESS PROCEDURE Svc.thing(bareKeys Array): Object\n\n")
CASES.append(("parameter declared as bare Array", """
return bareKeys
""", "bare-array-type", True, "Svc.thing", BARE_ARRAY))

TYPED_ARRAY = ("package com.atlas.health\n\n"
               "STATELESS PROCEDURE Svc.thing(bareKeys String Array): Object\n\n")
CASES.append(("parameter with an element type", """
return bareKeys
""", "bare-array-type", False, "Svc.thing", TYPED_ARRAY))

# --- NR-08: modifiers are only legal on service procedures -------------------
STANDALONE_MOD = "package com.atlas.health\n\nSTATELESS PROCEDURE probeDateMath(): Object\n\n"
CASES.append(("stateless on a standalone procedure", """
return 1
""", "modifier-on-standalone", True, "probeDateMath", STANDALONE_MOD))

STANDALONE_PLAIN = "package com.atlas.health\n\nPROCEDURE probeDateMath(): Object\n\n"
CASES.append(("standalone procedure with no modifier", """
return 1
""", "modifier-on-standalone", False, "probeDateMath", STANDALONE_PLAIN))

CASES.append(("stateless on a SERVICE procedure is correct", """
return 1
""", "modifier-on-standalone", False))

# --- NR-09 / PS-04: a DateTime is a java.time.Instant ------------------------
CASES.append(("minusMinutes on a DateTime", """
var cutoff = now().minusMinutes(10)
return cutoff
""", "instant-method", True))

CASES.append(("minusSeconds and toEpochMilli are real Instant methods", """
var cutoff = now().minusSeconds(600)
var ms = now().toEpochMilli()
return {cutoff: cutoff, ms: ms}
""", "instant-method", False))

CASES.append(("toInteger(now())", """
var ms = toInteger(now())
return ms
""", "instant-method", True))

# --- PS-04 / DM-05: builtins that do not exist -------------------------------
CASES.append(("dateDiff, which resolves into the package", """
var gap = dateDiff(a, b)
return gap
""", "missing-builtin", True))

CASES.append(("millisecond arithmetic instead of dateDiff", """
var gap = (toDate(a).toEpochMilli() - toDate(b).toEpochMilli())
return gap
""", "missing-builtin", False))

CASES.append(("Base64.encode, one of the four wrong spellings", """
var h = Base64.encode(raw)
return h
""", "missing-builtin", True))

CASES.append(("Encode.base64, the one that exists", """
var h = Encode.base64(raw)
return h
""", "missing-builtin", False))

# --- DM-04: exception() is Java MessageFormat --------------------------------
CASES.append(("exception with a bare {} placeholder", """
exception("io.atlas.refused", "cannot do this operation ({}).", [name])
return false
""", "exception-placeholder", True))

CASES.append(("exception with a positional {0}", """
exception("io.atlas.refused", "cannot do this operation ({0}).", [name])
return false
""", "exception-placeholder", False))

CASES.append(("log.error legitimately uses {}", """
log.error("could not reach {}", [host])
return false
""", "exception-placeholder", False))

# --- DM-10: the third rule deliberately NOT written --------------------------
# DM-10 says `updateAndGet` does not exist. The sweep found 11 uses of it in the
# Retail demo's shipping code, so it exists on some versions and DM-10's own fix
# line concedes the version dependence. A static check cannot know the version.
CASES.append(("updateAndGet is NOT flagged (DM-10 is version-specific)", """
Bogus.updateAndGet((prev) => { return cnt })
return true
""", "concurrent-api", False))

# --- NR-12: a method call in WHERE binds as a procedure path -----------------
CASES.append(("contains() inside a WHERE clause", """
var rows = SELECT * FROM com.atlas.health.Item WHERE memberName.contains("x")
return rows
""", "where-method-call", True))

CASES.append(("equality in WHERE, filtering afterwards", """
var rows = SELECT * FROM com.atlas.health.Item WHERE memberName == needle
return rows
""", "where-method-call", False))

CASES.append(("the raw document form with $regex is the substring search", """
var rows = SELECT * FROM com.atlas.health.Item WITH where = {memberName: {"$regex": needle}}
return rows
""", "where-method-call", False))

# `WHERE` matched this property path in the Retail demo and reported a
# correct ternary as a bad query.
CASES.append(("a variable named `where` is not a WHERE clause", """
var target = "x"
var where = target.trim()
where = where.trim()
return where
""", "where-method-call", False))

CASES.append(("a property named `where` is not the WHERE keyword", """
var whereStore = pre.where.storeId != null ? SimulationEngine.evalTemplate(pre.where.storeId) : null
return whereStore
""", "where-method-call", False))

# --- NR-22: two $ operator keys on one object collapse -----------------------
CASES.append(("a $gte and $lte range on one object", """
var q = {bookdate: {"$gte": start, "$lte": end}}
return q
""", "dollar-operator-collapse", True))

CASES.append(("the same range as an $and of single-operator objects", """
var q = {"$and": [{bookdate: {"$gte": start}}, {bookdate: {"$lte": end}}]}
return q
""", "dollar-operator-collapse", False))

# --- DM-01: FROM SOURCE is a compile-time literal ----------------------------
SRC_HEAD = ("package com.atlas.health\n\n"
            "STATELESS PROCEDURE Svc.thing(srcName String): Object\n\n")
CASES.append(("FROM SOURCE naming a parameter", """
var row = SELECT ONE FROM SOURCE srcName
return row
""", "dynamic-source", True, "Svc.thing", SRC_HEAD))

CASES.append(("FROM SOURCE naming a real source", """
var row = SELECT ONE FROM SOURCE AtlasRemote
return row
""", "dynamic-source", False, "Svc.thing", SRC_HEAD))

# --- NR-05 / PS-05: reserved words as PARAMETER names ------------------------
MAP_PARAM = ("package com.atlas.health\n\n"
             "STATELESS PROCEDURE Svc.thing(map Object): Object\n\n")
CASES.append(("a parameter named map", """
return 1
""", "reserved-var", True, "Svc.thing", MAP_PARAM))

KEYMAP_PARAM = ("package com.atlas.health\n\n"
                "STATELESS PROCEDURE Svc.thing(keyMap Object): Object\n\n")
CASES.append(("a parameter named keyMap", """
return 1
""", "reserved-var", False, "Svc.thing", KEYMAP_PARAM))

# PS-05 said `state` was reserved. A sweep over seven demos found `var state`
# 68 times and `state` as a PARAMETER twice, all of it in shipping code that
# works, so the entry did not survive. Both forms are asserted silent.
STATE_PARAM = ("package com.atlas.health\n\n"
               "STATELESS PROCEDURE Svc.thing(state Object): Object\n\n")
CASES.append(("a parameter named state is NOT flagged (PS-05 disproved)", """
return 1
""", "reserved-var", False, "Svc.thing", STATE_PARAM))

CASES.append(("`var state` is NOT flagged (68 uses in shipping code)", """
var state = {patient: pt}
return state
""", "reserved-var", False))

# --- the second rule deliberately NOT written --------------------------------
# DM-03 says `->` never compiles. A rule flagging it fired on the asserted-
# silent closure case above, which is real shipping code, and the entry did not
# survive going back to its evidence. This asserts the silence directly so the
# rule cannot be reintroduced without this case going red.
CASES.append(("`->` is NOT flagged (DM-03 did not survive its evidence)", """
var ids = things.map(t -> {
    var id = t.id
    return id
})
return ids
""", "arrow-lambda", False))


# ---------------------------------------------------------------------------
# NC, added 2026-09. A fourth audit, weighted toward what the platform's own
# bundled documentation shows that the real compiler then rejects. Every claim
# below was checked against the 1,757-file corpus before it became a rule:
# `END` 0 occurrences, `PUBLIC` 0, `INSERT {` 0, colon-less return types 0.
# ---------------------------------------------------------------------------

# --- NC-01: the colon, and the END ------------------------------------------
NO_COLON = ("package com.atlas.health\n\n"
            "STATELESS PROCEDURE Svc.thing(id String) Object\n\n")
CASES.append(("return type with no colon", """
return {}
""", "missing-return-colon", True, "Svc.thing", NO_COLON))

CASES.append(("return type with a colon", """
return {}
""", "missing-return-colon", False))

# `HIDDEN` is a declaration modifier, not a return type. 12 in the corpus.
HIDDEN_DECL = ("package com.atlas.health\n\n"
               "PROCEDURE Svc.thing(id String) HIDDEN WITH ars_dependentResource=true\n\n")
CASES.append(("HIDDEN after the params is not a return type", """
return {}
""", "missing-return-colon", False, "Svc.thing", HIDDEN_DECL))

CASES.append(("a trailing END terminator", """
var found = 1
return found
END
""", "end-terminator", True))

CASES.append(("no END terminator", """
var found = 1
return found
""", "end-terminator", False))

# --- NC-02: PUBLIC is not a modifier, PRIVATE is ----------------------------
PUBLIC_DECL = ("package com.atlas.health\n\n"
               "PUBLIC PROCEDURE Svc.thing(): String\n\n")
CASES.append(("PUBLIC as a visibility modifier", """
return "pong"
""", "public-modifier", True, "Svc.thing", PUBLIC_DECL))

# NC-02 guesses PRIVATE fails too. It does not: 820 uses in the demo corpus,
# and private-cross-service exists because the platform enforces it.
PRIVATE_DECL = ("package com.atlas.health\n\n"
                "PRIVATE STATELESS PROCEDURE Svc.thing(): String\n\n")
CASES.append(("PRIVATE is NOT flagged (820 uses in shipping code)", """
return "pong"
""", "public-modifier", False, "Svc.thing", PRIVATE_DECL))

# --- NC-04: Array and void in the return position ---------------------------
RET_ARRAY = ("package com.atlas.health\n\n"
             "STATELESS PROCEDURE Svc.thing(): Array\n\n")
CASES.append(("Array as a return type", """
return []
""", "bare-array-type", True, "Svc.thing", RET_ARRAY))

RET_OBJECT = ("package com.atlas.health\n\n"
              "STATELESS PROCEDURE Svc.thing(): Object\n\n")
CASES.append(("Object as a return type is fine", """
return []
""", "bare-array-type", False, "Svc.thing", RET_OBJECT))

# --- NC-07: the INSERT object literal ---------------------------------------
CASES.append(("INSERT with an object literal", """
INSERT {sensorId: targetSensorId, status: "open"} INTO com.atlas.health.Alert
return true
""", "insert-object-literal", True))

CASES.append(("INSERT in the call form", """
INSERT com.atlas.health.Alert(sensorId: targetSensorId, status: "open")
return true
""", "insert-object-literal", False))

# --- NC-05: the WHEN payload is not implicitly `event` ----------------------
CASES.append(("a WHEN with no alias whose body reads event.", """
RULE IngestTemperatureReading
WHEN MESSAGE ARRIVES FROM TemperatureSensorSource

var payload = event.message
""", "when-alias", True, None, RULE_HEAD))

CASES.append(("the same WHEN with AS event", """
RULE IngestTemperatureReading
WHEN MESSAGE ARRIVES FROM TemperatureSensorSource AS event

var payload = event.message
""", "when-alias", False, None, RULE_HEAD))

CASES.append(("a rule that never dereferences the payload", """
RULE Heartbeat
WHEN MESSAGE ARRIVES FROM TemperatureSensorSource

var n = 1
""", "when-alias", False, None, RULE_HEAD))


def blanking_cases():
    """The two incidents that motivated source.blank, as direct assertions."""
    out = []

    # An odd number of quotes inside a comment must not desynchronise the
    # matcher for the code that follows it.
    src = ('// the "vital" class matters, and one stray " here\n'
           'var x = {clinicalUse: "a note"}\n')
    b = blank(src)
    out.append(("comment with an odd quote does not swallow following code",
                "clinicalUse" in b and "vital" not in b and "a note" not in b))

    # A rule must never match inside a string literal.
    src2 = 'var a = "for (it in things)"\nvar b = 1\n'
    fired = [f for f in check_text(HEAD + src2, "Svc.thing") if f.rule == "groovy-it"]
    out.append(("a rule does not fire on its own example inside a string", not fired))

    # Length and line numbers must survive blanking.
    src3 = 'var a = 1  // c\nvar b = "x\\ny"\nvar c = 3\n'
    out.append(("blank preserves length", len(blank(src3)) == len(src3)))
    out.append(("blank preserves line count",
                blank(src3).count("\n") == src3.count("\n")))
    return out


# --- 1.45: an unqualified system resource compiles and fails at runtime -----

CASES.append(("SELECT FROM llms, unqualified (AR-F08)", """
var l = SELECT ONE FROM llms WHERE name == "x"
return l
""", "unqualified-system-resource", True))

CASES.append(("the same SELECT, qualified", """
var l = SELECT ONE FROM system.llms WHERE name == "x"
return l
""", "unqualified-system-resource", False))

CASES.append(("a fully qualified user type is not a system resource", """
var r = SELECT ONE FROM com.acme.notify.DeliveryLog WHERE id == "x"
return r
""", "unqualified-system-resource", False))

CASES.append(("UPSERT mcpservers, unqualified", """
UPSERT mcpservers({name: "s"})
return 1
""", "unqualified-system-resource", True))

CASES.append(("DELETE system.mcpservers is left alone", """
DELETE system.mcpservers WHERE name == "s"
return 1
""", "unqualified-system-resource", False))

# --- 1.45: a null field in an MCP server definition -------------------------

CASES.append(("a null field written into an MCP server (AR-B05)", """
var def = {name: "s", toolPrefix: null}
UPSERT system.mcpservers(def)
return 1
""", "mcpserver-null", True))

CASES.append(("an == null comparison in the same file is not a null field", """
var def = {name: "s"}
if (def.name == null) {
    def.name = "fallback"
}
UPSERT system.mcpservers(def)
return 1
""", "mcpserver-null", False))

CASES.append(("a null field in a file that writes no MCP server", """
var def = {name: "s", toolPrefix: null}
return def
""", "mcpserver-null", False))

CASES.append(("a file with no PROCEDURE declaration at all", """
var x = 1
return x
""", "no-signature", True, "Svc.thing", "package com.atlas.health\n\n"))

CASES.append(("the null branch of a ternary is not a null field", """
var p = opts.prefix != null ? opts.prefix : null
var def = {name: "s"}
UPSERT system.mcpservers(def)
return p
""", "mcpserver-null", False))

# The exporter writes `PACKAGE`. A case-sensitive package test - the mistake
# behind 67 false findings once already - made the 1.45 rule silent on every
# exported tree.
EXPORTED_HEAD = "PACKAGE com.atlas.health\n\nSTATELESS PROCEDURE Svc.thing(): Object\n\n"
CASES.append(("an exporter's upper-case PACKAGE line counts (AR-F08)", """
var l = SELECT ONE FROM llms WHERE name == "x"
return l
""", "unqualified-system-resource", True, "Svc.thing", EXPORTED_HEAD))

CASES.append(("lower-case keywords still find a bare system resource", """
var l = select one from llms where name == "x"
return l
""", "unqualified-system-resource", True))

CASES.append(("a packaged type of your own called Projects is not system.projects", """
var r = SELECT ONE FROM Projects WHERE projectId == "x"
return r
""", "unqualified-system-resource", False))


def cross_file_case():
    files = {
        "src/procedures/Simulation/profileCatalog.vail":
            "package com.atlas.health\n\n"
            "PRIVATE STATELESS PROCEDURE Simulation.profileCatalog(): Object\n\nreturn {}\n",
        "src/procedures/ApiGateway/submitCommand.vail":
            "package com.atlas.health\n\n"
            "STATELESS PROCEDURE ApiGateway.submitCommand(): Object\n\n"
            "var cat = Simulation.profileCatalog()\nreturn cat\n",
        "src/procedures/Simulation/seedNetwork.vail":
            "package com.atlas.health\n\n"
            "STATELESS PROCEDURE Simulation.seedNetwork(): Object\n\n"
            "var cat = Simulation.profileCatalog()\nreturn cat\n",
    }
    found = cross_file(files)
    priv = [(p, f) for p, f in found if f.rule == "private-cross-service"]
    caller_flagged = any("submitCommand" in p for p, _f in priv)
    sibling_quiet = not any("seedNetwork" in p for p, _f in priv)
    out = [("private procedure called from another service is flagged", caller_flagged),
           ("the owning service calling its own private is not flagged", sibling_quiet)]

    # NR-03. Chaining onto a PROCEDURE invocation is a compile error; chaining
    # onto a builtin is not. The whole precision of this check is knowing which
    # names are procedures, which is why it lives here and not in check_text.
    chain = {
        "src/procedures/Reports/stripPrefix.vail":
            "package com.atlas.health\n\n"
            "STATELESS PROCEDURE Reports.stripPrefix(s String): String\n\nreturn s\n",
        "src/procedures/Reports/ingest.vail":
            "package com.atlas.health\n\n"
            "STATELESS PROCEDURE Reports.ingest(): Object\n\n"
            "var failedId = Hash.md5(report.filename).encodeHex().toString()\n"
            "return failedId\n",
        "src/procedures/Reports/split.vail":
            "package com.atlas.health\n\n"
            "STATELESS PROCEDURE Reports.split(): Object\n\n"
            "var failedHash = Hash.md5(report.filename)\n"
            "var failedId = failedHash.encodeHex().toString()\n"
            "return failedId\n",
        "src/procedures/Reports/plain.vail":
            "package com.atlas.health\n\n"
            "STATELESS PROCEDURE Reports.plain(): Object\n\n"
            "var t = Math.abs(delta).toString()\nreturn t\n",
    }
    hits = [p for p, f in cross_file(chain) if f.rule == "chained-procedure-call"]
    out.append(("a method chained onto a procedure invocation is flagged",
                any("ingest" in p for p in hits)))
    out.append(("the same call split across two statements is not",
                not any("split" in p for p in hits)))
    out.append(("chaining onto a builtin that is not a known procedure is not",
                not any("plain" in p for p in hits)))
    # AR-B7, 1.45: two private procedures of one service nested in one
    # expression. The controls that matter are the negatives - the same
    # nesting where one of them is public is legal, and so is nesting across
    # services.
    nested = {
        "procedures/com/acme/notify/Hub_attempt.vail":
            "package com.acme.notify\n\n"
            "PRIVATE STATELESS PROCEDURE Hub.attempt(x Object): Object\n\nreturn x\n",
        "procedures/com/acme/notify/Hub_summarize.vail":
            "package com.acme.notify\n\n"
            "PRIVATE STATELESS PROCEDURE Hub.summarize(x Object): Object\n\nreturn x\n",
        "procedures/com/acme/notify/Hub_report.vail":
            "package com.acme.notify\n\n"
            "STATELESS PROCEDURE Hub.report(x Object): Object\n\nreturn x\n",
        "procedures/com/acme/notify/Hub_send.vail":
            "package com.acme.notify\n\n"
            "STATELESS PROCEDURE Hub.send(x Object): Object\n\n"
            "return Hub.summarize(Hub.attempt(x))\n",
        "procedures/com/acme/notify/Hub_sendOk.vail":
            "package com.acme.notify\n\n"
            "STATELESS PROCEDURE Hub.sendOk(x Object): Object\n\n"
            "var r = Hub.attempt(x)\nreturn Hub.summarize(r)\n",
        "procedures/com/acme/notify/Hub_sendPublic.vail":
            "package com.acme.notify\n\n"
            "STATELESS PROCEDURE Hub.sendPublic(x Object): Object\n\n"
            "return Hub.report(Hub.attempt(x))\n",
    }
    nf = [(p, f) for p, f in cross_file(nested) if f.rule == "nested-private-call"]
    flagged = set(os.path.basename(p) for p, _f in nf)
    out.append(("two private calls nested in one expression are flagged (AR-B07)",
                "Hub_send.vail" in flagged))
    out.append(("the same pair in two statements is not flagged",
                "Hub_sendOk.vail" not in flagged))
    out.append(("nesting a private call inside a PUBLIC one is not flagged",
                "Hub_sendPublic.vail" not in flagged))

    return out


def client_cases():
    """The REST traps, which are knowledge rather than parsing.

    None of these needs a server. Each is a shape the platform answers
    plausibly and wrongly, so the assertion is that the harness refuses the
    call rather than that it handles the reply.
    """
    from .client import _path_trap, strip_server_fields, is_not_found, _modal
    out = []

    # NR-30: the server adds the `system.` prefix itself.
    out.append(("a `system.` resource prefix is refused",
                bool(_path_trap("system.genaiflows", "GET"))))
    out.append(("the unprefixed path is allowed",
                not _path_trap("genaiflows", "GET")))

    # DM-16: instances live at custom/<T>. But the DEFINITION is read at
    # types/<T>, and trapping that broke reading a schema.
    out.append(("writing an instance to types/<T> is refused",
                bool(_path_trap("types/Ticket", "POST"))))
    out.append(("reading a type definition at types/<T> is allowed",
                not _path_trap("types/Ticket", "GET")))
    # PUT updates the definition and DELETE removes the type; both are right.
    # An earlier version trapped every write verb here.
    out.append(("updating or deleting a type DEFINITION at types/<T> is allowed",
                not _path_trap("types/Ticket", "PUT")
                and not _path_trap("types/Ticket", "DELETE")))
    out.append(("custom/<T> is allowed",
                not _path_trap("custom/Ticket", "POST")))

    # NR-35: the documented content sub-resource 400s on 1.44.1.
    out.append(("documents/<name>/content is refused",
                bool(_path_trap("documents/x.md/content", "GET"))))

    # NR-36: the GET-edit-PUT round trip does not work on the record you got.
    stripped = strip_server_fields(
        {"_id": "a", "ars_version": 2, "vailErrors": None,
         "currentState": {}, "name": "n", "script": "s"})
    out.append(("_id and the ars_/compiler fields are stripped before PUT",
                stripped == {"name": "n", "script": "s"}))

    # NR-33: not-found is 400 with a code.
    out.append(("a 400 carrying io.vantiq.resource.not.found reads as not-found",
                is_not_found(400, [{"code": "io.vantiq.resource.not.found",
                                    "message": "m"}])))
    out.append(("an ordinary 200 row does not",
                not is_not_found(200, [{"name": "x"}])))

    # NR-48: the listing carries inherited records.
    out.append(("the owning namespace is the modal one",
                _modal(["ours", "ours", "inherited", None]) == "ours"))

    # NC-11: system.projects has no description, and the failure cascades.
    from .client import body_trap
    out.append(("a project created with a description is refused",
                bool(body_trap("projects", {"name": "P", "description": "x"}))))
    out.append(("a project with no description is allowed",
                not body_trap("projects", {"name": "P"})))

    # NC-06 is deliberately NOT a guard: the entry records the error but not
    # the create body, so which field holds the package would be a guess, and a
    # guessed field in raw() refuses valid writes. This asserts the silence.
    out.append(("a VEH body is not second-guessed (NC-06 recorded no body)",
                not body_trap("collaborationtypes",
                              {"name": "onReading", "isEventHandler": True,
                               "boundService": "com.example.TemperatureMonitor"})))
    return out


def ops_cases():
    """PS-14, PS-15, PS-16 and NR-38, all on scheduledevents."""
    from .opscheck import scheduled_faults, service_schedule_faults, dead_schedules
    out = []

    ok = {"name": "tick", "interval": 5000, "topic": "/demo/eda/simTick"}
    out.append(("a well-formed scheduled event has no faults",
                not scheduled_faults(ok)))

    out.append(("an interval below the 1000ms floor is caught",
                any("floor" in f for f in scheduled_faults(
                    dict(ok, interval=500)))))
    out.append(("no topic and no resource is caught",
                any("no topic" in f for f in scheduled_faults(
                    {"name": "t", "interval": 5000}))))
    out.append(("a /services/ target is caught",
                any("service-event path" in f for f in scheduled_faults(
                    dict(ok, topic="/services/demo.eda.SimulatorService/tickRequest")))))

    # PS-15: the 60,000ms grid, and only for SERVICE scheduled procedures.
    out.append(("15,000ms on a service scheduled procedure is caught",
                bool(service_schedule_faults([{"name": "w", "interval": 15000}]))))
    out.append(("120,000ms is an even multiple and passes",
                not service_schedule_faults([{"name": "w", "interval": 120000}])))

    # PS-16, and a bug in the check itself. A rule's body is WRITTEN under
    # `ruleText` and STORED as `source` (NR-38); asking for one field only came
    # back empty and would have reported every scheduled event as dead.
    class _Rules(object):
        def __init__(self, rows):
            self.rows = rows

        def select(self, resource, **kw):
            return self.rows

    events = [{"name": "tick", "topic": "/demo/eda/simTick"},
              {"name": "orphan", "topic": "/demo/eda/nobody"}]
    stored = _Rules([{"name": "onTick",
                      "source": 'RULE onTick\nWHEN EVENT OCCURS ON '
                                '"/topics/demo/eda/simTick" AS event\n'}])
    dead, err = dead_schedules(stored, events)
    out.append(("a rule body stored as `source` counts as a subscriber",
                not err and ("tick", "/demo/eda/simTick") not in dead))
    out.append(("a scheduled event nothing subscribes to is reported",
                ("orphan", "/demo/eda/nobody") in dead))
    dead2, err2 = dead_schedules(_Rules([{"name": "onTick"}]), events)
    out.append(("rules with no readable body are refused, not read as all-dead",
                bool(err2) and not dead2))

    # The poll report, found wrong live: a read model that could not be called
    # was printed with no reason, and the day was projected from what was left,
    # which with nothing left was a confident zero.
    import contextlib
    from . import cli, opscheck
    from .client import VantiqError

    class _Server(object):
        server = "https://example.invalid"

        def __init__(self):
            self.calls = []

        def execute(self, fqn, params=None):
            self.calls.append(fqn)
            if fqn.endswith(".missing"):
                raise VantiqError("%s -> 400: io.vantiq.resource.not.found" % fqn)
            return {"ok": True}

        def select(self, resource, **kw):
            return []

    server = _Server()
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        cost = opscheck.report(None, "com.acme", ["Svc.getState", "Svc.missing"],
                               client=server)
    said = buf.getvalue()
    out.append(("a read model that cannot be called says why",
                "Svc.missing" in said and "resource.not.found" in said))
    out.append(("and no daily figure is projected from the ones that answered",
                cost["failed"] == 1 and "per day" not in said
                and "no daily figure: 1 of 2" in said))
    # Pinned, not read off the constant: one warm-up let cold start pass for a
    # 1630ms regression that did not exist (see time_call).
    out.append(("three warm-up calls, then five timed, and the report says so",
                "after 3 warm-up calls, median of 5" in said
                and server.calls.count("com.acme.Svc.getState") == 3 + 5))
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        cost = opscheck.report(None, "com.acme", ["Svc.getState"], client=_Server())
    out.append(("with every read model measured, the day is projected",
                not cost["failed"] and "procedure calls per day" in buf.getvalue()
                and "21,600" in buf.getvalue()))

    real_client, cli._client = cli._client, lambda project: _Server()
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            failed = cli.main(["ops", ".", "com.acme", "Svc.missing"])
            fine = cli.main(["ops", ".", "com.acme", "Svc.getState"])
    finally:
        cli._client = real_client
    out.append(("`ops` exits 1 when a read model could not be measured, 0 when all were",
                failed == 1 and fine == 0))
    return out


def ui_cases():
    """NR-20 and PS-22: the same defect, found separately by two contributors."""
    from .uilint import check_page
    out = []
    subscribing = ('const ws = new WebSocket(u);\n'
                   'ws.send(JSON.stringify({op: "subscribe", '
                   'resourceId: "/topics/triage/escalations"}))')
    fired = [f.rule for f in check_page(subscribing)]
    out.append(("a WebSocket subscription to a topic is flagged",
                "topic-subscription" in fired))

    crud = ('const ws = new WebSocket(u);\n'
            'ws.send(JSON.stringify({op: "subscribe", '
            'resourceId: "/types/com.x.Ticket/insert"}))')
    out.append(("subscribing to type CRUD instead is not flagged",
                "topic-subscription" not in [f.rule for f in check_page(crud)]))

    # A topic path that is not a subscription must stay quiet.
    mention = 'const HELP = "/topics/help-index"'
    out.append(("a topic path that is not a subscription is not flagged",
                "topic-subscription" not in [f.rule for f in check_page(mention)]))

    # Every other console rule, both ways. Until this block six of the eight
    # had no case at all, while the README said every rule was driven both ways.
    def rules(page, house=False):
        return set(f.rule for f in check_page(page, house_style=house))

    # Assembled at run time: a token-shaped literal in this file would be a
    # finding of the repository scan, rightly.
    url_safe = "Zq9-" + "x" * 39 + "="
    standard = "Zq9+" + "x" * 38 + "/="
    cases = [
        ("hardcoded-endpoint", True, "an absolute Vantiq host assigned in the page (DF-03)",
         'window.CFG = {baseUrl: "https://dev.vantiq.com/api/v1"}'),
        ("hardcoded-endpoint", False, "an editable server field's default is not",
         '<input id="server" value="https://dev.vantiq.com">'),
        ("source-token", True, "a URL-safe token in the page source",
         'const t = "%s"' % url_safe),
        ("source-token", True, "a standard-alphabet token in the page source (it was missed)",
         'const t = "%s"' % standard),
        ("source-token", False, "a base64 data URI is not a token",
         '<img src="data:image/png;base64,%s==">' % ("QUJD" * 40)),
        ("swallowed-refusal", True, "a fetch whose failure is never inspected (DF-09)",
         "const r = await fetch(u);\nrender(await r.json());"),
        ("swallowed-refusal", False, "a fetch that checks r.ok is not",
         "const r = await fetch(u);\nif (!r.ok) { showError(r) }"),
        ("grid-min-width", True, "a grid with no minmax(0, ...) guard (DF-19)",
         "#app{display:grid}"),
        ("grid-min-width", False, "a grid whose column is pinned is not",
         "#app{display:grid;grid-template-columns:minmax(0,1fr)}"),
        ("external-reference", True, "a relative asset reference in a hosted page",
         '<link rel="stylesheet" href="./styles.css">'),
        ("external-reference", False, "an in-page anchor and an absolute URL are not",
         '<a href="#top">top</a><link rel="stylesheet" href="https://cdn.example/x.css">'),
    ]
    for rule, fires, label, page in cases:
        out.append(("%s %s" % (label, "is flagged" if fires else ""), (rule in rules(page)) == fires))
    dash = u"<p>one — two</p>"
    out.append(("an em-dash is house style, silent by default", "em-dash" not in rules(dash)))
    out.append(("and reported only when house style is asked for",
                "em-dash" in rules(dash, house=True)))
    return out


def tree_cases():
    """check_tree against the layouts that actually exist on disk.

    These are not hypothetical. Run over seven demos, check_tree reported 520
    findings and 474 of them - 91% - were its own assumptions: 407 name
    mismatches because only one directory layout was supported, and 67 missing
    package declarations because the rule matched `package` case-sensitively
    while the platform's exporter writes `PACKAGE`. After these, 32.
    """
    import shutil
    import tempfile
    from .lint import check_tree
    root = tempfile.mkdtemp()
    try:
        def w(rel, body):
            p = os.path.join(root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            io.open(p, "w", encoding="utf-8").write(body)
            return p

        # Layout A, hand-maintained: <Service>/<operation>.vail
        w("src/procedures/BedCapacityAgent/placePatient.vail",
          "package com.atlas.health\n\n"
          "stateless PROCEDURE BedCapacityAgent.placePatient(): Object\n\nreturn {}\n")
        # Layout B, the Vantiq exporter: <pkg dirs>/<Service>_<operation>.vail
        w("export/procedures/com/atlas/health/BedCapacityAgent_findBed.vail",
          "PACKAGE com.atlas.health\n\n"
          "stateless PROCEDURE BedCapacityAgent.findBed(): Object\n\nreturn {}\n")
        # Layout B with an underscore in the OPERATION as well.
        w("export/procedures/com/atlas/health/IsrAgent_a2a_dispatchPlan.vail",
          "PACKAGE com.atlas.health\n\n"
          "PRIVATE STATELESS PROCEDURE IsrAgent.a2a_dispatchPlan(): Object\n\nreturn {}\n")
        # Genuinely wrong: declares something neither reading allows.
        w("src/procedures/BedCapacityAgent/relieveCapacity.vail",
          "package com.atlas.health\n\n"
          "stateless PROCEDURE SomethingElse.notThis(): Object\n\nreturn {}\n")
        # Platform-generated: nobody can edit it, so it is not linted.
        w("export/procedures/com/atlas/health/Agent_a2a_bridge.vail",
          "PACKAGE com.atlas.health\n\n"
          "/**\n * GENERATED -- DO NOT EDIT\n */\n"
          "PRIVATE STATELESS PROCEDURE WrongName.whatever(): Object\n\nreturn {}\n")

        res = check_tree(root)
        rules = dict((os.path.basename(p), [f.rule for f in fs])
                     for p, fs in res.items())
        out = [
            ("layout A: <Service>/<operation>.vail is accepted",
             "placePatient.vail" not in rules),
            ("layout B: the Vantiq export layout is accepted",
             "BedCapacityAgent_findBed.vail" not in rules),
            ("layout B: an underscore in the operation still resolves",
             "IsrAgent_a2a_dispatchPlan.vail" not in rules),
            ("uppercase PACKAGE counts as a package declaration",
             not any("no-package" in v for v in rules.values())),
            ("a name matching NEITHER layout is still flagged",
             "name-mismatch" in rules.get("relieveCapacity.vail", [])),
            ("a GENERATED -- DO NOT EDIT file is not linted at all",
             "Agent_a2a_bridge.vail" not in rules),
        ]

        # AR-N08 against PS-02, settled at tree level. A packaged rule
        # binding "/topics/retry" really binds /<package>/retry, which is a
        # defect only if nobody publishes there. The shipped asset that does
        # this publishes to the qualified path, and the single-file version
        # of the rule flagged it: a rule firing on working code.
        topic_root = tempfile.mkdtemp()
        try:
            def wt(rel, lines):
                path = os.path.join(topic_root, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                io.open(path, "w", encoding="utf-8").write("\n".join(lines))

            retry_rule = ["package com.acme.notify.Hub", "", "RULE RetryDue",
                          'WHEN EVENT OCCURS ON "/topics/retry" AS retryEvent',
                          "", "var id = retryEvent.value.deliveryId", ""]
            publisher = ["package com.acme.notify", "",
                         "PRIVATE STATELESS PROCEDURE Hub.attempt(id String): Object",
                         "",
                         'PUBLISH {deliveryId: id} TO TOPIC "/com.acme.notify.Hub/retry'
                         '" SCHEDULE {interval: 30000}',
                         "return {ok: true}", ""]
            wt(os.path.join("rules", "com", "acme", "notify", "Hub",
                            "RetryDue.vail"), retry_rule)
            pub_path = os.path.join("procedures", "com", "acme", "notify",
                                    "Hub_attempt.vail")
            wt(pub_path, publisher)
            out.append((
                "a packaged rule whose qualified topic IS published is not flagged",
                not any(f.rule == "rule-topic-package"
                        for fs in check_tree(topic_root).values() for f in fs)))

            os.remove(os.path.join(topic_root, pub_path))
            flagged = [f for fs in check_tree(topic_root).values() for f in fs
                       if f.rule == "rule-topic-package"]
            out.append(("the same rule with nothing publishing there is flagged",
                        len(flagged) == 1 and flagged[0].note == "AR-N08"))
            out.append(("and it names the path the binding actually moved to",
                        bool(flagged)
                        and "/com.acme.notify.Hub/retry" in flagged[0].message))

            # A LONGER path is a different topic. A substring test counted
            # /<pkg>/retryDelivery as naming /<pkg>/retry.
            wt(pub_path, [line.replace("/retry", "/retryDelivery") for line in publisher])
            out.append(("a publisher to a longer path does not satisfy the binding",
                        any(f.rule == "rule-topic-package"
                            for fs in check_tree(topic_root).values() for f in fs)))
            os.remove(os.path.join(topic_root, pub_path))

            # The file alone, as the hooks see it: no tree to search, and its
            # comment names the real path.
            alone = check_text("// Consumers publish to /com.acme.notify.Hub/retry.\n"
                               + "\n".join(retry_rule), None)
            out.append(("a rule naming its real path is not flagged even on its own",
                        not any(f.rule == "rule-topic-package" for f in alone)))

            # An ingestion topic: the publisher is a CONSUMER, outside the tree
            # by design, and the rule names its real path. IntersectionTwin's
            # Readings rule is exactly this, and was flagged while working.
            wt(os.path.join("rules", "com", "acme", "notify", "Hub", "RetryDue.vail"),
               ["// Consumers publish readings to /com.acme.notify.Hub/retry."] + retry_rule)
            out.append(("a rule whose real topic is named for its consumers is not flagged",
                        not any(f.rule == "rule-topic-package"
                                for fs in check_tree(topic_root).values() for f in fs)))
            wt(os.path.join("rules", "com", "acme", "notify", "Hub", "RetryDue.vail"),
               retry_rule)

            # PS-02's own input: not a /topics/ path, so the package is
            # prepended whole and the binding resolves to nothing. No
            # publisher makes that correct, so suppression must not reach it.
            wt(os.path.join("rules", "com", "acme", "eda", "SimTick.vail"),
               ["package demo.eda", "", "RULE SimTick",
                'WHEN EVENT OCCURS ON "/demo/eda/simTick" AS event',
                "", "var v = event.value", ""])
            wt(os.path.join("procedures", "com", "acme", "eda", "Sim_emit.vail"),
               ["package demo.eda", "",
                "STATELESS PROCEDURE Sim.emit(): Object", "",
                'PUBLISH {t: 1} TO TOPIC "/demo.eda/demo/eda/simTick"',
                "return {ok: true}", ""])
            ps02 = [f for fs in check_tree(topic_root).values() for f in fs
                    if f.rule == "rule-topic-package" and f.note == "PS-02"]
            out.append(("a non-/topics path is still flagged, publisher or not",
                        len(ps02) == 1))
        finally:
            shutil.rmtree(topic_root, ignore_errors=True)
        return out
    finally:
        shutil.rmtree(root, ignore_errors=True)


def connection_cases():
    """The VIA connection is found where Claude Code finds it, and nowhere else.

    Every case builds a throwaway home directory and project, so nothing here
    reads the real ~/.claude.json or the real environment.
    """
    import json as _json
    import shutil
    import tempfile
    from .client import VantiqError, describe_connection, find_connection
    root = tempfile.mkdtemp()
    via = "https://%s/mcp/io.vantiq.via.mcpServer"

    def entry(host, token="fake-token"):
        e = {"type": "http", "url": via % host}
        if token is not None:
            e["headers"] = {"Authorization": "Bearer " + token}
        return e

    def setup(user=None, local=None, project=None, local_key=None):
        case = tempfile.mkdtemp(dir=root)
        home, proj = os.path.join(case, "home"), os.path.join(case, "proj")
        os.makedirs(home)
        os.makedirs(proj)
        cfg = {}
        if user is not None:
            cfg["mcpServers"] = user
        if local is not None:
            cfg["projects"] = {(local_key or (lambda d: d))(proj): {"mcpServers": local}}
        if cfg:
            io.open(os.path.join(home, ".claude.json"), "w",
                    encoding="utf-8").write(_json.dumps(cfg))
        if project is not None:
            io.open(os.path.join(proj, ".mcp.json"), "w",
                    encoding="utf-8").write(_json.dumps({"mcpServers": project}))
        return proj, home

    def find(proj, home, env=None):
        return find_connection(proj, home=home, env=env or {})

    def error(proj, home, env=None):
        try:
            find(proj, home, env)
        except VantiqError as exc:
            return str(exc)
        return None

    out = []
    try:
        p, h = setup(project={"vantiq": entry("dev.vantiq.com")})
        c = find(p, h)
        out.append(("a project .mcp.json connection is found",
                    c["scope"] == "project" and c["server"] == "https://dev.vantiq.com"))

        # The case that stopped every command: VIA at user scope, no .mcp.json.
        p, h = setup(user={"vantiqVia": entry("test.vantiq.com")})
        c = find(p, h)
        out.append(("a user-scope VIA connection is found with no .mcp.json",
                    c["scope"] == "user" and c["host"] == "test.vantiq.com"))

        # Local scope is keyed by path; written here with the other separator
        # and a trailing one, which must still match.
        p, h = setup(local={"vantiq": entry("local.vantiq.com")},
                     project={"vantiq": entry("dev.vantiq.com")},
                     user={"vantiqVia": entry("test.vantiq.com")},
                     local_key=lambda d: d.replace("\\", "/") + "/")
        c = find(p, h)
        out.append(("precedence is local, then project, then user",
                    c["scope"] == "local" and [o["scope"] for o in c["others"]]
                    == ["project", "user"]))

        p, h = setup(project={"vantiq": entry("dev.vantiq.com")},
                     user={"vantiqVia": entry("test.vantiq.com")})
        text = describe_connection(find(p, h))
        out.append(("a second connection to a different host is called out",
                    "note:" in text and "test.vantiq.com" in text))
        p, h = setup(project={"vantiq": entry("test.vantiq.com")},
                     user={"vantiqVia": entry("test.vantiq.com")})
        out.append(("a second connection to the same host is not",
                    "note:" not in describe_connection(find(p, h))))

        # The Vantiq plugin's own servers, and unrelated ones, are not VIA.
        p, h = setup(project={"vantiq-help": {"type": "stdio", "command": "npx"},
                              "vantiq-docs": {"type": "http",
                                              "url": "https://docs.vantiq.com/mcp"},
                              "github": {"type": "http",
                                         "url": "https://api.githubcopilot.com/mcp/",
                                         "headers": {"Authorization": "Bearer x"}}},
                     user={"vantiqVia": entry("test.vantiq.com")})
        out.append(("plugin, docs and unrelated servers do not stand in front of VIA",
                    find(p, h)["scope"] == "user"))

        p, h = setup(project={"vantiq": {
            "type": "http",
            "url": "https://${VANTIQ_HOST:-dev.vantiq.com}/mcp/io.vantiq.via.mcpServer",
            "headers": {"Authorization": "Bearer ${VANTIQ_TOKEN}"}}})
        c = find(p, h, env={"VANTIQ_TOKEN": "from-env"})
        out.append(("${VAR} and ${VAR:-default} expand as Claude Code expands them",
                    c["token"] == "from-env" and c["host"] == "dev.vantiq.com"))
        e = error(p, h, env={})
        out.append(("an unset ${VAR} is refused, never sent as a literal token",
                    bool(e) and "VANTIQ_TOKEN" in e))

        p, h = setup(project={"vantiq": entry("dev.vantiq.com", token=None)})
        e = error(p, h)
        out.append(("a VIA connection with no token is refused with the reason",
                    bool(e) and "Authorization" in e))

        p, h = setup()
        e = error(p, h)
        out.append(("with no connection anywhere, every place looked is named",
                    bool(e) and ".mcp.json" in e and ".claude.json" in e))

        p, h = setup(project={"vantiq": {
            "type": "http", "url": "not-a-url-io.vantiq.via.mcpServer",
            "headers": {"Authorization": "Bearer fake-secret-value"}}})
        e = error(p, h)
        out.append(("an error about a connection never contains its token",
                    bool(e) and "fake-secret-value" not in e))
        p, h = setup(project={"vantiq": entry("dev.vantiq.com", token="fake-secret-value")})
        out.append(("describe_connection never contains the token",
                    "fake-secret-value" not in describe_connection(find(p, h))))
        return out
    finally:
        shutil.rmtree(root, ignore_errors=True)


def hook_cases():
    """The Claude Code hooks, against a fake VIA and a disposable settings folder.

    Nothing here touches a real namespace. The fake records every method the
    hooks use, which is how read-only is proven rather than promised.
    """
    import json as _json
    import re as _re
    import shutil
    import tempfile
    from . import hooks
    from .client import VantiqError

    root = tempfile.mkdtemp()
    saved_root = hooks.STATE_ROOT
    hooks.STATE_ROOT = os.path.join(root, "state")
    methods = []

    class Fake(object):
        def __init__(self, errors=None, missing=(), fail=None):
            self.errors, self.missing, self.fail = errors or {}, set(missing), fail
            self.paths = []
            self.server = "https://dev.example"
            self.connection = {"name": "vantiq", "scope": "project",
                               "host": "dev.example", "others": []}

        def raw(self, method, path, body=None, query=None, api=True):
            methods.append(method)
            self.paths.append(path)
            if self.fail:
                raise VantiqError(self.fail)
            if path in self.missing:
                return 400, [{"code": "io.vantiq.resource.not.found", "message": "m"}]
            return 200, {"name": path, "vailErrors": self.errors.get(path)}

    env = {"CLAUDE_PROJECT_DIR": root}
    src = "package com.acme\n\nPROCEDURE Svc.op(): Object\n\nreturn 1\n"
    err = [{"error": {"code": "io.vantiq.vail.syntax.error", "message": "boom"},
            "location": {"startPosition": {"line": 8, "column": 42}}}]

    def pay(tool, inp, resp=None, session="s1"):
        return {"session_id": session, "tool_name": "mcp__vantiq__" + tool,
                "tool_input": inp, "tool_response": resp}

    def run(fn, payload, fake=None, e=None):
        called = []

        def make(server, project):
            called.append(server)
            return fake or Fake()
        code, out, errtext = fn(payload, make_client=make, env=e or env)
        return code, out, errtext, called

    out = []
    try:
        # --- what fires, and what does not ---------------------------------
        c, o, e, called = run(hooks.post_tool_use,
                              pay("select", {"resource": "system.procedures"}))
        out.append(("a VIA read does not trigger a check", c == 0 and not o and not called))
        c, o, e, called = run(hooks.post_tool_use,
                              pay("upsert", {"resource": "system.types",
                                             "instance": {"name": "T"}}))
        out.append(("a write that carries no VAIL does not trigger a check",
                    c == 0 and not o and not called))
        c, o, e, called = run(hooks.post_tool_use,
                              pay("upsert", {"resource": "procedures",
                                             "instance": {"name": "Svc.op", "script": src}}),
                              e={"CLAUDE_PROJECT_DIR": root, "VQ_HOOKS": "off"})
        out.append(("VQ_HOOKS=off disables it completely", c == 0 and not o and not called))

        # --- a write to another namespace cannot be read back --------------
        # VIA tools take a `namespace` argument; REST reads the token's own
        # namespace only (AR-F09). Reading back there would read a DIFFERENT
        # resource - the installed copy, in an author/consumer pair - and call
        # it clean. A live run found exactly that pair.
        class Consumer(Fake):
            def namespace(self):
                methods.append("GET")
                return "consumer"

        fake = Consumer()
        c, o, e, called = run(hooks.post_tool_use,
                              pay("upsert", {"resource": "procedures", "namespace": "author",
                                             "instance": {"name": "Svc.op", "script": src}},
                                  session="elsewhere"), fake)
        said = (_json.loads(o) if o else {}).get("hookSpecificOutput", {}) \
            .get("additionalContext", "")
        out.append(("a write naming another namespace is not read back in the wrong one",
                    c == 0 and not fake.paths and "could not check this write" in said
                    and "`author`" in said and "`consumer`" in said))
        c, o, e, _ = run(hooks.stop, {"session_id": "elsewhere"}, Consumer())
        said = (_json.loads(o) if o else {}).get("systemMessage", "")
        out.append(("and Stop says so, instead of calling the session's writes clean",
                    "could not be checked" in said and "read back clean" not in said))
        fake = Consumer()
        c, o, e, called = run(hooks.post_tool_use,
                              pay("upsert", {"resource": "procedures", "namespace": "consumer",
                                             "instance": {"name": "Svc.op", "script": src}},
                                  session="same-ns"), fake)
        out.append(("a write naming the token's own namespace is read back as usual",
                    "procedures/com.acme.Svc.op" in fake.paths))
        # Lint needs no server, so a write that cannot be read back still gets it.
        fake = Consumer()
        looping = src.replace("return 1", "while (true) {\n    var x = 1\n}\nreturn 1")
        c, o, e, called = run(hooks.post_tool_use,
                              pay("upsert", {"resource": "procedures", "namespace": "author",
                                             "instance": {"name": "Svc.op", "script": looping}},
                                  session="elsewhere-lint"), fake)
        said = (_json.loads(o) if o else {}).get("hookSpecificOutput", {}) \
            .get("additionalContext", "")
        out.append(("and it still lints the source Claude sent",
                    "could not check this write" in said and "while-loop" in said))
        fake = Fake()       # no way to tell which namespace the token reads
        c, o, e, called = run(hooks.post_tool_use,
                              pay("upsert", {"resource": "procedures", "namespace": "author",
                                             "instance": {"name": "Svc.op", "script": src}},
                                  session="unknown-ns"), fake)
        said = (_json.loads(o) if o else {}).get("hookSpecificOutput", {}) \
            .get("additionalContext", "")
        out.append(("when the token's namespace is unknown, nothing is read back",
                    not fake.paths and "could not be determined" in said))

        # --- the procedure and its SERVICE are both read back -------------
        fake = Fake()
        c, o, e, _ = run(hooks.post_tool_use,
                         pay("upsert", {"resource": "system.procedures",
                                        "instance": {"name": "Svc.op", "script": src}}), fake)
        out.append(("a clean write is silent and reads back procedure and service",
                    c == 0 and not o and not e and sorted(fake.paths) ==
                    ["procedures/com.acme.Svc.op", "services/com.acme.Svc"]))

        fake = Fake(errors={"procedures/com.acme.Svc.op": err})
        c, o, e, _ = run(hooks.post_tool_use,
                         pay("upsert", {"resource": "procedures",
                                        "instance": {"name": "Svc.op", "script": src}}), fake)
        out.append(("a compile error goes back to Claude (exit 2, on stderr)",
                    c == 2 and "boom" in (e or "") and "line 8" in (e or "")))

        fake = Fake(errors={"services/com.acme.Svc": err})
        c, o, e, _ = run(hooks.post_tool_use,
                         pay("upsert", {"resource": "procedures",
                                        "instance": {"name": "Svc.op", "script": src}}), fake)
        out.append(("a clean procedure in a broken service is still caught (SC-44)",
                    c == 2 and "its service" in (e or "")))

        # --- lint is context, not an error ---------------------------------
        trap = src.replace("return 1", "var i = 0\nwhile (i < 3) {\n    i = i + 1\n}\nreturn i")
        c, o, e, _ = run(hooks.post_tool_use,
                         pay("upsert", {"resource": "procedures",
                                        "instance": {"name": "Svc.op", "script": trap}}))
        ctx = (_json.loads(o).get("hookSpecificOutput") or {}).get("additionalContext", "") \
            if o else ""
        out.append(("a lint finding reaches Claude as context, cited, without blocking",
                    c == 0 and "while-loop" in ctx and "SC-A06" in ctx))

        # --- names arrive in every form VIA accepts -----------------------
        T = hooks.target
        out.append(("a fully qualified procedure name is used as given",
                    T("upsert", {"resource": "procedures", "instance":
                                 {"name": "com.acme.Svc.op"}}, None)[1:3]
                    == ("com.acme.Svc.op", "com.acme.Svc")))
        out.append(("serviceName in the body qualifies a short name",
                    T("insert", {"resource": "procedures", "instance":
                                 {"name": "op", "serviceName": "com.acme.Svc"}}, None)[1:3]
                    == ("com.acme.Svc.op", "com.acme.Svc")))
        blocks = [{"type": "text", "text": _json.dumps(
            {"name": "op", "serviceName": "com.acme.Svc", "vailErrors": None})}]
        out.append(("the record VIA returned is preferred, in content blocks",
                    T("upsert", {"resource": "procedures", "instance": {"name": "x"}},
                      blocks)[1] == "com.acme.Svc.op"))
        big = "Error: result (315,557 characters) exceeds maximum allowed tokens."
        out.append(("an oversized result falls back to the name in the input",
                    T("upsert", {"resource": "procedures", "instance":
                                 {"name": "Svc.op", "script": src}}, big)[1]
                    == "com.acme.Svc.op"))
        out.append(("an update addressed by id is identified",
                    T("update", {"resource": "system.procedures",
                                 "resourceId": "com.acme.Svc.op",
                                 "updates": {"script": src}}, None)[1] == "com.acme.Svc.op"))
        out.append(("an update addressed by a query is skipped, not guessed",
                    T("update", {"resource": "procedures", "qual": {"name": "op"},
                                 "updates": {"script": src}}, None) is None))

        # --- the shapes a real Claude Code session produced ------------------
        # test.vantiq.com, 1.45.0-SNAPSHOT, 2026-10-26. Claude sent the script
        # alone and the server named the procedure from it; VIA answered with
        # the record and then a REMINDER block of its own. The hook skipped
        # both writes, one of which did not compile, and called the session's
        # package a service.
        def named(*a):
            hit = T(*a)
            return hit[1:3] if hit else None

        plain = "package com.acme\n\nPROCEDURE plainOp()\nvar x = ((1)\nreturn x\n"
        script_only = {"resource": "system.procedures", "instance": {"script": plain}}
        record = {"type": "text", "text": _json.dumps(
            {"name": "com.acme.plainOp", "serviceName": None, "script": plain})}
        reminder = {"type": "text", "text": "REMINDER: Procedure or rule upserted. Before "
                    "reporting this task as complete you MUST (1) selectOne the procedure "
                    "and then its service to check vailErrors"}
        out.append(("a record followed by VIA's REMINDER block is still read",
                    named("upsert", script_only, [record, reminder])
                    == ("com.acme.plainOp", None)))
        out.append(("and so is the same text arriving as one string",
                    named("upsert", script_only, record["text"] + "\n" + reminder["text"])
                    == ("com.acme.plainOp", None)))
        out.append(("a script sent with no name is named from its header, as the server does",
                    named("upsert", script_only, None) == ("com.acme.plainOp", None)))
        out.append(("a record saying serviceName: null means no service, whatever the name",
                    named("upsert", {"resource": "procedures",
                                     "instance": {"name": "com.acme.plainOp"}},
                          [record, reminder]) == ("com.acme.plainOp", None)))
        out.append(("so does a header with no service in it, with no record",
                    named("upsert", {"resource": "procedures", "instance":
                                     {"name": "com.acme.plainOp", "script": plain}},
                          None) == ("com.acme.plainOp", None)))
        out.append(("and a service procedure's header names its service",
                    named("upsert", {"resource": "procedures", "instance": {"script": src}},
                          None) == ("com.acme.Svc.op", "com.acme.Svc")))
        fake = Fake(errors={"procedures/com.acme.plainOp": err})
        c, o, e, _ = run(hooks.post_tool_use, pay("upsert", script_only, [record, reminder],
                                                  session="live-shape"), fake)
        out.append(("that write, not compiling, goes back to Claude, and no package is "
                    "read as a service",
                    c == 2 and "boom" in (e or "")
                    and fake.paths == ["procedures/com.acme.plainOp"]))
        for name in ("com.acme.plainA", "com.acme.plainB"):
            run(hooks.post_tool_use, pay("delete", {"resource": "system.procedures",
                                                    "resourceId": name}, "1",
                                         session="deleted-plain"))
        fake = Fake(missing={"services/com.acme"})
        c, o, e, _ = run(hooks.stop, {"session_id": "deleted-plain"}, fake)
        out.append(("a session that deleted all it wrote is not called clean at Stop",
                    c == 0 and not o and fake.paths == ["services/com.acme"]))

        # --- a failure of the hook never blocks ---------------------------
        fake = Fake(fail="connection refused")
        c1, o1, e1, _ = run(hooks.post_tool_use,
                            pay("upsert", {"resource": "procedures", "instance":
                                           {"name": "Svc.op", "script": src}},
                                session="infra"), fake)
        c2, o2, e2, _ = run(hooks.post_tool_use,
                            pay("upsert", {"resource": "procedures", "instance":
                                           {"name": "Svc.op", "script": src}},
                                session="infra"), fake)
        out.append(("an unreachable server is reported once, and never blocks",
                    c1 == 0 and c2 == 0 and o1 and "could not" in o1
                    and "systemMessage" in o1 and not o2))

        # --- Stop ------------------------------------------------------------
        c, o, e, called = run(hooks.stop, {"session_id": "nothing-written"})
        out.append(("Stop does nothing, and calls nothing, if nothing was written",
                    c == 0 and not o and not called))

        run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance":
                                                {"name": "Svc.op", "script": src}},
                                     session="stop"))
        bad = Fake(errors={"procedures/com.acme.Svc.op": err})
        results = [run(hooks.stop, {"session_id": "stop"}, bad)[1] for _ in range(3)]
        decisions = [(_json.loads(r) if r else {}).get("decision") for r in results]
        out.append(("Stop refuses to finish on a compile error, at most twice",
                    decisions == ["block", "block", None]
                    and "Not blocking again" in (results[2] or "")))
        later = Fake(errors={"procedures/com.acme.Svc.op": err})
        c, o, e, _ = run(hooks.stop, {"session_id": "stop"}, later)
        out.append(("and once it has let the session end, says it once, not every turn",
                    not o and not later.paths))

        run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance":
                                                {"name": "Svc.op", "script": src}},
                                     session="clean"))
        c, o, e, _ = run(hooks.stop, {"session_id": "clean"}, Fake())
        said = _json.loads(o).get("systemMessage") or ""
        out.append(("Stop confirms a clean session to the user",
                    c == 0 and "read back clean" in said))
        # One procedure written is two reads: it, and its service. The message
        # used to call those "2 VIA write(s)".
        out.append(("and counts reads as reads, not as writes (%s)" % said[-30:],
                    "write(s)" not in said and "(2 reads)" in said))

        run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance":
                                                {"name": "Svc.op", "script": src}},
                                     session="deleted"))
        run(hooks.post_tool_use, pay("delete", {"resource": "procedures",
                                                "resourceId": "com.acme.Svc.op"},
                                     session="deleted"))
        fake = Fake()
        run(hooks.stop, {"session_id": "deleted"}, fake)
        out.append(("a deleted procedure is not re-read, but its service is",
                    fake.paths == ["services/com.acme.Svc"]))

        # --- latency: Stop reads only when something changed, and in parallel
        # Measured on test.vantiq.com before this: 1.8 s after every write, and
        # at the end of EVERY turn 1.8 s to 16 s, growing with what the session
        # had written, for an answer that could not have changed.
        import threading as _threading
        import time as _time

        class Slow(Fake):
            """A Fake that takes 50 ms a read and remembers the most at once."""
            def __init__(self, **kw):
                Fake.__init__(self, **kw)
                self.inflight, self.most, self.guard = 0, 0, _threading.Lock()

            def raw(self, method, path, body=None, query=None, api=True):
                with self.guard:
                    self.inflight += 1
                    self.most = max(self.most, self.inflight)
                _time.sleep(0.05)
                try:
                    return Fake.raw(self, method, path, body, query, api)
                finally:
                    with self.guard:
                        self.inflight -= 1

        slow = Slow()
        run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance":
                                                {"name": "Svc.op", "script": src}},
                                     session="ptu-parallel"), slow)
        out.append(("a write's procedure and its service are read at the same time",
                    slow.most == 2 and len(slow.paths) == 2))
        for i in range(4):
            op = "Svc.op%d" % i
            run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance":
                                                    {"name": op,
                                                     "script": src.replace("Svc.op", op)}},
                                         session="turns"))
        slow = Slow()
        c, o, e, _ = run(hooks.stop, {"session_id": "turns"}, slow)
        out.append(("Stop reads what the session wrote in parallel (%d at once)" % slow.most,
                    slow.most >= 2 and len(slow.paths) == 5 and "read back clean" in (o or "")))
        quiet = Fake()
        c, o, e, called = run(hooks.stop, {"session_id": "turns"}, quiet)
        out.append(("a turn that wrote nothing since a clean check reads nothing, says nothing",
                    c == 0 and not o and not quiet.paths and not called))
        run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance":
                                                {"name": "Svc.op9",
                                                 "script": src.replace("Svc.op", "Svc.op9")}},
                                     session="turns"))
        again = Fake()
        run(hooks.stop, {"session_id": "turns"}, again)
        out.append(("a turn that wrote something re-checks everything the session wrote",
                    len(again.paths) == 6))

        saved_cap = hooks.MAX_TRACKED
        hooks.MAX_TRACKED = 1
        try:
            run(hooks.post_tool_use, pay("upsert", {"resource": "procedures", "instance":
                                                    {"name": "Svc.op", "script": src}},
                                         session="cut-short"))
            first = Fake()
            c, o, e, _ = run(hooks.stop, {"session_id": "cut-short"}, first)
            second = Fake()
            run(hooks.stop, {"session_id": "cut-short"}, second)
        finally:
            hooks.MAX_TRACKED = saved_cap
        out.append(("a check cut short says so, and is not taken as done at the next turn",
                    "1 more not checked" in (o or "") and len(second.paths) == 1))

        # A quiet turn's Stop imports none of the network, linting or command-
        # line modules: they were most of its 0.26 s.
        import subprocess
        vq = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vq.py")
        heavy = ["http.client", "ssl", "urllib.request", "vantiq_harness.cli",
                 "vantiq_harness.lint"]
        probe = ("import io, json, runpy, sys\n"
                 "sys.argv = [%r, 'hook', 'stop']\n"
                 "sys.stdin = io.TextIOWrapper(io.BytesIO(b'{\"session_id\": \"probe\"}'))\n"
                 "code = None\n"
                 "try:\n"
                 "    runpy.run_path(sys.argv[0], run_name='__main__')\n"
                 "except SystemExit as exc:\n"
                 "    code = exc.code\n"
                 "print(json.dumps([code, sorted(m for m in sys.modules if m in %r)]))\n"
                 % (vq, heavy + ["vantiq_harness.hooks"]))
        child_env = dict((k, v) for k, v in os.environ.items() if k != "VQ_HOOKS")
        child_env.update({"TEMP": root, "TMP": root, "TMPDIR": root})
        p = subprocess.run([sys.executable, "-c", probe], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, env=child_env)
        loaded = _json.loads(p.stdout.strip().splitlines()[-1]) if p.stdout.strip() else None
        out.append(("a quiet turn's Stop loads no network, lint or command-line module (%s)"
                    % (loaded[1] if loaded else p.stderr.strip()[-120:]),
                    os.path.exists(vq) and loaded == [0, ["vantiq_harness.hooks"]]))

        out.append(("every call the hooks made was a GET (read-only)",
                    methods and set(methods) == {"GET"}))

        # --- the real connection path: offline, and the token never leaks ---
        proj = os.path.join(root, "proj with spaces")
        os.makedirs(proj)
        io.open(os.path.join(proj, ".mcp.json"), "w", encoding="utf-8").write(_json.dumps(
            {"mcpServers": {"vantiq": {"type": "http",
             "url": "https://127.0.0.1:9/mcp/io.vantiq.via.mcpServer",
             "headers": {"Authorization": "Bearer fake-secret-hook"}}}}))
        code, o, e = hooks.post_tool_use(
            pay("upsert", {"resource": "procedures", "instance":
                           {"name": "Svc.op", "script": src}}, session="real"),
            env={"CLAUDE_PROJECT_DIR": proj})
        out.append(("through the real client, an unreachable host does not block or leak",
                    code == 0 and o and "fake-secret-hook" not in (o or "") + (e or "")))
        # SECURITY.md promises the token is not written to the hooks' state
        # either. The state outlives the session, in the temp directory, so it
        # is the place a leak would sit unnoticed.
        state = hooks.state_dir("real")
        persisted = "".join(io.open(os.path.join(state, f), encoding="utf-8").read()
                            for f in sorted(os.listdir(state)))
        out.append(("the token is not written to the hooks' session state (%d file(s))"
                    % len(os.listdir(state)),
                    os.listdir(state) and "fake-secret-hook" not in persisted))

        # --- install ---------------------------------------------------------
        settings = os.path.join(proj, ".claude", "settings.local.json")
        os.makedirs(os.path.dirname(settings))
        mine = {"permissions": {"allow": ["Bash(npm *)"]},
                "hooks": {"PostToolUse": [{"matcher": "Write|Edit", "hooks": [
                    {"type": "command", "command": "prettier --write"}]}]}}
        io.open(settings, "w", encoding="utf-8").write(_json.dumps(mine))
        os.makedirs(os.path.join(proj, ".git"))
        hooks.install(proj, python="C:/Py/python.exe", names=["vantiq", "prod"])
        hooks.install(proj, python="C:/Py/python.exe", names=["vantiq", "prod"])
        cfg = _json.load(io.open(settings, encoding="utf-8"))
        post = cfg["hooks"]["PostToolUse"]

        # Written independently of hooks._is_ours, which is what is under test.
        def is_ours(h):
            args = [str(a).replace("\\", "/") for a in (h.get("args") or [])]
            return (len(args) >= 2 and args[0].endswith("tools/vharness/vq.py")
                    and args[1] == "hook")
        ours = [h for g in post for h in g["hooks"] if is_ours(h)]
        out.append(("install keeps the user's own hooks and settings",
                    cfg["permissions"] == mine["permissions"]
                    and any(h.get("command") == "prettier --write"
                            for g in post for h in g["hooks"])))
        out.append(("re-running install does not add a second set",
                    len(ours) == 1 and len(cfg["hooks"]["Stop"]) == 1))
        out.append(("hooks run in exec form, so no shell parses a path with spaces",
                    len(ours) == 1 and ours[0]["command"] == "C:/Py/python.exe"
                    and ours[0]["args"][0].endswith("tools/vharness/vq.py")
                    and ours[0]["args"][1:] == ["hook", "post-tool-use"]
                    and " " in ours[0]["args"][0]))
        ours_groups = [g for g in post if any(is_ours(h) for h in g["hooks"])]
        m = _re.compile(ours_groups[0]["matcher"] if ours_groups else "^$")
        out.append(("the matcher takes VIA writes on every Vantiq connection, and nothing else",
                    all(m.search(n) for n in ("mcp__vantiq__upsert", "mcp__vantiqVia__delete",
                                              "mcp__prod__update"))
                    and not any(m.search(n) for n in ("mcp__vantiq__select",
                                                      "mcp__github__update",
                                                      "mcp__vantiq__upsert_x"))))
        gi = io.open(os.path.join(proj, ".gitignore"), encoding="utf-8").read()
        out.append(("in a git project, settings.local.json is ignored exactly once",
                    gi.count(".claude/settings.local.json") == 1))
        hooks.install(proj, remove=True)
        cfg = _json.load(io.open(settings, encoding="utf-8"))
        out.append(("removal takes out only this harness's hooks",
                    "Stop" not in cfg["hooks"] and len(cfg["hooks"]["PostToolUse"]) == 1
                    and not any(is_ours(h) for g in cfg["hooks"]["PostToolUse"]
                                for h in g["hooks"])))
        io.open(settings, "w", encoding="utf-8").write("{ not json")
        try:
            hooks.install(proj)
            refused = False
        except VantiqError:
            refused = io.open(settings, encoding="utf-8").read() == "{ not json"
        out.append(("a malformed settings file is refused and left untouched", refused))

        # An upgrade from the flat layout: its entries named hooks.py directly.
        # They have to be REPLACED, or the session runs both sets.
        legacy = {"hooks": {"Stop": [{"hooks": [{
            "type": "command", "command": "C:/Py/python.exe",
            "args": [os.path.join(proj, "tools", "vharness", "hooks.py").replace("\\", "/"),
                     "stop"]}]}]}}
        io.open(settings, "w", encoding="utf-8").write(_json.dumps(legacy))
        hooks.install(proj, python="C:/Py/python.exe", names=["vantiq"])
        cfg = _json.load(io.open(settings, encoding="utf-8"))
        stops = [h for g in cfg["hooks"]["Stop"] for h in g["hooks"]]
        out.append(("an upgrade replaces flat-layout hook entries instead of doubling them",
                    len(stops) == 1 and is_ours(stops[0])))
        return out
    finally:
        hooks.STATE_ROOT = saved_root
        shutil.rmtree(root, ignore_errors=True)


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
    from . import cli as vq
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
    from . import cli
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
        from .client import Client as _Client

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
        from . import push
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


def push_cases():
    """The push pipeline's gates, each driven both ways against a fake server.

    `push` is the one command that WRITES, and it had no tests at all. Its
    whole design is that a gate which cannot test must not report a pass, so
    the cases that matter most are the ones where nothing ran.
    """
    import contextlib
    import shutil
    import tempfile
    import urllib.parse as _up
    from . import push

    class FakeClient(object):
        server = "https://vantiq.example"
        connection = None

        def __init__(self, services=None, procedures=None, replies=None,
                     service_post=200):
            self.services = services or {}
            self.procedures = procedures or []
            self.replies = replies or {}
            self.service_post = service_post
            self.upserts, self.executed = [], []

        def call(self, method, path, body=None, **kw):
            name = _up.unquote(path.split("/", 1)[1]) if "/" in path else ""
            if method == "GET" and path.startswith("services/") and name in self.services:
                return 200, self.services[name]
            return 400, [{"code": "io.vantiq.resource.not.found"}]

        def select(self, resource, where=None, props=None, limit=None):
            svc = (where or {}).get("serviceName")
            return [dict(r) for r in self.procedures if r.get("serviceName") == svc]

        def raw(self, method, path, body=None, **kw):
            if path.startswith("procedures/"):
                fqn = path.split("/", 1)[1]
                self.executed.append(fqn)
                return self.replies.get(fqn, (200, {"ok": True}))
            return self.service_post, {}

        def snapshot(self, package):
            return {"procedures/%s" % u["name"]: 2 for u in self.upserts}

        def upsert(self, resource, definition):
            self.upserts.append(definition)

        def vail_errors(self, package):
            return {}

    out = []

    # --- signature_of ------------------------------------------------------
    sig = push.signature_of(
        'package com.acme\n\nPROCEDURE Svc.op(a String DESCRIPTION "x (y) | z", '
        'b Integer): Object\n\nif (a) {\n    b = 1\n}\nreturn b\n')
    out.append(("signature: parentheses inside a DESCRIPTION do not end the list",
                sig == ("Svc.op", ["a", "b"], False)))
    sig = push.signature_of("package com.acme\n\nPRIVATE STATELESS PROCEDURE Svc.h(x Object)"
                            ": Object\n\nreturn x\n")
    out.append(("signature: PRIVATE at the start of a line is seen", bool(sig) and sig[2]))
    out.append(("signature: no declaration is None, not a guess",
                push.signature_of("var x = 1\nreturn x\n") is None))

    # --- interface_drift ---------------------------------------------------
    explicit = {"com.acme.Svc": {"hasExplicitInterface": True, "interface": [
        {"name": "op", "parameters": [{"name": "a"}]}]}}
    procs = [{"name": "op", "serviceName": "com.acme.Svc",
              "script": "package com.acme\n\nPROCEDURE Svc.op(a String, b String): Object\n\nreturn a\n"},
             {"name": "h", "serviceName": "com.acme.Svc",
              "script": "package com.acme\n\nPRIVATE PROCEDURE Svc.h(): Object\n\nreturn 1\n"},
             {"name": "fresh", "serviceName": "com.acme.Svc",
              "script": "package com.acme\n\nPROCEDURE Svc.fresh(): Object\n\nreturn 1\n"}]
    drift = dict(((s, n), why) for s, n, why, _d, _l in
                 push.interface_drift(FakeClient(services=explicit), procs, "com.acme"))
    out.append(("drift: a changed parameter list on an explicit interface is caught",
                drift.get(("com.acme.Svc", "op")) == "parameter list differs"))
    out.append(("drift: a new public procedure missing from the interface is caught",
                drift.get(("com.acme.Svc", "fresh")) == "not in the declared interface"))
    out.append(("drift: a PRIVATE helper is not an operation and is not drift",
                ("com.acme.Svc", "h") not in drift))
    derived = {"com.acme.Svc": {"hasExplicitInterface": False, "interface": []}}
    out.append(("drift: a service that derives its interface cannot drift",
                not push.interface_drift(FakeClient(services=derived), procs, "com.acme")))

    # --- smoke: what counts as proof that the class assembled ---------------
    def smoke_one(status, body, params=None):
        fc = FakeClient(procedures=[{"name": "op", "serviceName": "com.acme.Svc",
                                     "isPrivate": False, "parameters": params}],
                        replies={"com.acme.Svc.op": (status, body)})
        return push.smoke(fc, ["com.acme.Svc"])

    b, t, u = smoke_one(400, [{"message": "Service could not be compiled: startup failed"}])
    out.append(("smoke: a compile failure is BROKEN", b and not t))
    b, t, u = smoke_one(200, {"ok": True})
    out.append(("smoke: a 200 proves assembly", t == 1 and not b and not u))
    b, t, u = smoke_one(400, [{"message": "The parameter: x is required but has not "
                                          "been assigned a value"}], params=[{"name": "x"}])
    out.append(("smoke: an argument error proves assembly too", t == 1))
    b, t, u = smoke_one(401, {"error": "Authentication failed"})
    out.append(("smoke: a rejected token proves NOTHING ran (was counted a pass)",
                t == 0 and len(u) == 1 and "nothing ran" in u[0][1]))
    b, t, u = smoke_one(400, [{"code": "io.vantiq.resource.not.found",
                               "message": "not found"}])
    out.append(("smoke: not-found is HTTP 400 on Vantiq, and is not a pass (NR-33)",
                t == 0 and len(u) == 1 and "does not exist" in u[0][1]))
    b, t, u = smoke_one(0, None)
    out.append(("smoke: an unreachable server is unverifiable", t == 0 and len(u) == 1))
    b, t, u = smoke_one(500, [{"code": "io.vantiq.vail.runtime.error", "message": "boom"}])
    out.append(("smoke: a runtime error raised BY the class proves it assembled",
                t == 1 and not u))
    fc = FakeClient(procedures=[{"name": "h", "serviceName": "com.acme.Svc", "isPrivate": True}])
    b, t, u = push.smoke(fc, ["com.acme.Svc"])
    out.append(("smoke: a service with nothing public to call is named unverifiable",
                t == 0 and u and "no public procedure" in u[0][1]))
    fc = FakeClient(procedures=[
        {"name": "withArgs", "serviceName": "com.acme.Svc", "parameters": [{"name": "x"}]},
        {"name": "noArgs", "serviceName": "com.acme.Svc", "parameters": None}])
    push.smoke(fc, ["com.acme.Svc"])
    out.append(("smoke: a zero-argument procedure is preferred as the probe",
                fc.executed == ["com.acme.Svc.noArgs"]))

    # --- run: the pipeline end to end ---------------------------------------
    root = tempfile.mkdtemp()
    try:
        tree = os.path.join(root, "src", "procedures")
        os.makedirs(os.path.join(tree, "Svc"))
        io.open(os.path.join(tree, "Svc", "op.vail"), "w", encoding="utf-8").write(
            "package com.acme\n\nSTATELESS PROCEDURE Svc.op(): Object\n\nreturn {ok: true}\n")
        rows = [{"name": "op", "serviceName": "com.acme.Svc", "isPrivate": False}]

        def go(fc, **kw):
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                code = push.run(root, "com.acme", client=fc, **kw)
            return code, buf.getvalue()

        code, text = go(FakeClient(procedures=rows))
        out.append(("run: a clean tree pushes, executes and exits 0", code == 0))
        fc = FakeClient(procedures=rows, services={"com.acme.Svc": {
            "hasExplicitInterface": True, "interface": [{"name": "op", "parameters": [
                {"name": "a"}]}]}})
        code, text = go(fc)
        out.append(("run: interface drift stops the push before anything is written",
                    code == 1 and fc.upserts == [] and "nothing was pushed" in text))
        out.append(("run: the drift message names a flag the command line accepts",
                    "--allow-drift" in text))
        fc = FakeClient(procedures=rows, services={"com.acme.Svc": {
            "hasExplicitInterface": True, "interface": [{"name": "op", "parameters": [
                {"name": "a"}]}]}})
        code, text = go(fc, allow_drift=True)
        out.append(("run: allowed drift is pushed, and the interface rebuilt",
                    code == 0 and len(fc.upserts) == 1 and "proceeding as asked" in text))
        code, text = go(FakeClient(procedures=rows, service_post=400))
        out.append(("run: a refused interface rebuild fails the push (was ignored)",
                    code == 1 and "was refused" in text))
        code, text = go(FakeClient(procedures=rows, replies={
            "com.acme.Svc.op": (400, [{"message": "startup failed"}])}))
        out.append(("run: a service that will not assemble fails the push", code == 1))
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            code = push.run(os.path.join(root, "nowhere"), "com.acme", client=FakeClient())
        out.append(("run: a missing procedure tree is a message, not a traceback",
                    code == 1 and "no procedure tree" in buf.getvalue()))
    finally:
        shutil.rmtree(root, ignore_errors=True)

    # --- collect: the filesystem is the manifest ----------------------------
    root = tempfile.mkdtemp()
    try:
        for rel in ("Svc/op.vail", "Other/x.vail", "_package/util.vail"):
            path = os.path.join(root, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            io.open(path, "w", encoding="utf-8").write("return 1\n")
        every = dict((p["name"], p.get("serviceName")) for p in push.collect(root, "com.acme"))
        out.append(("collect: a service procedure is short name plus serviceName",
                    every.get("op") == "com.acme.Svc"))
        out.append(("collect: _package holds standalone procedures, fully qualified",
                    "com.acme.util" in every and every["com.acme.util"] is None))
        only = [p["name"] for p in push.collect(root, "com.acme", only={"Svc"})]
        out.append(("collect: `only` limits the push to the named services", only == ["op"]))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return out


def citation_cases():
    """Every note a finding prints is an id NOTES.md actually has.

    `vq.py check` prints `[note SC-A06]` beside a finding so the reader can look
    it up. Those values were once the original author's loose count of an
    unnumbered block, off by one from the sixth note on, and every rule added
    from the pooled learnings printed no note at all. Both are held here: a
    cited id must exist, and a rule that came from a recorded learning must
    cite it. The rules allowed to print none are structural checks with no
    single incident behind them.
    """
    import re as _re
    here = os.path.dirname(os.path.abspath(__file__))
    notes = io.open(os.path.join(os.path.dirname(here), "NOTES.md"),
                    encoding="utf-8").read()
    ids = set(_re.findall(r"(?m)^(?:\| |- )([A-Z]{2}-[A-Z]?\d{2})\b", notes))
    structural = {"duplicate-key", "unquoted-key", "name-mismatch",
                  "no-package", "no-signature"}

    printed, uncited = set(), set()
    for c in CASES:
        name, body, rule, should_fire = c[:4]
        if not should_fire:
            continue
        expect = c[4] if len(c) > 4 else "Svc.thing"
        head = c[5] if len(c) > 5 else HEAD
        for f in check_text(head + body, expect):
            if f.rule != rule:
                continue
            if f.note:
                printed.add(f.note)
            elif rule not in structural:
                uncited.add(rule)

    written = set()
    for module in ("lint.py", "uilint.py", "assetcheck.py"):
        src = io.open(os.path.join(here, module), encoding="utf-8").read()
        written |= set(_re.findall(r'"((?:AR|DM|NC|NR|PS|SC|DF)-[A-Z]?\d{2})"', src))

    return [
        ("every note a lint finding prints is an id in NOTES.md",
         printed and printed <= ids),
        ("every rule from a recorded learning cites it (uncited: %s)"
         % (", ".join(sorted(uncited)) or "none"), not uncited),
        ("every id written into lint.py, uilint.py and assetcheck.py exists in NOTES.md "
         "(missing: %s)" % (", ".join(sorted(written - ids)) or "none"),
         written <= ids),
    ]


def asset_cases():
    """Every assetcheck rule, proved to fire and proved not to over-fire.

    These are the install-time and configuration-time traps found on
    1.45.0-SNAPSHOT while publishing five assets through a catalog. They are
    worth controls of their own because an assembly that saves clean can still
    fail in a CONSUMER's namespace, which is the one place the author cannot
    look - and the first run of these rules against the real corpus produced
    two false positives (an LLM written `/system.llms/...` read as an
    unvisible kind, and healthCheck demanded on every visible service rather
    than one), so the over-fire cases below are not hypothetical.
    """
    from . import assetcheck
    clean = {
        "name": "com.vantiq.accel.demo.Thing",
        "isAssembly": True,
        "options": {"description": "Thing: does a thing. Set apiKeySecret. Version 1.0.0"},
        "ars_properties": {"importedProject": True, "accelVersion": "1.0.0", "tags": "#x"},
        "resources": [
            {"resourceReference": "/services/com.vantiq.accel.demo.Thing"},
            {"resourceReference": "/procedures/com.vantiq.accel.demo.Thing.healthCheck"},
            {"resourceReference": "/documents/com/vantiq/accel/demo/Thing/README.md"}],
        "visibleResources": [
            {"resourceReference": "/services/com.vantiq.accel.demo.Thing"},
            {"resourceReference": "/system.llms/com.vantiq.accel.ai.Generative"},
            {"resourceReference": "/documents/com/vantiq/accel/demo/Thing/README.md"}],
        "configurationProperties": {
            "apiKeySecret": {"type": "Secret", "required": True, "description": "the key"}},
        "configurationMappings": {
            "apiKeySecret": [{"resource": "llms", "resourceId": "com.vantiq.accel.ai.Generative",
                              "property": "config.apiKeySecret"}]},
    }
    ctx = {"procedures": {"com.vantiq.accel.demo.Thing.healthCheck":
                          "procedures/com/vantiq/accel/demo/Thing_healthCheck.vail"},
           "interfaces": {"com.vantiq.accel.demo.Thing": ["healthCheck", "doThing"]}}

    def with_(**kw):
        out = copy.deepcopy(clean)
        out.update(kw)
        return out

    def plus(ref, field="resources", **extra):
        out = copy.deepcopy(clean)
        entry = {"resourceReference": ref}
        entry.update(extra)
        out[field] = out[field] + [entry]
        return out

    def tagged(tags, **kw):
        out = copy.deepcopy(clean)
        out["ars_properties"] = dict(out["ars_properties"], tags=tags)
        out.update(kw)
        return out

    def without(section, key):
        out = copy.deepcopy(clean)
        del out[section][key]
        return out

    def prop(name, spec):
        out = copy.deepcopy(clean)
        out["configurationProperties"] = dict(out["configurationProperties"], **{name: spec})
        return out

    def ifaces(mapping):
        return {"procedures": ctx["procedures"], "interfaces": mapping}

    cases = [
        ("a clean assembly is clean", clean, ctx, None),
        ("the IDE dropped importedProject (AR-F18)",
         without("ars_properties", "importedProject"), ctx, "imported-project"),
        ("accelVersion is not semver",
         with_(ars_properties=dict(clean["ars_properties"], accelVersion="1.0")), ctx,
         "accel-version"),
        ("the catalog description states no version",
         with_(options={"description": "Thing: does a thing."}), ctx, "accel-version"),
        ("description and accelVersion disagree",
         with_(options={"description": "Thing. Version 2.0.0"}), ctx, "accel-version"),
        ("an MCP server in resources fails every install (AR-B03)",
         plus("/system.mcpservers/com.vantiq.accel.demo.Server"), ctx, "mcpserver-in-assembly"),
        ("an MCP server in visibleResources, unqualified spelling",
         plus("/mcpservers/com.vantiq.accel.demo.Server", "visibleResources"), ctx,
         "mcpserver-in-assembly"),
        ("a source cannot be made visible (AR-F16)",
         plus("/sources/com.vantiq.accel.demo.Channel", "visibleResources"), ctx, "visible-kind"),
        ("an LLM CAN be visible, in either spelling",
         plus("/llms/com.vantiq.accel.ai.Embedding", "visibleResources"), ctx, None),
        # Verified in the asset standards: a GenAI Component is visible, listed
        # under genaiflows. A guessed spelling flagged the first two that did.
        ("a GenAI Component CAN be visible, as /system.genaiflows/<name>",
         plus("/system.genaiflows/com.vantiq.accel.demo.GuardedTool", "visibleResources"),
         ctx, None),
        ("no README in visibleResources", with_(visibleResources=[
            {"resourceReference": "/services/com.vantiq.accel.demo.Thing"}]), ctx,
         "readme-visible"),
        ("no visible service carries healthCheck",
         clean, ifaces({"com.vantiq.accel.demo.Thing": ["doThing"]}), "healthcheck"),
        ("one service carries it and the agents need not",
         clean, ifaces({"com.vantiq.accel.demo.Thing": ["healthCheck"],
                        "com.vantiq.accel.demo.Agent": ["handleRequest"]}), None),
        ("a service not in this export is not judged",
         clean, ifaces({}), None),
        ("a procedure in the export is not listed in resources", clean,
         {"procedures": dict(ctx["procedures"],
                             **{"com.vantiq.accel.demo.Thing.send": "p/Thing_send.vail"}),
          "interfaces": ctx["interfaces"]}, "procedure-listed"),
        ("a generated <Service>.js is listed",
         plus("/documents/com.vantiq.accel.demo.Thing.js"), ctx, "generated-listed"),
        # A `.js` document is generated only when it is named after a service.
        # Any-`.js` flagged a viewer and a bundled three.js in a real asset.
        ("a hand-written .js document is not generated",
         plus("/documents/com/vantiq/accel/demo/Thing/viewer.js"), ctx, None),
        ("a third-party library shipped as a document is not generated",
         plus("/documents/com/vantiq/accel/demo/Thing/lib/three.r128.min.js"), ctx, None),
        ("a generated PartitionedState type is listed",
         plus("/types/com.vantiq.accel.demo.Agent.PartitionedState"), ctx, "generated-listed"),
        # The IDE adds `<Service>.js` itself and marks it. Those entries are
        # kept: VIA's project payload has to round-trip, the IDE puts the entry
        # back on the next open, and in the consumer namespace every `.js`
        # document is regenerated whether or not a project listed one. The
        # first version of this rule told the asset team to delete two, which
        # contradicted the imported-project rule.
        ("an IDE-added entry flagged isGenerated is kept",
         plus("/documents/com.vantiq.accel.demo.Thing.js", isGenerated=True,
              name="com.vantiq.accel.demo.Thing.js", type=19), ctx, None),
        ("a flagged PartitionedState type is kept too",
         plus("/types/com.vantiq.accel.demo.Agent.PartitionedState", isGenerated=True),
         ctx, None),
        # `#test` buys exemption from what a consumer receives, and nothing
        # else. The fixture that asked for this exemption exists to be
        # installed over and over, so an install blocker in it is the last
        # thing that should be silenced.
        ("a #test fixture owes nobody a README or a healthCheck",
         tagged("#accelerator\n#mcp\n#test", visibleResources=[
             {"resourceReference": "/services/com.vantiq.accel.demo.Thing"}]),
         ifaces({"com.vantiq.accel.demo.Thing": ["doThing"]}), None),
        ("a #test tag as a list is read the same way",
         tagged(["#test"], visibleResources=[
             {"resourceReference": "/services/com.vantiq.accel.demo.Thing"}]),
         ifaces({"com.vantiq.accel.demo.Thing": ["doThing"]}), None),
        ("a #test fixture still cannot contain an MCP server (AR-B03)",
         tagged("#test", resources=clean["resources"] + [
             {"resourceReference": "/system.mcpservers/com.vantiq.accel.demo.Server"}]),
         ctx, "mcpserver-in-assembly"),
        # The exemption is an exact tag, not a prefix: `#testing` is a feature
        # tag and keeps every rule.
        ("#testing is not #test, so the README rule still applies",
         tagged("#testing", visibleResources=[
             {"resourceReference": "/services/com.vantiq.accel.demo.Thing"}]),
         ifaces({"com.vantiq.accel.demo.Thing": ["healthCheck"]}), "readme-visible"),
        ("required: true AND a default",
         prop("mode", {"type": "String", "required": True, "default": "fast",
                       "description": "d"}), ctx, "config-shape"),
        ("neither required nor a default (AR-N13)",
         prop("mode", {"type": "String", "description": "d"}), ctx, "config-shape"),
        ("a configuration property with no description",
         prop("mode", {"type": "String", "default": "fast"}), ctx, "config-shape"),
        ("a configuration property that is not camelCase",
         prop("Mode", {"type": "String", "default": "f", "description": "d"}), ctx,
         "config-shape"),
        ("a mapping for a property nobody declared", with_(
            configurationMappings=dict(clean["configurationMappings"],
                                       retries=[{"resource": "procedures", "resourceId": "x",
                                                 "property": "retries"}])), ctx,
         "mapping-orphan"),
        ("a Secret mapped straight at a source credential (AR-N01)", with_(
            configurationMappings={"apiKeySecret": [
                {"resource": "sources", "resourceId": "com.vantiq.accel.demo.Channel",
                 "property": "config.password"}]}), ctx, "secret-to-source"),
        ("the same mapping, with the customGenerationProcedure that fixes it", with_(
            customGenerationProcedure="com.vantiq.accel.demo.ThingAssembly.generateResourceConfigs",
            configurationMappings={"apiKeySecret": [
                {"resource": "sources", "resourceId": "com.vantiq.accel.demo.Channel",
                 "property": "config.password"}]}), ctx, None),
        ("an LLM's apiKeySecret takes the bare name, so it is not flagged",
         clean, ctx, None),
    ]
    for label, proj, context, expect in cases:
        found = assetcheck.check_project(proj, context)
        rules = sorted(set(f.rule for f in found))
        if expect is None:
            yield label, not found
        else:
            yield label, (rules == [expect])

    # A rule whose reason is not written down gets deleted the first time it is
    # inconvenient. Every asset finding carries the id of the 1.45 observation
    # that earned it.
    uncited = []
    for rule in assetcheck.RULES:
        for proj, context in (({"isAssembly": True}, {"procedures": {}, "interfaces": {}}),
                              (clean, ctx)):
            for f in rule(proj, context):
                if not f.note:
                    uncited.append("%s/%s" % (rule.__name__, f.rule))
    yield "every asset finding cites the 1.45 id that earned it", not uncited

    # A folder with no project definition cannot fail to install, so it is not
    # a finding. Four of the eight folders in the real workspace are like this.
    tmp = tempfile.mkdtemp()
    try:
        os.makedirs(os.path.join(tmp, "documents"))
        path, found = assetcheck.check_asset(tmp)
        yield "a folder with no assembly definition is silent", (path is None and not found)

        # A procedure the exporter marks GENERATED is regenerated by install
        # and must not be listed, so procedure-listed must not ask for it.
        pdir = os.path.join(tmp, "procedures", "com", "acme")
        os.makedirs(pdir)
        io.open(os.path.join(pdir, "Svc_op.vail"), "w", encoding="utf-8").write(
            "package com.acme\n\nPROCEDURE Svc.op(): Object\n\nreturn 1\n")
        io.open(os.path.join(pdir, "Agent_a2a_dispatchPlan.vail"), "w", encoding="utf-8").write(
            "// GENERATED -- DO NOT EDIT\npackage com.acme\n\n"
            "PROCEDURE Agent.a2a_dispatchPlan(): Object\n\nreturn 1\n")
        yield ("a GENERATED procedure is not one the assembly has to list",
               sorted(assetcheck.on_disk_procedures(tmp)) == ["com.acme.Svc.op"])

        # A project definition that is not JSON is reported, not crashed on.
        os.makedirs(os.path.join(tmp, "projects"))
        io.open(os.path.join(tmp, "projects", "broken.json"), "w",
                encoding="utf-8").write("{ not json")
        _path, broken = assetcheck.check_asset(tmp)
        yield ("an unreadable project definition is a finding, not a traceback",
               [f.rule for f in broken] == ["project-unreadable"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _rule_results():
    """The single-rule cases, labelled with what fired when one fails."""
    for c in CASES:
        ok, name, rule, fired, unexpected = case(*c)
        label = "%-52s %s" % (name[:52], rule)
        if not ok:
            label += "  (fired: %s%s)" % (
                [f.rule for f in fired] or "nothing",
                (", collateral: %s" % unexpected) if unexpected else "")
        yield label, ok


# Every group, in run order. tests/test_selftest.py parametrizes over this, so a
# group added here is picked up by pytest and CI with no second list to update.
def transport_cases():
    """The client's connections, against a stand-in server on this machine.

    Opening a connection was most of the hooks' time, so connections are kept
    and reused. These hold that one is reused; that a dead one is replaced,
    and a READ sent again; that a WRITE is never sent twice; and that a proxy
    and a redirect are honoured as urllib honoured them.
    """
    import contextlib
    import http.server
    import json as _json
    import threading
    import time as _time
    from .client import Client

    seen = {"connections": 0, "requests": []}
    mode = {}
    lock = threading.Lock()

    class StandIn(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self):
            with lock:
                seen["connections"] += 1
            http.server.BaseHTTPRequestHandler.setup(self)

        def log_message(self, *args):
            pass

        def reply(self, status, body, headers=()):
            data = b"" if body is None else _json.dumps(body).encode("utf-8")
            self.send_response(status)
            for k, v in headers:
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            if mode.pop("close_after", False):
                self.close_connection = True    # as a server closing an idle connection

        def answer(self, method):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            seen["requests"].append((method, self.path, self.headers.get("Authorization")))
            if mode.get("hang_up") == method:
                mode.pop("hang_up")
                self.close_connection = True    # read the request, then hang up unanswered
                return
            if self.path.startswith("http://"):
                return self.reply(200, {"via": "proxy"})
            if self.path.endswith("/moved"):
                return self.reply(302, None, [("Location", "/api/v1/resources/procedures/x")])
            if self.path.endswith("/missing"):
                return self.reply(400, [{"code": "io.vantiq.resource.not.found",
                                         "message": "m"}])
            return self.reply(200, {"name": self.path.rsplit("/", 1)[-1]})

        def do_GET(self):
            self.answer("GET")

        def do_POST(self):
            self.answer("POST")

    @contextlib.contextmanager
    def proxies(**values):
        """The *_proxy environment, replaced for the duration. With any of them
        set, urllib reads only the environment - not the Windows registry - so
        the result does not depend on the machine running the test. urllib
        reads it once, into the opener it builds on first use, so that opener
        is dropped on the way in and out."""
        import urllib.request

        def ours():
            return [k for k in os.environ if k.lower().endswith("_proxy")]
        saved = dict((k, os.environ[k]) for k in ours())
        for k in ours():
            del os.environ[k]
        os.environ.update(values)
        urllib.request.install_opener(None)
        try:
            yield
        finally:
            for k in ours():
                del os.environ[k]
            os.environ.update(saved)
            urllib.request.install_opener(None)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    here = "http://127.0.0.1:%d" % server.server_address[1]
    out = []

    def posts():
        return len([r for r in seen["requests"] if r[0] == "POST"])

    try:
        with proxies(NO_PROXY="127.0.0.1,localhost"):
            c = Client(server=here, token="t", timeout=5)
            got = [c.raw("GET", "procedures/p%d" % i) for i in range(10)]
            gone = c.raw("GET", "procedures/missing")
            out.append(("ten reads share one connection (%d opened)" % seen["connections"],
                        seen["connections"] == 1
                        and all(s == 200 and b["name"] == "p%d" % i
                                for i, (s, b) in enumerate(got))))
            out.append(("an error status and its body come back as before",
                        gone[0] == 400 and gone[1][0]["code"] == "io.vantiq.resource.not.found"
                        and seen["requests"][0][2] == "Bearer t"))

            mode["hang_up"] = "GET"
            before = seen["connections"]
            s, b = c.raw("GET", "procedures/again")
            out.append(("a read the server hung up on is sent again, on a new connection",
                        s == 200 and b["name"] == "again" and seen["connections"] == before + 1))

            mode["hang_up"] = "POST"
            sent = posts()
            s, b = c.raw("POST", "procedures", {"name": "p"})
            out.append(("a write that got no answer is not sent again (status %s)" % s,
                        s == 0 and posts() == sent + 1))

            mode["close_after"] = True
            c.raw("GET", "procedures/then-closed")
            _time.sleep(0.2)
            sent = posts()
            s, b = c.raw("POST", "procedures", {"name": "p"})
            out.append(("a connection the server closed while idle is replaced before a write",
                        s == 200 and posts() == sent + 1))

            s, b = c.raw("GET", "procedures/moved")
            out.append(("a redirect on a read is followed, as urllib followed it",
                        s == 200 and b == {"name": "x"}))
            c.close()

            s, b = Client(server="http://127.0.0.1:1", token="t", timeout=5).raw("GET", "x")
            out.append(("no server at all is status 0, with the reason",
                        s == 0 and isinstance(b, str) and len(b) > 5))

        with proxies(HTTP_PROXY=here, NO_PROXY="127.0.0.1,localhost"):
            s, b = Client(server="http://vantiq.invalid", token="t", timeout=5).raw("GET", "x")
            out.append(("a proxy set in the environment is used, as urllib used it",
                        s == 200 and b == {"via": "proxy"}))
    finally:
        server.shutdown()
        server.server_close()
    return out


GROUPS = (
    ("rule cases", _rule_results),
    ("blanking", blanking_cases),
    ("cross-file", cross_file_case),
    ("citations", citation_cases),
    ("tree layouts", tree_cases),
    ("VIA connection", connection_cases),
    ("hooks", hook_cases),
    ("push", push_cases),
    ("assets", asset_cases),
    ("copies", copy_cases),
    ("command line", cli_cases),
    ("REST traps", client_cases),
    ("kept connections", transport_cases),
    ("scheduled events", ops_cases),
    ("console", ui_cases),
)


def run_group(fn):
    """[(name, ok)] for one group. A group that raises is one failure.

    Without this, one group raising - a fixture that no longer matches, a
    regression that crashes instead of failing - aborted the whole run, and
    every group after it reported nothing at all.
    """
    try:
        return list(fn())
    except Exception as exc:  # reported, never swallowed
        return [("the group itself raised %s: %s" % (type(exc).__name__, exc), False)]


def main():
    """Run every group and print the results. Returns 1 if anything failed."""
    failures = 0
    for i, (label, fn) in enumerate(GROUPS):
        print("%s%s" % ("\n" if i else "", label))
        for name, ok in run_group(fn):
            if not ok:
                failures += 1
            print("  %s %s" % ("ok  " if ok else "FAIL", name))
    print("\n%d failure(s)" % failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
