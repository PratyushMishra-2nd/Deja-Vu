"""Shared paths for every Déjà Vu script, whatever agent runs it.

Project memory lives in <project>/.deja-vu/ (lessons.md, guard-rules.json, maps/, logs/, backups/).
Older projects that keep it in .claude/ (lessons.md there) are still read from .claude/.
"""
import json
import os
import time
import traceback

AGENT_DIR_ENV = ("DEJA_VU_PROJECT_DIR", "CLAUDE_PROJECT_DIR", "GEMINI_PROJECT_DIR", "CURSOR_PROJECT_DIR")


def project_dir(cwd=None):
    for name in AGENT_DIR_ENV:
        if os.environ.get(name):
            return os.environ[name]
    return cwd or os.getcwd()


def memory_dir(root):
    new = os.path.join(root, ".deja-vu")
    old = os.path.join(root, ".claude")
    if not os.path.isdir(new) and os.path.exists(os.path.join(old, "lessons.md")):
        return old
    return new


def memory_path(root, *parts):
    return os.path.join(memory_dir(root), *parts)


def rel(root, path):
    return os.path.relpath(path, root).replace("\\", "/")


def load_config(root):
    """.deja-vu/config.json, e.g. {"fail_closed": true}. Missing or broken file -> defaults."""
    try:
        with open(memory_path(root, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {}


def fail_closed(root):
    return os.environ.get("DEJA_VU_FAIL_CLOSED") == "1" or bool(load_config(root).get("fail_closed"))


def log_error(root, where):
    """Record an internal error so a silently failing hook is visible (errors.log, session-start warning, doctor)."""
    try:
        path = memory_path(root, "logs", "errors.log")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"=== {time.strftime('%Y-%m-%dT%H:%M:%S')} {where}\n{traceback.format_exc()}\n")
    except OSError:
        pass


def recent_errors(root, since_ts):
    """Number of errors.log entries newer than since_ts (epoch seconds)."""
    path = memory_path(root, "logs", "errors.log")
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            stamps = [line[4:23] for line in f if line.startswith("=== ")]
    except OSError:
        return 0
    n = 0
    for st in stamps:
        try:
            if time.mktime(time.strptime(st, "%Y-%m-%dT%H:%M:%S")) >= since_ts:
                n += 1
        except ValueError:
            pass
    return n
