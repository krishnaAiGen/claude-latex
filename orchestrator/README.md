# Code mode

A fourth app mode alongside `writing` / `review` / `research`. A code project gets
a per-user, per-project **sandbox container**; inside it runs
[opencode](https://github.com/anomalyco/opencode) as a headless agent server plus a
small supervisor API. The product UI (file tree, editor, chat, terminal) talks to
the sandbox only through the backend, which enforces auth and ownership.

## Why this shape

The agent executes arbitrary model-written code. That has to happen on the far side
of an isolation boundary, and the agent has to be on the *same* side as the code it
runs — otherwise every tool call becomes a network hop and the blast radius of a
prompt injection is your API server. So: agent and workload both live in the
sandbox; the backend is a proxy.

The previous security audit removed the `/var/run/docker.sock` mount from the API
container and recorded the remedy: *"if you ever reintroduce docker-in-docker, do it
via a dedicated compile sidecar over HTTP, not by mounting the host socket."* The
orchestrator is that sidecar, generalized — it is the **only** component with Docker
access, it runs on its own host, and the backend reaches it over authenticated HTTP.

```
browser ──► backend (FastAPI, JWT + project RBAC) ──► orchestrator (Docker access)
                                                            │
                                                            ├─► sandbox: user A / project 1
                                                            └─► sandbox: user B / project 2
                                                                  ├ opencode serve  :4096
                                                                  └ supervisor.py   :8080
```

## Trust boundaries

| Component | Trusted? | Holds secrets? |
|---|---|---|
| backend | yes | yes — DB, S3, JWT signing key, LLM gateway key |
| orchestrator | yes | Docker socket, S3 write scoped to workspace prefixes |
| sandbox container | **no** | never — see "LLM credentials" below |

**LLM credentials.** The OpenRouter key is never placed in a sandbox. Sandboxes are
pointed at an LLM gateway on the backend side, authenticated with a short-lived
per-sandbox token. A compromised sandbox can therefore burn its own session's quota
and nothing else, and every token is attributable to a (user, project) for billing.

## opencode API contract (verified against the running server)

Everything below was confirmed live during the Phase 0 spike, not read off docs.

- `POST /api/session` → `{data: {id: "ses_…"}}`. Optional `model: {providerID, id}`.
- `POST /api/session/{id}/prompt` body `{prompt: {text}, delivery?: "steer"|"queue"}`.
- `GET /api/session/{id}/event?after=<seq>` — **resumable** per-session SSE. The
  `after` cursor is what makes a dropped browser connection recoverable; it is the
  same guarantee `chat_stream.py` already provides for writing mode.
- `GET /api/session/{id}/history?after=<seq>&limit=` — the durable event log, same
  envelopes as the stream. Used to rebuild a conversation on page load.
- `POST /api/session/{id}/permission/{requestID}/reply` body `{reply: "once"|"always"|"reject"}`.
- `POST /api/session/{id}/interrupt` — stop a run.
- PTY: `POST /api/pty` → `{data:{id}}`; `POST /api/pty/{id}/connect-token` mints a
  short-lived single-use ticket; `GET /api/pty/{id}/connect?ticket=…` upgrades to a
  WebSocket carrying output and accepting input; `PUT /api/pty/{id}` resizes.

Event envelope: `{id, type, durable: {aggregateID, seq, version}, data: {...}}`.
The `durable.seq` is the resume cursor.

Event types seen in a single file-create-then-run turn:

```
session.next.prompt.admitted   session.next.tool.input.started
session.next.prompted          session.next.tool.input.delta
session.next.step.started      session.next.tool.input.ended
session.next.reasoning.started session.next.tool.called
session.next.reasoning.ended   permission.v2.asked      ← approval card
session.next.text.started      permission.v2.replied
session.next.text.delta        session.next.tool.success
session.next.text.ended        session.next.step.ended
```

A permission ask carries everything an approval card needs:

```json
{"type":"permission.v2.asked","data":{
  "id":"per_…","sessionID":"ses_…","action":"edit",
  "resources":["hello.py"],"save":["*"],
  "source":{"type":"tool","messageID":"msg_…","callID":"call_…"}}}
```

`action` is `edit` | `bash` | `webfetch` | …, and `resources` is the concrete target
(file path, or the literal command line for bash).

### Permission events are on the GLOBAL feed only

The single most important quirk, and one that is invisible until it bites:
**`permission.v2.asked` is published on `/api/event` and NOT on
`/api/session/{id}/event`.** Measured directly — a run that emitted 10 events on
the per-session feed emitted the permission ask on the global feed alone.

A per-session proxy therefore produces approval cards that never appear and an
agent that waits forever for an answer nobody was asked for. `_merged_events` in
`backend/app/routers/code.py` reads both feeds and interleaves them: the
per-session feed for durable, resumable events, plus the global feed narrowed to
interactive requests (`permission.*`, `question.*`) for that session. The
autonomous driver reads the same merged stream, for the same reason.

### Other API notes

* `GET /api/session/{id}/message` returns empty for v2 sessions — use `/history`.
  The legacy `/session/{id}/message` route is v1 and is also empty.
* `/history` caps `limit` at 100 and 400s anything larger.
* A custom openai-compatible provider must **declare its models**. opencode will
  not resolve a model ref against a provider that lists none, and the failure is
  silent — the session simply never starts a step.
* A session's model must be set at creation (`POST /api/session` with
  `{model: {providerID, id}}`). Relying on the config default leaves the first
  turn on opencode's own default provider, which fails auth and never bills
  through the gateway.
* `POST /prompt` defaults to `delivery: "steer"`, which **interrupts** the
  running turn. A client that resends (retry, double-click) destroys in-flight
  tool calls. `code.py` makes this an explicit request field.

## Sandbox permission policy

`permission: {edit: "ask", bash: "ask", webfetch: "ask"}` in the sandbox's
opencode config. Manual mode surfaces each ask as an approval card; autonomous mode
auto-replies `once` in the backend driver — mirroring how `_drive_run` already
decides between surfacing and auto-accepting in writing mode.

## Runtime isolation

See `orchestrator/app/docker_runtime.py`. Defaults: non-root uid 10001, `cap-drop
ALL`, `no-new-privileges`, pids/memory/CPU caps, a dedicated bridge network, no
published ports, and `runtime=runsc` (gVisor) when the host provides it. The link
to the cloud metadata endpoint (`169.254.169.254`) must be firewalled off at the
host — on EC2 it is otherwise reachable from a bridge network and hands out the
instance role's credentials.
