"""PreToolUse guard: blocks tool calls that repeat a known mistake. Exit 2 blocks; stderr tells Claude why.

The idea: when a mistake can be caught mechanically (a command pattern, a protected file, a repo state), a
rule Claude must *remember* becomes a rule it *cannot skip*. Put the check here, not in MISTAKES.md.

Rules = built-in DEFAULT_RULES + built-in CHECKS + <project>/.deja-vu/guard-rules.json (a JSON list):
    {"tool": "Bash",  "pattern": "<regex on one command>", "message": "what to do instead"}
    {"tool": "Read|Edit|Write|Grep", "path": "<glob on the file path>", "message": "..."}
    {"disable": "no-verify"}          # turn off any built-in rule or check by id

Patterns are matched against each command in a chain (split on && || ; | and newlines) with quoted text
and heredoc bodies removed, so a commit message that *mentions* a flag is not read as *using* it.
Every message should say what to do instead, not just "no".

Test:  echo '{"tool_name":"Bash","tool_input":{"command":"git push -f origin main"}}' | python guard.py
"""
import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys

from common import memory_path, project_dir as _project_dir

SHELL_TOOLS = ("Bash", "PowerShell")

DEFAULT_RULES = [
    {"id": "no-verify", "tool": "Bash",
     "pattern": r"\bgit\b.*\s--no-verify\b|\bgit\b.*\bcommit\b(.*\s)?-(?!-)[a-zA-Z]*n",
     "message": "Do not skip git hooks (--no-verify / commit -n). Fix what the hook reports, then commit normally."},
    {"id": "hooks-path", "tool": "Bash", "pattern": r"\bgit\b.*\bcore\.hooksPath\b",
     "message": "Do not repoint core.hooksPath to skip git hooks. Commit normally and fix what the hook reports."},
    {"id": "force-push-main", "tool": "Bash",
     "pattern": r"\bgit\b.*\bpush\b(?=.*(\s--force\b|\s--force-with-lease\b|\s--force-if-includes\b|\s-[a-zA-Z]*f[a-zA-Z]*\b|\s\+\S))"
                r"(?=.*(\s|:|\+|refs/heads/)(main|master|production)(\s|$))",
     "message": "Do not force-push main/master/production. Rebase and push normally, or ask the user."},
    {"id": "git-stash", "tool": "Bash",
     "pattern": r"^\s*(\S+=\S*\s+)*git(\s+-[Cc]\s+\S+)*\s+stash\b\s*(-\S+\s*)*($|(push|save|pop|drop|clear)\b)",
     "message": "Do not push/pop git stash: the stack is shared by every worktree and parallel session, so a pop "
                "can take someone else's entry. Save work as a patch (git diff HEAD > /tmp/x.patch; git apply) "
                "or a WIP commit."},
    {"id": "env-files", "tool": "Read|Edit|Write|Grep", "path": "*/.env",
     "message": "Do not read or print .env files; they hold secrets. Ask the user for the specific value you need."},
]


# ---------------------------------------------------------------- helpers

def project_dir(data):
    return _project_dir(data.get("cwd"))


def load_project_rules(root):
    try:
        with open(memory_path(root, "guard-rules.json"), encoding="utf-8") as f:
            extra = json.load(f)
    except (OSError, ValueError):
        return [], set()
    return [r for r in extra if "disable" not in r], {r["disable"] for r in extra if "disable" in r}


def tool_matches(rule_tool, tool_name):
    names = rule_tool.split("|")
    return tool_name in names or ("Bash" in names and tool_name in SHELL_TOOLS)


def strip_quotes(command):
    """The command with heredoc bodies and quoted strings removed (what the shell will actually run)."""
    command = re.sub(r"<<-?\s*['\"]?(\w+)['\"]?.*?\n.*?^\s*\1\s*$", "<<heredoc", command, flags=re.S | re.M)
    return re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "''", command)


def command_segments(command):
    if not command:
        return []
    return [s.strip() for s in re.split(r"&&|\|\||;|\||\n", strip_quotes(command)) if s.strip()]


# Commands hidden inside other commands: shell wrappers and substitutions. Their text is in quotes, which
# strip_quotes() removes, so they are pulled out first and checked as commands of their own.
_Q = r"""('(?:[^'])*'|"(?:\\.|[^"\\])*"|[^\s;&|]+(?:\s+[^\s;&|]+)*)"""
NESTED_RE = [
    re.compile(r"(?:^|[\s;&|(])(?:ba|z|da|k|fi)?sh(?:\.exe)?\s+(?:-[a-zA-Z]+\s+)*-[a-zA-Z]*c\s+" + _Q),
    re.compile(r"(?:^|[\s;&|(])eval\s+" + _Q),
    re.compile(r"(?:^|[\s;&|(])(?:pwsh|powershell)(?:\.exe)?\s+(?:-\w+\s+)*-(?:c|command)\s+" + _Q, re.I),
    re.compile(r"(?:^|[\s;&|(])cmd(?:\.exe)?\s+/[ckCK]\s+" + _Q),
]
SUBST_RE = [re.compile(r"\$\(([^()]*(?:\([^()]*\)[^()]*)*)\)"), re.compile(r"`([^`]*)`")]
# Words that only wrap the real command: `command git stash`, `sudo git ...`, `\git`, `env X=1 git ...`.
PREFIX_RE = re.compile(r"^(?:\\(?=\w)|(?:command|builtin|exec|sudo|doas|nohup|nice|time|xargs|env)(?:\s+-\S+)*\s+|\S+=\S*\s+)")


def _unwrap(text):
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1]
        if text and '\\"' in text:
            text = text.replace('\\"', '"')
    return text


def expand(command, depth=0):
    """The command plus every command nested inside it (shell -c, eval, pwsh -Command, cmd /c, $(...), `...`)."""
    found = [command]
    if depth >= 3 or not command:
        return found
    for rx in NESTED_RE + SUBST_RE:
        for m in rx.finditer(command):
            inner = _unwrap(m.group(1))
            if inner and inner != command:
                found += expand(inner, depth + 1)
    return found


_ALIASES = {}


def git_alias(word, cwd):
    """`git pf` where pf = `push -f`: what git would run. Cached; only asked for words git doesn't know."""
    if word in _ALIASES:
        return _ALIASES[word]
    try:
        out = subprocess.run(["git", "config", "--get", f"alias.{word}"], cwd=cwd or None,
                             capture_output=True, text=True, timeout=3)
        _ALIASES[word] = out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        _ALIASES[word] = ""
    return _ALIASES[word]


GIT_COMMANDS = {"add", "am", "apply", "bisect", "blame", "branch", "checkout", "cherry-pick", "clean", "clone",
                "commit", "config", "describe", "diff", "fetch", "grep", "init", "log", "merge", "mv", "pull",
                "push", "rebase", "reflog", "remote", "reset", "restore", "revert", "rm", "show", "stash",
                "status", "switch", "tag", "worktree", "rev-parse", "ls-files", "submodule", "gc"}


def normalize(segment, cwd=""):
    prev = None
    while prev != segment:
        prev, segment = segment, PREFIX_RE.sub("", segment.strip(), count=1)
    m = re.match(r"^git((?:\s+-[Cc]\s+\S+)*)\s+([\w-]+)(.*)$", segment)
    if m and m.group(2) not in GIT_COMMANDS and not m.group(2).startswith("-"):
        alias = git_alias(m.group(2), cwd)
        if alias:
            segment = alias[1:] if alias.startswith("!") else f"git{m.group(1)} {alias}{m.group(3)}"
    return segment


def all_segments(command, cwd=""):
    """Every simple command the shell would run, nested ones included, with wrapper prefixes removed."""
    out = []
    for cmd in expand(command):
        for seg in command_segments(cmd):
            out.append(normalize(seg, cwd))
    return out


def unquote(path):
    return path.strip().strip('"').strip("'")


def win_path(path):
    """git-bash /c/... -> c:/... so Python on Windows can open it."""
    return path[1] + ":" + path[2:] if os.name == "nt" and re.match(r"^/[a-zA-Z]/", path) else path


class Blocked(Exception):
    pass


def block(message):
    raise Blocked(message)


# ---------------------------------------------------------------- built-in checks (need more than a regex)

def check_push_after_unchecked_step(command, cwd):
    """A push after another step must run only if that step passed.

    `npm test; git push`, `build | tee log && git push` (the pipe hides build's exit code) or a newline
    between them all push on a red build.
    """
    plain = strip_quotes(command)
    m = re.search(r"\bgit\b(\s+-C\s+\S+)?\s+push\b", plain)
    if not m:
        return
    before = plain[:m.start()]
    before = re.sub(r"^(\s*cd\s+[^;&|\n]+&&)+", "", before)  # leading `cd dir &&` is fine
    if before.strip() and re.search(r";|\|\||(?<![>&|])\|(?!\|)|\n", before):
        block("This git push runs even if an earlier step fails (joined by ';', '||', a pipe or a newline). "
              "Join the steps with && only, or run the check first, read its exit code, then push in a "
              "separate command.")


CONTINUE_RE = re.compile(
    r"\bgit\b(?:\s+-C\s+(\"[^\"]+\"|'[^']+'|\S+))?[^\n;&|]*?\s(?:(?:cherry-pick|rebase|merge|revert)\s+--continue|commit)\b")
MARKER_RE = re.compile(r"^(<{7} |>{7} )", re.M)


def check_conflict_markers(command, cwd):
    """Block commit / --continue while unmerged or staged files still hold <<<<<<< / >>>>>>> markers.

    The repo is read before the command runs, so "resolve and continue" in one command is blocked when
    the tree still holds markers: resolve first, check, then continue in a separate command.
    """
    for m in CONTINUE_RE.finditer(command):
        repo = unquote(m.group(1)) if m.group(1) else None
        if not repo:
            cds = re.findall(r"(?:^|[;&|\n]\s*)cd\s+(\"[^\"]+\"|'[^']+'|[^\s;&|]+)", command[:m.start()])
            repo = unquote(cds[-1]) if cds else cwd
        if not repo:
            continue
        repo = win_path(repo)
        if cwd and not os.path.isabs(repo):
            repo = os.path.join(cwd, repo)
        try:
            names = set()
            for args in (["diff", "--name-only", "--diff-filter=U"], ["diff", "--cached", "--name-only"]):
                out = subprocess.run(["git", "-C", repo] + args, capture_output=True, text=True, timeout=8)
                if out.returncode != 0:
                    return
                names.update(n for n in out.stdout.splitlines() if n.strip())
            top = subprocess.run(["git", "-C", repo, "rev-parse", "--show-toplevel"],
                                 capture_output=True, text=True, timeout=8).stdout.strip()
        except Exception:
            continue
        bad = []
        for name in sorted(names):
            try:
                with open(os.path.join(win_path(top) or repo, name), encoding="utf-8", errors="replace") as f:
                    if MARKER_RE.search(f.read()):
                        bad.append(name)
            except OSError:
                pass
        if bad:
            block("These files still hold merge-conflict markers (<<<<<<< / >>>>>>>): " + ", ".join(bad[:5])
                  + ". Resolve them, confirm with grep, then run git add and the commit/--continue in a "
                  "separate command.")


def check_worktree_remove(command, cwd):
    """`git worktree remove` on Windows follows junctions/symlinks inside the worktree (a borrowed
    node_modules, say) and empties the folder they point at."""
    for segment in command_segments(command):
        m = re.search(r"\bworktree\s+remove\b(.*)", segment)
        if not m:
            continue
        raw = re.search(r"\bworktree\s+remove\b([^;&|\n]*)", command)
        try:
            words = shlex.split(raw.group(1) if raw else m.group(1))
        except ValueError:
            words = m.group(1).split()
        args = [a for a in words if not a.startswith("-")]
        if not args:
            continue
        path = win_path(args[0])
        if not os.path.isabs(path) and cwd:
            path = os.path.join(cwd, path)
        links = []
        try:
            with os.scandir(path) as entries:
                for e in entries:
                    if e.is_symlink() or getattr(os.path, "isjunction", lambda p: False)(e.path):
                        links.append(e.name)
        except OSError:
            continue
        if links:
            block(f"{path} contains links ({', '.join(links)}); git worktree remove can follow them and delete "
                  "what they point at. Remove the links first (Windows: rmdir <path>\\node_modules; "
                  "macOS/Linux: rm <path>/node_modules), then remove the worktree.")


CHECKS = {
    "push-after-unchecked-step": check_push_after_unchecked_step,
    "conflict-markers": check_conflict_markers,
    "worktree-links": check_worktree_remove,
}


# ---------------------------------------------------------------- entry points

def evaluate(tool, command="", path="", cwd="", root=None):
    """Agent-neutral entry point. tool: Claude-style name ("Bash", "Read", "Edit", "Write", "Grep").

    Returns the block message, or None if the call is allowed.
    """
    root = root or _project_dir(cwd)
    path = (path or "").replace("\\", "/")
    segments = all_segments(command, cwd) if command else []
    project_rules, disabled = load_project_rules(root)
    rules = [r for r in DEFAULT_RULES if r["id"] not in disabled] + project_rules
    try:
        for rule in rules:
            # Path rules also guard shell commands: `cat secret.txt` is the same leak as Read(secret.txt).
            shell_reads_path = "path" in rule and tool in SHELL_TOOLS
            if not (tool_matches(rule.get("tool", "Bash"), tool) or shell_reads_path):
                continue
            if "pattern" in rule and any(re.search(rule["pattern"], s, re.IGNORECASE) for s in segments):
                block(rule["message"])
            if "path" in rule:
                glob = rule["path"]
                if path and any(fnmatch.fnmatch(path, g) for g in (glob, "*/" + glob.lstrip("*/"), glob.lstrip("*/"))):
                    block(rule["message"])
                name = os.path.basename(glob.rstrip("/"))
                if command and name and "*" not in name and re.search(r"(?<![\w.-])" + re.escape(name) + r"(?![\w.-])", command):
                    block(rule["message"])
        if tool in SHELL_TOOLS and command:
            for cmd in expand(command):
                for check_id, check in CHECKS.items():
                    if check_id not in disabled:
                        check(cmd, cwd)
    except Blocked as b:
        return str(b)
    return None


def main():
    """Claude Code hook entry (kept for older installs; hook.py is the multi-agent entry)."""
    import hook
    hook.run("claude")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)
