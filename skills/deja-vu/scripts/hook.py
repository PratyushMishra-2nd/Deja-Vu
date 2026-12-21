"""Multi-agent hook entry point:  python hook.py <agent>   (hook payload JSON on stdin)

Agents: claude, codex, gemini, antigravity, cursor, copilot, devin, agent-plugins

Each agent's hook system speaks its own JSON. An adapter turns the payload into one neutral event,
the engine decides, and the adapter writes the answer back in that agent's format:

    event         what the engine does
    -----------   ---------------------------------------------------------------
    prompt        lessons matching the user's request      -> add to context
    post_tool     lessons matching the file / command used -> add to context
    pre_tool      guard rules and checks                    -> block with a message, or allow
    session_start MISTAKES.md (agents without @imports) + code-map staleness -> add to context
    session_reset forget which lessons were already shown (after clear / compaction)

Payload formats follow each agent's official hook docs (Dec 2026). Never breaks the agent: an internal
error allows the call and adds nothing (except Cursor permission hooks, which need an explicit allow).
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import guard  # noqa: E402
import lessons_match  # noqa: E402
import map_check  # noqa: E402
from common import fail_closed, load_config, log_error, project_dir, recent_errors  # noqa: E402
import time  # noqa: E402

# Canonical tool kinds the engine understands (guard rules use these names).
SHELL, READ, EDIT, SEARCH = "Bash", "Read", "Edit", "Grep"

TOOL_MAP = {
    # Claude Code / Devin (Claude-compatible) / Codex
    "bash": SHELL, "powershell": SHELL, "exec": SHELL, "shell": SHELL, "run_terminal_cmd": SHELL,
    "read": READ, "view": READ, "read_file": READ,
    "edit": EDIT, "write": EDIT, "multiedit": EDIT, "notebookedit": EDIT, "create": EDIT, "apply_patch": EDIT,
    "write_file": EDIT, "replace": EDIT, "edit_file": EDIT, "search_replace": EDIT,
    "grep": SEARCH, "glob": SEARCH, "search": SEARCH,
    # Gemini CLI / Antigravity
    "run_shell_command": SHELL, "run_command": SHELL,
    # Agent Plugins tool_profile names
    "file.read": READ, "file.modify": EDIT,
}
CMD_KEYS = ("command", "CommandLine", "cmd", "commandLine")
PATH_KEYS = ("file_path", "path", "Path", "filePath", "target_file", "filename")
PATCH_FILE_RE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File: (.+)$", re.M)


def canon_tool(name):
    return TOOL_MAP.get((name or "").lower(), name or "")


def pick(obj, keys):
    """First non-empty string under any of keys, looking one level into nested dicts."""
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except ValueError:
            return ""
    if not isinstance(obj, dict):
        return ""
    for k in keys:
        if isinstance(obj.get(k), str) and obj[k]:
            return obj[k]
    for v in obj.values():
        if isinstance(v, dict):
            found = pick(v, keys)
            if found:
                return found
    return ""


def event(kind, *, prompt="", tool="", command="", path="", cwd="", session="", raw_event=""):
    return {"kind": kind, "prompt": prompt, "tool": tool, "command": command, "path": path,
            "cwd": cwd, "session": session, "raw_event": raw_event}


def tool_event(kind, tool_name, tool_input, **common):
    tool = canon_tool(tool_name)
    command = pick(tool_input, CMD_KEYS)
    path = pick(tool_input, PATH_KEYS)
    if not path and command and "*** Begin Patch" in command:  # Codex apply_patch carries paths in the patch
        files = PATCH_FILE_RE.findall(command)
        path, command, tool = (files[0].strip() if files else ""), "", EDIT
    if tool != SHELL and path:
        command = ""
    return event(kind, tool=tool, command=command, path=path, **common)


# ------------------------------------------------------------------ engine

def mistakes_text(root):
    path = os.path.join(root, "MISTAKES.md")
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8", errors="replace") as f:
        body = f.read().strip()
    return "Project rules from MISTAKES.md (past mistakes; follow them this session):\n\n" + body[:9000]


def decide(ev, inject_mistakes):
    """Return ("context", text) | ("block", message) | (None, None)."""
    root = project_dir(ev["cwd"])
    kind = ev["kind"]
    if kind == "prompt":
        return "context", lessons_match.recall(root, ev["session"], "prompt", ev["prompt"])
    if kind == "post_tool":
        if ev["path"]:
            return "context", lessons_match.recall(root, ev["session"], "path", ev["path"],
                                                   tool="read" if ev["tool"] == READ else "edit")
        if ev["command"]:
            return "context", lessons_match.recall(root, ev["session"], "cmd", ev["command"])
        return None, None
    if kind == "pre_tool":
        return "block", guard.evaluate(ev["tool"], ev["command"], ev["path"], ev["cwd"], root)
    if kind == "session_start":
        lessons_match.cleanup_state()
        parts = [mistakes_text(root) if inject_mistakes else "",
                 lessons_match.index_text(root) if load_config(root).get("lesson_index") else "",
                 map_check.status(root) or "", error_warning(root)]
        return "context", "\n\n".join(p for p in parts if p) or None
    if kind == "session_reset":
        lessons_match.reset(ev["session"])
    return None, None


def error_warning(root):
    n = recent_errors(root, time.time() - 7 * 86400)
    if not n:
        return ""
    return (f"Déjà Vu warning: its hooks hit {n} internal error(s) in the last 7 days, so some lessons or guard "
            "checks may not have run. Tell the user, and run `deja_vu.py doctor`; details in .deja-vu/logs/errors.log.")


def write_json(obj):
    sys.stdout.buffer.write(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


# ------------------------------------------------------------------ Claude Code, Codex, Devin (same family)

def claude_parse(d):
    name = d.get("hook_event_name", "")
    common = dict(cwd=d.get("cwd", ""), session=d.get("session_id", ""), raw_event=name)
    if name == "UserPromptSubmit":
        return event("prompt", prompt=d.get("prompt", ""), **common)
    if name in ("PreToolUse", "PostToolUse"):
        return tool_event("pre_tool" if name == "PreToolUse" else "post_tool",
                          d.get("tool_name"), d.get("tool_input") or {}, **common)
    if name == "SessionStart":
        return event("session_reset" if d.get("source") in ("clear", "compact") else "session_start", **common)
    return None


def claude_emit(ev, action, text):
    if action == "block":
        sys.stderr.buffer.write((text + "\n").encode("utf-8"))
        sys.stderr.flush()
        sys.exit(2)
    write_json({"hookSpecificOutput": {"hookEventName": ev["raw_event"], "additionalContext": text}})


# ------------------------------------------------------------------ Gemini CLI (legacy)

GEMINI_EVENTS = {"BeforeAgent": "prompt", "BeforeTool": "pre_tool", "AfterTool": "post_tool",
                 "SessionStart": "session_start"}


def gemini_parse(d):
    name = d.get("hook_event_name", "")
    kind = GEMINI_EVENTS.get(name)
    common = dict(cwd=d.get("cwd", ""), session=d.get("session_id", ""), raw_event=name)
    if kind == "prompt":
        return event("prompt", prompt=d.get("prompt", ""), **common)
    if kind in ("pre_tool", "post_tool"):
        return tool_event(kind, d.get("tool_name"), d.get("tool_input") or {}, **common)
    if kind == "session_start":
        return event("session_reset" if d.get("source") in ("clear", "compact") else "session_start", **common)
    return None


gemini_emit = claude_emit  # exit 2 + stderr blocks; hookSpecificOutput.additionalContext injects


# ------------------------------------------------------------------ Antigravity CLI (Gemini CLI's successor)

def antigravity_parse(d):
    name = d.get("hookEventName", "")
    common = dict(cwd=d.get("cwd", "") or (d.get("workspacePaths") or [""])[0],
                  session=d.get("conversationId", ""), raw_event=name)
    if name == "PreInvocation":
        return event("prompt", prompt=d.get("lastUserInput", ""), **common)
    if name == "PreToolUse":
        call = d.get("toolCall") or {}
        return tool_event("pre_tool", call.get("name"), call.get("args") or {}, **common)
    if name == "SessionStart":
        return event("session_start", **common)
    return None  # PostToolUse has no inject field in Antigravity


def antigravity_emit(ev, action, text):
    if action == "block":
        write_json({"decision": "deny", "reason": text})  # exit 2 does not block here
        return
    write_json({"injectSteps": [{"systemMessage": text}]})


# ------------------------------------------------------------------ Cursor / Grok Build (Agents Window)

PERMISSION_EVENTS = ("preToolUse", "beforeShellExecution", "beforeReadFile")


def cursor_parse(d):
    name = d.get("hook_event_name", "")
    common = dict(cwd=d.get("cwd", "") or (d.get("workspace_roots") or [""])[0],
                  session=d.get("conversation_id", "") or d.get("session_id", ""), raw_event=name)
    if name == "beforeShellExecution":
        return event("pre_tool", tool=SHELL, command=d.get("command", ""), **common)
    if name == "beforeReadFile":
        return event("pre_tool", tool=READ, path=d.get("file_path", ""), **common)
    if name in ("preToolUse", "postToolUse"):
        return tool_event("pre_tool" if name == "preToolUse" else "post_tool",
                          d.get("tool_name"), d.get("tool_input") or {}, **common)
    if name == "sessionStart":
        return event("session_start", **common)
    return None  # beforeSubmitPrompt cannot inject context; AGENTS.md covers prompt recall


def cursor_emit(ev, action, text):
    if action == "block":
        write_json({"permission": "deny", "agent_message": text, "user_message": "Déjà Vu blocked this: " + text})
        return
    write_json({"additional_context": text})


def cursor_allow(ev):
    if ev and ev["raw_event"] in PERMISSION_EVENTS:
        write_json({"permission": "allow"})  # malformed or empty output can block permission hooks


# ------------------------------------------------------------------ GitHub Copilot (CLI / cloud agent)

def copilot_parse(d):
    if "hook_event_name" in d:  # PascalCase config -> Claude-style payload
        return claude_parse(d)
    name = d.get("hookEventName") or d.get("event") or os.environ.get("DEJA_VU_EVENT", "")
    common = dict(cwd=d.get("cwd", ""), session=d.get("sessionId", ""), raw_event=name)
    if "toolName" in d:
        kind = "post_tool" if "toolResult" in d or name == "postToolUse" else "pre_tool"
        return tool_event(kind, d.get("toolName"), d.get("toolArgs") or {}, **common)
    if name == "sessionStart" or (not d.get("prompt") and "sessionId" in d):
        return event("session_start", **common)
    return None  # userPromptSubmitted cannot inject context for command hooks


def copilot_emit(ev, action, text):
    if ev["raw_event"] in ("PreToolUse", "PostToolUse", "SessionStart", "UserPromptSubmit"):
        return claude_emit(ev, action, text)
    if action == "block":
        write_json({"permissionDecision": "deny", "permissionDecisionReason": text})
        return
    write_json({"additionalContext": text})


# ------------------------------------------------------------------ Agent Plugins standard (portable)

def agent_plugins_parse(d):
    name = d.get("hook_event_name", "")
    common = dict(cwd=d.get("cwd", ""), session=d.get("session_id", ""), raw_event=name)
    if name == "UserPromptSubmit":
        return event("prompt", prompt=d.get("prompt", ""), **common)
    if name in ("PreToolUse", "PostToolUse"):
        profile = d.get("tool_profile") or {}
        tool_name = profile.get("name") or d.get("tool_name")
        if tool_name in ("mcp", "web.fetch", "web.search"):
            return None
        tool_input = profile.get("input") or d.get("tool_input") or {}
        return tool_event("pre_tool" if name == "PreToolUse" else "post_tool", tool_name, tool_input, **common)
    if name == "SessionStart":
        return event("session_start", **common)
    return None


def agent_plugins_emit(ev, action, text):
    if action == "block":
        write_json({"decision": "deny", "reason": text})  # exit 0; the standard has no "exit 2 = deny"
        return
    write_json({"additional_context": text})


# ------------------------------------------------------------------ registry

# agent: (parse, emit, inject MISTAKES.md at session start?)
# Claude and Gemini load MISTAKES.md through an @import in CLAUDE.md / GEMINI.md, so they skip it.
ADAPTERS = {
    "claude": (claude_parse, claude_emit, False),
    "codex": (claude_parse, claude_emit, True),
    "devin": (claude_parse, claude_emit, True),
    "gemini": (gemini_parse, gemini_emit, False),
    "antigravity": (antigravity_parse, antigravity_emit, True),
    "cursor": (cursor_parse, cursor_emit, True),
    "copilot": (copilot_parse, copilot_emit, True),
    "agent-plugins": (agent_plugins_parse, agent_plugins_emit, True),
}


def run(agent):
    parse, emit, inject_mistakes = ADAPTERS[agent]
    ev, data = None, {}
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        ev = parse(data)
        action, text = decide(ev, inject_mistakes) if ev else (None, None)
    except Exception:
        # Default: fail open (a broken hook must not break the agent), but never silently: the error is logged
        # and the next session start warns about it. With fail_closed on, a crashed guard blocks the call.
        root = project_dir((ev or {}).get("cwd") or (data.get("cwd") if isinstance(data, dict) else None))
        log_error(root, f"hook.py {agent} {(ev or {}).get('kind', 'parse')}")
        action, text = None, None
        if ev and ev["kind"] == "pre_tool" and fail_closed(root):
            action, text = "block", ("Déjà Vu's guard crashed, and fail_closed is on, so this call is blocked. "
                                     "Run `deja_vu.py doctor`; details in .deja-vu/logs/errors.log.")
    if action and text:
        emit(ev, action, text)
    elif agent == "cursor":
        cursor_allow(ev)


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in ADAPTERS:
        sys.stderr.write(f"usage: hook.py <{'|'.join(ADAPTERS)}>\n")
        sys.exit(0)
    if len(sys.argv) > 2:
        os.environ["DEJA_VU_EVENT"] = sys.argv[2]  # event hint for payloads without an event name (Copilot)
    run(sys.argv[1])
