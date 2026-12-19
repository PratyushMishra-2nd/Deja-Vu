"""Déjà Vu command line: the same engine the hooks use, for any agent that can run a shell command.

Agents without hooks follow AGENTS.md, which tells them to call these before acting:

  python deja_vu.py recall "<the user's request>"      # lessons matching a task
  python deja_vu.py recall --path src/billing/tax.ts   # lessons for a file before editing it
  python deja_vu.py recall --cmd "psql -c 'update …'"  # lessons for a command before running it
  python deja_vu.py check-cmd "git push -f origin main" # exit 2 + message if the guard would block it
  python deja_vu.py check-path .env                     # same, for reading/editing a file
  python deja_vu.py maps                                # is any code map stale?
  python deja_vu.py report                              # which lessons fire / never fire / fail anyway
  python deja_vu.py stale                               # memory rules naming files/functions that are gone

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


def main(argv):
    if not argv or argv[0] in ("-h", "--help", "help"):
        out(__doc__)
        return 0
    cmd, args = argv[0], argv[1:]
    root = project_dir()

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

    out(f"unknown command: {cmd}\n\n{__doc__}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
