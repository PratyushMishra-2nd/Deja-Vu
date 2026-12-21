"""Inject matching past lessons into Claude's context. Never blocks: any error exits 0 silently.

Reads <project>/.deja-vu/lessons.md (or .claude/lessons.md in older setups). Each lesson is one line:
    - DD-MM-YY: rule (what went wrong) [kw: word, word!, two words] [path: *glob*] [cmd: text]

UserPromptSubmit : scores lessons by [kw: ...] against the prompt, adds the top MAX_LESSONS.
PostToolUse      : adds lessons whose [path: ...] glob matches the file touched, or whose [cmd: ...]
                   text appears in the shell command run. Catches work the prompt never named.
SessionStart     : (compact|clear) forgets what was added, since compaction may have dropped it.

Each lesson is added once per session. Injections are logged to .deja-vu/logs/lessons.jsonl so you can
see which lessons actually fire.

Test:  python lessons_match.py --test "prompt text"
       python lessons_match.py --test-path "src/billing/invoice.ts"
       python lessons_match.py --test-cmd "psql -c 'update orders ...'"
"""
import fnmatch
import json
import os
import re
import sys
import tempfile
import time

from common import memory_path, project_dir as _project_dir, rel

MAX_LESSONS = 5
MIN_SCORE = 2
TAG_RE = re.compile(r"\[(kw|path|cmd):([^\]]+)\]")
DATES_RE = re.compile(r"^[0-9x(), \-]+:\s*")


def project_dir(data=None):
    return _project_dir((data or {}).get("cwd"))


def paths(root):
    return memory_path(root, "lessons.md"), memory_path(root, "logs", "lessons.jsonl")


def lesson_key(rule):
    """The rule without its date list, so adding a repeat date keeps the same key."""
    return DATES_RE.sub("", rule)


def load_lessons(lessons_file):
    lessons = []
    with open(lessons_file, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line.startswith("- ") or not TAG_RE.search(line):
                continue
            tags = {"kw": [], "path": [], "cmd": []}
            for kind, vals in TAG_RE.findall(line):
                tags[kind] += [v.strip().lower() for v in vals.split(",") if v.strip()]
            lessons.append((TAG_RE.sub("", line[2:]).strip(), tags))
    return lessons


def normalise(text):
    text = text.lower().replace("’", "'").replace("‘", "'")
    return re.sub(r"[\s_]+", " ", text)


def keyword_hits(text, kws):
    hits = []
    for kw in kws:
        word = kw.rstrip("!")
        # Keyword must start a word; words inside a phrase may be joined by space, hyphen or nothing.
        pattern = r"(?<![a-z0-9])" + r"[\s\-]?".join(re.escape(p) for p in re.split(r"[\s\-]+", word))
        if re.search(pattern, text):
            hits.append(kw)
    return hits


def weight(kw):
    # A strong keyword (marked "!") or a phrase counts alone; a plain word needs a second hit.
    return 2 if kw.endswith("!") or re.search(r"[\s']", kw) else 1


def match_prompt(lessons, prompt, seen=()):
    text = normalise(prompt)
    scored = []
    for i, (rule, tags) in enumerate(lessons):
        if lesson_key(rule) in seen:
            continue
        hits = keyword_hits(text, tags["kw"])
        score = sum(weight(k) for k in hits)
        if score >= MIN_SCORE:
            scored.append((-score, i, rule, hits))
    scored.sort()
    return [(rule, hits) for _, _, rule, hits in scored[:MAX_LESSONS]]


def explain(lessons, prompt):
    """Every lesson with at least one keyword hit, with its score: shows near-misses (score 1) for tuning."""
    text = normalise(prompt)
    rows = []
    for rule, tags in lessons:
        hits = keyword_hits(text, tags["kw"])
        if hits:
            rows.append((sum(weight(k) for k in hits), rule, hits))
    return sorted(rows, key=lambda r: -r[0])


def index_text(root, max_words=14):
    """One short line per lesson, for the optional session-start index (config: "lesson_index": true).

    Keyword matching can't catch paraphrases; the index lets the model notice a relevant lesson by meaning.
    It costs context for the whole session, so it is off by default.
    """
    lessons_file, _ = paths(root)
    if not os.path.exists(lessons_file):
        return ""
    lines = []
    for rule, _ in load_lessons(lessons_file):
        words = lesson_key(rule).split()
        lines.append("- " + " ".join(words[:max_words]) + (" …" if len(words) > max_words else ""))
    if not lines:
        return ""
    return (f"Lesson index ({rel(root, lessons_file)}, one line each). If one looks relevant to a task, read its full "
            "line there before acting:\n" + "\n".join(lines))


def match_path(lessons, path, seen=()):
    p = path.replace("\\", "/").lower()
    found = []
    for rule, tags in lessons:
        if lesson_key(rule) in seen:
            continue
        hits = [g for g in tags["path"] if fnmatch.fnmatch(p, g) or fnmatch.fnmatch(p, "*" + g.strip("*") + "*")]
        if hits:
            found.append((rule, hits))
    return found[:MAX_LESSONS]


def match_cmd(lessons, cmd, seen=()):
    c = re.sub(r"\s+", " ", cmd.lower())
    found = []
    for rule, tags in lessons:
        if lesson_key(rule) in seen:
            continue
        hits = [t for t in tags["cmd"] if t in c]
        if hits:
            found.append((rule, hits))
    return found[:MAX_LESSONS]


def state_path(session_id):
    safe = re.sub(r"[^A-Za-z0-9_-]", "", session_id or "nosession")[:80]
    return os.path.join(tempfile.gettempdir(), "deja-vu", safe + ".json")


def read_seen(session_id):
    try:
        with open(state_path(session_id), encoding="utf-8") as f:
            return set(json.load(f))
    except (OSError, ValueError):
        return set()


def write_seen(session_id, seen):
    """Atomic: write a temp file, then rename over the old one, so a parallel hook never reads half a file.

    Two hooks of one session racing can lose one update; the cost is a lesson shown twice, never a crash.
    """
    path = state_path(session_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f)
    # On Windows, os.replace fails with PermissionError while another process has the target open or is
    # replacing it at the same moment. Retry briefly; if it still fails, give up quietly: the only cost is
    # that a lesson may be shown again, which is better than a hook error.
    for attempt in range(10):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.005 * (attempt + 1))
    try:
        os.remove(tmp)
    except OSError:
        pass


def cleanup_state(max_age_days=7):
    """Delete session files older than a week (sessions that ended without a reset)."""
    folder = os.path.dirname(state_path("x"))
    cutoff = time.time() - max_age_days * 86400
    try:
        for name in os.listdir(folder):
            p = os.path.join(folder, name)
            if os.path.getmtime(p) < cutoff:
                os.remove(p)
    except OSError:
        pass


def log(log_file, session_id, trigger, found):
    try:
        os.makedirs(os.path.dirname(log_file), exist_ok=True)
        with open(log_file, "a", encoding="utf-8") as f:
            for rule, hits in found:
                f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "session": session_id,
                                    "trigger": trigger, "lesson": lesson_key(rule), "hits": hits},
                                   ensure_ascii=False) + "\n")
    except OSError:
        pass


def recall(root, session_id, kind, value, tool=None):
    """Agent-neutral entry point. kind: 'prompt' | 'path' | 'cmd'. Returns context text, or None.

    Applies the once-per-session filter and logs what it returns.
    """
    lessons_file, log_file = paths(root)
    if not value or not os.path.exists(lessons_file):
        return None
    if kind == "prompt" and re.search(r"<task-notification>|<agent-message\b", value):
        return None  # subagent reports and task notifications are not the user's request
    lessons = load_lessons(lessons_file)
    seen = read_seen(session_id)
    if kind == "prompt":
        found, why = match_prompt(lessons, value, seen), "this request"
    elif kind == "path":
        found, why = match_path(lessons, value, seen), "the file just " + ("read" if tool == "read" else "changed")
    else:
        found, why = match_cmd(lessons, value, seen), "the command just run"
    if not found:
        return None
    write_seen(session_id, seen | {lesson_key(rule) for rule, _ in found})
    log(log_file, session_id, kind, found)
    return format_found(found, why, rel(root, lessons_file))


def reset(session_id):
    try:
        os.remove(state_path(session_id))
    except OSError:
        pass
    cleanup_state()


def format_found(found, why, source):
    lines = [f"Past mistakes on this project that match {why} (from {source}); apply them:"]
    lines += [f"- {rule}" for rule, _ in found]
    return "\n".join(lines)


def main():
    """Claude Code hook entry (kept for older installs; hook.py is the multi-agent entry)."""
    if len(sys.argv) > 2 and sys.argv[1] in ("--test", "--test-path", "--test-cmd"):
        lessons = load_lessons(paths(project_dir())[0])
        fn = {"--test": match_prompt, "--test-path": match_path, "--test-cmd": match_cmd}[sys.argv[1]]
        found = fn(lessons, " ".join(sys.argv[2:]))
        report = "\n".join(f"[{', '.join(h)}] {r}" for r, h in found) or "(no match)"
        sys.stdout.buffer.write((report + "\n").encode("utf-8"))
        return
    import hook
    hook.run("claude")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(0)
