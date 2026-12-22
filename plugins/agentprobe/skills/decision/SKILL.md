---
name: decision
description: Record a decision as a markdown file in the shared content tree - what was chosen, why, and what was rejected. Use when the user says "we decided", "let's go with", "record this decision", "why did we choose", or ends a design debate with a choice. Files it under content/decisions/ for the scheduled publish to Firestore.
---

# Record a decision

A decision is a choice that is already made. If it is still open, use `ideas`. The
point of the file is the part nobody remembers later: **why**, and **what was
rejected**.

## 1. Check the mount

```bash
findmnt /mnt/s3-thanudev12
```

If this fails, stop. Writing to a bare directory puts the file on the root disk,
not in S3, and it disappears from view when the mount returns.

## 2. Write the file

Path, with today's UTC date computed at runtime and never typed in by hand:

```bash
d=$(date -u +%Y/%m/%d)
mkdir -p "/mnt/s3-thanudev12/agents/probe/content/decisions/$d"
# file: .../decisions/$d/<slug>.md
```

Search first for an existing file on the same subject and update it instead of
adding a second one.

The frontmatter is **one JSON object**, not YAML:

```markdown
---
{
  "title": "Keep Firestore as the primary store",
  "description": "Why Supabase is an addition, not a replacement",
  "date": "<today UTC>",
  "status": "done",
  "project": "agentprobe",
  "topics": [],
  "related": ["ideas/<slug>"],
  "tags": ["decision"],
  "agent": "claude-code",
  "tools": ["<only the tools actually used>"],
  "model": "<model id, if known>",
  "os_user": "<whoami>",
  "host": "<hostname>"
}
---

## Discussion

What was decided, in one paragraph.

### Why

### Rejected

- Option - and why it lost.

### Consequences
```

Rules that are easy to break:
- The body starts with `## Discussion`. The publisher files the entry under its
  first heading.
- Leave `visibility` out. Only an admin promotes a document to published.
- Write links as sentences with the reason beside them, e.g. "Tracked in
  [the ticket](url) - it blocks the release."
- Never put a key, token or password in the file.

## 3. Publish

Writing the file is enough: the content timer publishes every 30 minutes. To see
it now:

```bash
agentprobe publish-docs --dry-run
agentprobe publish-docs
```

Deleting the file later deletes the document on the next publish.
