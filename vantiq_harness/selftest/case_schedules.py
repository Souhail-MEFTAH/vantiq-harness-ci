# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Scheduled events and the ops report.
"""
import io


def ops_cases():
    """PS-14, PS-15, PS-16 and NR-38, all on scheduledevents."""
    from ..opscheck import scheduled_faults, service_schedule_faults, dead_schedules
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

        select_all = select

    events =[{"name": "tick", "topic": "/demo/eda/simTick"},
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
    from .. import cli, opscheck
    from ..client import VantiqError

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

        select_all = select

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

    # What runs whether or not anyone is there, as the report prints it.
    class _Scheduled(_Server):
        def __init__(self, tables, refuse=()):
            _Server.__init__(self)
            self.tables, self.refuse = tables, refuse

        def select_all(self, resource, **kw):
            if resource in self.refuse:
                raise VantiqError("select %s -> 403: not allowed" % resource)
            return self.tables.get(resource, [])

    tables = {
        "scheduledevents": [
            {"name": "tick", "interval": 5000, "topic": "/demo/eda/simTick", "isActive": True},
            {"name": "orphan", "interval": 500, "topic": "/demo/eda/nobody", "isActive": True}],
        "rules": [{"name": "onTick",
                   "source": 'RULE onTick\nWHEN EVENT OCCURS ON "/topics/demo/eda/simTick"'}]}
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        opscheck.report(None, "com.acme", ["Svc.getState"], nodes=3,
                        client=_Scheduled(tables))
    said = buf.getvalue()
    out.append(("the report lists each scheduled event and what it costs a day, per node",
                "tick" in said and "51,840/day" in said and "once PER CLUSTER NODE" in said))
    out.append(("with each fault under the event that has it",
                "below the 1000ms floor" in said.split("orphan", 1)[-1]))
    out.append(("and the events firing into a topic nothing subscribes to",
                "firing into a topic nothing subscribes to" in said
                and "/demo/eda/nobody" in said.split("nothing subscribes to", 1)[-1]
                and "/demo/eda/simTick" not in said.split("nothing subscribes to", 1)[-1]))
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        opscheck.report(None, "com.acme", ["Svc.getState"],
                        client=_Scheduled(tables, refuse=("scheduledevents",)))
    out.append(("scheduled events it cannot read are said to be unread, not absent",
                "could not read scheduledevents" in buf.getvalue()
                and "none in this namespace" not in buf.getvalue()))
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        opscheck.report(None, "com.acme", ["Svc.getState"],
                        client=_Scheduled(tables, refuse=("rules",)))
    out.append(("and rules it cannot read leave subscribers unchecked, not every event dead",
                "could not cross-check subscribers" in buf.getvalue()
                and "firing into a topic nothing subscribes to" not in buf.getvalue()))
    return out
