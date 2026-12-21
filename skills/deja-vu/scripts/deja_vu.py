"""Déjà Vu command line: the same engine the hooks use, for any agent that can run a shell command.

Agents without hooks follow AGENTS.md, which tells them to call these before acting:

  python deja_vu.py recall "<the user's request>"      # lessons matching a task
  python deja_vu.py recall --path src/billing/tax.ts   # lessons for a file before editing it
  python deja_vu.py recall --cmd "psql -c 'update …'"  # lessons for a command before running it
  python deja_vu.py recall --explain "<prompt>"         # every keyword hit with its score (find near-misses)
  python deja_vu.py check-cmd "git push -f origin main" # exit 2 + message if the guard would block it
  python deja_vu.py check-path .env                     # same, for reading/editing a file
  python deja_vu.py maps                                # is any code map stale?
  python deja_vu.py report                              # which lessons fire / never fire / fail anyway
  python deja_vu.py stale                               # memory rules naming files/functions that are gone
  python deja_vu.py doctor                              # self-test: guard works, hooks wired, recent errors

Run from the project root (or set DEJA_VU_PROJECT_DIR). Python 3.8+, standard library only.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import guard  # noqa: E402
import lessons_match  # noqa: E402
import map_check  # noqa: E402
from common import project_dir  # noqa: E402


def out(text):
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))


HOOK_CONFIGS = {
    "claude": [".claude/settings.json", "~/.claude/settings.json"],
    "codex": [".codex/hooks.json", "~/.codex/hooks.json"],
    "gemini": [".gemini/settings.json", "~/.gemini/settings.json"],
    "antigravity": [".agents/hooks.json", "~/.gemini/config/hooks.json"],
    "cursor": [".cursor/hooks.json", "~/.cursor/hooks.json"],
    "copilot": [".github/hooks/deja-vu.json", "~/.copilot/hooks/deja-vu.json"],
    "devin": [".devin/hooks.v1.json", "~/.config/devin/config.json"],
}
SELF_TEST = [  # (command, must block?)
    ("git push -f origin main", True), ('bash -c "git stash"', True), ("git commit --no-verify -m x", True),
    ("cat .env", True), ("git status", False), ('git commit -m "about --no-verify"', False),
]


def doctor(root):
    import time
    from common import memory_dir, recent_errors
    problems = 0
    out(f"Déjà Vu doctor: project {root}")
    out(f"  python {sys.version.split()[0]} ({sys.executable})")
    mem = memory_dir(root)
    lessons = os.path.join(mem, "lessons.md")
    if os.path.exists(lessons):
        try:
            out(f"  ok   lessons: {len(lessons_match.load_lessons(lessons))} tagged lessons in {os.path.relpath(lessons, root)}")
        except OSError as e:
            problems += 1
            out(f"  FAIL lessons file unreadable: {e}")
    else:
        out("  --   no lessons.md yet (run setup)")
    out("  " + ("ok   MISTAKES.md found" if os.path.exists(os.path.join(root, "MISTAKES.md")) else "--   no MISTAKES.md yet"))
    for command, must_block in SELF_TEST:
        blocked = guard.evaluate("Bash", command=command, cwd=root, root=root) is not None
        good = blocked == must_block
        problems += not good
        out(f"  {'ok' if good else 'FAIL'}   guard {'blocks' if blocked else 'allows'}: {command}")
    wired = []
    for agent, paths in HOOK_CONFIGS.items():
        for p in paths:
            full = os.path.expanduser(p) if p.startswith("~") else os.path.join(root, p)
            try:
                with open(full, encoding="utf-8") as f:
                    if "hook.py" in f.read():
                        wired.append(f"{agent} ({p})")
            except OSError:
                pass
    out("  " + (f"ok   hooks wired for: {', '.join(wired)}" if wired else
                "--   no hook config found here (fine if installed as a plugin; otherwise run install.py)"))
    n = recent_errors(root, time.time() - 7 * 86400)
    problems += bool(n)
    out("  " + (f"WARN {n} hook error(s) in the last 7 days: see {os.path.relpath(os.path.join(mem, 'logs', 'errors.log'), root)}"
                if n else "ok   no hook errors in the last 7 days"))
    out("  " + (map_check.status(root) or "ok   code maps up to date (or none)").replace("\n", "\n       "))
    out("healthy" if not problems else f"{problems} problem(s)")
    return 1 if problems else 0


def main(argv):
    if not argv or argv[0] in ("-h", "--help", "help"):
        out(__doc__)
        return 0
    cmd, args = argv[0], argv[1:]
    root = project_dir()

    if cmd == "recall" and args[:1] == ["--explain"]:
        from common import memory_path
        lessons_file = memory_path(root, "lessons.md")
        rows = lessons_match.explain(lessons_match.load_lessons(lessons_file), " ".join(args[1:])) \
            if os.path.exists(lessons_file) else []
        for score, rule, hits in rows:
            state = "fires" if score >= lessons_match.MIN_SCORE else "near-miss"
            out(f"[{state}, score {score}: {', '.join(hits)}] {rule[:110]}")
        out("" if rows else "(no keyword hits)")
        return 0

    if cmd == "recall":
        kind = "prompt"
        if args and args[0] in ("--path", "--cmd"):
            kind, args = args[0][2:], args[1:]
        # The CLI has no session; a fixed id would hide lessons on the second call, so never filter.
        session = "cli-%d" % os.getpid()
        text = lessons_match.recall(root, session, kind, " ".join(args), tool="edit")
        lessons_match.reset(session)
        out(text or "(no matching lessons)")
        return 0

    if cmd in ("check-cmd", "check-path"):
        value = " ".join(args)
        msg = (guard.evaluate("Bash", command=value, cwd=os.getcwd(), root=root) if cmd == "check-cmd"
               else guard.evaluate("Read", path=value, cwd=os.getcwd(), root=root))
        if msg:
            out("BLOCKED: " + msg)
            return 2
        out("ok")
        return 0

    if cmd == "maps":
        out(map_check.status(root) or "(maps up to date)")
        return 0

    if cmd == "report":
        import lessons_report
        lessons_report.main()
        return 0

    if cmd == "stale":
        import check_memory
        sys.argv = [sys.argv[0]] + args
        check_memory.main()
        return 0

    if cmd == "doctor":
        return doctor(root)

    out(f"unknown command: {cmd}\n\n{__doc__}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
