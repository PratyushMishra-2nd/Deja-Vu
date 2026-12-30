"""SessionStart hook: tell Claude when a code map is out of date. Never blocks; any error exits 0 silently.

Code maps are AI-written files in .deja-vu/maps/*.md (made by `/deja-vu map`). Each one records the commit it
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
import sys

from common import memory_path, project_dir, read_text, rel

MARKER_RE = re.compile(r"<!--\s*deja-vu-map\s+repo=(\S+)\s+commit=([0-9a-fA-F]{4,40})\s*-->")
MAX_FILES = 8
MAX_MARKERS = 20  # markers checked per run (one git call each)


def git(repo, *args):
    """Run git; None on any failure (git missing from PATH, timeout, not a repo, non-zero exit)."""
    import subprocess  # here, not at the top: hook.py loads this file on every tool call
    try:
        r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=5,
                           encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def inside(root, path):
    """True when path resolves (symlinks included) to root or somewhere below it."""
    try:
        root, path = os.path.realpath(root), os.path.realpath(path)
        return os.path.commonpath([root, path]) == root
    except ValueError:  # different drives
        return False


def stale_notes(root):
    maps_dir = memory_path(root, "maps")
    if not os.path.isdir(maps_dir):
        return []
    notes, checked = [], 0
    for name in sorted(os.listdir(maps_dir)):
        full = os.path.join(maps_dir, name)
        if not name.endswith(".md") or not os.path.isfile(full):
            continue
        try:
            text = read_text(full)
        except OSError:
            continue
        for repo_rel, commit in MARKER_RE.findall(text):
            repo = os.path.normpath(os.path.join(root, repo_rel))
            if not inside(root, repo):
                continue  # a map may only point inside its own project
            checked += 1
            if checked > MAX_MARKERS:
                return notes
            head_sha = git(repo, "rev-parse", "HEAD")
            if not head_sha or head_sha.startswith(commit):
                continue
            behind = git(repo, "rev-list", "--count", f"{commit}..HEAD")
            changed = git(repo, "diff", "--name-only", commit, "HEAD")
            if behind is None or changed is None:
                notes.append(f"- {rel(root, maps_dir)}/{name} ({repo_rel}): built from {commit[:7]}, which is not in this "
                             "checkout's history. Treat the whole map as unverified.")
                continue
            # Only files the map talks about (full path or file name): other commits don't make its rows wrong.
            files = [c for c in changed.splitlines() if c and (c in text or os.path.basename(c) in text)]
            if not files:
                continue
            shown = ", ".join(files[:MAX_FILES]) + (f" (+{len(files) - MAX_FILES} more)" if len(files) > MAX_FILES else "")
            notes.append(f"- {rel(root, maps_dir)}/{name} ({repo_rel}): {behind} commits behind; changed since: {shown}")
    return notes


def message(notes):
    return ("Code maps are out of date:\n" + "\n".join(notes) + "\n"
            "Before relying on a map row that involves a changed file, confirm it in the code. When you next work "
            "in that area, update those rows and the map's commit marker (deja-vu skill, Mode 4).")


def status(root):
    """Agent-neutral entry point: the staleness note, or None."""
    notes = stale_notes(root)
    return message(notes) if notes else None


def main():
    if "--test" in sys.argv:
        print(status(project_dir()) or "(maps up to date)")
        return
    import hook
    hook.run("claude")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(0)
