"""PreToolUse guard: blocks tool calls that repeat a known mistake. Exit 2 blocks; stderr tells Claude why.

The idea: when a mistake can be caught mechanically (a command pattern, a protected file), a rule
Claude must *remember* becomes a rule it *cannot skip*. Put the check here, not in MISTAKES.md.

Rules = built-in DEFAULT_RULES + <project>/.claude/guard-rules.json (a JSON list):
    {"tool": "Bash",  "pattern": "<regex on the command>", "message": "what to do instead"}
    {"tool": "Read|Edit|Write|Grep", "path": "<glob on the file path>", "message": "..."}
    {"disable": "no-verify"}          # turn off a built-in rule by id

Every message should say what to do instead, not just "no".
Test:  echo '{"tool_name":"Bash","tool_input":{"command":"git push -f origin main"}}' | python guard.py
"""
import fnmatch
import json
import os
import re
import sys

SHELL_TOOLS = ("Bash", "PowerShell")

DEFAULT_RULES = [
    {"id": "no-verify", "tool": "Bash", "pattern": r"\bgit\b.*\s--no-verify\b",
     "message": "Do not skip git hooks (--no-verify). Fix what the hook reports, then commit normally."},
    {"id": "hooks-path", "tool": "Bash", "pattern": r"\bgit\b.*\bcore\.hooksPath\b",
     "message": "Do not repoint core.hooksPath to skip git hooks. Commit normally and fix what the hook reports."},
    {"id": "force-push-main", "tool": "Bash",
     "pattern": r"\bgit\b.*\bpush\b(?=.*(\s--force\b|\s--force-with-lease\b|\s-f\b))(?=.*(\s|:|\+)(main|master|production)(\s|$))",
     "message": "Do not force-push main/master/production. Rebase and push normally, or ask the user."},
    {"id": "git-stash", "tool": "Bash",
     "pattern": r"^\s*(\S+=\S*\s+)*git(\s+-[Cc]\s+\S+)*\s+stash\b\s*(-\S+\s*)*($|(push|save|pop|drop|clear)\b)",
     "message": "Do not push/pop git stash: the stack is shared by every worktree and parallel session, so a pop "
                "can take someone else's entry. Save work as a patch (git diff HEAD > /tmp/x.patch; git apply) "
                "or a WIP commit."},
    {"id": "env-files", "tool": "Read|Edit|Write|Grep", "path": "*/.env",
     "message": "Do not read or print .env files; they hold secrets. Ask the user for the specific value you need."},
]


def project_dir(data):
    return os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or os.getcwd()


def load_rules(root):
    rules = list(DEFAULT_RULES)
    try:
        with open(os.path.join(root, ".claude", "guard-rules.json"), encoding="utf-8") as f:
            extra = json.load(f)
    except (OSError, ValueError):
        return rules
    disabled = {r["disable"] for r in extra if "disable" in r}
    return [r for r in rules if r.get("id") not in disabled] + [r for r in extra if "disable" not in r]


def tool_matches(rule_tool, tool_name):
    names = rule_tool.split("|")
    return tool_name in names or ("Bash" in names and tool_name in SHELL_TOOLS)


def command_segments(command):
    """Split a shell command into the commands it runs, with quoted text and heredoc bodies removed.

    So `git commit -m "never use --no-verify"` is not read as using --no-verify, and `cd x && git stash`
    is still seen as starting with git.
    """
    if not command:
        return []
    # Heredoc bodies: everything from `<<WORD` / `<<'WORD'` up to the closing WORD line.
    command = re.sub(r"<<-?\s*['\"]?(\w+)['\"]?.*?\n.*?^\s*\1\s*$", "<<heredoc", command, flags=re.S | re.M)
    command = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "''", command)
    return [s.strip() for s in re.split(r"&&|\|\||;|\||\n", command) if s.strip()]


def block(message):
    print(message, file=sys.stderr)
    sys.exit(2)


def main():
    data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    tool = data.get("tool_name", "")
    tool_input = data.get("tool_input") or {}
    command = tool_input.get("command") or ""
    path = (tool_input.get("file_path") or tool_input.get("path") or "").replace("\\", "/")
    segments = command_segments(command)

    for rule in load_rules(project_dir(data)):
        # Path rules also guard shell commands: `cat secret.txt` is the same leak as Read(secret.txt).
        shell_reads_path = "path" in rule and tool in SHELL_TOOLS
        if not (tool_matches(rule.get("tool", "Bash"), tool) or shell_reads_path):
            continue
        if "pattern" in rule and any(re.search(rule["pattern"], s, re.IGNORECASE) for s in segments):
            block(rule["message"])
        if "path" in rule:
            glob = rule["path"]
            if path and (fnmatch.fnmatch(path, glob) or fnmatch.fnmatch(path, "*/" + glob.lstrip("*/"))):
                block(rule["message"])
            # A shell command that cats/greps a protected file is the same leak.
            name = os.path.basename(glob.rstrip("/"))
            if command and name and "*" not in name and re.search(r"(?<![\w.-])" + re.escape(name) + r"(?![\w.-])", command):
                block(rule["message"])


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)
