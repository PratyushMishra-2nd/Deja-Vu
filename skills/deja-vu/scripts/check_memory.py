"""Stale-fact checker for Claude's memory files. Used by `/deja-vu review`.

Rules that name a renamed or deleted file or function quietly mislead Claude. This script reads every
CLAUDE.md in the project, MISTAKES.md, .claude/lessons.md, .claude/maps/*.md and .claude/skills/*/{SKILL,mistakes}.md,
pulls out `backticked` tokens, and checks them against the code:
  1. file paths (anything with a file extension, or a dir like `src/billing/`): suffix match against the
     repo's files, `*` globs allowed; paths relative to the memory file and `.claude/...` paths are checked on disk;
  2. code identifiers (camelCase / PascalCase names such as `formatMoney`, `InvoiceService.total()`): one
     `git grep -w` per repo, also matched against file-name stems.

Works on a single repo, or a folder of repos (each direct subfolder with a .git). Any repo counts as a match.
Ignore false positives by listing tokens, one per line, in .claude/check-memory-ignore.txt.

Usage (from the project root): python check_memory.py [--ref origin/main] [--file PATH]
  --ref   check against a git ref instead of the working tree (fetch first yourself)
Exit 1 if anything is stale. Limits: fenced code blocks, snake_case, SQL and URL routes are not checked.
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

EXT = {"ts", "tsx", "js", "jsx", "mjs", "cjs", "vue", "svelte", "java", "kt", "py", "rb", "go", "rs", "cs", "php",
       "swift", "sh", "ps1", "md", "json", "yml", "yaml", "toml", "sql", "xml", "properties", "gradle", "html",
       "css", "scss", "txt", "cfg", "ini", "lock", "prisma", "graphql"}
SKIP = {
    "localStorage", "sessionStorage", "useState", "useEffect", "useMemo", "useCallback", "useRef", "useContext",
    "useReducer", "useLayoutEffect", "JavaScript", "TypeScript", "PostgreSQL", "MySQL", "SQLite", "MongoDB",
    "GitHub", "GitLab", "GraphQL", "FastAPI", "OpenAPI", "NextJS", "NodeJS", "iOS", "macOS", "iPhone", "iPad",
    "VSCode", "DevTools", "PowerShell", "JetBrains", "IntelliJ", "WebSocket", "OAuth", "JSONB", "UUID",
    "MISTAKES.md", "CLAUDE.md", "SKILL.md", "README.md", "mistakes.md", "lessons.md",
    "guard-rules.json", "settings.json", "settings.local.json", "package.json",
}
SKIP_PREFIX = ("node_modules", "dist/", "build/", "target/", ".env", "~", "%", "C:", "http", "/tmp", "$")
SKIP_DIRS = {"node_modules", ".git", "target", "build", "dist", ".next", ".expo", ".venv", "venv", "__pycache__",
             "graphify-out", "android", "ios", "vendor", ".gradle", ".idea"}


def run(args, cwd=None):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.stdout


def find_repos(root):
    if (root / ".git").exists():
        return [root]
    subs = [p for p in sorted(root.iterdir()) if p.is_dir() and (p / ".git").exists()]
    return subs or [root]


def load_repo(d, ref):
    if (d / ".git").exists():
        if ref:
            paths = run(["git", "-C", str(d), "ls-tree", "-r", "--name-only", ref]).splitlines()
        else:
            paths = run(["git", "-C", str(d), "ls-files", "--cached", "--others", "--exclude-standard"]).splitlines()
            # Gitignored local files (application.properties, generated folders) are real on this machine.
            paths += [p.rstrip("/") for p in run(["git", "-C", str(d), "ls-files", "--others", "--ignored",
                                                   "--exclude-standard", "--directory"]).splitlines()]
        git = True
    else:
        paths, git = [], False
        for dirpath, dirnames, filenames in os.walk(d):
            dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS]
            rel = os.path.relpath(dirpath, d).replace("\\", "/")
            paths += [f if rel == "." else f"{rel}/{f}" for f in filenames]
    paths = [p for p in paths if p]
    keys = set()
    for p in paths:
        seg = p.split("/")
        for i in range(len(seg)):
            keys.add("/".join(seg[i:]))
            for j in range(i + 1, len(seg)):
                keys.add("/".join(seg[i:j]) + "/")
    stems = {Path(p).name.split(".")[0] for p in paths}
    return {"dir": d, "paths": paths, "keys": keys, "stems": stems, "git": git}


def memory_files(root):
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS and not x.startswith(".claude-")]
        if "backups" in Path(dirpath).parts:
            continue
        if "CLAUDE.md" in filenames:
            out.append(Path(dirpath) / "CLAUDE.md")
    for rel in ("MISTAKES.md", ".claude/lessons.md"):
        if (root / rel).exists():
            out.append(root / rel)
    out += sorted((root / ".claude" / "maps").glob("*.md"))
    out += sorted((root / ".claude" / "skills").glob("*/SKILL.md"))
    out += sorted((root / ".claude" / "skills").glob("*/mistakes.md"))
    return out


def extract(path):
    """Yield (line, token) for inline backticked tokens outside fenced blocks."""
    fence = False
    for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if line.lstrip().startswith("```"):
            fence = not fence
            continue
        if not fence:
            for m in re.finditer(r"`([^`\n]+)`", line):
                yield n, m.group(1).strip()


def mixed(w):
    return (bool(re.fullmatch(r"[A-Za-z_]\w*", w)) and len(w) >= 4 and "_" not in w and not w.isupper()
            and bool(re.search(r"[a-z][A-Z]|^[A-Z][a-z]+[A-Z]|^use[A-Z]", w)))


def classify(tok, ignore):
    """('path', t) | ('glob', t) | ('ident', [names]) | None."""
    if (not tok or tok in SKIP or tok in ignore or tok.startswith("-") or re.search(r"\s", tok) or "://" in tok
            or "=" in tok or tok.startswith(SKIP_PREFIX) or re.search(r"[<{$…]|\.\.\.", tok)):
        return None
    if tok.startswith(".") and "/" not in tok:
        return None  # bare extension or dotfile
    t = tok[2:] if tok.startswith("./") else tok
    while t.startswith("../"):
        t = t[3:]
    last = t.rstrip("/").split("/")[-1]
    ext = last.rsplit(".", 1)[-1].lower() if "." in last.strip(".") else ""
    if ext in EXT and re.fullmatch(r"[\w.\-/*@\[\]()+]+", t) and not t.startswith("/"):
        return ("glob" if "*" in t else "path"), t
    if "/" in t:
        if t.endswith("/") and t.count("/") >= 2 and not t.startswith("/") and re.fullmatch(r"[\w.\-/]+", t):
            return "path", t
        return None
    core = re.sub(r"\(.*\)$", "", t).lstrip("@").replace("#", ".").replace("::", ".")
    if re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", core):
        names = [p for p in core.split(".") if mixed(p) and p not in SKIP and p not in ignore]
        if names:
            return "ident", names
    return None


def check_path(t, memfile, root, repos):
    if (memfile.parent / t).exists() or (root / t.rstrip("/")).exists():
        return True
    if t.startswith(".claude/"):
        return False
    if any((r["dir"] / t.rstrip("/")).exists() for r in repos):
        return True
    first, _, rest = t.partition("/")
    for r in repos:
        if r["dir"].name == first and rest:
            return rest in r["keys"]
    if "*" in t:
        rx = re.compile(re.escape(t).replace(r"\*\*", ".*").replace(r"\*", "[^/]*") + "$")
        return any(rx.search(p) for r in repos for p in r["paths"])
    if "/" not in t and any((root / ".claude").rglob(t)):
        return True
    return any(t in r["keys"] for r in repos)


def grep_words(r, words, ref):
    if not words or not r["git"]:
        return set()
    with tempfile.NamedTemporaryFile("w", delete=False, suffix=".pat", encoding="utf-8") as f:
        f.write("\n".join(sorted(words)) + "\n")
    try:
        args = ["git", "-C", str(r["dir"]), "grep", "-I", "-h", "-o", "-w", "-F", "-f", f.name]
        if ref:
            args.append(ref)
        else:
            args.append("--untracked")
        # The memory files mention every name they hold; a match there proves nothing.
        args += ["--", ".", ":(exclude,glob)**/CLAUDE.md", ":(exclude)MISTAKES.md", ":(exclude).claude"]
        return {w.split(":")[-1] for w in run(args).split()}
    finally:
        os.unlink(f.name)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref")
    ap.add_argument("--file")
    a = ap.parse_args()
    t0 = time.time()
    os.environ["MSYS_NO_PATHCONV"] = "1"
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()).resolve()
    ignore_file = root / ".claude" / "check-memory-ignore.txt"
    ignore = set(ignore_file.read_text(encoding="utf-8").split()) if ignore_file.exists() else set()
    repos = [load_repo(d, a.ref) for d in find_repos(root)]
    targets = [Path(a.file).resolve()] if a.file else memory_files(root)

    items = []
    for f in targets:
        for n, tok in extract(f):
            c = classify(tok, ignore)
            if c:
                items.append((f, n, tok, c[0], c[1]))

    words = {w for *_, kind, pay in items if kind == "ident" for w in pay}
    found = set()
    for r in repos:
        found |= grep_words(r, words, a.ref)
    stems = set().union(*(r["stems"] for r in repos)) if repos else set()
    can_grep = any(r["git"] for r in repos)

    bad = []
    for f, n, tok, kind, pay in items:
        if kind == "ident":
            ok = not can_grep or all(w in found or w in stems for w in pay)
        else:
            ok = check_path(pay, f, root, repos)
        if not ok:
            bad.append(f"  {f.relative_to(root).as_posix()}:{n}  `{tok}`  not found")
    print("\n".join(bad))
    print(f"\n{len(bad)} stale token(s); {len(items)} tokens in {len(targets)} file(s) checked in "
          f"{time.time() - t0:.1f}s. False positive? Add the token to .claude/check-memory-ignore.txt")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
