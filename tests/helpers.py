"""Shared helpers for the Déjà Vu test suite (stdlib unittest only)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SKILL = os.path.join(REPO, "skills", "deja-vu")
SCRIPTS = os.path.join(SKILL, "scripts")
TEMPLATES = os.path.join(SKILL, "templates")

if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

SAMPLE_LESSONS = """# Lessons

- DD-MM-YY: Measure before blaming a query. [kw: slow!, latency, timeout]
- DD-MM-YY: Read the importer upsert key first. [kw: upload, import] [path: *import*]
- DD-MM-YY: Check the cache expiry. [kw: cache] [cmd: expireafterwrite]
"""


def unique_session(prefix="t"):
    return f"{prefix}-{uuid.uuid4().hex}"


def make_project(lessons_text=None):
    """A fresh temp project dir. If lessons_text is given it is written to .deja-vu/lessons.md."""
    root = tempfile.mkdtemp(prefix="dejavu-test-")
    if lessons_text is not None:
        mem = os.path.join(root, ".deja-vu")
        os.makedirs(mem, exist_ok=True)
        with open(os.path.join(mem, "lessons.md"), "w", encoding="utf-8") as f:
            f.write(lessons_text)
    return root


def write(root, rel_path, text):
    path = os.path.join(root, *rel_path.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


def child_env(extra=None):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    if extra:
        env.update(extra)
    return env


def run_hook(agent, payload, event=None, env=None, cwd=None):
    """Run hook.py <agent> [event] with payload on stdin. Returns (exit_code, stdout, stderr)."""
    args = [sys.executable, os.path.join(SCRIPTS, "hook.py"), agent]
    if event:
        args.append(event)
    data = payload if isinstance(payload, (bytes, str)) else json.dumps(payload)
    if isinstance(data, str):
        data = data.encode("utf-8")
    p = subprocess.run(args, input=data, capture_output=True, env=child_env(env), cwd=cwd, timeout=60)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def run_script(name, *args, env=None, cwd=None):
    p = subprocess.run([sys.executable, os.path.join(SCRIPTS, name), *args], capture_output=True,
                       env=child_env(env), cwd=cwd, timeout=120)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def git(repo, *args, check=True):
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {p.stdout}\n{p.stderr}")
    return p


def make_git_repo(root):
    """git init + local identity in root. Skips the calling test if git is missing."""
    if shutil.which("git") is None:
        raise unittest.SkipTest("git not installed")
    git(root, "init", "-q")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    git(root, "config", "commit.gpgsign", "false")
    git(root, "config", "core.autocrlf", "false")
    return root


class ProjectCase(unittest.TestCase):
    """Fresh temp project per test, DEJA_VU_PROJECT_DIR pointing at it, env restored afterwards."""
    LESSONS = None

    def setUp(self):
        self.root = make_project(self.LESSONS)
        self._saved_env = os.environ.get("DEJA_VU_PROJECT_DIR")
        os.environ["DEJA_VU_PROJECT_DIR"] = self.root
        self.session = unique_session()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        if self._saved_env is None:
            os.environ.pop("DEJA_VU_PROJECT_DIR", None)
        else:
            os.environ["DEJA_VU_PROJECT_DIR"] = self._saved_env
        try:
            import lessons_match
            os.remove(lessons_match.state_path(self.session))
        except OSError:
            pass
        shutil.rmtree(self.root, ignore_errors=True)
