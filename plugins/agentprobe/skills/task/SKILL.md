---
name: task
description: Record a task and tie it to a ticket - link the existing Jira or ClickUp ticket, or create one in the Notion workspace when there is none - and keep the link in the Supabase tasks and refs tables. Use when the user says "add a task", "track this", "make a ticket for this", "log this work", or gives a task with or without a ticket key.
---

# Record a task and its ticket

Every task answers to a ticket. If one exists, link it; if not, make one in Notion
and link that. The task is never left unrecorded because a ticket call failed.

## 1. Is there a ticket?

Ask for the key or link if the user did not give one (`PROJ-123`, a ClickUp task
URL, a Notion page). Search before concluding there is none:

- Jira: `searchJiraIssuesUsingJql` on the title words
- ClickUp: `clickup_search`
- Notion: `notion-search`

Show the user what matched and let them pick. Do not link a ticket on a guess.

## 2a. A ticket exists

Read it (read-only) for its title and status. Cache **only** the title and status in
`refs`, never the ticket body - the link reaches the body.

## 2b. No ticket - create one in Notion

Find the workspace page or database the user calls **ThanuSpace** with
`notion-search`, and show them the exact parent you found before creating
anything. Creating a page is visible to the workspace and is not undone by this
skill, so confirm the parent and the title first, then create it with
`notion-create-pages` (title, status, and a link back if there is a session or MR).

If ThanuSpace is not found, or Notion is unreachable, stop and say so. Record the
task with no ticket (step 3) instead of inventing one.

## Writing the ticket

A ticket is read by someone with no context, so it holds the key points and
nothing else. Do not paste what already exists somewhere - link it.

```
Summary       one or two lines: what and why
Key points    short bullets: the facts someone needs to act
Tags          the important things, lowercase-kebab: prod-impact, security,
              blocker, data-loss, needs-decision, customer-facing
Links         the MR, the Slack thread, the doc, related tickets - as links
Updates       dated, newest last
```

- **No replication.** Before writing, search for an existing ticket on the same
  work. If one exists, update it. If two turn out to be the same work, link them
  `duplicates` and do not merge or copy text between them.
- **Updates are deltas.** An update says what changed since the last entry, in a
  sentence or two. It does not restate the summary or the key points.
- **Link, do not quote.** A diff, a thread or a log goes in as a link with the
  reason beside it, never pasted in.
- **Tags mark what a reader must not miss**, not every topic. Three or four is
  plenty; if everything is tagged important, nothing is.

## 3. Write to Supabase

Order matters because of the foreign key:

1. `refs`: upsert on `(system, kind, external_id)` - system is `jira`, `clickup` or
   `notion`, kind is `ticket`. Store url, title, status, `fetched_at`.
2. `tasks`: insert title, status, owner, `ref_id`. If there is no ref yet, leave
   `ref_id` null; the row appears in `tasks_without_ticket`.
3. `links`: `task/<id>` `tracks` `refs/<id>`, and `task/<id>` `came_from` the MR,
   session or Slack thread that prompted it, when there is one.

**Current limit:** AgentProbe has no Supabase store yet, so this session has no tool
that can write these rows. Until it does, show the user the exact rows you would
write and say they are not saved. Do not claim a task was recorded.

## 4. Report

Say which ticket the task is linked to (as a link), whether it was found or newly
created, and the task id. If anything was skipped, say what and why.
