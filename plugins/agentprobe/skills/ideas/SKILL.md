---
name: ideas
description: Capture an idea or brainstorm as a markdown discussion in the shared content tree, with its open questions. Use when the user says "idea", "what if we", "brainstorm", "maybe we should", or is exploring something not yet decided. Files it under content/ideas/ (short) or content/brainstorms/ (long) for the scheduled publish to Firestore.
---

# Capture an idea

An idea is something that might be worth doing. It is allowed to be unfinished;
what it needs is the **open questions**, so the next person (or agent) knows what
would have to be true. Once a choice is made, move it to `decision`.

| Length | Folder |
|---|---|
| a short idea with a few open questions | `content/ideas/` |
| a longer exploration | `content/brainstorms/` |

## Steps

1. `findmnt /mnt/s3-thanudev12` must succeed. If it does not, stop - a write would
   land on the root disk, not S3.
2. Look for an existing file on the same subject and extend it instead.
3. Write to
   `/mnt/s3-thanudev12/agents/probe/content/<ideas|brainstorms>/$(date -u +%Y/%m/%d)/<slug>.md`,
   creating folders as needed. The date is today's UTC date, computed at runtime.

Frontmatter is one JSON object:

```markdown
---
{
  "title": "...",
  "description": "one line",
  "date": "<today UTC>",
  "status": "open",
  "project": "agentprobe",
  "topics": [],
  "related": [],
  "tags": ["idea"],
  "agent": "claude-code",
  "tools": ["<only the tools actually used>"],
  "model": "<model id, if known>",
  "os_user": "<whoami>",
  "host": "<hostname>"
}
---

## Discussion

The idea in a few sentences.

### Open questions

- ...

### Possible next step
```

`status` is the author's workflow state (`open`, `implementing`, `done`), not who
can read it. Leave `visibility` out; an admin promotes. The body starts with
`## Discussion`. Links are written as sentences with the reason beside them. No
secrets.

## Publish

The content timer publishes every 30 minutes. For now:
`agentprobe publish-docs --dry-run`, then `agentprobe publish-docs`.
