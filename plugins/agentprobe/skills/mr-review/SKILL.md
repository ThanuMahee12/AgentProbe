---
name: mr-review
description: Review a GitLab merge request or GitHub pull request - understand the problem and the solution in parallel, rate production impact, put comments on the exact lines, and keep the review as a JSON record. Use when the user says "review MR !123", "review PR 45", or pastes a merge request or pull request link.
---

# Review an MR / PR

Three jobs, in this order: understand, comment, record. Do not comment on a
change you have not understood, and do not rate severity without asking what
breaks in production.

## 1. Fetch

```bash
glab mr view <iid> --comments ; glab mr diff <iid>      # GitLab
gh pr view <n> --comments    ; gh pr diff <n>           # GitHub
```

Read the whole diff, not the summary, plus the description, linked tickets or
docs, and existing comments (including a Gemini or other bot review). Say what you
did not read.

## 2. Understand - in parallel

Start these as **three subagents in one message** so they run concurrently, each
given the MR number, the repo and what to return:

| Agent | Answers |
|---|---|
| Problem | What is broken or missing? Who is affected? What do the description, ticket and docs say it should do? |
| Solution | Does the diff solve that problem? Correctness bugs, missed cases, missing tests, simpler alternatives. Quote `path:line`. |
| Production impact | What happens on deploy? Blast radius, reversibility, data and pipeline effects, migrations, config and secrets, behaviour under failure. |

Merge their answers yourself. If the Problem agent and the Solution agent
disagree about what the change is for, resolve that before commenting.

## 3. Severity

Rate each finding by production impact, not by how clever the bug is.

| Level | Meaning |
|---|---|
| `critical` | outage, data loss or corruption, or a security hole once deployed; blocks merge |
| `high` | wrong results or a failure on a common path in production; should block |
| `medium` | wrong on an edge path, or hard to roll back; fix before or soon after |
| `low` | maintainability, a missing test on a safe path |
| `nit` | style or taste; say so and never block on it |

A pipeline that rewrites stored data, a schema or migration change, and anything
touching credentials rate one level higher than the same bug in a read-only path.

## 4. Comment on the line

Put each finding on the line it is about, prefixed with its severity, e.g.
`[high] ...`. Include what fails and a suggested fix.

Show the user the list of comments (file, line, severity, text) and **post only
after they say go** - a posted comment notifies people and cannot be recalled.
If the invocation already said to post, post without asking again.

```bash
# GitHub: inline comment on a line of the PR
gh api repos/<owner>/<repo>/pulls/<n>/comments \
  -f body='[high] ...' -f commit_id=<head sha> -f path=<file> -F line=<n> -f side=RIGHT

# GitLab: a discussion anchored to a line of the diff
glab api projects/<id>/merge_requests/<iid>/discussions \
  -f body='[high] ...' -f position[position_type]=text \
  -f position[base_sha]=<base> -f position[start_sha]=<start> -f position[head_sha]=<head> \
  -f position[new_path]=<file> -f position[old_path]=<file> -F position[new_line]=<n>
```

Get the shas from `glab mr view <iid> --output json` (`diff_refs`) or
`gh pr view <n> --json headRefOid`. A finding with no single line gets one
summary comment, not a made-up position. Never approve or merge unless asked.
Record the URL each post returns.

## 5. Record

`findmnt /mnt/s3-thanudev12` must succeed, or stop.

File: `/mnt/s3-thanudev12/agents/probe/content/reviews/YYYY/MM/DD/<repo>-MR<num>.json`
for GitLab, `<repo>-PR<num>.json` for GitHub, where `<repo>` is the repo path
with `/` replaced by `-` (MR numbers repeat across repos) and the date is today's
UTC date computed at runtime. First look for an existing record of the same MR
and update that one, in place, instead of starting a second:

```bash
ls /mnt/s3-thanudev12/agents/probe/content/reviews/*/*/*/<repo>-MR<num>.json 2>/dev/null
```

```json
{
  "num": 1451,
  "type": "MR",
  "repo": "group/project",
  "title": "...",
  "link": "https://...",
  "project": "data-alchemy",
  "topics": ["alerting"],
  "docs": [
    {"link": "https://...", "note": "the ticket this closes and why it matters"}
  ],
  "desc": "what the change does, in a few sentences",
  "problem_statement": "what is broken or missing",
  "solution_summary": "how the change addresses it, and whether it does",
  "severity": "high",
  "my_status": "changes_requested",
  "production_impact": "what happens on deploy, and how to roll back",
  "comments": [
    {
      "author": "claude",
      "file": "path/to/file.py",
      "line": 42,
      "severity": "high",
      "body": "...",
      "posted": true,
      "url": "https://...",
      "status": "not_satisfied",
      "unmet": "the fix handles empty input but still fails on a null date"
    },
    {"author": "gemini", "file": "...", "line": 10, "body": "...", "posted": true, "url": "..."},
    {"author": "user",   "file": "...", "line": 7,  "body": "...", "posted": true, "url": "..."}
  ],
  "provenance": {
    "agent": "claude-code",
    "tools": ["Bash", "Agent"],
    "model": "<model id, if known>",
    "os_user": "<whoami>",
    "host": "<hostname>",
    "reviewed_at": "<UTC timestamp>"
  }
}
```

- `author` is who wrote the comment: `claude`, `gemini` (a Gemini run or its code
  review bot), `user`, or another reviewer's name. Copy other people's comments in
  as they are; never rewrite them as yours.
- `project` and `topics` are slugs of existing `content/projects/` and
  `content/topics/` documents; the review then appears on that topic's page.
  Check with `ls /mnt/s3-thanudev12/agents/probe/content/topics/`, and leave them
  out rather than invent one.
- The top-level `severity` is the highest of the comment severities.
- `my_status` is the user's own verdict: `pending`, `commented`,
  `changes_requested` or `approved`. It is the user's decision, not yours - set
  `approved` only when the user says to.
- Each comment has a `status`: `open` (raised, no reply yet), `addressed` (the
  author changed it and the change fixes it), `not_satisfied` (the author replied
  or changed something but the problem remains) or `wont_fix` (accepted as is, say
  why). For `not_satisfied`, `unmet` says in one sentence what is still wrong, so
  the next pass starts from that rather than rereading the thread.
- Re-reviewing the same MR appends new comments and updates `severity`; it does
  not delete earlier ones.
- Write it atomically (write a temp file, then `mv`) so a reader never sees half
  a file. No secrets: if a key appeared in the diff, record where, not what.

## 6. Re-review and approval

When the author pushes a fix, read the new diff and the replies, then set each
earlier comment's `status`. Check that the change actually fixes the problem, not
that a reply says it does.

Do not recommend approval while any `critical` or `high` comment is `open` or
`not_satisfied`; say which ones and why. Approving is outward-facing, so do it only
when the user asks:

```bash
gh pr review <n> --approve        # GitHub
glab mr approve <iid>             # GitLab
```

Then set `my_status` to `approved` in the record.

## 7. Publishing

After writing or updating the record, publish it straight away rather than
waiting for the 30-minute timer:

```bash
agentprobe publish-docs
```

That publishes `content/reviews/` to the `reviews` Firestore collection. Each record becomes
a searchable document (problem, solution, impact and comments as headings), with
the JSON kept whole under `review`. It lands as a draft; leave `visibility` out.
