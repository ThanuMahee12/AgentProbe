---
name: storage-connect
description: Connect AgentProbe to its storage - a Firebase project for documents and a Supabase project for relations - asking for the details, saving the non-secret ones in the machine config, and putting secrets where only the right accounts can read them. Use when the user says "connect storage", "new firebase project", "new supabase project", "set up the database", "point AgentProbe at", or runs /agentprobe:storage-connect.
---

# Connect storage

Two stores, two jobs:

| Store | Holds | Needs |
|---|---|---|
| Firebase (Firestore) | sessions, decisions, ideas, MR reviews, memory | project id, service-account key |
| Supabase (Postgres) | people, channels, servers, refs, links | project URL, service-role key |

## The rule that decides everything

**A secret never goes through chat, into the repo, into memory, or into a
published document.** Everything typed in this conversation is captured into a
session transcript and uploaded to Firestore, so a pasted key is stored in a
second place the moment it is sent. Ask for non-secret values in chat; for secrets,
tell the user the command to run themselves (the `!` prefix runs it in this
session without the key appearing in the prompt) and have them point at a file.

| Value | Secret? | Where it goes |
|---|---|---|
| Firebase project id | no | `/etc/agentcontext/config.json` -> `project_id` |
| Firebase service-account key (JSON) | **yes** | `/etc/agentcontext/sa.json` |
| Supabase project URL | no | `/etc/agentcontext/config.json` |
| Supabase service-role key | **yes** | `/etc/agentcontext/supabase.env` |
| Slack webhook URL | **yes** | a secret store; the database keeps only a `secret_ref` |

## 1. See what is already there

```bash
agentprobe doctor
ls -l /etc/agentcontext/
```

Report what exists. Do not `cat` `sa.json` or `supabase.env`.

## 2. Ask for the non-secret details

Ask for the Firebase project id and the Supabase project URL. Confirm each back
to the user before writing it - a wrong project id sends every session to the
wrong project, and the writes succeed.

## 3. Firebase

The user creates the project, enables Firestore in Native mode, and downloads a
service-account key from the console. Then:

```bash
sudo install -m 640 -o root -g <group the probe accounts share> /path/to/key.json /etc/agentcontext/sa.json
```

Check the mode against `ls -l /etc/agentcontext/` rather than assuming; the hook
runs as the user's own account, so a root-only 600 file makes every push fail
quietly. It must not be world-readable. Then set the project and verify:

```bash
sudo python3 - <<'PY'
import json
p = "/etc/agentcontext/config.json"
c = json.load(open(p))
c["project_id"] = "<project id>"
json.dump(c, open(p, "w"), indent=2)
PY
agentprobe doctor        # credential should now read service-account
```

Firestore also needs its indexes and rules deployed to the new project - the
collection-group index overrides and the `memory/{userId}` rule. Say so; do not
claim the setup is complete without them.

## 4. Supabase

The user creates the project, then applies every file in `supabase/migrations/`
in order (through the Supabase MCP `apply_migration`, or `supabase db push`). Run
the security advisor afterwards and fix what it reports in a new migration.

Set `supabase_url` in `config.json`. The secret key (`sb_secret_...`, not the
`sb_publishable_...` one, which RLS reduces to empty results) goes in a file the
user creates themselves, mode 640, owned like `sa.json`. Have them write it with a
hidden prompt so the key never enters the conversation:

```
! read -rsp 'service key: ' K && printf 'SUPABASE_URL=<url>\nSUPABASE_SERVICE_KEY=%s\n' "$K" | sudo install -m 640 -o root -g <group> /dev/stdin /etc/agentcontext/supabase.env; unset K
```

Rewrite the whole file rather than editing it in place: `open(p, "w")` truncates
before a read in the same expression sees the old contents.

`agentprobe doctor` then checks the URL, that the key is accepted as a secret key,
and that the schema is reachable. `agentprobe/relations.py` is the client; no
capture path writes to it yet.

## 5. Prove it

For Firebase, a real round trip, with the user's consent for what it uploads:

```bash
agentprobe status
agentprobe push --force -v
```

Then `history_search` for a word from that session. Report the output verbatim if
it fails. Do not say "connected" on the strength of a config file being written.

## 6. Leave it recoverable

Tell the user which files were created or changed and their modes. Never print a
key, never write one into a memory entry, and never offer to store a password in
the database - store a reference to where it lives.
