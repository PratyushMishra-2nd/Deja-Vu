"""SessionStart hook: tell Claude when a code map is out of date. Never blocks; any error exits 0 silently.

Code maps are AI-written files in .claude/maps/*.md (made by `/deja-vu map`). Each one records the commit it
was built from, one marker per repo it covers:

    <!-- deja-vu-map repo=. commit=3f2a9c1 -->
    <!-- deja-vu-map repo=backend commit=88e01d4 -->

On session start this compares each marker with the repo's HEAD. If the code moved, it adds a short note
to context: how many commits behind, and which mapped files changed, so Claude confirms those rows in the
code before trusting them and refreshes the map when it next touches that area. It never rebuilds the map
itself (that needs Claude), so session start stays fast.

Test: python map_check.py --test   (prints the note for the current project, or "(maps up to date)")
"""
import json
import os
import re
import subprocess
import sys

MARKER_RE = re.compile(r"<!--\s*deja-vu-map\s+repo=(\S+)\s+commit=([0-9a-fA-F]{4,40})\s*-->")
MAX_FILES = 8


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=5,
                       encoding="utf-8", errors="replace")
    return r.stdout.strip() if r.returncode == 0 else None


def stale_notes(root):
    maps_dir = os.path.join(root, ".claude", "maps")
    if not os.path.isdir(maps_dir):
        return []
    notes = []
    for name in sorted(os.listdir(maps_dir)):
        if not name.endswith(".md"):
            continue
        with open(os.path.join(maps_dir, name), encoding="utf-8", errors="replace") as f:
            head = f.read(4000)
        for repo_rel, commit in MARKER_RE.findall(head):
            repo = os.path.normpath(os.path.join(root, repo_rel))
            head_sha = git(repo, "rev-parse", "HEAD")
            if not head_sha or head_sha.startswith(commit):
                continue
            behind = git(repo, "rev-list", "--count", f"{commit}..HEAD")
            changed = git(repo, "diff", "--name-only", commit, "HEAD")
            if behind is None or changed is None:
                notes.append(f"- .claude/maps/{name} ({repo_rel}): built from {commit[:7]}, which is not in this "
                             "checkout's history. Treat the whole map as unverified.")
                continue
            files = [c for c in changed.splitlines() if c]
            if not files:
                continue
            shown = ", ".join(files[:MAX_FILES]) + (f" (+{len(files) - MAX_FILES} more)" if len(files) > MAX_FILES else "")
            notes.append(f"- .claude/maps/{name} ({repo_rel}): {behind} commits behind; changed since: {shown}")
    return notes


def message(notes):
    return ("Code maps are out of date:\n" + "\n".join(notes) + "\n"
            "Before relying on a map row that involves a changed file, confirm it in the code. When you next work "
            "in that area, update those rows and the map's commit marker (deja-vu skill, 'Code maps').")


def main():
    if "--test" in sys.argv:
        notes = stale_notes(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
        print(message(notes) if notes else "(maps up to date)")
        return
    data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    root = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or os.getcwd()
    notes = stale_notes(root)
    if notes:
        out = {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": message(notes)}}
        sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(0)
