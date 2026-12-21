"""Déjà Vu benchmarks: retrieval quality, token cost, guard accuracy, hook latency.

    python bench/run_bench.py            # human-readable report
    python bench/run_bench.py --markdown # tables for the README

Everything runs offline in a temp project. Numbers depend on the labeled cases in bench/retrieval_cases.py
and tests/guard_cases.py; they measure this matcher against those cases, nothing more.
"""
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "deja-vu", "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(ROOT, "bench"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import guard  # noqa: E402
import lessons_match  # noqa: E402
from retrieval_cases import LESSONS, PROMPTS  # noqa: E402

ID_RE = re.compile(r"\((L\d+)\)")


def tokens(text):
    return max(1, round(len(text) / 4))  # rough: ~4 characters per token for English prose


def retrieval(project):
    lessons = lessons_match.load_lessons(os.path.join(project, ".deja-vu", "lessons.md"))
    fn = {"prompt": lessons_match.match_prompt, "path": lessons_match.match_path, "cmd": lessons_match.match_cmd}
    rows = {}
    misses, false_hits = [], []
    injected_tokens = []
    for kind, text, expected in PROMPTS:
        found = fn[kind](lessons, text)
        got = {ID_RE.search(rule).group(1) for rule, _ in found if ID_RE.search(rule)}
        if kind == "prompt":
            # What the agent really receives: header line + the matched lessons (0 when nothing matched).
            injected_tokens.append(tokens(lessons_match.format_found(found, "this request", ".deja-vu/lessons.md"))
                                   if found else 0)
        cat = kind if kind != "prompt" else ("negative" if not expected else None)
        if cat is None:
            idx = PROMPTS.index((kind, text, expected))
            cat = "direct" if idx < 24 else "paraphrase"
        r = rows.setdefault(cat, {"tp": 0, "fp": 0, "fn": 0, "n": 0, "clean": 0})
        r["n"] += 1
        r["tp"] += len(got & expected)
        r["fp"] += len(got - expected)
        r["fn"] += len(expected - got)
        r["clean"] += got == expected
        if expected - got:
            misses.append((cat, text, sorted(expected - got)))
        if got - expected:
            false_hits.append((cat, text, sorted(got - expected)))
    return rows, misses, false_hits, injected_tokens


def guard_accuracy(project):
    try:
        from guard_cases import CASES
    except ImportError:
        return None
    wrong = []
    for command, should_block, *_ in CASES:
        blocked = guard.evaluate("Bash", command=command, cwd=project, root=project) is not None
        if blocked != should_block:
            wrong.append((command, should_block))
    bad = sum(1 for c in CASES if c[1])
    good = len(CASES) - bad
    missed = sum(1 for c, s in wrong if s)
    false_blocks = sum(1 for c, s in wrong if not s)
    return {"cases": len(CASES), "bad": bad, "good": good, "missed": missed, "false_blocks": false_blocks,
            "wrong": wrong}


def latency(project):
    env = dict(os.environ, DEJA_VU_PROJECT_DIR=project)
    payloads = {
        "prompt": {"hook_event_name": "UserPromptSubmit", "session_id": "bench", "prompt": "why is the page slow"},
        "pre_tool": {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "git status"}},
        "post_tool": {"hook_event_name": "PostToolUse", "session_id": "bench", "tool_name": "Read",
                      "tool_input": {"file_path": "src/import/a.ts"}},
    }
    out = {}
    for name, p in payloads.items():
        times = []
        for _ in range(15):
            t = time.perf_counter()
            subprocess.run([sys.executable, os.path.join(SCRIPTS, "hook.py"), "claude"], input=json.dumps(p).encode(),
                           capture_output=True, env=env)
            times.append((time.perf_counter() - t) * 1000)
            lessons_match.reset("bench")
        out[name] = statistics.median(times)
    t = time.perf_counter()
    for _ in range(200):
        guard.evaluate("Bash", command='bash -c "git push -f origin main" && npm test', cwd=project, root=project)
    out["guard_in_process"] = (time.perf_counter() - t) * 1000 / 200
    base = []
    for _ in range(15):
        t = time.perf_counter()
        subprocess.run([sys.executable, "-c", "pass"], capture_output=True)
        base.append((time.perf_counter() - t) * 1000)
    out["python_startup"] = statistics.median(base)
    return out


def fixed_overhead():
    """Tokens Déjà Vu itself adds to every session, whatever the lesson count."""
    tpl = os.path.join(ROOT, "skills", "deja-vu", "templates")
    agents = open(os.path.join(tpl, "AGENTS.md"), encoding="utf-8").read()
    ours = agents[agents.index("## Past mistakes"):agents.index("## Naming seams")]
    mistakes = open(os.path.join(tpl, "MISTAKES.md"), encoding="utf-8").read()
    mistakes_head = mistakes[:mistakes.index("## ")]
    skill = open(os.path.join(ROOT, "skills", "deja-vu", "SKILL.md"), encoding="utf-8").read()
    desc = re.search(r"^description: (.*)$", skill, re.M).group(1)
    hooks_line = "Déjà Vu hooks active (prompt recall: yes, command guard: yes)."
    return tokens(ours) + tokens(mistakes_head) + tokens(desc) + tokens(hooks_line)


def pct(a, b):
    return f"{100 * a / b:.0f}%" if b else "n/a"


def main():
    md = "--markdown" in sys.argv
    project = tempfile.mkdtemp()
    os.makedirs(os.path.join(project, ".deja-vu"))
    with open(os.path.join(project, ".deja-vu", "lessons.md"), "w", encoding="utf-8") as f:
        f.write(LESSONS)

    rows, misses, false_hits, injected = retrieval(project)
    all_lessons_tokens = sum(tokens(line) for line in LESSONS.strip().splitlines())
    g = guard_accuracy(project)
    lat = latency(project)

    print("## Retrieval (keyword / path / command matching)\n")
    print("| Probe set | Probes | Recall | Precision | Exactly right |")
    print("|---|---:|---:|---:|---:|")
    for cat in ("direct", "paraphrase", "negative", "path", "cmd"):
        r = rows.get(cat)
        if not r:
            continue
        recall = pct(r["tp"], r["tp"] + r["fn"]) if cat != "negative" else "n/a"
        precision = pct(r["tp"], r["tp"] + r["fp"]) if r["tp"] + r["fp"] else ("100%" if cat == "negative" else "n/a")
        if cat == "negative":
            precision = f"{r['fp']} false hits"
        print(f"| {cat} | {r['n']} | {recall} | {precision} | {pct(r['clean'], r['n'])} |")

    matched = [t for t in injected if t]
    avg_all, avg_hit = statistics.mean(injected), (statistics.mean(matched) if matched else 0)
    tag_re = re.compile(r"\s*\[(?:kw|path|cmd):[^\]]*\]")
    lesson_lines = [ln for ln in LESSONS.strip().splitlines() if ln.startswith("- ")]
    tag_free = sum(tokens(tag_re.sub("", ln)) for ln in lesson_lines)
    per_lesson = tag_free / len(lesson_lines)
    overhead = fixed_overhead()
    print(f"\n## Token cost ({len(lesson_lines)} lessons)\n")
    print("| | Tokens |")
    print("|---|---:|")
    print(f"| All lessons pasted into AGENTS.md / CLAUDE.md (no tags), in context all session | {tag_free} |")
    print(f"| Déjà Vu fixed cost per session (AGENTS.md sections, MISTAKES.md header, hooks line, skill description) | {overhead} |")
    print(f"| Déjà Vu per injection, when a lesson matched ({len(matched)} of {len(injected)} prompts) | {avg_hit:.0f} |")
    print(f"| Déjà Vu per prompt, averaged over all prompts | {avg_all:.0f} |")
    idx = lessons_match.index_text(project)
    print(f"| Optional lesson index (once per session) | {tokens(idx)} |")
    print(f"\nBreak-even: about {overhead / per_lesson:.0f} lessons. Below that, pasting every lesson into the instruction "
          "file is cheaper; above it, the always-loaded cost keeps growing while Déjà Vu's stays at the fixed cost plus "
          "the ≤5 lessons that match. Prompt caching makes static text cheaper than these raw counts suggest, which "
          "moves the break-even up.")

    if g:
        print("\n## Guard (tests/guard_cases.py)\n")
        print("| Cases | Should block | Should allow | Missed | False blocks |")
        print("|---:|---:|---:|---:|---:|")
        print(f"| {g['cases']} | {g['bad']} | {g['good']} | {g['missed']} | {g['false_blocks']} |")

    print("\n## Hook latency (median of 15 runs, this machine)\n")
    print("| Event | Time |")
    print("|---|---:|")
    print(f"| prompt (lesson match) | {lat['prompt']:.0f} ms |")
    print(f"| pre-tool (guard) | {lat['pre_tool']:.0f} ms |")
    print(f"| post-tool (file match) | {lat['post_tool']:.0f} ms |")
    print(f"| bare Python startup, for reference | {lat['python_startup']:.0f} ms |")
    print(f"| guard logic alone, in process | {lat['guard_in_process']:.2f} ms |")

    if not md:
        print("\nMissed (expected lesson not injected):")
        for cat, text, ids in misses:
            print(f"  [{cat}] {text!r} -> {ids}")
        print("\nFalse hits (lesson injected that wasn't expected):")
        for cat, text, ids in false_hits:
            print(f"  [{cat}] {text!r} -> {ids}")
        if g and g["wrong"]:
            print("\nGuard mistakes:")
            for command, should in g["wrong"]:
                print(f"  {'MISSED' if should else 'FALSE BLOCK'}: {command}")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
