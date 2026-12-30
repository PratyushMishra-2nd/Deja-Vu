"""Shared paths for every Déjà Vu script, whatever agent runs it.

Project memory lives in <project>/.deja-vu/ (lessons.md, guard-rules.json, maps/, logs/, backups/).
Older projects that keep it in .claude/ (lessons.md there) are still read from .claude/.
"""
import json
import os
import time

AGENT_DIR_ENV = ("DEJA_VU_PROJECT_DIR", "CLAUDE_PROJECT_DIR", "GEMINI_PROJECT_DIR", "CURSOR_PROJECT_DIR")


def project_dir(cwd=None):
    for name in AGENT_DIR_ENV:
        if os.environ.get(name):
            return os.environ[name]
    return cwd if isinstance(cwd, str) and cwd else os.getcwd()


def decode_text(data):
    """Bytes -> str. UTF-16 (BOM) and UTF-8 (with or without BOM); never raises on bad bytes."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def read_text(path):
    """Read a text file the way every Déjà Vu reader should: BOM-safe, UTF-16 aware, bad bytes replaced.
    Raises OSError if the path cannot be read (missing, a directory, ...)."""
    with open(path, "rb") as f:
        return decode_text(f.read())


def memory_dir(root):
    new = os.path.join(root, ".deja-vu")
    old = os.path.join(root, ".claude")
    if not os.path.isdir(new) and os.path.exists(os.path.join(old, "lessons.md")):
        return old
    return new


LEGACY_FILES = ("lessons.md", "guard-rules.json", "config.json", "maps")


def memory_path(root, *parts):
    """Path under .deja-vu/. Per file, an older .claude/ copy is used while no .deja-vu/ copy exists, so
    upgrading (which creates .deja-vu/backups/) never hides a legacy lessons.md."""
    new = os.path.join(memory_dir(root), *parts)
    if parts and parts[0] in LEGACY_FILES and not os.path.exists(new):
        old = os.path.join(root, ".claude", *parts)
        if os.path.exists(old):
            return old
    return new


def rel(root, path):
    return os.path.relpath(path, root).replace("\\", "/")


def load_config(root):
    """.deja-vu/config.json, e.g. {"fail_closed": true}. Missing or broken file -> defaults."""
    try:
        cfg = json.loads(read_text(memory_path(root, "config.json")))
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def truthy(value):
    """Strict boolean: JSON true, or the strings "true" / "1" / "yes" (any case). "false", "0", 0, 1 are not true."""
    if value is True:
        return True
    return isinstance(value, str) and value.strip().lower() in ("true", "1", "yes")


def fail_closed(root):
    try:
        return truthy(os.environ.get("DEJA_VU_FAIL_CLOSED")) or truthy(load_config(root).get("fail_closed"))
    except Exception:
        return False


LOG_MAX_BYTES = 256 * 1024
LOG_DEDUPE_SECONDS = 60


def log_error(root, where):
    """Record an internal error so a silently failing hook is visible (errors.log, session-start warning, doctor).

    Call it from an except block. Never raises. Rotates errors.log to errors.log.1 past 256 KB, and skips an entry
    whose traceback equals the previous one's when that was written less than a minute ago."""
    try:
        import traceback  # slow to import, and only needed when something broke
        path = memory_path(root, "logs", "errors.log")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        body = traceback.format_exc()
        now = time.time()
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        if size > LOG_MAX_BYTES:
            os.replace(path, path + ".1")
            size = 0
        if size:
            with open(path, "rb") as f:
                f.seek(max(0, size - 16384))
                tail = f.read().decode("utf-8", "replace").replace("\r\n", "\n")
            i = tail.rfind("\n=== ") if "\n=== " in tail else (0 if tail.startswith("=== ") else -1)
            if i >= 0:
                entry = tail[i:].lstrip("\n")
                head, _, last_body = entry.partition("\n")
                if last_body.strip() == body.strip():
                    try:
                        when = time.mktime(time.strptime(head[4:23], "%Y-%m-%dT%H:%M:%S"))
                    except ValueError:
                        when = 0
                    if now - when < LOG_DEDUPE_SECONDS:
                        return
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"=== {time.strftime('%Y-%m-%dT%H:%M:%S')} {where}\n{body}\n")
    except Exception:
        pass


def recent_errors(root, since_ts):
    """Number of errors.log entries newer than since_ts (epoch seconds)."""
    try:
        path = memory_path(root, "logs", "errors.log")
        with open(path, encoding="utf-8", errors="replace") as f:
            stamps = [line[4:23] for line in f if line.startswith("=== ")]
    except (OSError, TypeError, ValueError):
        return 0
    n = 0
    for st in stamps:
        try:
            if time.mktime(time.strptime(st, "%Y-%m-%dT%H:%M:%S")) >= since_ts:
                n += 1
        except ValueError:
            pass
    return n
