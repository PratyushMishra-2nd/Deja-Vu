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
import functools
import json
import os
import re
import sys
import time

from common import memory_path, project_dir as _project_dir, read_text, rel

MAX_LESSONS = 5
MIN_SCORE = 2
MAX_LESSON_CHARS = 500   # one injected lesson is cut here
MAX_INDEX_LINES = 60     # lesson index lines, then "(+N more)"
TAG_RE = re.compile(r"\[(kw|path|cmd):([^\]]+)\]")
LOOKS_TAGGED_RE = re.compile(r"\[\s*(?:kw|path|cmd)\b", re.I)
DATES_RE = re.compile(r"^[0-9x(), \-]+:\s*")
SUFFIXES = ("ers", "ing", "er", "es", "ed", "s")  # "ly" is deliberately absent: "slow" must not fire on "slowly"
WORD_RE = re.compile(r"[^\W_]+")


def project_dir(data=None):
    return _project_dir((data or {}).get("cwd"))


def paths(root):
    return memory_path(root, "lessons.md"), memory_path(root, "logs", "lessons.jsonl")


def lesson_key(rule):
    """The rule without its date list, so adding a repeat date keeps the same key."""
    return DATES_RE.sub("", rule)


def keyword_ok(kw):
    """A keyword needs two real characters once "!" and "-" are stripped; "[kw: !]" or "[kw: a!]" never fire."""
    return len(kw.strip("!- ")) >= 2


def path_glob_ok(g):
    """A path tag needs some literal text; "*", "?", "**", "*/*", "*.*" would match every file."""
    return bool(re.sub(r"[*?\[\]/\\.\s]", "", g))


def parse_line(line):
    """One lesson line -> (rule, tags) or None. Degenerate keywords and all-wildcard paths are dropped."""
    line = line.strip()
    if not line.startswith("- ") or not TAG_RE.search(line):
        return None
    tags = {"kw": [], "path": [], "cmd": []}
    for kind, vals in TAG_RE.findall(line):
        tags[kind] += [v.strip().lower() for v in vals.split(",") if v.strip()]
    tags["kw"] = [k for k in tags["kw"] if keyword_ok(k)]
    tags["path"] = [g.replace("\\", "/") for g in tags["path"] if path_glob_ok(g)]
    return TAG_RE.sub("", line[2:]).strip(), tags


def load_lessons(lessons_file):
    lessons = []
    for line in read_text(lessons_file).splitlines():
        parsed = parse_line(line)
        if parsed:
            lessons.append(parsed)
    return lessons


def lint_lessons(lessons_file):
    """Problems in lessons.md that make a tag silently do nothing: [(line number, message)]."""
    found = []
    for n, line in enumerate(read_text(lessons_file).splitlines(), 1):
        line = line.strip()
        if not line.startswith("- "):
            continue
        tags = TAG_RE.findall(line)
        if len(LOOKS_TAGGED_RE.findall(line)) > len(tags):
            found.append((n, "looks tagged but a tag did not parse (use exactly [kw: ...], [path: ...], [cmd: ...])"))
        for kind, vals in tags:
            for v in (x.strip().lower() for x in vals.split(",") if x.strip()):
                if kind == "kw" and not keyword_ok(v):
                    found.append((n, f"keyword '{v}' is too short and is ignored"))
                elif kind == "path" and not path_glob_ok(v):
                    found.append((n, f"path '{v}' matches every file and is ignored"))
    return found


def normalise(text):
    text = text.lower().replace("’", "'").replace("‘", "'")
    return re.sub(r"[\s_]+", " ", text)


def word_forms(w):
    """The word and its likely stems: 'prices' -> prices, price, pric; 'cached' -> cached, cach, cache.
    Two words match when their form sets overlap, so suffixes work in both directions."""
    forms = {w}
    for suf in SUFFIXES:
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            base = w[:-len(suf)]
            forms.add(base)
            if suf != "s" and suf != "es":
                forms.add(base + "e")
                if base[-1] == base[-2]:
                    forms.add(base[:-1])
    return forms


_SPECS = {}


def keyword_spec(kw):
    """Compiled once per process: (list of form-sets per word, form-set of the words joined together)."""
    spec = _SPECS.get(kw)
    if spec is None:
        parts = WORD_RE.findall(kw.rstrip("!").lower())
        spec = ([word_forms(p) for p in parts], word_forms("".join(parts)) if len(parts) > 1 else None)
        _SPECS[kw] = spec
    return spec


class PromptIndex:
    """A prompt split into words once; each lesson keyword is then a few set lookups."""

    def __init__(self, text):
        self.words = WORD_RE.findall(normalise(text))
        self.forms = [word_forms(w) for w in self.words]
        self.all_forms = set().union(*self.forms) if self.forms else set()
        self.positions = {}
        for i, fs in enumerate(self.forms):
            for f in fs:
                self.positions.setdefault(f, []).append(i)

    def has(self, kw):
        parts, joined = keyword_spec(kw)
        if not parts:
            return False
        if joined is not None and not joined.isdisjoint(self.all_forms):
            return True  # "e-mail" in the keyword, "email" in the prompt
        if len(parts) == 1:
            return not parts[0].isdisjoint(self.all_forms)
        starts = {i for f in parts[0] for i in self.positions.get(f, ())}
        return any(all(i + k < len(self.forms) and not parts[k].isdisjoint(self.forms[i + k])
                       for k in range(1, len(parts))) for i in starts)


def keyword_hits(text, kws):
    index = text if isinstance(text, PromptIndex) else PromptIndex(text)
    return [kw for kw in kws if index.has(kw)]


def weight(kw):
    # A strong keyword (marked "!") or a phrase counts alone; a plain word needs a second hit.
    return 2 if kw.endswith("!") or re.search(r"[\s']", kw) else 1


def match_prompt(lessons, prompt, seen=()):
    text = PromptIndex(prompt)
    scored = []
    for i, (rule, tags) in enumerate(lessons):
        if not tags["kw"]:
            continue
        hits = keyword_hits(text, tags["kw"])
        score = sum(weight(k) for k in hits)
        if score >= MIN_SCORE and not (seen and lesson_key(rule) in seen):
            scored.append((-score, i, rule, hits))
    scored.sort()
    return [(rule, hits) for _, _, rule, hits in scored[:MAX_LESSONS]]


def explain(lessons, prompt):
    """Every lesson with at least one keyword hit, with its score: shows near-misses (score 1) for tuning."""
    text = PromptIndex(prompt)
    rows = []
    for rule, tags in lessons:
        hits = keyword_hits(text, tags["kw"])
        if hits:
            rows.append((sum(weight(k) for k in hits), rule, hits))
    return sorted(rows, key=lambda r: -r[0])


def index_text(root, max_words=14):
    """One short line per lesson, for the optional session-start index (config: "lesson_index": true).

    Keyword matching can't catch paraphrases; the index lets the model notice a relevant lesson by meaning.
    It costs context for the whole session, so it is off by default and capped at MAX_INDEX_LINES lines.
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
    extra = len(lines) - MAX_INDEX_LINES
    if extra > 0:
        lines = lines[:MAX_INDEX_LINES] + [f"(+{extra} more in {rel(root, lessons_file)})"]
    return (f"Lesson index ({rel(root, lessons_file)}, one line each). If one looks relevant to a task, read its full "
            "line there before acting:\n" + "\n".join(lines))


def segments(path):
    return [s for s in path.replace("\\", "/").lower().split("/") if s and s != "."]


def path_matches(path, glob):
    """A glob (has * ? [) matches the whole path or any tail of it. A plain tag is whole path segments:
    'src' matches 'lib/src/x' but not 'lib/src2/x'; 'src/api' matches 'a/src/api/b.ts'."""
    segs = segments(path)
    if re.search(r"[*?\[]", glob):
        return any(fnmatch.fnmatchcase("/".join(segs[i:]), glob) for i in range(len(segs)))
    want = segments(glob)
    return bool(want) and any(segs[i:i + len(want)] == want for i in range(len(segs) - len(want) + 1))


def match_path(lessons, path, seen=()):
    found = []
    for rule, tags in lessons:
        hits = [g for g in tags["path"] if path_matches(path, g)]
        if hits and not (seen and lesson_key(rule) in seen):
            found.append((rule, hits))
    return found[:MAX_LESSONS]


CMD_TOKEN_RE = re.compile(r"[^\W_]+|_+|[^\w\s'\"`;|&()<>]")


@functools.lru_cache(maxsize=4096)
def tag_tokens(text):
    return tuple(CMD_TOKEN_RE.findall(text.lower()))


def cmd_tokens(text):
    return CMD_TOKEN_RE.findall(text.lower())


def match_cmd(lessons, cmd, seen=()):
    toks = cmd_tokens(cmd)
    found = []
    for rule, tags in lessons:
        hits = []
        for t in tags["cmd"]:
            want = list(tag_tokens(t))
            if want and any(toks[i:i + len(want)] == want for i in range(len(toks) - len(want) + 1)):
                hits.append(t)
        if hits and not (seen and lesson_key(rule) in seen):
            found.append((rule, hits))
    return found[:MAX_LESSONS]


def state_path(session_id, root=None):
    """Session state file. Named by a hash of (project root, raw session id), so 'a/b' and 'ab', non-ASCII ids, and
    two projects that reuse one session id never share a file."""
    import hashlib
    import tempfile
    root = os.path.normcase(os.path.abspath(root if isinstance(root, str) and root else project_dir()))
    sid = session_id if isinstance(session_id, str) and session_id else "nosession"
    digest = hashlib.sha256((root + "\0" + sid).encode("utf-8", "replace")).hexdigest()[:24]
    return os.path.join(tempfile.gettempdir(), "deja-vu", digest + ".json")


def read_seen(session_id, root=None):
    try:
        with open(state_path(session_id, root), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return set()
    if isinstance(data, list) and all(isinstance(x, str) for x in data):
        return set(data)
    return set()


def write_seen(session_id, seen, root=None):
    """Atomic: write a temp file, then rename over the old one, so a parallel hook never reads half a file.

    Two hooks of one session racing can lose one update; the cost is a lesson shown twice, never a crash.
    """
    import tempfile
    path = state_path(session_id, root)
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
    """Delete session files older than a week (sessions that ended without a reset). One bad file never stops the rest."""
    folder = os.path.dirname(state_path("x"))
    cutoff = time.time() - max_age_days * 86400
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        p = os.path.join(folder, name)
        try:
            if os.path.isfile(p) and os.path.getmtime(p) < cutoff:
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
    except Exception:
        pass


NOT_A_REQUEST_RE = re.compile(r"\s*(?:<task-notification>|<agent-message\b)")


def recall(root, session_id, kind, value, tool=None):
    """Agent-neutral entry point. kind: 'prompt' | 'path' | 'cmd'. Returns context text, or None.

    Applies the once-per-session filter and logs what it returns.
    """
    lessons_file, log_file = paths(root)
    if not value or not isinstance(value, str) or not os.path.exists(lessons_file):
        return None
    if kind == "prompt" and NOT_A_REQUEST_RE.match(value):
        return None  # subagent reports and task notifications are not the user's request (only when the prompt STARTS so)
    lessons = load_lessons(lessons_file)
    seen = read_seen(session_id, root)
    if kind == "prompt":
        found, why = match_prompt(lessons, value, seen), "this request"
    elif kind == "path":
        found, why = match_path(lessons, value, seen), "the file just " + ("read" if tool == "read" else "changed")
    else:
        found, why = match_cmd(lessons, value, seen), "the command just run"
    if not found:
        return None
    write_seen(session_id, seen | {lesson_key(rule) for rule, _ in found}, root)
    log(log_file, session_id, kind, found)
    return format_found(found, why, rel(root, lessons_file))


def reset(session_id, root=None):
    try:
        os.remove(state_path(session_id, root))
    except OSError:
        pass
    cleanup_state()


def clip(rule, limit=MAX_LESSON_CHARS):
    return rule if len(rule) <= limit else rule[:limit - 1].rstrip() + "…"


def format_found(found, why, source):
    lines = [f"Past mistakes on this project that match {why} (from {source}); apply them:"]
    lines += [f"- {clip(rule)}" for rule, _ in found]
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
