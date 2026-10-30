# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""The asset linter, against assemblies in export form.
"""
import io
import copy
import os
import shutil
import tempfile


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
    from .. import assetcheck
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

    # A workspace: `vq.py asset <workspace>` lints every assembly in it. One is
    # clean, read entirely from disk - its interface from services/*.json, its
    # procedures from procedures/ - and one exposes a service whose exported
    # interface has no healthCheck. Folders without an assembly are passed
    # over, and so are hidden ones.
    import contextlib
    import json
    from .. import cli
    ws = tempfile.mkdtemp()
    try:
        def export(folder, project, services, procedures=()):
            for sub in ("projects", "services"):
                os.makedirs(os.path.join(ws, folder, sub), exist_ok=True)
            io.open(os.path.join(ws, folder, "projects", folder + ".json"), "w",
                    encoding="utf-8").write(json.dumps(project))
            for svc, ops in services.items():
                io.open(os.path.join(ws, folder, "services", svc + ".json"), "w",
                        encoding="utf-8").write(json.dumps(
                            {"name": svc, "interface": [{"name": o} for o in ops]}))
            for rel in procedures:
                path = os.path.join(ws, folder, *rel.split("/"))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                io.open(path, "w", encoding="utf-8").write("return 1\n")

        export("thing", clean, {"com.vantiq.accel.demo.Thing": ["healthCheck", "doThing"]},
               ["procedures/com/vantiq/accel/demo/Thing_healthCheck.vail"])
        other = copy.deepcopy(clean)
        other["name"] = "com.vantiq.accel.demo.Other"
        other["resources"] = [{"resourceReference": "/services/com.vantiq.accel.demo.Other"},
                              {"resourceReference":
                               "/documents/com/vantiq/accel/demo/Other/README.md"}]
        other["visibleResources"] = [
            {"resourceReference": "/services/com.vantiq.accel.demo.Other"},
            {"resourceReference": "/documents/com/vantiq/accel/demo/Other/README.md"}]
        other.pop("configurationProperties")
        other.pop("configurationMappings")
        export("other", other, {"com.vantiq.accel.demo.Other": ["run"]})
        os.makedirs(os.path.join(ws, "docs", "documents"))
        # Hidden, and with a finding of its own, so reading it would show.
        export(".hidden", other, {"com.vantiq.accel.demo.Other": ["run"]})

        found = assetcheck.check_workspace(ws)
        yield ("a workspace: the clean assembly is clean, read from disk alone (%s)"
               % sorted(found), sorted(found) == ["other"])
        rules = dict((f.rule, f.message) for f in found.get("other", []))
        yield ("and the one whose exported service has no healthCheck is flagged, by name",
               "healthcheck" in rules and "Other" in rules["healthcheck"])
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            code = cli.main(["asset", ws])
        yield ("`asset <workspace>` counts the assemblies it checked, not every folder",
               code == 1 and "2 assemblies checked" in buf.getvalue())
    finally:
        shutil.rmtree(ws, ignore_errors=True)
