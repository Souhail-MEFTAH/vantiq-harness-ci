# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Static checks on a reusable asset - an assembly - before it is published.

`lint.py` checks whether VAIL compiles and runs. This checks whether an
assembly INSTALLS and CONFIGURES, which on 1.45 is where the expensive failures
are. Every rule here comes from a failure observed on 1.45.0-SNAPSHOT
(commit fefd558, 2026-10-10) while building and publishing five assets through
a catalog, recorded in the Asset Reusability corpus as `AR-` ids. None of them
is a style preference, and none of them needs a connection: they read the export
form on disk, which is what source control has and what a reviewer can see.

The failure mode these catch is specific and nasty. An assembly saves clean,
publishes clean, and then fails in the CONSUMER's namespace - a namespace you
may not be able to see, belonging to a customer or a partner. By then the fix
costs a republish and a reinstall, and the consumer's own resources are
read-only to them (`io.vantiq.installed.resource.update`).

Rules citing `AR-B*` are platform bugs with a verified workaround; the check
enforces the workaround. Rules citing `AR-F*` are confirmed platform behaviour.
Rules citing `AR-S*` are the team's standard where it exists because of one of
those two, and the id points at the section of ASSET_STANDARDS.md that records
the evidence.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from .lint import GENERATED as GENERATED_BANNER
from .lint import Finding

# Only these resource types can be visible. Anything else arrives in the
# consumer's namespace with `isHidden: true` whatever the assembly asks for
# (AR-F16, verified on a real install), so listing one is a silent no-op that
# reads like a promise. Procedures of a visible service are visible already.
#
# The asset standards name the kinds in prose ("GenAI Components"), and the
# first version of this list guessed the path spelling: `genaicomponents`. The
# standards then recorded, verified, that a GenAI Component is listed as
# `/system.genaiflows/<component name>`, and the guess had flagged the first two
# assemblies to make one visible. Spellings not yet seen in a real assembly stay
# in the list: a wrong
# one only makes the rule quieter, which is the safe direction.
VISIBLE_KINDS = ("services", "documents", "types", "llms", "clients",
                 "appcomponents", "clientcomponents", "storagemanagers",
                 "genaiflows")

# Generated resources. Install regenerates every one of them (AR-A04), so
# listing one ships a stale copy of something the platform is about to rewrite.
# The IDE's `<Service>.js` documents are matched by name in
# rule_generated_listed, not here: a pattern for any `.js` document flagged a
# hand-written viewer and a bundled copy of three.js in the first asset to ship
# a client.
GENERATED = (
    re.compile(r"/types/.*\.PartitionedState$"),    # agents' partition state
    re.compile(r"/[^/]*flows?/.*\ba2a_\w+", re.I),  # a2a_dispatchPlan/Skill
)

SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
CAMEL = re.compile(r"^[a-z][A-Za-z0-9]*$")

# A `#test` fixture is exempt from the rules about what a CONSUMER receives,
# and from nothing else. An assembly tagged `#test` is never published, so it
# owes nobody a README or a healthCheck - but an assembly that cannot install
# is broken whoever installs it, so AR-B3, AR-N1 and the rest still apply.
# Scoping by tag rather than by name was the asset team's request; scoping by
# RULE rather than skipping the assembly is this checker's call, because
# "skip the fixture" would have hidden an install blocker in the one asset
# whose whole job is to be installed repeatedly.
TEST_TAG = "#test"
TEST_EXEMPT = ("readme-visible", "healthcheck")


def _tags(proj: Dict[str, Any]) -> Set[str]:
    """Lowercased tags, from either spelling the standards use.

    ASSET_STANDARDS 3.2 writes `tags` as a newline-separated `#tag` string;
    section 5 tags agents with a LIST. Both are in the corpus, so both are read.
    """
    raw = (proj.get("ars_properties") or {}).get("tags")
    if isinstance(raw, str):
        items = re.split(r"[\s,]+", raw)
    elif isinstance(raw, (list, tuple)):
        items = [str(i) for i in raw]
    else:
        items = []
    return set(i.strip().lower() for i in items if i and i.strip())


def _ref(entry: Any) -> str:
    """A resources/visibleResources entry's reference, in either spelling."""
    if isinstance(entry, dict):
        return entry.get("resourceReference") or entry.get("resourceId") or ""
    return entry if isinstance(entry, str) else ""


def _kind(ref: str) -> str:
    """`/types/com.acme.Thing` -> `types`. Leading segment, lowercased.

    The `system.` prefix is dropped, because both spellings appear in the same
    project file: AI Foundation lists `/system.llms/...` in `visibleResources`
    and `/documents/...` beside it. Reading `system.llms` as its own kind said
    an LLM cannot be visible, which is wrong (ASSET_STANDARDS 3 permits LLMs,
    and that install was verified), and it was this checker's first false
    positive on the real corpus.
    """
    parts = [p for p in str(ref).split("/") if p]
    if not parts:
        return ""
    return re.sub(r"^system\.", "", parts[0].lower())


def find_project(folder: str) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """The assembly definition in an export tree: projects/<name>.json.

    Returns (path, dict) or (None, None). An export can legitimately have no
    project - DocumentIntake is documents and samples only - and that is not a
    finding, because a folder nobody publishes cannot fail to install.
    """
    root = os.path.join(folder, "projects")
    if not os.path.isdir(root):
        return None, None
    for dirpath, _dirs, names in os.walk(root):
        for fn in sorted(names):
            if not fn.endswith(".json"):
                continue
            path = os.path.join(dirpath, fn)
            try:
                with open(path, encoding="utf-8") as fh:
                    body = json.load(fh)
            except ValueError as exc:
                return path, {"__unreadable__": str(exc)}
            if isinstance(body, dict):
                return path, body
    return None, None


def on_disk_procedures(folder: str) -> Dict[str, str]:
    """{fqn: relative path} for every hand-written procedure in the export.

    The export writes a service procedure as `<Service>_<proc>.vail` under the
    package path, so the FIRST underscore separates the two. Service names are
    PascalCase and procedure names camelCase by standard (ASSET_STANDARDS 2),
    so a second underscore is not expected; a file without one is read as a
    standalone procedure, which is what the exporter writes for those.
    """
    out = {}
    root = os.path.join(folder, "procedures")
    for dirpath, _dirs, names in os.walk(root):
        pkg = os.path.relpath(dirpath, root).replace(os.sep, ".")
        pkg = "" if pkg == "." else pkg
        for fn in sorted(names):
            if not fn.endswith(".vail"):
                continue
            # A file the exporter marks GENERATED is the platform's - agents'
            # a2a_* procedures, GenAI bridges - and install regenerates it.
            # Demanding it in `resources` contradicted generated-listed, which
            # forbids exactly that.
            with open(os.path.join(dirpath, fn), encoding="utf-8", errors="replace") as fh:
                if GENERATED_BANNER.search(fh.read(400)):
                    continue
            stem = fn[:-5]
            name = stem.replace("_", ".", 1) if "_" in stem else stem
            fqn = (pkg + "." + name) if pkg else name
            out[fqn] = os.path.relpath(os.path.join(dirpath, fn), folder)
    return out


def service_interfaces(folder: str) -> Dict[str, List[str]]:
    """{service fqn: [operation name]} from the exported service definitions."""
    out = {}
    root = os.path.join(folder, "services")
    for dirpath, _dirs, names in os.walk(root):
        for fn in sorted(names):
            if not fn.endswith(".json"):
                continue
            try:
                with open(os.path.join(dirpath, fn), encoding="utf-8") as fh:
                    body = json.load(fh)
            except ValueError:
                continue
            if not isinstance(body, dict) or not body.get("name"):
                continue
            ops = [o.get("name") for o in (body.get("interface") or [])
                   if isinstance(o, dict)]
            out[body["name"]] = [o for o in ops if o]
    return out


# ---------------------------------------------------------------- rules -----


def rule_imported_project(proj: Dict[str, Any], ctx: Dict[str, Any]) -> List[Finding]:
    """`ars_properties.importedProject` has to be sent back on every update.

    AR-F18: opening the project in the IDE adds generated `<Service>.js`
    members and DROPS `importedProject`. `ars_properties` is replaced rather
    than merged on update, so the next save from a tool that does not re-read
    the project writes the flag away permanently. The export is where you can
    still see it missing.
    """
    if not proj.get("isAssembly"):
        return []
    props = proj.get("ars_properties") or {}
    if props.get("importedProject") is True:
        return []
    return [Finding("imported-project", 0,
                    "an assembly without `ars_properties.importedProject: true`; "
                    "the IDE drops it when the project is opened, and "
                    "ars_properties is replaced on update, not merged",
                    "ars_properties: %s" % json.dumps(props)[:90], note="AR-F18")]


def rule_accel_version(proj: Dict[str, Any], ctx: Dict[str, Any]) -> List[Finding]:
    """One version, in two places, and they have to agree.

    ASSET_STANDARDS 3 and 8: semver in `ars_properties.accelVersion`, and
    `Version x.y.z` in `options.description`, which is what a consumer browsing
    the catalog reads. They drift the moment one of them is edited by hand, and
    the catalog entry is the half nobody checks.
    """
    props = proj.get("ars_properties") or {}
    version = props.get("accelVersion")
    desc = ((proj.get("options") or {}).get("description") or "")
    out = []
    if not version:
        out.append(Finding("accel-version", 0,
                           "no `ars_properties.accelVersion`; a consumer cannot "
                           "tell which build they installed", note="AR-S08"))
    elif not SEMVER.match(str(version)):
        out.append(Finding("accel-version", 0,
                           "`accelVersion` %r is not semver x.y.z" % version,
                           note="AR-S08"))
    stated = re.search(r"\bVersion\s+(\d+\.\d+\.\d+)", desc)
    if version and stated and stated.group(1) != str(version):
        out.append(Finding("accel-version", 0,
                           "the description says Version %s, `accelVersion` is %s"
                           % (stated.group(1), version),
                           note="AR-S08"))
    elif version and not stated:
        out.append(Finding("accel-version", 0,
                           "`options.description` does not state `Version %s`; "
                           "that description is the catalog entry" % version,
                           note="AR-S03"))
    return out


def rule_mcpserver_in_assembly(proj: Dict[str, Any], ctx: Dict[str, Any]) -> List[Finding]:
    """An assembly containing an MCP server cannot be installed. At all.

    AR-B3, verified both ways on 1.45.0-SNAPSHOT: with a `system.mcpservers`
    resource the install dies with `groovy.lang.MissingMethodException: No
    signature of method: ... ProjectHelper.loadSchemaType ... values:
    [io.vantiq.mcp.ResourceDefinition]`, nothing is copied, and the failed
    install stays in the member's `system.catalogs.requestedEntries`. The same
    assembly without it installs cleanly. AR-F3 adds that `system.mcpservers`
    is separately rejected in `visibleResources`
    (`io.vantiq.illegal.visible.resource`).

    The verified workaround is to create the server from VAIL after install,
    which is what the MCP Server Kit does, so this is a hard error rather than
    a warning: shipping it means the consumer's install fails, not degrades.
    """
    out = []
    for field in ("resources", "visibleResources"):
        for entry in (proj.get(field) or []):
            ref = _ref(entry)
            if re.search(r"/(?:system\.)?mcpservers(?:/|$)", ref, re.I):
                out.append(Finding(
                    "mcpserver-in-assembly", 0,
                    "`%s` lists %s; an assembly containing an MCP server fails "
                    "to install (MissingMethodException in "
                    "ProjectHelper.loadSchemaType). Create it from VAIL after "
                    "install instead" % (field, ref),
                    ref, note="AR-B03"))
    return out


def rule_visible_kind(proj: Dict[str, Any], ctx: Dict[str, Any]) -> List[Finding]:
    """Only some resource types can be visible; the rest arrive hidden anyway.

    AR-F16, verified on a real install: services and documents listed in
    `visibleResources` arrive with `isHidden: false`, everything else arrives
    hidden whatever the assembly said. Listing a procedure or a source there
    does not fail - it silently does nothing, which is worse, because the
    README promises the consumer something they cannot see.
    """
    out = []
    for entry in (proj.get("visibleResources") or []):
        ref = _ref(entry)
        kind = _kind(ref)
        if kind and kind not in VISIBLE_KINDS and not re.search(
                r"/(?:system\.)?mcpservers(?:/|$)", ref, re.I):
            out.append(Finding(
                "visible-kind", 0,
                "`%s` cannot be made visible; it installs with isHidden: true "
                "whatever visibleResources says" % ref,
                ref, note="AR-F16"))
    return out


def rule_readme_visible(proj: Dict[str, Any], ctx: Dict[str, Any]) -> List[Finding]:
    """The README is the only thing a consumer reads before installing.

    ASSET_STANDARDS 3.4. A README that is not in `visibleResources` installs
    hidden (AR-F16), so the consumer cannot open the one document that tells
    them which Secret to create first - and install does not check that the
    Secret exists (AR-N13).
    """
    if not proj.get("isAssembly"):
        return []
    for entry in (proj.get("visibleResources") or []):
        if re.search(r"README", _ref(entry), re.I):
            return []
    return [Finding("readme-visible", 0,
                    "no README document in `visibleResources`; the consumer "
                    "installs with nothing to read and no way to see it",
                    note="AR-S03")]


def rule_healthcheck(proj: Dict[str, Any], ctx: Dict[str, Any]) -> List[Finding]:
    """`healthCheck()` is the only thing that can report configuration.

    ASSET_STANDARDS 3.3, and it is load-bearing because of two verified
    behaviours: install does not check that a Secret-typed value exists
    (AR-N13), and a plain `select` of a configured resource shows the AUTHOR's
    value, not the consumer's overlay (AR-F15). So neither the installer nor a
    read tells anyone whether the asset works. Only a call does.
    """
    if not proj.get("isAssembly"):
        return []
    visible_services = [_ref(e).split("/")[-1] for e in
                        (proj.get("visibleResources") or [])
                        if _kind(_ref(e)) == "services"]
    if not visible_services:
        return [Finding("healthcheck", 0,
                        "no interface service in `visibleResources`; an "
                        "assembly needs one visible service with healthCheck()",
                        note="AR-S03")]
    # ONE of them has to carry it, not all of them: the Agent Starter Kit
    # exposes StarterKit (which has healthCheck) beside TemplateAgent and
    # Orchestrator (which are the agents themselves). Demanding it on every
    # visible service flagged that asset twice for doing the right thing.
    known = [(svc, ctx["interfaces"][svc]) for svc in visible_services
             if svc in ctx["interfaces"]]
    if not known:
        return []             # not in this export; cannot judge, do not guess
    if any("healthCheck" in ops for _svc, ops in known):
        return []
    return [Finding(
        "healthcheck", 0,
        "no visible service has a healthCheck operation (%s); install does not "
        "verify Secrets exist and a select shows the author's configuration, so "
        "nothing else can report health"
        % ", ".join(svc.split(".")[-1] for svc, _ops in known),
        note="AR-S03")]


def rule_procedure_listed(proj: Dict[str, Any], ctx: Dict[str, Any]) -> List[Finding]:
    """Every procedure needs its own `resources` entry, not just its service.

    ASSET_STANDARDS 3.5. Listing the service alone installs the service with
    its interface and none of its bodies, and the consumer gets
    `io.vantiq.service.operations.implementation.missing` - the same
    service-level `vailErrors` entry this harness already reads back on write,
    now arriving in someone else's namespace.
    """
    if not proj.get("isAssembly"):
        return []
    listed = set()
    for entry in (proj.get("resources") or []):
        ref = _ref(entry)
        if _kind(ref) == "procedures":
            listed.add(ref.split("/", 2)[-1])
    out = []
    for fqn, rel in sorted(ctx["procedures"].items()):
        if fqn not in listed:
            out.append(Finding(
                "procedure-listed", 0,
                "%s is in the export but not in the assembly's `resources`; "
                "its service would install without its body" % fqn,
                rel, note="AR-S03"))
    return out


def rule_generated_listed(proj: Dict[str, Any], ctx: Dict[str, Any]) -> List[Finding]:
    """Install regenerates these, so shipping one ships a stale copy.

    AR-A04 and the RAG asset's R6: install regenerates `<Agent>.PartitionedState`, the
    `a2a_dispatchPlan` and `a2a_dispatchSkill` flows, the generated interface
    entries and the GenAI-procedure bridge procedures.

    An entry the IDE added itself carries `isGenerated: true`, and those are
    KEPT, not removed: VIA's project-files rule is that the project payload
    must round-trip, and the IDE puts the entry back on the next open. The
    first version of this rule told the asset team to delete two of them,
    which contradicted `imported-project` one rule above - that rule exists
    precisely because IDE fields have to be sent back unchanged. The evidence
    that settled it: in the consumer namespace all 13 `.js` documents carry
    `isGenerated: true` and none carries `ars_isInstalled`, including ones
    whose project never listed a `.js` at all, so service creation regenerates
    them whether they are listed or not. Nothing stale ships.

    So what is left to flag is the case the flag does not cover: a generated
    resource somebody added BY HAND, which install will overwrite with its own.
    """
    # The IDE's generated document is named exactly after its service:
    # `com.vantiq.accel.ai.Models.js` for `com.vantiq.accel.ai.Models`.
    services = set(ctx["interfaces"])
    services.update(_ref(e).split("/", 2)[-1] for e in (proj.get("resources") or [])
                    if _kind(_ref(e)) == "services")
    out = []
    for entry in (proj.get("resources") or []):
        ref = _ref(entry)
        if isinstance(entry, dict) and entry.get("isGenerated"):
            continue
        doc = re.match(r"^/documents/(.+)\.js$", ref)
        if (doc and doc.group(1) in services) or any(p.search(ref) for p in GENERATED):
            out.append(Finding(
                "generated-listed", 0,
                "`resources` lists %s by hand, with no `isGenerated: true`; "
                "install regenerates it, so the listed copy is overwritten. "
                "Entries the IDE adds itself are flagged and are kept" % ref,
                ref, note="AR-S03"))
    return out


def rule_config_property_shape(proj: Dict[str, Any], ctx: Dict[str, Any]) -> List[Finding]:
    """A configuration property the consumer cannot answer is a failed install.

    ASSET_STANDARDS 3.6: camelCase, a description, and either `required: true`
    or a `default` - never both, because a required property with a default
    reads as optional in the IDE and installs with the author's value.
    """
    out = []
    props = proj.get("configurationProperties") or {}
    for name in sorted(props):
        spec = props[name] if isinstance(props[name], dict) else {}
        if not CAMEL.match(name):
            out.append(Finding("config-shape", 0,
                               "configuration property %r is not camelCase" % name,
                               note="AR-S03"))
        if not spec.get("description"):
            out.append(Finding(
                "config-shape", 0,
                "configuration property %r has no description; it is the only "
                "thing shown at install time" % name, note="AR-S03"))
        if spec.get("required") is True and "default" in spec:
            out.append(Finding(
                "config-shape", 0,
                "configuration property %r is `required: true` AND has a "
                "default; pick one" % name,
                json.dumps(spec)[:90], note="AR-S03"))
        if spec.get("required") is not True and "default" not in spec:
            out.append(Finding(
                "config-shape", 0,
                "configuration property %r is neither required nor given a "
                "default; install leaves it unset and nothing checks" % name,
                json.dumps(spec)[:90], note="AR-N13"))
    return out


def rule_mapping_without_property(proj: Dict[str, Any], ctx: Dict[str, Any]) -> List[Finding]:
    """A mapping whose property does not exist can never be configured.

    The mapping is what carries a consumer's answer to the resource that reads
    it. One keyed on a property that is not declared is dead: nothing at
    install time can set it, and the overlay is simply never generated (AR-F7
    is the control - a saved `system.assemblyconfigs` generates one
    `system.resourceconfigs` per MAPPED target).
    """
    props = set(proj.get("configurationProperties") or {})
    out = []
    for key in sorted(proj.get("configurationMappings") or {}):
        if key not in props:
            out.append(Finding(
                "mapping-orphan", 0,
                "`configurationMappings` maps %r, which is not a declared "
                "configuration property" % key, note="AR-F07"))
    return out


def rule_secret_to_source(proj: Dict[str, Any], ctx: Dict[str, Any]) -> List[Finding]:
    """A Secret mapped straight at a source credential does not work.

    AR-N1 and AR-N2, verified through a real install: the overlay stores the
    BARE Secret name, and a typed secret field rejects it with
    `io.vantiq.sourcemgr.source.config.secret.invalid`; those fields need
    `/system.secrets/<name>`, and `@secrets(...)` fields need `@secrets(<name>)`.
    The verified fix is a `customGenerationProcedure` that builds the source
    `config` itself. An LLM's `config.apiKeySecret` is the exception: it takes
    the bare name (AR-F1, AR-F15).
    """
    props = proj.get("configurationProperties") or {}
    if proj.get("customGenerationProcedure"):
        return []
    out = []
    for key, targets in sorted((proj.get("configurationMappings") or {}).items()):
        found = props.get(key)
        spec = found if isinstance(found, dict) else {}
        if str(spec.get("type", "")).lower() != "secret":
            continue
        for target in (targets if isinstance(targets, list) else [targets]):
            if not isinstance(target, dict):
                continue
            if str(target.get("resource", "")).lower().endswith("sources"):
                out.append(Finding(
                    "secret-to-source", 0,
                    "the Secret property %r is mapped straight at a source's "
                    "%s; the overlay writes the bare name and the source "
                    "rejects it (io.vantiq.sourcemgr.source.config.secret."
                    "invalid). Build the config in a "
                    "customGenerationProcedure" % (key, target.get("property")),
                    json.dumps(target)[:90], note="AR-N01"))
    return out


RULES = [rule_imported_project, rule_accel_version, rule_mcpserver_in_assembly,
         rule_visible_kind, rule_readme_visible, rule_healthcheck,
         rule_procedure_listed, rule_generated_listed,
         rule_config_property_shape, rule_mapping_without_property,
         rule_secret_to_source]


def check_project(proj: Dict[str, Any], ctx: Optional[Dict[str, Any]] = None) -> List[Finding]:
    """Every rule against one assembly definition. Returns [Finding].

    An assembly tagged `#test` keeps every install-integrity rule and loses
    the two that are about what a consumer receives (see TEST_EXEMPT).
    """
    ctx = dict(ctx or {})
    ctx.setdefault("procedures", {})
    ctx.setdefault("interfaces", {})
    exempt = TEST_EXEMPT if TEST_TAG in _tags(proj) else ()
    out: List[Finding] = []
    for rule in RULES:
        out.extend(f for f in rule(proj, ctx) if f.rule not in exempt)
    return out


def check_asset(folder: str) -> Tuple[Optional[str], List[Finding]]:
    """One exported asset folder. Returns (project path, [Finding]).

    A folder with no project definition returns no findings: there is nothing
    to publish, so there is nothing that can fail to install.
    """
    path, proj = find_project(folder)
    if proj is None:
        return None, []
    if "__unreadable__" in proj:
        return path, [Finding("project-unreadable", 0,
                              "the project definition is not valid JSON: %s"
                              % proj["__unreadable__"], note=None)]
    ctx = {"procedures": on_disk_procedures(folder),
           "interfaces": service_interfaces(folder)}
    return path, check_project(proj, ctx)


def check_workspace(root: str) -> Dict[str, List[Finding]]:
    """Every asset folder directly under root. Returns {folder: [Finding]}."""
    out = {}
    for name in sorted(os.listdir(root)):
        folder = os.path.join(root, name)
        if not os.path.isdir(folder) or name.startswith("."):
            continue
        _path, found = check_asset(folder)
        if found:
            out[name] = found
    return out
