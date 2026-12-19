"""Shared paths for every Déjà Vu script, whatever agent runs it.

Project memory lives in <project>/.deja-vu/ (lessons.md, guard-rules.json, maps/, logs/, backups/).
Older projects that keep it in .claude/ (lessons.md there) are still read from .claude/.
"""
import os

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
