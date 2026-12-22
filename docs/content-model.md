# Content model

Plans, discussions, ideas and the rest are markdown files on the S3 mount,
published to Firestore every 30 minutes and rendered by the AgentContext
dashboard. This page is the format an author, human or agent, writes.

## Where files go

```
/mnt/s3-thanudev12/agents/probe/content/
  plans/        YYYY/MM/DD/<slug>.md    what we intend to do, and in what order
  discussions/  YYYY/MM/DD/<slug>.md    a conversation worth keeping
  decisions/    YYYY/MM/DD/<slug>.md    a choice made: what, why, what was rejected
  ideas/        YYYY/MM/DD/<slug>.md    something that might be worth doing
  brainstorms/  YYYY/MM/DD/<slug>.md    longer exploratory pieces
  workflows/    YYYY/MM/DD/<slug>.md    how a thing is done, step by step
  catchups/     YYYY/MM/DD.md           one per day: what happened, what is next
  reviews/      YYYY/MM/DD/<repo>-MR<num>.json   an MR/PR review record (the mr-review skill)
  topics/       <slug>.md               a subject, described once, linked from everywhere
  projects/     <slug>.md               a project: what it is, where it lives
```

`YYYY/MM/DD` is today's **UTC** date, computed at runtime. Topics and projects
are not dated: they are edited for months, and a date in the path would only
say when they were started.

The slug is the document id, so it has to be unique within a kind. Two files
with the same slug are reported as an error and the second is skipped. Folders
starting with `_` or `.` and any `README.md` are ignored.

| Folder | Firestore collection |
|---|---|
| `plans/` | `plans` |
| `discussions/` | `discussions` |
| `decisions/` | `decisions` |
| `ideas/` | `ideas` |
| `brainstorms/` | `brainstorms` |
| `workflows/` | `workflows` |
| `catchups/` | `catchups` (id is the date, `2026-09-30`) |
| `reviews/` | `reviews` - JSON, not markdown; the record is kept whole under `review` and also rendered as a searchable body |
| `topics/` | `topics` |
| `projects/` | **`project_docs`**, because `projects` already holds the session archive |

## A document

````markdown
---
{
  "title": "SPLC rollout",
  "description": "Getting supply_chain SPLC from staging to prod",
  "date": "2026-09-30",
  "status": "open",
  "project": "data-alchemy",
  "topics": ["splc-onboarding"],
  "related": ["ideas/bloomberg-supply-chain-pattern-fix", "catchups/2026-09-30"],
  "tags": ["bloomberg", "supply_chain"],
  "agent": "claude-code",
  "tools": ["Bash", "Read", "Edit"],
  "model": "claude-opus-5-5",
  "session": "4828301a-5413-47bb-92ea-df3c59d607ac",
  "os_user": "root",
  "host": "bench-dev"
}
---

## Discussion

The mapping fix is tracked in [SPLC onboarding](https://app.clickup.com/t/868kavmc1) -
this ticket is blocking the staging merge. The decision to split the grabber map
came out of [this Slack thread](https://codewilling.slack.com/archives/C09274AFYTY/p1727700000),
and the row counts are in [the DQ sheet](https://docs.google.com/spreadsheets/d/1AbC.../edit).

```mermaid
flowchart LR
  bronze --> silver --> gold
```
````

**Frontmatter is one JSON object.** JSON, not YAML, so punctuation in a title
cannot break the parse. The older one-`key: <json>`-per-line form is still read.

**Start the body with `## Discussion`.** `##` and `###` headings become the
`headings` array the dashboard navigates by; headings inside code fences are
ignored.

### Fields

| Key | Meaning |
|---|---|
| `title`, `description`, `date`, `status`, `tags` | as they say. `date` defaults to the date in the path |
| `project` | slug of a file in `projects/` |
| `topics` | slugs of files in `topics/` |
| `related` | `<folder>/<slug>` of any other document |
| `visibility` | leave it out. Absent means `draft`; an admin promotes in the panel |
| `agent`, `tools`, `model`, `session`, `os_user`, `host` | provenance - who wrote this and how |
| `url`, `clickup`, `slack`, `gist`, `notion` | a link that belongs to the whole document; `clickup` may be a bare task id |

Any other key is kept under `extra` rather than dropped.

## Links

Write links as sentences, with the reason they matter next to them:
"tracked in [SPLC onboarding](https://app.clickup.com/t/...) - this ticket blocks the release".
Publishing extracts every URL outside code fences into `links`:

```json
{"url": "...", "source": "clickup", "type": "ticket", "external_id": "868kavmc1",
 "label": "SPLC onboarding", "sentence": "The mapping fix is tracked in SPLC onboarding - this ticket ...",
 "origin": "body"}
```

`source` comes from the same classifier the session archive uses: `clickup`,
`slack`, `google-sheets`, `google-docs`, `google-drive`, `github`, `gitlab`,
`jira`, `notion`, `figma`, otherwise `web`. There is no model in this path -
the sentence is the line the link sits on.

## Links between documents

`project`, `topics` and `related` become `refs`, Firestore paths like
`topics/splc-onboarding`. Publishing inverts them: every target gets a
`backlinks` array of what points at it, so a topic page can list its plans,
ideas and catchups without anyone maintaining that list. A reference to
something that does not exist is reported as `dangling` and kept.

## Diagrams

A ` ```mermaid ` block is a diagram. It stays in `body` and is also extracted to
`diagrams: [{"index", "type": "mermaid", "source"}]`, so the dashboard can
render it without re-parsing. Mermaid is text: it diffs, it upserts like prose,
and it fits comfortably inside Firestore's 1 MiB document limit.

Free-hand canvas drawings (Excalidraw) are not supported yet. When they are,
they will be a `<slug>.excalidraw` file next to the markdown, stored in their
own subcollection, because a drawing runs to megabytes.

## Publishing

```bash
agentprobe publish-docs --dry-run     # counts, changes, dangling refs - writes nothing
agentprobe publish-docs               # root: content_root in /etc/agentcontext/config.json
agentprobe publish-docs --reconcile   # also delete documents that have no file
```

The root is `content_root` in `/etc/agentcontext/config.json` (or
`AGENTPROBE_CONTENT`), defaulting to `/mnt/s3-thanudev12/agents/probe/content`.
The `agentprobe-content.timer` systemd unit runs the second form every 30
minutes. `install.sh` installs it; `--no-timer` skips it.

- **Only changes are written.** A hash per document is kept in
  `~/.local/state/agentprobe/content-<project>.json`; an unchanged tree costs no
  Firestore writes and no reads.
- **Visibility is never reverted.** Writes are masked to the fields the file
  owns, so a document an admin promoted stays promoted.
- **Deleting a file deletes the document** on the next run. `--reconcile` also
  removes documents this machine never published.
- **An unmounted root is refused.** A path under `/mnt/<x>` whose mount is
  missing is a bare directory on the root disk; publishing it would delete
  everything it does not happen to contain. The unit fails instead.
- **An empty tree with published documents is refused** for the same reason.

The old `docs` collection is left alone. The dashboard reads it until it is
switched to the new collections.
