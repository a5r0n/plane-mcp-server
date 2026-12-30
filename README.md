# Plane MCP Server

A [Model Context Protocol](https://modelcontextprotocol.io) server for
[Plane](https://plane.so). Gives an AI agent tools to read and manage projects,
work items, cycles, modules, releases, customers and more.

Built on [FastMCP](https://github.com/jlowin/fastmcp) and the official
[`plane-sdk`](https://pypi.org/project/plane-sdk/).

- **35 tools**, one per Plane resource, covering 245 operations, plus an opt-in `skill` tool
- **Local or remote** — stdio, streamable HTTP, SSE
- **OAuth or API key** authentication

## Quick start

Get an API key from Plane: **Workspace Settings → API tokens**.

Add this to your MCP client's configuration:

```json
{
  "mcpServers": {
    "plane": {
      "command": "uvx",
      "args": ["plane-mcp-server", "stdio"],
      "env": {
        "PLANE_API_KEY": "<your-api-key>",
        "PLANE_WORKSPACE_SLUG": "<your-workspace-slug>"
      }
    }
  }
}
```

`uvx` needs no install step. Requires Python 3.10+.

For a self-hosted Plane, add `"PLANE_BASE_URL": "https://plane.example.com"`.

## Transports

### stdio — local

Runs as a subprocess of your MCP client. Configuration as shown above; needs
`PLANE_API_KEY` and `PLANE_WORKSPACE_SLUG`.

```bash
PLANE_API_KEY=... PLANE_WORKSPACE_SLUG=... uvx plane-mcp-server stdio
```

### HTTP with OAuth — hosted

`https://mcp.plane.so/http/mcp`

The OAuth flow is handled on connect; no credentials in your config. For clients
without native remote MCP support, bridge with `mcp-remote`:

```json
{
  "mcpServers": {
    "plane": {
      "command": "npx",
      "args": ["mcp-remote@latest", "https://mcp.plane.so/http/mcp"]
    }
  }
}
```

Requires Node.js 22+.

### HTTP with a personal access token — hosted

`https://mcp.plane.so/http/api-key/mcp`

| Header | Value |
|---|---|
| `Authorization` | `Bearer <PAT>` |
| `X-Workspace-slug` | `<workspace-slug>` |

```json
{
  "mcpServers": {
    "plane": {
      "command": "npx",
      "args": ["mcp-remote@latest", "https://mcp.plane.so/http/api-key/mcp"],
      "headers": {
        "Authorization": "Bearer <PAT>",
        "X-Workspace-slug": "<workspace-slug>"
      }
    }
  }
}
```

### HTTP with a personal access token — self-hosted

```bash
docker run -p 8211:8211 -e PLANE_BASE_URL=https://plane.example.com \
  ghcr.io/<owner>/plane-mcp-server:<sha> api-key
```

`api-key` mode serves only the token endpoints, with no OAuth or SSE routes, so it
needs no OAuth client or Redis. Each caller sends its own PAT and workspace in the
headers above.

| Path | Serves |
|---|---|
| `/http/api-key/mcp` | every tool |
| `/http/api-key/read-only/mcp` | every tool, but a call is refused unless it is a read; for agents that must not change Plane |
| `/healthz` | `ok`, for container health checks |

The read-only endpoint lets a call through only when it resolves to an action
declared a read, including through a retired tool name; anything it cannot
resolve is refused. `MCP_PATH_PREFIX` moves all three paths.

A key that validates against Plane is trusted for 60 seconds without asking again,
so a revoked key keeps working for up to a minute. A rejected key is never cached.
Only a 401 or 403 from Plane rejects a key. If Plane can't be reached or answers
anything else, the server answers 503, `Plane is unavailable`, and the next call
checks the key again.

### SSE — deprecated

`https://mcp.plane.so/sse` is maintained for backward compatibility only. Use an
HTTP transport instead.

## Tools

The server advertises 35 tools, one per resource, and a 36th, `skill`, when `PLANE_MCP_SKILLS_DIR` is set. Each takes an `action`
parameter that selects the operation:

```python
workitem(action="create", project_id=..., name="Fix login")
workitem(action="list", project_id=..., pql='state__group = "started"')
cycle(action="archive", project_id=..., cycle_id=...)
```

Every tool's description lists its actions with their required and optional
parameters, so the catalogue is self-documenting at call time.

**→ [Full tool and action reference](plane_mcp/tools/README.md)**

### Querying work items

List, count and search accept **PQL**, Plane's query language:

```python
workitem(action="list", project_id=..., pql='state__group = "started" AND priority = "urgent"')
workitem(action="count", pql='assignees__id = "<member id>"', group_by="state_id")
```

Call `get_pql_reference` for the full syntax, operators and worked examples.

### Custom fields

On a Plane build with custom properties (stock Community Edition has none),
`custom_field` defines a project's fields, and `workitem` reads and writes their
values as `custom_fields`, an object of key to value:

```python
custom_field(action="create", project_id=..., name="Risk", key="risk", property_type="choice",
             options=[{"label": "Low"}, {"label": "High"}])
workitem(action="update", project_id=..., workitem_id=..., custom_fields={"risk": "high"})
workitem(action="list", project_id=..., pql='prop.risk = "high"')
```

`null` clears a key. A rejected value comes back as an answer naming each key and
why, and nothing is saved.

### Workspace activity

On a Plane build with a workspace activity feed (stock Community Edition has none),
`workitem_activity` reads what changed across every project you're an active member
of, oldest first:

```python
workitem_activity(action="list_workspace", since="2026-11-28T15:00:00Z", project_id="<id>,<id>",
                  field="state,comment", agent="pilot", per_page=100)
```

`since` is inclusive. While `more` is true, call again with `since` set to the last
row's `created_at`, even when a page held nothing new, and skip rows whose `id` and
`created_at` you've already seen (a re-edited description keeps its `id` with a new
`created_at`, so it counts as new). Only if the last row's `created_at` equals the
`since` you just sent are all its rows tied on one time: raise `per_page` (up to 100).

A row can land a few seconds after its `created_at`. When polling, start each poll's
first call a margin (say a minute) before the last `created_at` you saw; page on
from there as above.

### Step templates

On a Plane build with step templates (stock Community Edition has none),
`step_template` keeps a project's standard paths and applies one to a work item:

```python
step_template(action="create", project_id=..., name="Standard",
              steps=[{"title": "Plan", "actor": "pilot"}, {"title": "Approve plan", "actor": "owner"}])
step_template(action="apply", project_id=..., template_id=..., workitem_id=...)
```

A step's `actor` is a member id, `null`, or a role (`owner`, `pilot`, `wingman`)
resolved to a member when applied. Applying copies the steps into the item's path as
ordinary pending steps and returns the path; nothing links back, so editing either
side later leaves the other alone.

### Knowledge

On a Plane build with knowledge docs (stock Community Edition has none), `knowledge`
reads a workspace's rules, decisions and facts by address, and proposes changes to them:

```python
knowledge(action="read", address="repo:api/profile")       # a doc with its active entries
knowledge(action="read", address="repo:api/profile#F3")    # one entry
knowledge(action="search", query="deploy")
knowledge(action="propose", address="repo:api/profile", reason="Deploys moved to tags",
          operations=[{"op": "add", "kind": "fact", "section": "Deploy", "body": "Ships by tag.",
                       "from_source": "repo:api:DEPLOY.md"}])
knowledge(action="context", workitem_identifier="ENG-42")  # what applies to an item
```

Plane works out each proposal's level, and the answer says what became of it: `status` is
`applied`, or `proposed` with `waits_on` set to `review` or `owner`. A refusal comes back
in Plane's own words. `decide` accepts or rejects a proposal and `confirm` confirms an
entry; Plane decides which accounts may. `history` lists a doc's, an entry's or a work
item's revisions, `cited_by` the comments and step notes that name an address, and
`levels` the policy behind the levels.

`context` gives what applies to a work item, or to a feature's, repo's or project's
`address`; `project_key` goes with a repo that serves several projects. Unless
`PLANE_MCP_DISABLED_TOOLS` names `knowledge`, the server's instructions tell an agent to
call it before working an item. A long text in it may come as its first line with `cut: true`;
`read` on its address gives all of it.

Claude Code saves a tool's answer over 50,000 characters to a file. `knowledge` raises that to
100,000 for itself, so a longer `context` still reaches the agent whole.

`workitem` reads take `spec`, `readiness` and `foldback` in `fields` there too. `foldback`
lists what an item learned that no doc records yet, and most of its rows carry a `mark`.
Pass that object on as it is once the row is dealt with, and keep it to take the mark back:

```python
row = {"route": "foldback-marks", "body": {"source": "feature:ENG/login#F1"}}
knowledge(action="mark", workitem_identifier="ENG-42", mark=row, url="https://github.com/acme/web/pull/7")
knowledge(action="unmark", workitem_identifier="ENG-42", mark=row)
```

A `local-marks` mark is for a comment or step note that matters only to its item, so it takes no `url`. The
mark on a purged comment can't be taken back. The read-only endpoint serves the reads and
refuses `propose`, `decide`, `confirm`, `mark` and `unmark`.

### Skills

With `PLANE_MCP_SKILLS_DIR` set, the server serves the skill set `<dir>/current`
points to, read-only: each skill as `skill://<name>/SKILL.md`, its file listing as
`skill://<name>/_manifest` and its other files as `skill://<name>/<path>`. The
`skill` tool lists them (`list`, with the set's `VERSION`) and reads one (`get`).
`current` is resolved on every request, so swapping it to a new set takes effect
without a restart. Mount the folder, not `current`: Docker resolves a mounted
symlink once. `PLANE_MCP_DISABLED_TOOLS` can't hide `skill`.

### Upgrading from the per-operation tools

Earlier releases exposed one tool per API operation. **Existing integrations keep
working**: 169 of those 177 names still resolve to the consolidated tool, so a
saved prompt or script calling `create_work_item` or `list_cycles` needs no
change. They are no longer advertised, and they keep the parameter names they
shipped with (`work_item_id`, not `workitem_id`).

Seven names chose between two operations with a parameter
(`manage_project_archive(archive=False)`), which one tool-and-action pair cannot
reproduce; calling one tells you its replacement. `get_pql_reference` is
unchanged.

## Configuration

### Authentication

| Variable | Required for | Purpose |
|---|---|---|
| `PLANE_API_KEY` | stdio | API key |
| `PLANE_WORKSPACE_SLUG` | stdio | Target workspace |
| `PLANE_BASE_URL` | optional | Plane API URL (default `https://api.plane.so`) |
| `PLANE_WEB_URL` | optional | Plane web app URL for work items' `web_url`, when it differs from `PLANE_BASE_URL` (default: `PLANE_BASE_URL`; `https://app.plane.so` for Plane Cloud). When set, attachment `download_url` links are signed for its host, so a server that reaches Plane on an internal URL still returns links its callers can fetch; `read` fetches the same link, so the server must reach that host too |
| `PLANE_EXTRA_HEADERS` | optional, all transports | Extra headers sent on every request to the Plane origin — a JSON object or `Name: value` lines |

The remote transports carry credentials in the connection — the OAuth flow or the
PAT headers — and need none of the first two.

`PLANE_EXTRA_HEADERS` is for a gateway in front of Plane, such as Cloudflare Access
service-token headers:

```bash
export PLANE_EXTRA_HEADERS='{"CF-Access-Client-Id": "<id>", "CF-Access-Client-Secret": "<secret>"}'
```

They go on a request only when its origin (scheme, host, port) is that of
`PLANE_BASE_URL` or `PLANE_INTERNAL_BASE_URL`: SDK calls, token verification, the
OAuth token exchange, and attachment storage when it is served from the Plane
origin. Storage on any other origin gets none, and a redirect that leaves the
Plane origin drops them. `upload_from_url` never sends them, even to a Plane URL,
so callers cannot use the server as a credentialed proxy into the gateway.
`Authorization` and `X-Api-Key` are refused: the server sets those from the
caller's credentials. A malformed value stops the server at startup.

The OAuth authorize step runs in the user's browser, so it cannot carry these
headers. If the gateway also guards the authorize page, users sign in to the
gateway themselves, or the operator exempts the OAuth authorize and token paths
from it.

#### Client provenance headers

On the HTTP transports, a caller may send `X-Client-Session` and `X-Client-Agent`
on its MCP request; every Plane call made while serving that request carries them,
under the same origin rule as `PLANE_EXTRA_HEADERS`. A Plane that records activity
provenance stores them on each activity; any other Plane ignores them. A value that
is empty, longer than 255 characters, or not printable ASCII (a line break, any
other control character, a non-ASCII character) is dropped. A caller's
value replaces one set in `PLANE_EXTRA_HEADERS`. stdio has no request headers, so
there they come only from `PLANE_EXTRA_HEADERS`:

```bash
export PLANE_EXTRA_HEADERS='{"X-Client-Session": "<session>", "X-Client-Agent": "<agent>"}'
```

### Outbound proxy for attachment uploads

`HTTP_PROXY` / `HTTPS_PROXY` / `NO_PROXY` (and their lowercase forms) are honored
for the attachment-upload-from-URL fetch (`upload_from_url`). When a proxy
applies to a given request, **the proxy — not this server — is that request's
SSRF control**: the server does not pin or validate the target's resolved
address itself, since the proxy connects to and resolves the target
independently. Scope `NO_PROXY` and proxy egress policy accordingly.

Self-hosting the server itself:

| Variable | Purpose |
|---|---|
| `PLANE_INTERNAL_BASE_URL` | Internal URL for server-to-server calls, preferred over `PLANE_BASE_URL` |
| `REDIS_URL` | OAuth token storage as one connection URL (`redis://` or `rediss://` for TLS); wins over host/port |
| `REDIS_HOST` / `REDIS_PORT` | OAuth token storage; falls back to in-memory |
| `PLANE_OAUTH_PROVIDER_*` | OAuth client credentials and base URL |
| `PLANE_MCP_DISABLED_TOOLS` | Comma-separated tool names to leave out, with their retired names — e.g. features your Plane edition or plan lacks. An unknown name fails startup |
| `PLANE_MCP_SKILLS_DIR` | Folder whose `current` link names the skill set to serve as `skill://` resources and the `skill` tool; unset serves none |
| `MCP_PATH_PREFIX` | Path prefix for the HTTP routes, when mounted behind a proxy — `/plane` serves `/plane/http/mcp` |

### OAuth redirect URIs

The OAuth transports validate each client's redirect URI against an allowlist.
Common clients (Cursor, VS Code, Claude.ai, ChatGPT connectors, localhost) are
allowed by default.

To onboard a new client without a release, append patterns:

```bash
export PLANE_OAUTH_ALLOWED_REDIRECT_URIS="https://newclient.com/cb,https://other.app/oauth/*"
```

`*` matches any port, path segment or subdomain. Keep the host pinned and
wildcard only the port or path.

### Logging

Structured JSON. Each tool call logs its name, duration, status and — when
available — an opaque user id and the workspace slug.

```bash
export LOG_USER_INFO=false    # also log the display name (PII);
export LOG_PAYLOADS=false    # keep request payloads out of logs; default true
```

Only the OAuth and PAT transports carry a display name; stdio is unaffected.

## Development

```bash
git clone https://github.com/makeplane/plane-mcp-server
cd plane-mcp-server
uv pip install -e ".[dev]"
```

Run the server against a workspace:

```bash
PLANE_API_KEY=... PLANE_WORKSPACE_SLUG=... python -m plane_mcp stdio
python -m plane_mcp http            # port 8211
```

Tests, format, lint:

```bash
pytest                              # no network or credentials needed
ruff format plane_mcp/ tests/       # line length 120
ruff check plane_mcp/ tests/        # rules E, F, I, UP, B
```

The suite runs fully offline — every action of every resource is
executed against a stand-in that binds each call against the genuine `plane-sdk`
signature. See [`plane_mcp/tools/README.md`](plane_mcp/tools/README.md#tests).

Live integration tests are skipped unless you point them at a running server:

```bash
export PLANE_TEST_API_KEY=... PLANE_TEST_WORKSPACE_SLUG=...
export PLANE_TEST_MCP_URL=http://localhost:8211    # optional; this is the default
pytest tests/test_integration.py -v
```

They write real data to that workspace.

### Repository layout

| Path | Contents |
|---|---|
| `plane_mcp/__main__.py` | entry point; picks the transport from `argv[1]` |
| `plane_mcp/server.py` | one factory per transport |
| `plane_mcp/client.py` | resolves credentials into a `plane-sdk` client |
| `plane_mcp/auth/` | OAuth provider and header auth |
| `plane_mcp/tools/` | the tool surface: one module per Plane resource |
| `plane_mcp/toolkit/` | shared building blocks for the tool surface |
| `plane_mcp/pql_reference.py` | PQL syntax reference served to models |

## Contributing

Pull requests welcome. Please run `pytest` and `ruff check` before submitting; new
tools should come with the invariants described in
[`plane_mcp/tools/README.md`](plane_mcp/tools/README.md).

See [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## Migrating from the Node.js server

`@makeplane/plane-mcp-server` (Node.js) is deprecated and unmaintained. This
Python implementation replaces it.

| Node.js | Python |
|---|---|
| `PLANE_API_KEY` | `PLANE_API_KEY` |
| `PLANE_API_HOST_URL` | `PLANE_BASE_URL` |
| `PLANE_WORKSPACE_SLUG` | `PLANE_WORKSPACE_SLUG` |

Replace the `command` and `args` with the stdio configuration in
[Quick start](#quick-start).

## License

MIT — see [LICENSE](LICENSE).
