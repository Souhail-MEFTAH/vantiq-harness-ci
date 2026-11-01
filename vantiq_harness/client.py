# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""A Vantiq client that refuses to mistake acknowledgement for success.

The platform's failure signature is uniform: the write returns HTTP 200 and
something is broken somewhere else, or later. Everything here exists to replace
that 200 with a real answer.

Among the things this encodes, each of which cost time to learn:

  * An error can arrive INSIDE a success envelope, shaped like a result set.
    `[{"code": ..., "message": ...}]` is not one row. Counting it as data was
    reported as fact twice in one session, once as "1 RolePermission row" and
    once as "the type exists".

  * Document CONTENT is at /docs/<name>. /api/v1/resources/documents/<name>
    returns the metadata record, which looks plausible enough to be mistaken for
    the file.

  * A procedure's body is `script`, not `source`. Reading the wrong field
    downloaded 129 procedures and 0 characters, silently.

  * A procedure's `name` is the SHORT name; the package lives in `serviceName`.
    Filtering on `name.startswith(package)` found 1 procedure of 129. But only
    in a service: a procedure in none has an empty `serviceName` and its FULL
    name in `name`, so filtering on `serviceName` alone misses it instead.

  * One select returns at most `limit` rows and says nothing about the rest,
    so whole resources are read in pages (select_all).
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import __version__

Row = Dict[str, Any]            # one record, as the server returned it
Connection = Dict[str, Any]     # where a token came from, and the token

# The network modules - http.client, ssl, urllib.request - are imported where a
# request is made. The Stop hook runs at the end of every turn and usually has
# nothing to read; importing them cost it most of its 0.26 s.

# A kept connection idle longer than this is reopened before a WRITE. A GET on a
# connection the server has closed is sent again; a write never is, because the
# server may already have applied it.
IDLE_REUSE = 15             # seconds
POOL_SIZE = 8               # open connections kept per client, one per thread

# Rows per request when reading a whole resource. The server allows 10,000.
PAGE = 1000


class VantiqError(RuntimeError):
    """A request the platform refused, or one this client refused to send
    because it matches a recorded trap.
    """


# Every Vantiq host serves its VIA MCP server at this path. It is the connection
# Claude Code builds through, and so the one this harness reads back through.
VIA_PATH = "io.vantiq.via.mcpServer"

_ENV_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _load_json(path: str) -> Any:
    """The parsed file, or None when it does not exist."""
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except ValueError as exc:
        raise VantiqError("could not parse %s: %s" % (path, exc))


def _same_dir(a: str, b: str) -> bool:
    """True when two paths name the same directory.

    Claude Code keys local-scope servers in ~/.claude.json by the absolute path
    of the folder it was started in, written with backslashes on Windows. A
    project passed as `.`, or with forward slashes, or with a trailing
    separator, has to be normalised first or its local-scope connection is
    invisible.
    """
    def norm(p: str) -> str:
        return os.path.normcase(os.path.abspath(p)).replace("\\", "/").rstrip("/")
    return norm(a) == norm(b)


def _expand(value: str, env: Mapping[str, str], where: str) -> str:
    """`${VAR}` and `${VAR:-default}`, expanded the way Claude Code expands them.

    A `.mcp.json` committed to a shared repository should not carry a token,
    and `"Authorization": "Bearer ${VANTIQ_TOKEN}"` is how that is avoided.
    Without this the harness would send the literal text `${VANTIQ_TOKEN}` as
    the token, and report a 401 against a connection Claude Code is using
    successfully in the same folder. An unset variable with no default is an
    error here, as it is in Claude Code, rather than an empty token.
    """
    def sub(m: re.Match[str]) -> str:
        name, default = m.group(1), m.group(2)
        if name in env:
            return env[name]
        if default is not None:
            return default
        raise VantiqError("%s uses ${%s}, which is not set in this environment"
                          % (where, name))
    return _ENV_VAR.sub(sub, value)


def _pick_vantiq(servers: Any) -> Optional[Tuple[str, Dict[str, Any]]]:
    """(name, entry) for the Vantiq connection in one scope's servers, or None.

    Most certain first: an entry whose URL is the VIA server; an entry named
    `vantiq`, the conventional key; then any other HTTP entry naming Vantiq,
    but only if it carries a token. That last condition is not fussiness. The
    Vantiq Claude Code plugin adds servers of its own (`vantiq-help`,
    `vantiq-agentic`), and a documentation server with no credential must not
    stand in front of the VIA connection one scope further down. An entry with
    no URL is a local process, not a host anything can be read back from.
    """
    ranked = []
    for name, entry in (servers or {}).items():
        if not isinstance(entry, dict) or not entry.get("url"):
            continue
        url = entry["url"]
        has_token = bool((entry.get("headers") or {}).get("Authorization"))
        if VIA_PATH in url:
            rank = 0
        elif name == "vantiq":
            rank = 1
        elif has_token and ("vantiq" in url.lower() or "vantiq" in name.lower()):
            rank = 2
        else:
            continue
        ranked.append((rank, name, entry))
    if not ranked:
        return None
    ranked.sort(key=lambda r: (r[0], r[1]))
    return ranked[0][1], ranked[0][2]


def _scopes(project: str, home: str) -> List[Tuple[str, Any, str]]:
    """[(scope, servers, origin)] in Claude Code's precedence, most specific first."""
    user_file = os.path.join(home, ".claude.json")
    project_file = os.path.join(project, ".mcp.json")
    user_cfg = _load_json(user_file) or {}
    project_cfg = _load_json(project_file) or {}
    local_servers = None
    for key, entry in (user_cfg.get("projects") or {}).items():
        if _same_dir(key, project):
            local_servers = (entry or {}).get("mcpServers")
            break
    return [("local", local_servers, user_file),
            ("project", project_cfg.get("mcpServers"), project_file),
            ("user", user_cfg.get("mcpServers"), user_file)]


def _connect(scope: str, name: str, entry: Dict[str, Any], origin: str,
             env: Mapping[str, str]) -> Connection:
    """A usable connection from one config entry, or VantiqError saying why not."""
    where = "the Vantiq connection '%s' (%s scope, %s)" % (name, scope, origin)
    auth = (entry.get("headers") or {}).get("Authorization")
    if not auth:
        raise VantiqError(
            "%s has no Authorization header, so there is no token for the harness "
            "to read back with. Add one to that connection; in a shared .mcp.json, "
            "`Bearer ${VANTIQ_TOKEN}` keeps the token itself out of the repository."
            % where)
    token = _expand(auth, env, where).split(None, 1)[-1].strip()
    parts = urllib.parse.urlsplit(_expand(entry["url"], env, where))
    if not parts.scheme or not parts.netloc:
        raise VantiqError("%s has no usable url" % where)
    return {"server": "%s://%s" % (parts.scheme, parts.netloc), "token": token,
            "scope": scope, "name": name, "origin": origin, "host": parts.netloc,
            "others": []}


def find_connection(project: Optional[str] = None, home: Optional[str] = None,
                    env: Optional[Mapping[str, str]] = None) -> Connection:
    """The Vantiq VIA connection Claude Code uses in `project`, found the same way.

    Claude Code can hold that connection at three scopes, and they are read here
    in its own order of precedence, most specific first:

      local    ~/.claude.json, under the project's path   `claude mcp add`
      project  <project>/.mcp.json                        shared in the repo
      user     ~/.claude.json, top level                  `claude mcp add --scope user`

    An earlier version read only the project `.mcp.json`. Every Vantiq project
    on the machine it was built on happened to be set up that way, but VIA is
    just as readily added at user scope, and for anyone set up like that every
    command stopped at "this is not a Vantiq project folder" - while Claude Code
    was talking to VIA perfectly well in the same folder.

    Returns server, token, scope, name, origin and host, plus `others`: the
    Vantiq connections found at lower-precedence scopes. Claude Code loads
    those too when their names differ, and writes land in whatever namespace
    the token belongs to (DM-21, NR-51), so describe_connection() says so when
    one points at a different host.

    The token never appears in an exception message, in `others`, or in
    describe_connection().
    """
    project = os.path.abspath(project or os.getcwd())
    home = home or os.path.expanduser("~")
    env = os.environ if env is None else env

    scopes = _scopes(project, home)
    found = []
    for scope, servers, origin in scopes:
        pick = _pick_vantiq(servers)
        if pick:
            found.append((scope, pick[0], pick[1], origin))
    if not found:
        raise VantiqError(
            "no Vantiq VIA connection for %s. Looked where Claude Code looks: "
            "local scope in %s, the project's %s, and user scope in %s. Connect "
            "Claude Code to VIA first: https://<your-vantiq-host>/mcp/%s"
            % (project, scopes[0][2], scopes[1][2], scopes[2][2], VIA_PATH))

    scope, name, entry, origin = found[0]
    conn = _connect(scope, name, entry, origin, env)
    conn["others"] = [{"scope": s, "name": n,
                       "host": urllib.parse.urlsplit(e["url"]).netloc}
                      for s, n, e, _o in found[1:]]
    return conn


def find_connection_named(name: str, project: Optional[str] = None,
                          home: Optional[str] = None,
                          env: Optional[Mapping[str, str]] = None) -> Connection:
    """The connection Claude Code knows by `name`, from its most specific scope.

    A hook knows exactly which server Claude wrote through - it is in the tool
    name, mcp__<server>__<tool> - so it reads back through that one rather than
    through whichever Vantiq connection find_connection() would prefer. The two
    differ precisely when a folder loads two Vantiq connections to different
    hosts, which is the case where reading back through the wrong one reports a
    clean result from a namespace nothing was written to.
    """
    project = os.path.abspath(project or os.getcwd())
    home = home or os.path.expanduser("~")
    env = os.environ if env is None else env
    for scope, servers, origin in _scopes(project, home):
        entry = (servers or {}).get(name)
        if isinstance(entry, dict) and entry.get("url"):
            return _connect(scope, name, entry, origin, env)
    raise VantiqError("no MCP connection named '%s' for %s at local, project or "
                      "user scope" % (name, project))


def vantiq_connection_names(project: Optional[str] = None,
                            home: Optional[str] = None) -> List[str]:
    """Every server name, at any scope, that counts as a Vantiq connection here."""
    project = os.path.abspath(project or os.getcwd())
    home = home or os.path.expanduser("~")
    names = set()
    for _scope, servers, _origin in _scopes(project, home):
        for n, e in (servers or {}).items():
            if _pick_vantiq({n: e}):
                names.add(n)
    return sorted(names)


def describe_connection(conn: Connection) -> str:
    """Which VIA connection is in use, for printing. Never includes the token.

    Adds a note for each other Vantiq connection Claude Code will also load in
    this folder - a different name at a lower scope - that points at a
    different host, because a clean result read from one namespace says nothing
    about the namespace Claude is actually writing to.
    """
    lines = ["VIA connection '%s' (%s scope) -> %s"
             % (conn["name"], conn["scope"], conn["host"])]
    for o in conn.get("others") or []:
        if o["name"] != conn["name"] and o["host"] != conn["host"]:
            lines.append("  note: Claude Code also loads '%s' (%s scope) -> %s "
                         "in this folder; make sure Claude is writing through "
                         "the one above." % (o["name"], o["scope"], o["host"]))
    return "\n".join(lines)


def namespace_line(client: Client) -> str:
    """Which namespace a command reads, as the server says, for its banner.

    The host alone is not enough. A live run named only test.vantiq.com, and the
    token turned out to read the consumer namespace of an author/consumer pair,
    where the installed copies live - nothing on screen said so.
    """
    try:
        return "  namespace %s (read off the server: the token decides it)" % client.namespace()
    except VantiqError as exc:
        return "  namespace could not be determined: %s" % exc


def build_line(client: Client) -> str:
    """Which Vantiq build a command talks to, for its banner.

    A report that does not say which build it was made against cannot be
    compared with the next one, and most recorded learnings name no version.
    """
    b = client.build()
    if not b:
        return "  Vantiq build could not be determined"
    commit = str(b.get("buildCommit") or "")[:7]
    return "  Vantiq %s%s%s" % (b.get("buildVersion"), (", commit %s" % commit) if commit else "",
                                (", built %s" % b["buildDate"]) if b.get("buildDate") else "")


def creds_from_mcp(repo: Optional[str]) -> Tuple[str, str]:
    """(server, token) for `repo`, via find_connection. Kept for existing scripts."""
    conn = find_connection(repo)
    return conn["server"], conn["token"]


def looks_like_error(body: Any) -> bool:
    """True when a 200 body is actually an error.

    Vantiq returns errors as a LIST of {code, message} objects, which has the
    same shape as a result set of one row. Anything that treats a response as
    data without this check will eventually count an error as a record.
    """
    if isinstance(body, dict):
        return "code" in body and "message" in body
    if isinstance(body, list) and len(body) >= 1 and isinstance(body[0], dict):
        return "code" in body[0] and "message" in body[0]
    return False


def is_not_found(status: int, body: Any) -> bool:
    """Missing resources answer 400 with a code, not 404.

    NR-33, verified live on 1.44.1 against `GET .../mcpservers/<missing>` and
    `.../documents/<missing>/content`: "Not-found is HTTP 400, not 404, with
    code `io.vantiq.resource.not.found` - the script checks the error code, not
    the status." A `status == 404` branch never runs, so "does it exist?" comes
    out as "it exists", or as an unhandled error.
    """
    if status == 404:
        return True
    rows = body if isinstance(body, list) else [body]
    return any(isinstance(r, dict) and r.get("code") == "io.vantiq.resource.not.found"
               for r in rows)


# Fields the server owns. Echoing them back on a PUT is rejected, and the
# rejection names Mongo rather than the field you added.
#
# NR-36, cost hours, hit three times before the pattern was recognised and then
# again months later by a migration script doing a full-record PUT:
#
#     WriteError{code=66, message='Performing an update on the path '_id' would
#     modify the immutable field '_id''}
#
# `_id` is the one Mongo refuses outright. The rest are audit fields and
# compiler OUTPUT - echoing a stale `vailErrors` or `currentState` back at the
# platform is at best meaningless and at worst overwrites what it just computed.
SERVER_MANAGED = (
    "_id",
    "ars_version", "ars_createdAt", "ars_createdBy", "ars_modifiedAt",
    "ars_modifiedBy", "ars_namespace", "ars_relationships",
    "compilerOCC", "currentState", "resourceBinding", "vailErrors",
)


def strip_server_fields(record: Dict[str, Any]) -> Dict[str, Any]:
    """A copy of `record` safe to PUT back. See SERVER_MANAGED.

    The GET-change-one-field-PUT round trip is the single most common way to
    edit a Vantiq resource, and it does not work on the record you were given.
    """
    return dict((k, v) for k, v in record.items() if k not in SERVER_MANAGED)


# Resource paths that look right and are not. Checked on every call, because
# each of these returns something plausible rather than an obvious refusal.
def _path_trap(path: str, method: str = "GET") -> Optional[str]:
    """The reason `path` is wrong, or None."""
    p = path.strip("/").split("?")[0]
    head = p.split("/")[0]
    # NR-30. The namespace listing labels these under `system`, so writing the
    # prefix is the obvious move; the server adds its own and the error names a
    # resource nobody asked for:
    #   "The resource system.system.genaiflows is not recognized as a Vantiq
    #    system resource" (HTTP 500)
    #   "The resource system.system.secrets is not recognized ... Either correct
    #    resource name or adjust access URI/prefix."
    if head.startswith("system."):
        return ("system resource paths take no `system.` prefix; the server adds "
                "it and reports `system.%s`. Use `%s`." % (head, head[7:]))
    # DM-16. `types/<T>` is the type DEFINITION resource. Instances of a custom
    # type live at `custom/<T>`, and the wrong one 400s.
    #
    # Only on POST, which is the instance INSERT that DM-16 describes. Every
    # other verb on `types/<T>` addresses the definition and is exactly right:
    # GET reads a schema, PUT updates it, DELETE removes the type. An earlier
    # version trapped every write verb, and would have refused a legitimate
    # schema update or type deletion with advice about instances - the guard
    # crying wolf on the write path, which is where it costs most.
    parts = p.split("/")
    if (method == "POST"
            and len(parts) >= 2 and parts[0] == "types" and parts[1] not in ("", "@")):
        return ("`types/%s` is the type DEFINITION; instances of a custom type "
                "insert at `custom/%s`." % (parts[1], parts[1]))
    # NR-35, and already encoded in Client.document(). The documented content
    # sub-resource 400s with io.vantiq.resource.not.found even for a document
    # that exists, on 1.44.1.
    if parts[0] == "documents" and parts[-1] == "content":
        return ("`documents/<name>/content` 400s even for a document that "
                "exists; the served bytes are at `<server>/docs/<name>`.")
    return None


def body_trap(resource: str, body: Any) -> Optional[str]:
    """The reason this create or update body is wrong, or None.

    NC-11: `system.projects` has no `description`, unlike most resources, and
    the failure cascades. "The property: system.projects.description is not
    defined." was followed by five "The requested instance
    ('{name=<ProjectName>}') of the projects resource could not be found."
    errors on the dependent attach calls - one root cause reported as five
    failures somewhere else.

    Deliberately NOT here: NC-06, a Visual Event Handler's package must be a
    compound name. The error is real - "The package name 'TemperatureMonitor'
    is a simple name.  Packages must be compound names with at least one
    package separator ('.')." - but the entry does not record the create BODY,
    so which field carries the package would be a guess. A guard in raw() that
    guesses a field refuses valid writes whose package lives in a field it did
    not guess, `boundService` among them (NR-25). It was written, then
    withdrawn before release, and stays a convention in NOTES.md until someone
    records the body that failed.
    """
    if not isinstance(body, dict):
        return None
    head = resource.strip("/").split("/")[0]
    if head == "projects" and "description" in body:
        return ("`system.projects` defines no `description` property; the create "
                "is rejected and every later step that attaches to this project "
                "then reports the project missing.")
    # NR-29: "The property: system.secrets.value is not defined." The field is
    # `secret`, and a read returns the metadata only.
    if head == "secrets" and "value" in body:
        return ("a Secret's value goes in `secret`, not `value`, which "
                "`system.secrets` does not define; reads never return it.")
    if head == "types":
        return _type_trap(body)
    return None


TYPE_ROLES = ("standard", "schema")


def _type_trap(body: Dict[str, Any]) -> Optional[str]:
    """SC-A05, from the Supply Chain demo's platform notes.

    There is no `entity` role, and `io.vantiq.modelmgr.type.role.unknown`
    arrives only on the write. `indexes[].keys` is a list of field names: a
    `{field: direction}` map is accepted and then does nothing useful, which
    is the worse of the two. 225 type definitions across the demos and assets
    use only these two roles, and a list for every one of their 360 indexes.
    """
    role = body.get("role")
    if role is not None and role not in TYPE_ROLES:
        return ("a type's `role` is `standard` or `schema`; %r is refused with "
                "io.vantiq.modelmgr.type.role.unknown." % (role,))
    for index in body.get("indexes") or []:
        if isinstance(index, dict) and isinstance(index.get("keys"), dict):
            return ("an index's `keys` is a list of field names; the map %s is "
                    "accepted and does not index anything useful. Write %s."
                    % (json.dumps(index["keys"]), json.dumps(list(index["keys"]))))
    return None


def _modal(values: Iterable[Optional[str]]) -> Optional[str]:
    """The most common non-empty value, or None.

    Used to infer the owning namespace from a listing without spending a round
    trip, on the reasoning that your own package's procedures are overwhelmingly
    yours and the inherited ones are the minority. When that is not true - a
    package with more inherited procedures than its own - this infers the wrong
    one, so `Client.namespace()` is the answer that is actually read back from
    the server, and it wins when it has been called.
    """
    counts: Dict[str, int] = {}
    for v in values:
        if v:
            counts[v] = counts.get(v, 0) + 1
    if not counts:
        return None
    return max(counts.items(), key=lambda kv: kv[1])[0]


def _open(parts: urllib.parse.SplitResult, timeout: float) -> Any:
    """A new connection to the host in `parts`, verified as urllib verified it."""
    import http.client
    if not parts.hostname:
        raise VantiqError("the server address %r has no host" % parts.geturl())
    if parts.scheme == "https":
        import ssl
        return http.client.HTTPSConnection(parts.hostname, parts.port, timeout=timeout,
                                           context=ssl.create_default_context())
    return http.client.HTTPConnection(parts.hostname, parts.port, timeout=timeout)


def _dropped(conn: Any) -> bool:
    """True when a kept connection can no longer be used as it is.

    An idle connection the server has closed reads as ready: its end-of-file
    is waiting. Sending on it would fail, and a write that fails there cannot
    be retried. A false alarm costs only a new connection.
    """
    import select
    sock = getattr(conn, "sock", None)
    if sock is None:
        return True
    try:
        return bool(select.select([sock], [], [], 0)[0])
    except (OSError, ValueError):
        return True


def belongs(name: Optional[str], package: str) -> bool:
    """True when `name` is `package` or something inside it - not a sibling
    whose name merely starts the same way (`com.acme` is not `com.acmecorp`)."""
    if not name:
        return False
    return name == package or name.startswith(package + ".")


def procedure_fqn(row: Row) -> str:
    """A procedure row's full name.

    In a service, `name` is the short name and the service is in
    `serviceName`. In no service, `serviceName` is empty and `name` is the full
    name, package included - a procedure written through VIA with a `package`
    line and no service came back `serviceName: null`, `name:
    com.vantiq.harness.scratch.hookTrialOk`. A filter on `serviceName` alone
    never sees those.
    """
    svc = row.get("serviceName")
    return "%s.%s" % (svc, row.get("name")) if svc else (row.get("name") or "")


def in_package(package: str) -> Dict[str, Any]:
    """The server-side filter for the procedures in `package`: in one of its
    services, or in no service with the package in the name."""
    esc = re.escape(package)
    return {"$or": [{"serviceName": {"$regex": "^%s(\\.|$)" % esc}},
                    {"serviceName": None, "name": {"$regex": "^%s\\." % esc}}]}


def named_in(package: str) -> Dict[str, Any]:
    """The server-side filter for resources whose `name` is in `package`."""
    return {"name": {"$regex": "^%s(\\.|$)" % re.escape(package)}}


def error_text(body: Any) -> str:
    """The `code: message` pairs of a Vantiq error body, joined for display."""
    rows = body if isinstance(body, list) else [body]
    return "; ".join("%s: %s" % (r.get("code"), r.get("message"))
                     for r in rows if isinstance(r, dict))


class Client(object):
    """REST client for one Vantiq namespace, on the VIA connection Claude Code uses.

    Given no token, it reads the connection from Claude Code's MCP
    configuration for `repo` - local, project or user scope - and
    `connection` records which one, without the token, so a caller can say
    which namespace it is about to touch.
    """
    def __init__(self, repo: Optional[str] = None, server: Optional[str] = None,
                 token: Optional[str] = None, timeout: float = 180) -> None:
        # `connection` describes where the credentials came from, without the
        # token, so callers can say which namespace they are about to touch.
        self.connection: Optional[Connection] = None
        if token is None:
            conn = find_connection(repo)
            server, token = conn["server"], conn["token"]
            self.connection = dict((k, v) for k, v in conn.items() if k != "token")
        if not server:
            raise VantiqError("a token needs the server it belongs to")
        self.server: str = server
        self._token: str = token
        self.timeout = timeout
        self._namespace: Optional[str] = None
        self._build: Optional[Dict[str, Any]] = None
        self._idle: List[Tuple[Any, float]] = []    # (connection, when it was last used)
        self._lock: Any = None                      # a threading.Lock, made on first use
        self._proxied: Optional[bool] = None

    # ---------------------------------------------------------------- raw ---
    def raw(self, method: str, path: str, body: Any = None,
            query: Optional[Mapping[str, Any]] = None, api: bool = True) -> Tuple[int, Any]:
        """One request. Returns (status, body), the body parsed as JSON when it is.

        Refuses before sending a path, or a POST or PUT body, that matches a
        recorded trap (see _path_trap and body_trap), raising VantiqError.

        A failure to get any answer - a refused connection, a timeout - is status
        0. A timeout usually means a write LANDED: the caller must re-read before
        retrying, or it will double-apply.
        """
        if api:
            trap = _path_trap(path, method)
            if trap:
                raise VantiqError("%s %s: %s" % (method, path, trap))
            # PUT too: a type's indexes are as wrong in an update as in a create.
            if method in ("POST", "PUT"):
                trap = body_trap(path, body)
                if trap:
                    raise VantiqError("%s %s: %s" % (method, path, trap))
        url = self.server + ("/api/v1/resources/" if api else "/") + path.lstrip("/")
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Authorization": "Bearer " + self._token,
                   "User-Agent": "vantiq-harness/" + __version__}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if self._through_proxy(url):
            status, raw = self._send_urllib(method, url, data, headers)
        else:
            status, raw = self._send_kept(method, url, data, headers)
            if status in (301, 302, 303, 307, 308) and method == "GET":
                # urllib followed redirects; a kept connection does not. A GET
                # is safe to send again the old way.
                status, raw = self._send_urllib(method, url, data, headers)
        if status == 0 or isinstance(raw, str):
            return status, raw
        if not raw.strip():
            return status, None
        try:
            return status, json.loads(raw)
        except ValueError:
            return status, raw.decode("utf-8", "replace")

    def close(self) -> None:
        """Close the connections this client keeps open."""
        while self._idle:
            self._idle.pop()[0].close()

    def _through_proxy(self, url: str) -> bool:
        """True when the system routes this host through a proxy.

        Those requests go through urllib, as every request did before, so a
        proxy - from the environment or, on Windows, the registry - is honoured
        exactly as it was. Decided once per client.
        """
        if self._proxied is None:
            import urllib.request
            parts = urllib.parse.urlsplit(url)
            self._proxied = bool(urllib.request.getproxies().get(parts.scheme)) \
                and not urllib.request.proxy_bypass(parts.hostname or "")
        return bool(self._proxied)

    def _send_urllib(self, method: str, url: str, data: Optional[bytes],
                     headers: Dict[str, str]) -> Tuple[int, Any]:
        """(status, body bytes) through urllib: the proxy path, and redirects."""
        import urllib.error
        import urllib.request
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
        except urllib.error.URLError as exc:
            return 0, str(exc)

    def _send_kept(self, method: str, url: str, data: Optional[bytes],
                   headers: Dict[str, str]) -> Tuple[int, Any]:
        """(status, body bytes) over a kept connection.

        A new HTTPS connection to test.vantiq.com took 840 ms a request; one kept
        open, 230 ms. The hooks read up to dozens of resources a run, so they
        were spending most of their time opening connections.
        """
        import http.client
        parts = urllib.parse.urlsplit(url)
        target = parts.path + ("?" + parts.query if parts.query else "")
        for attempt in (1, 2):
            conn, reused = self._take(parts, method)
            try:
                conn.request(method, target, body=data, headers=headers)
                resp = conn.getresponse()
                raw = resp.read()
            except TimeoutError:        # socket.timeout too, since 3.10
                conn.close()
                return 0, "timed out: no answer in %ss" % self.timeout
            except (OSError, http.client.HTTPException) as exc:
                conn.close()
                if reused and method == "GET" and attempt == 1:
                    continue        # the server had closed it; only a read is safe to resend
                return 0, "%s: %s" % (type(exc).__name__, exc)
            self._give(conn, resp)
            return resp.status, raw
        return 0, "no answer"       # not reached: the second attempt always returns

    def _take(self, parts: urllib.parse.SplitResult, method: str) -> Tuple[Any, bool]:
        """(connection, reused): a kept one if it is still usable, else a new one."""
        import threading
        if self._lock is None:
            self._lock = threading.Lock()
        with self._lock:
            while self._idle:
                conn, last = self._idle.pop()
                old = method != "GET" and time.monotonic() - last > IDLE_REUSE
                if old or _dropped(conn):
                    conn.close()
                    continue
                return conn, True
        return _open(parts, self.timeout), False

    def _give(self, conn: Any, resp: Any) -> None:
        if resp.will_close:
            conn.close()
            return
        with self._lock:
            if len(self._idle) < POOL_SIZE:
                self._idle.append((conn, time.monotonic()))
                return
        conn.close()

    def call(self, method: str, path: str, body: Any = None,
             query: Optional[Mapping[str, Any]] = None, api: bool = True) -> Tuple[int, Any]:
        """raw(), with an error inside a 200 raised rather than returned."""
        status, body_out = self.raw(method, path, body, query, api)
        if status == 200 and looks_like_error(body_out):
            raise VantiqError("%s %s -> 200 carrying an error: %s"
                              % (method, path, error_text(body_out)))
        return status, body_out

    # -------------------------------------------------------------- reads ---
    def select(self, resource: str, where: Optional[Dict[str, Any]] = None,
               props: Optional[Sequence[str]] = None,
               limit: Optional[int] = None) -> List[Row]:
        """Rows of `resource` matching `where`, limited to `props` if given.

        Raises VantiqError on any status but 200, so an empty list always means
        nothing matched, never that the query failed.
        """
        q: Dict[str, Any] = {}
        if where:
            q["where"] = json.dumps(where)
        if props:
            q["props"] = json.dumps(props)
        if limit:
            q["limit"] = limit
        status, body = self.call("GET", resource, query=q or None)
        if status != 200:
            raise VantiqError("select %s -> %s: %s" % (resource, status,
                                                       json.dumps(body)[:300]))
        return body if isinstance(body, list) else []

    def select_all(self, resource: str, where: Optional[Dict[str, Any]] = None,
                   props: Optional[Sequence[str]] = None, page: int = PAGE) -> List[Row]:
        """EVERY row of `resource` matching `where`, however many there are.

        One select returns at most `limit` rows and says nothing about the rest.
        The harness read whole namespaces in one select capped at 2,000
        procedures and 500 services, then filtered to the package: in a
        namespace with more, the rest were never read, and the answer was still
        "clean". This reads in pages ordered by `_id`, each starting after the
        last. The server has no `skip` - it answers HTTP 400 - so the page
        boundary is a key.
        """
        if props and "_id" not in props:
            props = list(props) + ["_id"]       # the page boundary
        out, last = [], None
        while True:
            w = dict(where or {})
            if last is not None:
                w["_id"] = {"$gt": last}
            q: Dict[str, Any] = {"sort": json.dumps({"_id": 1}), "limit": page}
            if w:
                q["where"] = json.dumps(w)
            if props:
                q["props"] = json.dumps(props)
            status, body = self.call("GET", resource, query=q)
            if status != 200:
                raise VantiqError("select %s -> %s: %s" % (resource, status,
                                                           json.dumps(body)[:300]))
            rows = body if isinstance(body, list) else []
            out.extend(rows)
            if len(rows) < page:
                return out
            last = rows[-1].get("_id")
            if last is None:
                raise VantiqError("select %s: a full page came back without `_id`, so the "
                                  "rest cannot be read; refusing to call %d rows all of "
                                  "them" % (resource, len(out)))

    def execute(self, fqn: str, params: Optional[Dict[str, Any]] = None) -> Any:
        """Run a procedure by fully-qualified name and return its result.

        Raises VantiqError on any status but 200.
        """
        status, body = self.call("POST", "procedures/" + fqn, params or {})
        if status != 200:
            raise VantiqError("%s -> %s: %s" % (fqn, status, json.dumps(body)[:600]))
        return body

    def document(self, name: str) -> str:
        """The SERVED bytes. Note /docs/, not the resources path."""
        status, body = self.raw("GET", "docs/" + name.lstrip("/"), api=False)
        if status != 200:
            raise VantiqError("document %s -> %s" % (name, status))
        return body if isinstance(body, str) else json.dumps(body)

    def procedures(self, package: str, hand_written_only: bool = True) -> Dict[str, str]:
        """Every procedure in a package, with its body.

        `name` is the short name and the package is in `serviceName`, so the
        filter is on serviceName. Getting that wrong finds almost nothing and
        reports it as a clean sweep.

        `ars_createdBy == "system"` marks procedures the PLATFORM generated:
        collaboration machinery, A2A dispatch, activity-pattern handlers. In one
        project 451 of 527 procedures were system-generated. Linting them is
        pure noise, because nobody wrote them and nobody can edit them, and it
        was 22 of the first 46 findings against unseen namespaces.

        `ars_namespace` is the second filter and it matters more for WRITES than
        for reads. NR-48: this listing returns system-owned and INHERITED
        records alongside your own, and a sweep that re-POSTed everything it
        returned - to force a recompile after a platform upgrade - materialised
        a local copy of every one. The count afterwards was 522 new procedures
        plus 5 rules, under services the project had never defined
        (ActivityPattern 65, Broker 61, Deployment 64, Test 35, Utils 21).
        Cleanup deleted 437 of them, each checked against a surviving original
        first.

        Nothing here re-POSTs anything. The filter is applied so that a caller
        who feeds this list into a write loop is not handed the inherited rows
        in the first place.

        Every procedure in the package is read, in pages, including those in no
        service; see select_all and procedure_fqn. The bodies come in the same
        listing. They were fetched one GET at a time, which made `check` take
        48 s on a 215-procedure package; listed, it takes 2 s, and all 215
        bodies matched their single GETs, the longest 15,091 characters.
        """
        rows = self.select_all("procedures", where=in_package(package),
                               props=["name", "serviceName", "isPrivate", "script",
                                      "ars_createdBy", "ars_namespace"])
        # Checked here too: a server that ignored the filter would otherwise
        # hand back the whole namespace as the package.
        ours = [r for r in rows if belongs(procedure_fqn(r).rsplit(".", 1)[0], package)]
        if hand_written_only:
            ours = [r for r in ours if r.get("ars_createdBy") != "system"]
        mine = self._namespace or _modal(r.get("ars_namespace") for r in ours)
        if mine:
            ours = [r for r in ours
                    if (r.get("ars_namespace") or mine) == mine]
        out = {}
        for r in ours:
            fqn = procedure_fqn(r)
            # `script`, not `source`. The wrong field returns empty strings for
            # every procedure and no error at all.
            if "script" in r:
                out[fqn] = r.get("script") or ""
                continue
            status, body = self.call("GET", "procedures/" + urllib.parse.quote(fqn))
            if status == 200 and isinstance(body, dict):
                out[fqn] = body.get("script") or ""
        return out

    def namespace(self) -> str:
        """The namespace this TOKEN authenticates to, read off a real record.

        Two entries, from two contributors, and the same failure both times: the
        namespace you believe you are in is not a property of anything you
        configured.

          DM-21: "REST installs land in whatever namespace the auth token
          belongs to, with no failure signal - a day's procedures silently went
          into the wrong namespace."

          NR-51: a CLI profile's `namespace =` line disagreed with its token
          after the profile was repurposed. A throwaway secret created through
          it came back `"ars_namespace":"<other namespace>"`. "Token namespace
          wins over the profile field."

        So this reads `ars_namespace` back from the server rather than trusting
        any local configuration - which is the only way either team found out.
        NOT `limit=1`. A listing returns system-owned and inherited records
        alongside your own - NR-48 is 522 stray procedures created by trusting
        one - so the first row of `types` can belong to `system` or to a parent
        namespace, and the one guard meant to catch a wrong namespace would then
        report one. This takes the most common `ars_namespace` among rows that
        are neither system-owned nor platform-named. A namespace with no types
        of its own still defeats that, and it raises rather than guessing.

        Executed against a 1.45 namespace on 2026-10-25: it named the token's
        namespace correctly, and assert_namespace refused a different one.
        """
        if self._namespace is None:
            rows = self.select_all("types", props=["name", "ars_namespace"])
            own = [r.get("ars_namespace") for r in rows
                   if r.get("ars_namespace") and r.get("ars_namespace") != "system"
                   and not (r.get("name") or "").startswith(("system.", "io.vantiq."))]
            ns = _modal(own)
            if not ns:
                raise VantiqError(
                    "cannot determine the token's namespace; refusing to guess. "
                    "Check it by hand before writing anything.")
            self._namespace = ns
        return self._namespace

    def build(self) -> Optional[Dict[str, Any]]:
        """The server's build, or None: {"buildVersion", "buildCommit", "buildDate"}.

        From the builtin `Context.buildInfo`, which returns the build and changes
        nothing. No GET carries it: on 1.45, `/api/v1/status`, `/api/v1/version`,
        `/resources/version`, `/resources/configurations` and the node records
        were all probed with a working token, and none names the build. So this
        is a POST, made once per client.

        Worth the call: the 1.45 test server moved from one snapshot build to a
        newer one between the asset tests and this harness's first run against
        it, with the version string unchanged and nothing saying so.
        """
        if self._build is None:
            try:
                status, body = self.raw("POST", "procedures/Context.buildInfo", {})
            except VantiqError:
                status, body = 0, None
            ok = status == 200 and isinstance(body, dict) and body.get("buildVersion")
            self._build = body if ok else {}
        return self._build or None

    def assert_namespace(self, expected: str) -> str:
        """Refuse to continue unless the token authenticates to `expected`.

        Call this before any write session. It is one round trip against a day
        of procedures written into someone else's namespace.
        """
        actual = self.namespace()
        if actual != expected:
            raise VantiqError(
                "this token authenticates to namespace `%s`, not `%s`. The token "
                "decides where writes land; nothing else does." % (actual, expected))
        return actual

    # ------------------------------------------------------------- writes ---
    def put(self, resource: str, name: str, record: Dict[str, Any]) -> Tuple[int, Any]:
        """PUT a record the server gave you, with its own fields stripped.

        NR-36. `GET`, change one field, `PUT` it back is the obvious edit and it
        is rejected on `_id`. See SERVER_MANAGED for the full list and the
        WriteError it produces.

        For `genaiflows` and `collaborationtypes` this is also the call that
        COMPILES the resource: NR-31 found POST stores the body and leaves
        `ars_version: 1` with `currentState: unbound`, and a PUT of the identical
        body takes it to `ars_version: 2` and compiles it. Two independent
        sessions. So a POST alone is never finished for those two.
        """
        return self.call("PUT", "%s/%s" % (resource, urllib.parse.quote(name)),
                         strip_server_fields(record))

    def upsert(self, resource: str, definition: Dict[str, Any], key: str = "name") -> Row:
        """Write, then PROVE it by reading the row back.

        Identity is (serviceName, name) where a serviceName exists. Keying on the
        short name alone collapses six services' `ping` into one, which reports
        five silent failures on a clean push and would hide a real one.
        """
        status, body = self.raw("POST", resource, definition)
        if status not in (200, 201) and status not in (0, 504):
            raise VantiqError("%s %s -> %s: %s"
                              % (resource, definition.get(key), status,
                                 json.dumps(body)[:400]))
        where = {key: definition.get(key)}
        if definition.get("serviceName"):
            where["serviceName"] = definition["serviceName"]
        rows = self.select(resource, where=where, props=[key, "ars_version"])
        if not rows:
            raise VantiqError("%s %s: wrote with status %s and the row is not there"
                              % (resource, definition.get(key), status))
        return rows[0]

    # ------------------------------------------------------------- health ---
    def vail_errors(self, package: str) -> Dict[str, Any]:
        """Every compile error in the package, at BOTH levels.

        A procedure carries its own vailErrors and the parent service does not
        aggregate them, so a procedure can fail to parse while its service reads
        perfectly clean. The reverse also happens and is worse: adding a
        parameter to a procedure on a service that declares an explicit interface
        leaves the PROCEDURE clean and puts the error on the SERVICE, where
        nothing that only checks procedures will ever see it, while every
        procedure in that service stops compiling.

        Every resource in the package is read, in pages. This read the first
        2,000 procedures and 500 services of the whole NAMESPACE and filtered
        afterwards, so in a larger namespace part of the package was never
        looked at and the answer was still "no errors"; and it filtered on
        `serviceName`, so a procedure in no service was never looked at at all.
        """
        out = {}
        for r in self.select_all("procedures", where=in_package(package),
                                 props=["name", "serviceName", "vailErrors"]):
            fqn = procedure_fqn(r)
            if not belongs(fqn.rsplit(".", 1)[0], package):
                continue
            if r.get("vailErrors"):
                svc = r.get("serviceName")
                label = "%s.%s" % (svc.split(".")[-1], r["name"]) if svc else fqn.split(".")[-1]
                out["procedure/" + label] = r["vailErrors"]
        for res in ("services", "collaborationtypes", "rules"):
            for r in self.select_all(res, where=named_in(package),
                                     props=["name", "vailErrors"]):
                if not belongs(r.get("name"), package):
                    continue
                if r.get("vailErrors"):
                    out["%s/%s" % (res, r["name"])] = r["vailErrors"]
        return out

    def snapshot(self, package: str,
                 resources: Optional[Sequence[str]] = None) -> Dict[str, Any]:
        """{resource/name: ars_version} for everything in the package.

        Taken before and after a change, the difference is the honest answer to
        "what did that just do". Used to prove a guide rebuild touched two
        documents and nothing else.
        """
        resources = resources or ("procedures", "services", "types", "documents",
                                  "rules", "sources", "topics", "collaborationtypes",
                                  "projects", "semanticindexes", "llms")
        out = {}
        for res in resources:
            try:
                rows = self.select_all(
                    res, where=in_package(package) if res == "procedures" else named_in(package),
                    props=["name", "serviceName", "ars_version"])
            except VantiqError:
                continue
            for r in rows:
                name = procedure_fqn(r)
                if belongs(name, package):
                    out["%s/%s" % (res, name)] = r.get("ars_version")
        return out


def diff_snapshot(before: Dict[str, Any],
                  after: Dict[str, Any]) -> Tuple[List[str], List[str], List[str]]:
    """(added, removed, changed) between two snapshots."""
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(k for k in set(before) & set(after) if before[k] != after[k])
    return added, removed, changed
