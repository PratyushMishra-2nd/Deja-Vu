"""Inject matching past lessons into Claude's context. Never blocks: any error exits 0 silently.

Reads <project>/.claude/lessons.md. Each lesson is one line:
    - DD-MM-YY: rule (what went wrong) [kw: word, word!, two words] [path: *glob*] [cmd: text]

UserPromptSubmit : scores lessons by [kw: ...] against the prompt, adds the top MAX_LESSONS.
PostToolUse      : adds lessons whose [path: ...] glob matches the file touched, or whose [cmd: ...]
                   text appears in the shell command run. Catches work the prompt never named.
SessionStart     : (compact|clear) forgets what was added, since compaction may have dropped it.

Each lesson is added once per session. Injections are logged to .claude/logs/lessons.jsonl so you can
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

MAX_LESSONS = 5
MIN_SCORE = 2
TAG_RE = re.compile(r"\[(kw|path|cmd):([^\]]+)\]")
DATES_RE = re.compile(r"^[0-9x(), \-]+:\s*")


def project_dir(data=None):
    return os.environ.get("CLAUDE_PROJECT_DIR") or (data or {}).get("cwd") or os.getcwd()


def paths(root):
    claude = os.path.join(root, ".claude")
    return os.path.join(claude, "lessons.md"), os.path.join(claude, "logs", "lessons.jsonl")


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
    os.makedirs(os.path.dirname(state_path(session_id)), exist_ok=True)
    with open(state_path(session_id), "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f)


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


def emit(event, found, why):
    lines = [f"Past mistakes on this project that match {why} (from .claude/lessons.md); apply them:"]
    lines += [f"- {rule}" for rule, _ in found]
    out = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": "\n".join(lines)}}
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))


def main():
    if len(sys.argv) > 2 and sys.argv[1] in ("--test", "--test-path", "--test-cmd"):
        lessons = load_lessons(paths(project_dir())[0])
        fn = {"--test": match_prompt, "--test-path": match_path, "--test-cmd": match_cmd}[sys.argv[1]]
        found = fn(lessons, " ".join(sys.argv[2:]))
        report = "\n".join(f"[{', '.join(h)}] {r}" for r, h in found) or "(no match)"
        sys.stdout.buffer.write((report + "\n").encode("utf-8"))
        return

    data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    event = data.get("hook_event_name", "")
    session_id = data.get("session_id", "")

    if event == "SessionStart":
        try:
            os.remove(state_path(session_id))
        except OSError:
            pass
        return

    lessons_file, log_file = paths(project_dir(data))
    if not os.path.exists(lessons_file):
        return
    lessons = load_lessons(lessons_file)
    seen = read_seen(session_id)

    if event == "UserPromptSubmit":
        prompt = data.get("prompt", "")
        # Subagent reports and task notifications arrive as prompts too; they are not the user's request.
        if re.search(r"<task-notification>|<agent-message\b", prompt):
            return
        found, trigger, why = match_prompt(lessons, prompt, seen), "prompt", "this request"
    elif event == "PostToolUse":
        tool_input = data.get("tool_input") or {}
        if tool_input.get("file_path"):
            found, trigger = match_path(lessons, tool_input["file_path"], seen), "path"
            why = "the file just " + ("read" if data.get("tool_name") == "Read" else "changed")
        elif tool_input.get("command"):
            found, trigger, why = match_cmd(lessons, tool_input["command"], seen), "cmd", "the command just run"
        else:
            return
    else:
        return

    if not found:
        return
    write_seen(session_id, seen | {lesson_key(rule) for rule, _ in found})
    log(log_file, session_id, trigger, found)
    emit(event, found, why)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(0)
