"""Report whether lessons are working. Used by `/deja-vu review`.

Reads .claude/logs/lessons.jsonl (written by lessons_match.py) and the dates on every lesson in MISTAKES.md and
.claude/lessons.md, then prints:
- lessons repeated AFTER they were first injected: the lesson fired and the mistake still happened (or it
  happened in a session where the lesson never fired). Either way, rewrite it or turn it into a guard rule;
- how often each lesson was injected, and by what (prompt keywords, file path, command);
- matched lessons never injected: keywords may be wrong, or the topic never came up.

Usage (from the project root): python lessons_report.py [--days N]
"""
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta

TAG_RE = re.compile(r"\[(kw|path|cmd):[^\]]+\]")
DATES_RE = re.compile(r"^[0-9x(), \-]+:\s*")


def lesson_dates(prefix):
    """'14-12 (x2), 11-12, 04-12-26' -> dates; a bare DD-MM takes the year of the last full date."""
    parts = re.findall(r"(\d{2})-(\d{2})(?:-(\d{2}))?", prefix)
    year = next((y for _, _, y in reversed(parts) if y), datetime.now().strftime("%y"))
    out = []
    for d, m, y in parts:
        try:
            out.append(datetime.strptime(f"{d}-{m}-{y or year}", "%d-%m-%y"))
        except ValueError:
            pass
    return out


def main():
    root = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    claude = os.path.join(root, ".claude")
    log_file = os.path.join(claude, "logs", "lessons.jsonl")
    sources = [(os.path.join(root, "MISTAKES.md"), "core"), (os.path.join(claude, "lessons.md"), "matched")]
    days = int(sys.argv[sys.argv.index("--days") + 1]) if "--days" in sys.argv else None
    since = datetime.now() - timedelta(days=days) if days else datetime.min

    lessons = {}
    for path, kind in sources:
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            for line in f:
                if not line.startswith("- "):
                    continue
                rule = TAG_RE.sub("", line[2:]).strip()
                m = DATES_RE.match(rule)
                if m:
                    lessons[DATES_RE.sub("", rule)] = (kind, lesson_dates(m.group(0)))

    fired, triggers, first = Counter(), defaultdict(Counter), {}
    if os.path.exists(log_file):
        with open(log_file, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                    ts = datetime.strptime(e["ts"], "%Y-%m-%dT%H:%M:%S")
                except (ValueError, KeyError):
                    continue
                if ts < since:
                    continue
                fired[e["lesson"]] += 1
                triggers[e["lesson"]][e["trigger"]] += 1
                first.setdefault(e["lesson"], ts)

    out = [f"Lessons report: {len(lessons)} lessons, {sum(fired.values())} injections logged"
           + (f" in the last {days} days" if days else ""), ""]
    repeated = [(k, v) for k, v in lessons.items() if k in first and any(d.date() > first[k].date() for d in v[1])]
    out.append(f"Repeated AFTER first injection ({len(repeated)}): rewrite these or turn them into guard rules.")
    out += [f"  [{kind}] {k[:110]}" for k, (kind, _) in repeated]
    out += ["", "Injected (count, by trigger):"]
    for k, n in fired.most_common():
        t = ", ".join(f"{a} {b}" for a, b in triggers[k].most_common())
        out.append(f"  {n:>3}  ({t})  {k[:100]}")
    never = [k for k, (kind, _) in lessons.items() if kind == "matched" and k not in fired]
    out += ["", f"Matched lessons never injected ({len(never)}): fix their keywords, or retire them."]
    out += [f"  {k[:110]}" for k in never]
    sys.stdout.buffer.write(("\n".join(out) + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
