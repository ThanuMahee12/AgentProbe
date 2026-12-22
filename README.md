# AgentProbe

One store for what your agents did and what they know — and the thing that keeps
every machine wired into it.

Development is spread across a growing set of agents — Claude Code, Antigravity,
Gemini, OpenCode, Cursor — and each keeps its own history in its own format.
Claude Code writes JSONL transcripts and fires lifecycle hooks. Cursor keeps
conversations in SQLite inside workspace storage. Memory is worse: Claude Code
scopes it per *project directory*, so a fact learned in one repository is
invisible from the next, no other tool can read it, and none of it survives a
rebuilt machine.

AgentProbe does three jobs.

**Capture.** One probe per agent, each understanding a single tool's storage
format and normalizing it into a shared schema — transcript, every command,
every file touched, plus timing, project and user metadata. Deterministic by
design: **no language model anywhere in the collection path**, so capture costs
nothing per session, adds no latency, and never invents detail that was not in
the original record.

**Serve.** An MCP server exposes remembered facts and the session archive back to
*any* agent that speaks the protocol, on any machine. One store, many agents,
rather than one memory per tool per directory.

**Maintain.** An installer that wires every account on a machine — capture hook
and MCP registration across four clients — and a `doctor` that says what is set
up, what is not, and the command that fixes each thing.

AgentProbe is not itself the database; **Firestore** is. AgentProbe owns writing
to it and serving from it. **AgentContext** is the other half of the pair — the
dashboard that reads what this writes, rendering your work day by day.

---

## Probes

| Provider    | Source                            | Method          | Status |
|-------------|-----------------------------------|-----------------|--------|
| Claude Code | `~/.claude/projects/*/*.jsonl`     | SessionEnd hook | ✅ working |
| Antigravity | `~/.gemini/antigravity-cli/conversations/*.db` | SQLite read | ✅ text only: protobuf, no schema |
| Gemini CLI  | `~/.gemini/tmp/*/chats/session-*.json` | poll + diff | ✅ working (verified on 0.60.0) |
| Copilot     | VS Code extension storage          | poll + diff     | planned |
| Cursor      | `workspaceStorage/*.vscdb`         | SQLite read     | planned |

Only Claude Code exposes real lifecycle hooks. The rest are poll-and-diff, which
is why the collector needs a watcher daemon rather than just a hook script.

> Paths for the planned probes are best-effort and **not yet verified against real
> installs**. Do not trust that column until the probe exists.

## What gets extracted

Purely structural — read straight out of each tool's own records:

- **Sessions** — id, provider, project, cwd, git branch, agent version, start/end,
  message count, and the full transcript (chunked, since Firestore caps a document
  at 1 MiB)
- **Commands** — every shell invocation with its description, correlated to whether
  the result came back an error
- **Files** — every path read, written or edited
- **Context items** — every URL pasted into any chat, classified by source
  (ClickUp ticket, Google Sheet, Slack thread, GitHub/GitLab repo), deduplicated
  across sessions, and tokenized into keywords for search

## Layout

```
agentprobe/
├── schema.py        the normalized Session record every probe produces
├── context.py       URL extraction, classification, keyword tokenizer
└── probes/
    ├── base.py      probe interface + shared identity helpers
    └── claude.py    Claude Code JSONL parser
```

## Memory over MCP

Capture is only half of it. `agentprobe mcp` serves the archive back as an MCP
server, so remembered facts and past sessions are reachable from any agent that
speaks the protocol — Claude Code, Gemini CLI, OpenCode — on any wired machine.

```
memory_search / memory_write / memory_get / memory_list / memory_delete
history_search      past sessions, shell commands, touched files
```

Memory is otherwise per-tool and per-project-directory: a fact learned in one
project is invisible from the next, none of it survives a rebuilt machine, and no
other tool can read it. One server and one store fixes all three at once.

See [docs/mcp.md](docs/mcp.md).

## Firestore

```
projects/{project}/days/{YYYYMMDD}/sessions/{session_id}
  └─ parts/{n}       transcript chunks
context/{id}         links, tickets, sheets, notes — flat, queried by field
memory/{owner}/entries/{slug}    remembered facts
```

Hierarchy is project → day → session, with every filterable value **also** stored
as a plain field. Firestore cannot filter a collection-group query on ancestor
path segments, so the duplication is what makes the dashboard's filters work.

Search is `array-contains-any` over `keywords`, built at write time. Firestore has
no full-text search and this repo does not pretend otherwise — no Algolia or
Typesense until keyword matching demonstrably stops being enough.

## Design rules

1. **No LLM in the collection path.** Everything captured is parsed, not inferred.
2. **Credentials are inventory, never values.** Presence, fingerprint, location and
   what a key unlocks are safe to store and display. The secret itself never enters
   Firestore or a browser.
3. **Config is global, credentials are per-user.** SSH refuses a key readable by
   group or others, so keys cannot be shared from a common path — by design.

## Checking a machine

```bash
agentprobe doctor
```

Reports what is set up and what is not — runtime, credential, Firestore
reachability, MCP registration across all four clients, and whether `firebase`,
`gh` and `glab` are actually authenticated rather than merely installed. Every
failing line carries the command that fixes it, and the exit status is the
failure count.

## Status

Working today: session capture, the memory MCP server, multi-client registration,
and `doctor`. Storage is Firestore.

`search.py` is **provisional** — Firestore has no full-text search, so it is a
bounded scan ranked in memory. It works and is bounded; it is not extended. A
store with real full-text search replaces its query layer wholesale, which is a
future concern rather than current work.

## Documentation

| Document | For |
|---|---|
| [docs/install.md](docs/install.md) | setting this up on a new machine, and the credential step people get wrong |
| [docs/mcp.md](docs/mcp.md) | the MCP server: tools, storage, protocol, troubleshooting |
| [.claude/skills/](.claude/skills) | `machine-setup` and `agent-memory` — skills an agent loads to set this up or use the memory |
| [AGENTS.md](AGENTS.md) | working *on* this repo — principles, layout, and the gotchas that have cost someone a day |
