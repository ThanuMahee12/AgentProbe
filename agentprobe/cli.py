"""Command line entry point.

    agentprobe status          what is configured, which credential, what is pending
    agentprobe push            push sessions that changed since the last run
    agentprobe push --force    push everything regardless of state
    agentprobe export FILE     dump parsed sessions to JSON (dashboard fixtures)
    agentprobe mcp             serve memory + archive over MCP (stdio)
    agentprobe doctor          what is set up, what is not, how to fix it
    agentprobe daily           publish per-day activity totals (counts only)
    agentprobe publish-docs    publish the markdown content tree (plans, ideas, ...)

`push` is what the SessionEnd hook calls. It is deliberately quiet on success
and never exits non-zero for a capture failure: a hook that fails loudly when
the network is down would make every session end in an error the user cannot
act on. Problems go to stderr and the session still closes cleanly.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, List, Optional

from . import health
from .config import Config
from .context import extract_many
from .probes.antigravity import AntigravityProbe
from .probes.base import Probe
from .probes.claude import ClaudeProbe
from .probes.gemini import GeminiProbe
from .schema import Session


def _probes(config: Config) -> List[Probe]:
    # Poll-based probes register here as they land.
    return [ClaudeProbe(user_email=config.user_email), GeminiProbe(user_email=config.user_email),
            AntigravityProbe(user_email=config.user_email)]


def _collect(config: Config) -> List[Session]:
    sessions: List[Session] = []
    for probe in _probes(config):
        sessions.extend(probe.sessions())
    return sessions


# --------------------------------------------------------------------------- #


def cmd_status(args: argparse.Namespace) -> int:
    config = Config.load()
    info = config.describe()

    print("AgentProbe")
    for key in ("config_file", "project_id", "user_email", "enabled", "state_dir", "content_root"):
        print("  %-14s %s" % (key, info[key]))
    print("  %-14s %s" % ("credential", info["credential"] or "NONE FOUND"))
    if info["credential_path"]:
        print("  %-14s %s" % ("", info["credential_path"]))

    last = health.load(config)
    if last:
        line = "%s  %s" % (last["at"], "ok" if last["ok"] else "FAILED")
        if last["ok"]:
            line += "  %d pushed" % last["pushed"]
        else:
            line += "  %d in a row: %s" % (last["consecutive_failures"], last["error"])
        print("  %-14s %s" % ("last push", line))
    else:
        print("  %-14s %s" % ("last push", "never"))

    sessions = _collect(config)
    print("\nDiscovered %d session(s)" % len(sessions))

    if info["credential"]:
        from .store import State

        state = State(config)
        pending = [s for s in sessions if not state.is_current(s)]
        print("  %d pending push, %d already current" % (len(pending), len(sessions) - len(pending)))
        for s in pending[:10]:
            print("    %s  %-16s %4d msg  %3d cmd  %s" % (
                s.date, s.project, s.message_count, len(s.commands), s.session_id[:8]))
    else:
        print("  (no credential - nothing can be pushed)")

    if args.verbose:
        items = extract_many(sessions)
        print("\nContext items: %d" % len(items))

    return 0


def _spawn_detached() -> None:
    """Run the push in its own session and return at once.

    SessionEnd hooks may only get a short time budget, and a first push of a big
    transcript will not fit in it. A detached child is not killed with the hook.
    PYTHONPATH is set explicitly because the child must find this package whatever
    launcher started the hook.
    """
    import os
    import subprocess

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ)
    env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    subprocess.Popen(
        [sys.executable, "-m", "agentprobe", "push", "--quiet"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True, env=env,
    )


def cmd_push(args: argparse.Namespace) -> int:
    config = Config.load()

    if not config.enabled:
        return 0

    if args.detach:
        try:
            _spawn_detached()
        except Exception as exc:  # never fail the hook, not even to start the push
            print("agentprobe: could not start push: %s" % exc, file=sys.stderr)
        return 0

    # One push per account at a time. The loser exits quietly: the running push
    # or the retry timer picks up anything it missed, and every write is idempotent.
    lock = health.PushLock(config)
    if not lock.acquire():
        if args.verbose:
            print("another push is running")
        return 0
    try:
        return _push(args, config)
    finally:
        lock.release()


def _push(args: argparse.Namespace, config: Config) -> int:
    try:
        from .store import Firestore, State
    except ImportError as exc:
        print("agentprobe: %s" % exc, file=sys.stderr)
        return 0

    sessions = _collect(config)
    if not sessions:
        return 0

    try:
        store = Firestore(config)
        state = State(config)

        pending = sessions if args.force else [s for s in sessions if not state.is_current(s)]
        if not pending:
            health.record(config, True)
            if args.verbose:
                print("nothing to push")
            return 0

        totals = {"sessions": 0, "writes": 0}
        pushed: List[Session] = []
        interrupted = ""
        for session in pending:
            try:
                result = store.push_session(session)
            except Exception as exc:
                # Persist what already landed before surfacing the failure. A
                # bulk import that dies two thirds through must resume from
                # there, not start over - re-pushing 8k writes to reach the same
                # wall is how a quota problem becomes a permanent one.
                interrupted = str(exc)
                break
            state.mark(session)
            pushed.append(session)
            totals["sessions"] += 1
            totals["writes"] += result["writes"]
            if args.verbose:
                print("pushed %s  %s  %d writes" % (
                    session.session_id[:8], session.project, result["writes"]))

        context_writes = 0
        if pushed and not interrupted:
            items = extract_many(pushed)
            context_writes = store.push_context(items)
            _link_sessions(config, pushed, items)
        state.save()

        if interrupted:
            health.record(config, False, pushed=totals["sessions"],
                          remaining=len(pending) - totals["sessions"], error=interrupted)
            print("agentprobe: stopped after %d session(s), %d remaining: %s" % (
                totals["sessions"], len(pending) - totals["sessions"], interrupted),
                file=sys.stderr)
            return 0

        health.record(config, True, pushed=totals["sessions"])
        if args.verbose or not args.quiet:
            print("agentprobe: %d session(s), %d writes, %d context item(s) via %s" % (
                totals["sessions"], totals["writes"], context_writes, store.creds.kind))
        return 0

    except Exception as exc:
        # Never fail the hook. A capture problem must not surface as a session
        # that ended badly.
        health.record(config, False, error=str(exc))
        print("agentprobe: push failed: %s" % exc, file=sys.stderr)
        return 0


def _link_sessions(config: Config, pushed: List[Session], items: List[Any]) -> None:
    """Record which merge requests and tickets each pushed session touched.

    Supabase is optional and secondary: no URL configured means skip, and a
    failure is reported without touching the push result.
    """
    if not config.supabase_url:
        return
    try:
        from . import graph
        from .relations import Relations

        by_session = graph.session_edges(items)
        edges = [e for s in pushed for e in by_session.get(s.session_id, [])]
        graph.replace(Relations(config), "push",
                      [("sessions", s.session_id) for s in pushed], edges)
    except Exception as exc:
        print("agentprobe: supabase links: %s" % exc, file=sys.stderr)


def cmd_today(args: argparse.Namespace) -> int:
    """Today.jsonl and the end-of-day note. See agentprobe/today.py."""
    import json as _json
    from datetime import date as _date

    from . import today

    config = Config.load()

    if args.action == "notice":
        # A SessionStart hook: never fail, never print anything but the one
        # JSON object Claude Code reads, and print nothing at all most days.
        try:
            msg = today.notice(config)
        except Exception:
            msg = None
        if msg:
            print(_json.dumps({
                "systemMessage": msg,
                "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": msg},
            }))
        return 0

    day = _date.fromisoformat(args.date) if getattr(args, "date", "") else None
    try:
        if args.action == "add":
            e = today.add(config, args.type, args.text, args.url)
            print("%s %s: %s" % ("added" if e["added"] else "already there,", e["type"], e["title"]))
        elif args.action == "prune":
            for p in today.prune(config):
                print("removed %s" % p)
        elif args.action == "show":
            res = today.build(config, day)
            for e in res["entries"]:
                print("%-8s %s%s" % (e["type"], e["title"],
                                     ("  - " + e["summary"][:90]) if e.get("summary") else ""))
            print("(%d entries, %s)" % (len(res["entries"]), res["path"]))
        elif args.action == "run":
            res = today.build(config, day)
            d = day or __import__("datetime").datetime.now().astimezone().date()
            state = today._load_state(config)
            unchanged = (state.get("date") == d.isoformat()
                         and state.get("digest") == today._digest(res["entries"]))
            if res["entries"] and not unchanged:
                doc = today.publish(config, d, res["entries"])
                print("published %s: %s" % (doc["date"], doc["counts"]))
            elif args.verbose:
                print("nothing new for %s" % d.isoformat())
            # Catchup's calendar reads the daily totals, which nothing else
            # refreshes on a schedule. The last few days are enough: a session
            # resumed late can still change yesterday.
            try:
                from . import daily
                from datetime import timedelta as _td
                daily.publish(since=(d - _td(days=3)).isoformat())
            except Exception as exc:
                print("agentprobe: daily totals: %s" % exc, file=sys.stderr)
            today.prune(config)
    except Exception as exc:
        print("agentprobe: today: %s" % exc, file=sys.stderr)
        return 1
    return 0


def cmd_member(args: argparse.Namespace) -> int:
    """Dashboard access: who can sign in, and as admin, collaborator or guest."""
    from .members import Members, MemberError, role_of
    from .store import AuthError

    try:
        members = Members()
        if args.action == "add":
            r = members.set_role(args.email, args.role)
            print("%s %s as %s" % ("created" if r["created"] else "updated", r["email"], r["role"]))
            if r["reset_link"]:
                print("send them this link to set a password:\n  %s" % r["reset_link"])
            else:
                print("they must sign out and back in for the new role to apply")
        elif args.action == "list":
            for u in sorted(members.list(), key=lambda u: u.get("email", "")):
                print("%-40s %-13s %s" % (u.get("email", "?"), role_of(u) or "-",
                                          "disabled" if u.get("disabled") else ""))
        elif args.action == "remove":
            print("disabled %s" % args.email if members.remove(args.email) else "no such account")
    except (MemberError, AuthError) as exc:
        print("agentprobe: %s" % exc, file=sys.stderr)
        return 1
    return 0


def cmd_publish_docs(args: argparse.Namespace) -> int:
    """Publish the markdown content tree to Firestore, one collection per kind."""
    from .content.kinds import BY_FOLDER
    from .content.sync import NotMounted, publish
    from .store import Firestore

    config = Config.load()
    try:
        stats = publish(Firestore(config), args.path or config.content_root, dry_run=args.dry_run,
                        reconcile=args.reconcile, force=args.force)
    except NotMounted as exc:
        print("agentprobe: %s" % exc, file=sys.stderr)
        return 1

    print("markdown found : %d" % stats["found"])
    for kind, n in sorted(stats["kinds"].items()):
        print("  %-12s -> %-12s %d" % (kind, BY_FOLDER[kind].collection, n))
    print("changed        : %d" % stats["changed"])
    print("stale          : %d" % stats["stale"])
    for line in stats["errors"]:
        print("  ERROR    %s" % line, file=sys.stderr)
    for line in stats["dangling"]:
        print("  dangling %s" % line)
    if args.dry_run:
        print("  (dry run - nothing written)")
    else:
        print("written %d, removed %d" % (stats["written"], stats["removed"]))
    return 1 if stats["errors"] else 0


def cmd_mcp(args: argparse.Namespace) -> int:
    """Serve the memory and archive tools over MCP on stdio.

    Never prints to stdout itself - that stream is the protocol. The client
    launches this; it is not meant to be run interactively.
    """
    from .mcp_server import main as serve

    return serve(Config.load())


def cmd_doctor(args: argparse.Namespace) -> int:
    """Report setup state. Exits with the failure count, so a caller can branch."""
    from .doctor import main as run_doctor

    if args.all_users:
        from .doctor import all_users

        extra = []
        if args.no_auth:
            extra.append("--no-auth")
        if args.offline:
            extra.append("--offline")
        return all_users(extra)

    return run_doctor(Config.load(), auth=not args.no_auth,
                      network=not args.offline, as_json=args.json)


def cmd_clean(args: argparse.Namespace) -> int:
    """Delete old local copies that are already safe in the cloud. See clean.py."""
    from .clean import clean

    config = Config.load()
    try:
        from .store import State
    except ImportError as exc:
        # Without the push state nothing can be shown to be safe, so nothing goes.
        print("agentprobe: cannot verify what was pushed, deleting nothing: %s" % exc,
              file=sys.stderr)
        return 1

    s = clean(config, State(config), days=args.days, dry_run=args.dry_run)
    verb = "would remove" if args.dry_run else "removed"
    print("transcripts older than %d days : %d" % (args.days, s["transcripts_old"]))
    print("  %-26s %d  (%.1f MB)" % (verb, s["transcripts_removed"], s["bytes"] / 1e6))
    print("  kept, not pushed yet       %d" % s["transcripts_kept_unpushed"])
    print("  kept, unreadable           %d" % s["transcripts_kept_unreadable"])
    print("staged files %s : %d, kept (not published yet) : %d" % (verb, s["staged_removed"], s["staged_kept"]))
    return 0


def cmd_daily(args: argparse.Namespace) -> int:
    """Publish per-day totals. Counts only - see daily.py for why."""
    from .daily import COLLECTION, publish
    from .store import Firestore

    stats = publish(Firestore(Config.load()), since=args.since, dry_run=args.dry_run)
    print("days       : %d" % stats["days"])
    print("sessions   : %d" % stats["sessions"])
    if args.dry_run:
        print("  (dry run - nothing written)")
    else:
        print("written to %s/ : %d" % (COLLECTION, stats.get("written", 0)))
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    config = Config.load()
    sessions = _collect(config)
    items = extract_many(sessions)

    def as_json(s: Session) -> dict:
        d = s.summary_doc()
        d["commands"] = [c.to_dict() for c in s.commands]
        d["files"] = [f.to_dict() for f in s.files]
        return d

    payload = {"sessions": [as_json(s) for s in sessions], "context": [i.to_dict() for i in items]}
    with open(args.path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
    print("wrote %s (%d sessions, %d context items)" % (args.path, len(sessions), len(items)))
    return 0


# --------------------------------------------------------------------------- #


def main(argv: Optional[List[str]] = None) -> int:
    # Shared flags are declared on a parent so they work on either side of the
    # subcommand - `agentprobe -v push` and `agentprobe push -v` both being
    # natural things to type, and the hook command reads better with the flag last.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-v", "--verbose", action="store_true")
    common.add_argument("-q", "--quiet", action="store_true")

    parser = argparse.ArgumentParser(prog="agentprobe", description=__doc__, parents=[common])
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("status", help="show configuration and pending work", parents=[common])

    push = sub.add_parser("push", help="push changed sessions to Firestore", parents=[common])
    push.add_argument("--force", action="store_true", help="ignore state, push everything")
    push.add_argument("--detach", action="store_true",
                      help="start the push in the background and return at once (for hooks)")

    export = sub.add_parser("export", help="dump parsed sessions to JSON", parents=[common])
    export.add_argument("path")

    sub.add_parser("mcp", parents=[common],
                   help="serve memory and archive tools over MCP (stdio)")

    doc = sub.add_parser("doctor", parents=[common],
                         help="check what is set up on this machine")
    doc.add_argument("--json", action="store_true", help="machine-readable output")
    doc.add_argument("--no-auth", action="store_true",
                     help="skip the `gh`/`glab`/`firebase` auth probes")
    doc.add_argument("--offline", action="store_true", help="skip the Firestore round trip")
    doc.add_argument("--all-users", action="store_true",
                     help="check every account with a login shell (needs root)")

    cl = sub.add_parser("clean", parents=[common],
                        help="delete old local transcripts already pushed (never unpushed ones)")
    cl.add_argument("--days", type=int, default=7, help="age in days by last modification (default 7)")
    cl.add_argument("--dry-run", action="store_true", help="report only, delete nothing")

    day = sub.add_parser("daily", parents=[common],
                         help="publish per-day activity totals (counts only)")
    day.add_argument("--since", default="", help="YYYY-MM-DD lower bound")
    day.add_argument("--dry-run", action="store_true")

    pub = sub.add_parser("publish-docs", parents=[common],
                         help="publish the markdown content tree to Firestore")
    pub.add_argument("path", nargs="?", default="",
                     help="the content directory (default: content_root from config)")
    pub.add_argument("--dry-run", action="store_true")
    pub.add_argument("--reconcile", action="store_true",
                     help="also delete Firestore documents with no file, not only ones this machine published")
    pub.add_argument("--force", action="store_true", help="rewrite every document, changed or not")

    tod = sub.add_parser("today", parents=[common],
                         help="the day's running record (Today.jsonl) and end-of-day note")
    tod_sub = tod.add_subparsers(dest="action", required=True)
    tod_run = tod_sub.add_parser("run", parents=[common], help="rebuild, publish if anything changed, prune (the timer)")
    tod_run.add_argument("--date", default="", help="YYYY-MM-DD, default today (local)")
    tod_show = tod_sub.add_parser("show", parents=[common], help="print the day's entries")
    tod_show.add_argument("--date", default="")
    tod_add = tod_sub.add_parser("add", help="add a meeting, task or note the sources cannot see")
    tod_add.add_argument("type", choices=("meeting", "task", "note"))
    tod_add.add_argument("text")
    tod_add.add_argument("--url", default="")
    tod_sub.add_parser("prune", help="delete Today.jsonl folders older than three days")
    tod_sub.add_parser("notice", help="SessionStart hook: mention today's note after 17:00")

    mem = sub.add_parser("member", parents=[common],
                         help="manage who can sign in to the dashboard, and as what")
    mem_sub = mem.add_subparsers(dest="action", required=True)
    mem_add = mem_sub.add_parser("add", help="create or update a member")
    mem_add.add_argument("email")
    mem_add.add_argument("role", choices=("admin", "collaborator", "guest"))
    mem_sub.add_parser("list", help="every account and its role")
    mem_rm = mem_sub.add_parser("remove", help="revoke access (disables, does not delete)")
    mem_rm.add_argument("email")

    args = parser.parse_args(argv)

    if args.command == "push":
        return cmd_push(args)
    if args.command == "export":
        return cmd_export(args)
    if args.command == "mcp":
        return cmd_mcp(args)
    if args.command == "doctor":
        return cmd_doctor(args)
    if args.command == "clean":
        return cmd_clean(args)
    if args.command == "daily":
        return cmd_daily(args)
    if args.command == "publish-docs":
        return cmd_publish_docs(args)
    if args.command == "member":
        return cmd_member(args)
    if args.command == "today":
        return cmd_today(args)
    return cmd_status(args)


if __name__ == "__main__":
    sys.exit(main())
