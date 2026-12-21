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

Run from the project root (or set DEJA_VU_PROJECT_DIR). Python 3.10+, standard library only.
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
    """Each check runs on its own: one broken file shows up as a FAIL line and the rest still run."""
    import time
    from common import memory_dir, memory_path, read_text, recent_errors
    problems = 0
    out(f"Déjà Vu doctor: project {root}")
    out(f"  python {sys.version.split()[0]} ({sys.executable})")

    def check(label, fn):
        nonlocal problems
        try:
            problems += fn() or 0
        except Exception as e:  # noqa: BLE001
            problems += 1
            out(f"  FAIL {label}: {type(e).__name__}: {e}")

    def lessons_check():
        lessons = memory_path(root, "lessons.md")
        if not os.path.exists(lessons):
            out("  --   no lessons.md yet (run setup)")
            return 0
        name = os.path.relpath(lessons, root)
        try:
            n = len(lessons_match.load_lessons(lessons))
            lint = lessons_match.lint_lessons(lessons)
        except OSError as e:
            out(f"  FAIL lessons file unreadable: {e}")
            return 1
        out(f"  ok   lessons: {n} tagged lessons in {name}")
        for line_no, msg in lint[:20]:
            out(f"  WARN {name}:{line_no}: {msg}")
        if len(lint) > 20:
            out(f"  WARN ... and {len(lint) - 20} more lesson warning(s)")
        return 0

    def mistakes_check():
        path = os.path.join(root, "MISTAKES.md")
        if os.path.isdir(path):
            out("  FAIL MISTAKES.md is a directory")
            return 1
        out("  " + ("ok   MISTAKES.md found" if os.path.exists(path) else "--   no MISTAKES.md yet"))
        if os.path.exists(path):
            read_text(path)
        return 0

    def guard_check():
        bad = 0
        for command, must_block in SELF_TEST:
            blocked = guard.evaluate("Bash", command=command, cwd=root, root=root) is not None
            good = blocked == must_block
            bad += not good
            out(f"  {'ok' if good else 'FAIL'}   guard {'blocks' if blocked else 'allows'}: {command}")
        return bad

    def rules_check():
        res = guard.load_project_rules(root)
        found = list(res[2]) if isinstance(res, tuple) and len(res) > 2 and res[2] else []
        for problem in found:
            out(f"  FAIL guard-rules.json: {problem}")
        return len(found)

    def wired_check():
        wired = []
        for agent, paths in HOOK_CONFIGS.items():
            for p in paths:
                full = os.path.expanduser(p) if p.startswith("~") else os.path.join(root, p)
                try:
                    if "hook.py" in read_text(full):
                        wired.append(f"{agent} ({p})")
                except OSError:
                    pass
        out("  " + (f"ok   hooks wired for: {', '.join(wired)}" if wired else
                    "--   no hook config found here (fine if installed as a plugin; otherwise run install.py)"))
        return 0

    def errors_check():
        n = recent_errors(root, time.time() - 7 * 86400)
        log = os.path.relpath(os.path.join(memory_dir(root), 'logs', 'errors.log'), root)
        out("  " + (f"WARN {n} hook error(s) in the last 7 days: see {log}" if n else "ok   no hook errors in the last 7 days"))
        return bool(n)

    def maps_check():
        out("  " + (map_check.status(root) or "ok   code maps up to date (or none)").replace("\n", "\n       "))
        return 0

    check("lessons", lessons_check)
    check("MISTAKES.md", mistakes_check)
    check("guard self-test", guard_check)
    check("guard-rules.json", rules_check)
    check("hook config", wired_check)
    check("errors.log", errors_check)
    check("code maps", maps_check)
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
        lessons_match.reset(session, root)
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
        return lessons_report.main(args)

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
