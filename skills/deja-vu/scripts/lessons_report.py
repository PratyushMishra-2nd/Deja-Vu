"""Report whether lessons are working. Used by `/deja-vu review`.

Reads .deja-vu/logs/lessons.jsonl (written by the lessons hook) and the dates on every lesson in MISTAKES.md and
.deja-vu/lessons.md (or .claude/ in older setups), then prints:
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

from common import memory_path, project_dir, read_text

TAG_RE = re.compile(r"\[(kw|path|cmd):[^\]]+\]")
DATES_RE = re.compile(r"^[0-9x(), \-]+:\s*")


def lesson_dates(prefix):
    """'14-12 (x2), 11-12, 04-12-26' -> dates; a bare DD-MM takes the year of the last full date, or the next
    year when that would put it before the full date (repeats are newer: '03-01, 28-12-26' is Jan 2027)."""
    parts = re.findall(r"(\d{2})-(\d{2})(?:-(\d{2}))?", prefix)
    full = next(((d, m, y) for d, m, y in reversed(parts) if y), None)
    try:
        anchor = datetime.strptime("-".join(full), "%d-%m-%y") if full else None
    except ValueError:
        anchor = None
    year = int(anchor.strftime("%y")) if anchor else int(datetime.now().strftime("%y"))
    out = []
    for d, m, y in parts:
        try:
            dt = datetime.strptime(f"{d}-{m}-{y or f'{year:02d}'}", "%d-%m-%y")
            if not y and anchor and dt < anchor:
                dt = dt.replace(year=dt.year + 1)
            out.append(dt)
        except ValueError:
            pass
    return out


MAX_DAYS = 36500


def parse_days(argv):
    """(days or None, error message or None) from --days N."""
    if "--days" not in argv:
        return None, None
    i = argv.index("--days")
    if i + 1 >= len(argv):
        return None, "--days needs a number of days, e.g. --days 30"
    try:
        days = int(argv[i + 1])
    except ValueError:
        return None, f"--days must be a whole number of days, got {argv[i + 1]!r}"
    if not 1 <= days <= MAX_DAYS:
        return None, f"--days must be between 1 and {MAX_DAYS}, got {days}"
    return days, None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    days, error = parse_days(argv)
    if error:
        sys.stderr.write(f"lessons_report: {error}\n")
        return 2
    root = project_dir()
    log_file = memory_path(root, "logs", "lessons.jsonl")
    sources = [(os.path.join(root, "MISTAKES.md"), "core"), (memory_path(root, "lessons.md"), "matched")]
    since = datetime.now() - timedelta(days=days) if days else datetime.min

    lessons = {}
    for path, kind in sources:
        try:
            lines = read_text(path).splitlines()
        except OSError:
            continue
        for line in lines:
            if not line.startswith("- "):
                continue
            rule = TAG_RE.sub("", line[2:]).strip()
            m = DATES_RE.match(rule)
            if m:
                lessons[DATES_RE.sub("", rule)] = (kind, lesson_dates(m.group(0)))

    fired, triggers, first = Counter(), defaultdict(Counter), {}
    try:
        log_lines = read_text(log_file).splitlines()
    except OSError:
        log_lines = []
    for line in log_lines:
        try:
            e = json.loads(line)
            lesson, trigger = e["lesson"], e["trigger"]
            ts = datetime.strptime(e["ts"], "%Y-%m-%dT%H:%M:%S")
            if not isinstance(lesson, str) or not isinstance(trigger, str):
                continue
        except (ValueError, KeyError, TypeError):  # not JSON, not an object, or a key is missing / the wrong type
            continue
        if ts < since:
            continue
        fired[lesson] += 1
        triggers[lesson][trigger] += 1
        first.setdefault(lesson, ts)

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
    return 0


if __name__ == "__main__":
    sys.exit(main())
