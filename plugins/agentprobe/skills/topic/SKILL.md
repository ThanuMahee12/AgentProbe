---
name: topic
description: Keep a topic file current - one markdown document per subject (BenchConnect, Alchemy ACL, ...) that is written locally as the discussion goes and published to the cloud when a discussion or session ends, on the timer, or when the user asks. Use when the user names a subject to document, says "add this to the topic", "update the topic", "what do we know about X", or finishes a discussion about a system or subject that deserves a standing page.
---

# Topics

A topic is a subject described **once** and linked from everywhere else: a
system, a service, an access model. Decisions, ideas and MR reviews point at it
with `topics` or `related` in their frontmatter rather than re-explaining it.

```
content/topics/<slug>.md          e.g. benchconnect.md, alchemy-acl.md
```

Topics are not dated. They are edited for months, so a date in the path would say
when someone started, not what it is.

## Find before you write

```bash
ls /mnt/s3-thanudev12/agents/probe/content/topics/
```

If the subject has a file, update it. Two files for one subject is the failure this
skill exists to prevent. Slugs are lowercase kebab-case of the name as people say it.

## Where it is written

1. `findmnt /mnt/s3-thanudev12` succeeds: write
   `/mnt/s3-thanudev12/agents/probe/content/topics/<slug>.md`.
2. It does not: **do not write under the mount path** - that lands on the root disk
   and is hidden when the mount returns. Write to
   `~/.local/share/agentprobe/staging/topics/<slug>.md` instead, tell the user it is
   staged and not yet publishable, and copy it over once `findmnt` succeeds.

## File shape

Frontmatter is one JSON object. No `visibility`; an admin promotes.

```markdown
---
{
  "title": "Alchemy ACL",
  "description": "who can read and write which Alchemy datasets, and how it is granted",
  "status": "open",
  "project": "data-alchemy",
  "topics": [],
  "related": [],
  "tags": ["access", "alchemy"],
  "agent": "claude-code",
  "tools": ["<only the tools actually used>"],
  "model": "<model id, if known>",
  "os_user": "<whoami>",
  "host": "<hostname>"
}
---

## Discussion

What this is, in a short paragraph a stranger could act on.

### Key facts

- Short, checkable statements. Say where each came from if it is not obvious.

### Open questions

- ...

### Links

Sentences with the reason beside each: "Granted through [the access MR](url) -
it shows the group-to-dataset mapping."

### Log

- 2026-12-22 - one line on what changed and why it matters.
```

## When to update

- **While it happens.** When a discussion settles a fact, add it to *Key facts* then,
  not at the end. Notes written from memory afterwards lose the reasons.
- **At the end of a discussion or session.** Reconcile once: remove what turned out
  wrong, move answered questions out of *Open questions*, add one *Log* line.
- **When asked.** "Update the topic" means do the end-of-discussion pass now.

## The dated write-up, in parallel

The topic file is the standing page. The session itself also deserves a dated
record of what was worked out about the topic, kept apart so the topic stays short.

When the user runs this skill, start a **fork in the background** (the Agent tool
with `subagent_type: "fork"`) so it keeps working while you carry on with the
topic file. The fork inherits this conversation, so it needs no briefing beyond the
topic slug. It writes:

```
content/discussions/YYYY/MM/DD/<topic-slug>-<short-subject>.md
```

with today's UTC date computed at runtime, the same `findmnt` check and staging
fallback as above, JSON frontmatter with `"topics": ["<topic-slug>"]` and
`"tags": ["<topic-slug>", "session"]`, and a body that starts `## Discussion`: what
was asked, what was found, what was decided or left open, and the commands or files
that mattered. It links to the topic instead of repeating it, and the topic's `Log`
gets one line linking to the write-up. One write-up per session per topic: if the
file exists, append a dated section instead of making a second.

Do not wait for the fork before finishing; when its report arrives, say where the
write-up went.

## Rules that keep it small

- **Edit in place.** Do not append a second copy of a fact. Change the line that is
  now wrong.
- **The log is deltas.** One line on what changed, never a restatement.
- **Link, do not quote.** Config, logs, diffs and threads go in as links.
- **A topic is not a decision.** If a choice was made, write it with `decision` and
  link to it from here.
- **No secrets.** Hosts and ssh aliases may appear; keys, tokens, passwords and
  webhook URLs never do. Production IPs stay in shellrc.
- Dates in the log are today's UTC date, computed at runtime.

## Getting it to the cloud

Writing the file is enough: the content timer publishes every 30 minutes. To
publish now:

```bash
agentprobe publish-docs --dry-run
agentprobe publish-docs
```

The dry run lists what would change and what would be removed. Deleting a topic
file deletes the document on the next publish, so say so before removing one.
