---
name: init
description: One-time setup that makes every agent session on this machine save itself to the shared store, and checks it can be read back. Use when the user says "save my sessions", "persist my work", "set up persistence", "nothing is being saved", or runs /init-persistence. Wraps machine-setup with a fixed order and a read-back check.
---

# Make session persistence work on this machine

The goal is narrow: every session ends up in Firestore without anyone remembering
to push it, and one of them can be read back. Capture itself is done by the
`SessionEnd` hook and `agentprobe push`, never by this skill - a skill only runs
when a model chooses to, and capture has to be deterministic.

## 1. Find out what is missing

```bash
agentprobe doctor
agentprobe status
```

`doctor` exits with the failure count. `status` shows how many discovered
sessions are pending; "N pending, 0 already current" means nothing was ever
pushed. If `agentprobe` is not on PATH, follow `machine-setup` first.

## 2. Credential

`doctor` reports which one is in use. A service account at
`/etc/agentcontext/sa.json` works for every account on the box. The `firebase
login` refresh token belongs to one person and the CLI calls it deprecated, so a
`credential` warning means the box works today but should be moved to a service
account. Never paste a key into chat, memory or a committed file.

## 3. The hook

This plugin ships the `SessionEnd` hook. Check it is not also registered by the
installer, or every session pushes twice:

```bash
grep -n agentprobe ~/.claude/settings.json
```

A hook only applies to sessions started after it was registered. Tell the user
to start a new session; do not promise the current one will be captured by it.

## 4. Back-fill, with consent

Existing transcripts are not pushed by the hook until their next change. Run
`agentprobe status`, tell the user how many sessions and which projects would be
uploaded, and ask before `agentprobe push -v`. Transcripts contain whatever was
said and run in those sessions.

## 5. Prove it

```
history_search(query="<a word from a recent session>")
```

Persistence is not done until a saved session comes back through this call.
Report what failed, verbatim, if it does not.
