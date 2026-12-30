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
from common import (decode_text, fail_closed, load_config, log_error, project_dir, read_text,  # noqa: E402
                    recent_errors)
import time  # noqa: E402

# Canonical tool kinds the engine understands (guard rules use these names).
SHELL, READ, EDIT, SEARCH = "Bash", "Read", "Edit", "Grep"
PWSH = "PowerShell"  # a shell too; the guard lexes it with PowerShell quoting rules

TOOL_MAP = {
    # Claude Code / Devin (Claude-compatible) / Codex
    "bash": SHELL, "powershell": PWSH, "exec": SHELL, "shell": SHELL, "run_terminal_cmd": SHELL,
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


def S(x):
    """A string, or "" for anything else (payload fields can have any type)."""
    return x if isinstance(x, str) else ""


def canon_tool(name):
    name = S(name)
    return TOOL_MAP.get(name.lower(), name)


def as_dict(x):
    if isinstance(x, str):
        try:
            x = json.loads(x)
        except ValueError:
            return {}
    return x if isinstance(x, dict) else {}


def pick(obj, keys):
    """First non-empty string under any of keys, looking one level into nested dicts."""
    obj = as_dict(obj)
    for k in keys:
        if isinstance(obj.get(k), str) and obj[k]:
            return obj[k]
    for v in obj.values():
        if isinstance(v, dict):
            found = pick(v, keys)
            if found:
                return found
    return ""


def event(kind, *, prompt="", tool="", command="", path="", cwd="", session="", raw_event="", tool_input=None):
    return {"kind": kind, "prompt": S(prompt), "tool": tool, "command": S(command), "path": S(path),
            "cwd": S(cwd), "session": S(session), "raw_event": S(raw_event), "tool_input": tool_input}


def tool_event(kind, tool_name, tool_input, **common):
    tool = canon_tool(tool_name)
    raw_input = as_dict(tool_input)
    command = pick(raw_input, CMD_KEYS)
    path = pick(raw_input, PATH_KEYS)
    if not path and command and "*** Begin Patch" in command:  # Codex apply_patch carries paths in the patch
        files = PATCH_FILE_RE.findall(command)
        path, command, tool = (files[0].strip() if files else ""), "", EDIT
    if tool not in (SHELL, PWSH) and path:
        command = ""
    return event(kind, tool=tool, command=command, path=path, tool_input=raw_input or None, **common)


# What each agent's hooks can do. "recall": the prompt hook can inject lessons; "guard": a pre-tool hook can block;
# "mistakes": MISTAKES.md comes through injection at session start (Claude and Gemini load it via @import instead).
CAPABILITIES = {
    "claude": dict(recall=True, guard=True, mistakes=False),
    "codex": dict(recall=True, guard=True, mistakes=True),
    "devin": dict(recall=True, guard=True, mistakes=True),
    "gemini": dict(recall=True, guard=True, mistakes=False),
    "antigravity": dict(recall=True, guard=True, mistakes=True),
    "cursor": dict(recall=False, guard=True, mistakes=True),   # beforeSubmitPrompt cannot inject context
    "copilot": dict(recall=False, guard=True, mistakes=True),  # userPromptSubmitted cannot inject context
    "agent-plugins": dict(recall=True, guard=True, mistakes=True),
}
MAX_CONTEXT_CHARS = 12000


def active_line(agent):
    caps = CAPABILITIES.get(agent, {})
    yn = lambda v: "yes" if v else "no"  # noqa: E731
    return f"Déjà Vu hooks active (prompt recall: {yn(caps.get('recall'))}, command guard: {yn(caps.get('guard'))})."


def cap_context(text, limit=MAX_CONTEXT_CHARS):
    if text and len(text) > limit:
        return text[:limit - 1].rstrip() + "…"
    return text


def call_guard(ev, root):
    """guard.evaluate with the raw tool_input when the guard accepts it (older guards do not)."""
    kwargs = {}
    try:
        code = guard.evaluate.__code__  # not inspect.signature: importing inspect costs ~20 ms on every call
        named = code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]
        if "tool_input" in named or code.co_flags & 0x08:  # 0x08: takes **kwargs
            kwargs["tool_input"] = ev.get("tool_input")
    except AttributeError:
        pass
    return guard.evaluate(ev["tool"], ev["command"], ev["path"], ev["cwd"], root, **kwargs)


# ------------------------------------------------------------------ engine

def mistakes_text(root):
    path = os.path.join(root, "MISTAKES.md")
    if not os.path.exists(path):
        return ""
    body = read_text(path).strip()
    return "Project rules from MISTAKES.md (past mistakes; follow them this session):\n\n" + body[:9000]


def session_context(root, agent, inject_mistakes):
    """Everything added at session start. Each part is built on its own, so one broken file (bad bytes in
    lessons.md, git missing, maps/x.md a directory) loses that part only, and is logged."""
    def part(label, fn):
        try:
            return fn() or ""
        except Exception:
            log_error(root, f"hook.py session_start {label}")
            return ""

    parts = [active_line(agent),
             part("MISTAKES.md", lambda: mistakes_text(root)) if inject_mistakes else "",
             part("lesson index", lambda: lessons_match.index_text(root) if load_config(root).get("lesson_index") else ""),
             part("map check", lambda: map_check.status(root)),
             part("error warning", lambda: error_warning(root))]
    return cap_context("\n\n".join(p for p in parts if p))


def decide(ev, inject_mistakes, agent=None):
    """Return ("context", text) | ("block", message) | (None, None)."""
    root = project_dir(ev["cwd"])
    kind = ev["kind"]
    if kind == "prompt":
        return "context", cap_context(lessons_match.recall(root, ev["session"], "prompt", ev["prompt"]))
    if kind == "post_tool":
        if ev["path"]:
            return "context", cap_context(lessons_match.recall(root, ev["session"], "path", ev["path"],
                                                               tool="read" if ev["tool"] == READ else "edit"))
        if ev["command"]:
            return "context", cap_context(lessons_match.recall(root, ev["session"], "cmd", ev["command"]))
        return None, None
    if kind == "pre_tool":
        return "block", call_guard(ev, root)
    if kind == "session_start":
        lessons_match.cleanup_state()
        return "context", session_context(root, agent, inject_mistakes) or None
    if kind == "session_reset":
        # After /clear or compaction the lessons already shown may be gone: forget them. Agents that get MISTAKES.md
        # by injection also need it again (the old copy was cleared or summarised away).
        lessons_match.reset(ev["session"], root)
        return "context", session_context(root, agent, inject_mistakes) or None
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

RESET_SOURCES = ("clear", "compact")


def session_kind(d):
    """'session_reset' when the session was cleared or compacted (the agent's own record of what we injected is gone),
    else 'session_start'. The field is `source` for Claude, Codex, Devin, Gemini and Copilot; the other spellings are
    accepted for agents whose payload is not documented. A resume is a normal start: see decide()."""
    for key in ("source", "reason", "trigger", "sessionSource"):
        src = S(d.get(key)).strip().lower().lstrip("/")
        if src.startswith(RESET_SOURCES):
            return "session_reset"
    return "session_start"


def claude_parse(d):
    name = S(d.get("hook_event_name"))
    common = dict(cwd=d.get("cwd"), session=d.get("session_id"), raw_event=name)
    if name == "UserPromptSubmit":
        return event("prompt", prompt=d.get("prompt"), **common)
    if name in ("PreToolUse", "PostToolUse"):
        return tool_event("pre_tool" if name == "PreToolUse" else "post_tool",
                          d.get("tool_name"), d.get("tool_input"), **common)
    if name == "SessionStart":
        return event(session_kind(d), **common)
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
    name = S(d.get("hook_event_name"))
    kind = GEMINI_EVENTS.get(name)
    common = dict(cwd=d.get("cwd"), session=d.get("session_id"), raw_event=name)
    if kind == "prompt":
        return event("prompt", prompt=d.get("prompt"), **common)
    if kind in ("pre_tool", "post_tool"):
        return tool_event(kind, d.get("tool_name"), d.get("tool_input"), **common)
    if kind == "session_start":
        return event(session_kind(d), **common)
    return None


gemini_emit = claude_emit  # exit 2 + stderr blocks; hookSpecificOutput.additionalContext injects


# ------------------------------------------------------------------ Antigravity CLI (Gemini CLI's successor)

def first_str(items):
    return S(items[0]) if isinstance(items, list) and items else ""


def antigravity_parse(d):
    name = S(d.get("hookEventName"))
    common = dict(cwd=S(d.get("cwd")) or first_str(d.get("workspacePaths")),
                  session=d.get("conversationId"), raw_event=name)
    if name == "PreInvocation":
        return event("prompt", prompt=d.get("lastUserInput"), **common)
    if name == "PreToolUse":
        call = as_dict(d.get("toolCall"))
        return tool_event("pre_tool", call.get("name"), call.get("args"), **common)
    if name == "SessionStart":
        return event(session_kind(d), **common)
    return None  # PostToolUse has no inject field in Antigravity


def antigravity_emit(ev, action, text):
    if action == "block":
        write_json({"decision": "deny", "reason": text})  # exit 2 does not block here
        return
    write_json({"injectSteps": [{"systemMessage": text}]})


# ------------------------------------------------------------------ Cursor / Grok Build (Agents Window)

PERMISSION_EVENTS = ("preToolUse", "beforeShellExecution", "beforeReadFile")


def cursor_parse(d):
    name = S(d.get("hook_event_name"))
    common = dict(cwd=S(d.get("cwd")) or first_str(d.get("workspace_roots")),
                  session=S(d.get("conversation_id")) or d.get("session_id"), raw_event=name)
    if name == "beforeShellExecution":
        return event("pre_tool", tool=SHELL, command=d.get("command"), **common)
    if name == "beforeReadFile":
        return event("pre_tool", tool=READ, path=d.get("file_path"), **common)
    if name in ("preToolUse", "postToolUse"):
        return tool_event("pre_tool" if name == "preToolUse" else "post_tool",
                          d.get("tool_name"), d.get("tool_input"), **common)
    if name == "sessionStart":
        return event(session_kind(d), **common)
    return None  # beforeSubmitPrompt cannot inject context; AGENTS.md covers prompt recall


def cursor_emit(ev, action, text):
    if action == "block":
        write_json({"permission": "deny", "agent_message": text, "user_message": "Déjà Vu blocked this: " + text})
        return
    write_json({"additional_context": text})


def cursor_allow(ev):
    # Malformed or empty output can block permission hooks, so allow explicitly: for the permission events and for
    # anything unrecognised (junk stdin, no event name). Other known events (sessionStart, postToolUse) have no
    # permission to grant and print nothing when there is nothing to add.
    if ev is None or ev["raw_event"] in PERMISSION_EVENTS or not ev["raw_event"]:
        write_json({"permission": "allow"})


# ------------------------------------------------------------------ GitHub Copilot (CLI / cloud agent)

def copilot_parse(d):
    if "hook_event_name" in d:  # PascalCase config -> Claude-style payload
        return claude_parse(d)
    name = S(d.get("hookEventName")) or S(d.get("event")) or os.environ.get("DEJA_VU_EVENT", "")
    common = dict(cwd=d.get("cwd"), session=d.get("sessionId"), raw_event=name)
    if "toolName" in d:
        kind = "post_tool" if "toolResult" in d or name == "postToolUse" else "pre_tool"
        return tool_event(kind, d.get("toolName"), d.get("toolArgs"), **common)
    if name == "sessionStart" or (not d.get("prompt") and "sessionId" in d):
        return event(session_kind(d), **common)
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
    name = S(d.get("hook_event_name"))
    common = dict(cwd=d.get("cwd"), session=d.get("session_id"), raw_event=name)
    if name == "UserPromptSubmit":
        return event("prompt", prompt=d.get("prompt"), **common)
    if name in ("PreToolUse", "PostToolUse"):
        profile = as_dict(d.get("tool_profile"))
        tool_name = profile.get("name") or d.get("tool_name")
        if tool_name in ("mcp", "web.fetch", "web.search"):
            return None
        tool_input = profile.get("input") or d.get("tool_input")
        return tool_event("pre_tool" if name == "PreToolUse" else "post_tool", tool_name, tool_input, **common)
    if name == "SessionStart":
        return event(session_kind(d), **common)
    return None


def agent_plugins_emit(ev, action, text):
    if action == "block":
        write_json({"decision": "deny", "reason": text})  # exit 0; the standard has no "exit 2 = deny"
        return
    write_json({"additional_context": text})


# ------------------------------------------------------------------ registry

# agent: (parse, emit). Whether MISTAKES.md is injected at session start is CAPABILITIES[agent]["mistakes"]:
# Claude and Gemini load it through an @import in CLAUDE.md / GEMINI.md, so they skip it.
ADAPTERS = {
    "claude": (claude_parse, claude_emit),
    "codex": (claude_parse, claude_emit),
    "devin": (claude_parse, claude_emit),
    "gemini": (gemini_parse, gemini_emit),
    "antigravity": (antigravity_parse, antigravity_emit),
    "cursor": (cursor_parse, cursor_emit),
    "copilot": (copilot_parse, copilot_emit),
    "agent-plugins": (agent_plugins_parse, agent_plugins_emit),
}

EVENT_NAME_RE = re.compile(r'"(?:hook_event_name|hookEventName|event)"\s*:\s*"([^"]*)"')
NOT_TOOL_RE = re.compile(r"prompt|agent|invocation|submit|compact|session", re.I)


def raw_event_name(raw, data):
    """The event name from a payload that could not be parsed into an event (dict keys, else a text scan)."""
    if isinstance(data, dict):
        for key in ("hook_event_name", "hookEventName", "event"):
            if isinstance(data.get(key), str) and data[key]:
                return data[key]
    m = EVENT_NAME_RE.search(raw or "")
    return m.group(1) if m else os.environ.get("DEJA_VU_EVENT", "")


def looks_like_pre_tool(name):
    """PreToolUse, BeforeTool, preToolUse, beforeShellExecution ...; not PreInvocation / BeforeAgent / PreCompact."""
    return bool(re.search(r"pre|before", name, re.I)) and not NOT_TOOL_RE.search(name)


def run(agent):
    parse, emit = ADAPTERS[agent]
    inject_mistakes = CAPABILITIES[agent]["mistakes"]
    ev, data, raw = None, {}, ""
    try:
        raw = decode_text(sys.stdin.buffer.read())
        data = json.loads(raw or "{}")
        if not isinstance(data, dict):
            data = {}
        ev = parse(data)
        action, text = decide(ev, inject_mistakes, agent) if ev else (None, None)
    except Exception:
        # Default: fail open (a broken hook must not break the agent), but never silently: the error is logged
        # and the next session start warns about it. With fail_closed on, a crashed guard blocks the call.
        root = project_dir(data.get("cwd") if isinstance(data, dict) else None)
        if ev and isinstance(ev.get("cwd"), str) and ev["cwd"]:
            root = project_dir(ev["cwd"])
        log_error(root, f"hook.py {agent} {(ev or {}).get('kind', 'parse')}")
        action, text = None, None
        name = (ev or {}).get("raw_event") or raw_event_name(raw, data)
        pre_tool = (ev["kind"] == "pre_tool") if ev else looks_like_pre_tool(name)
        if pre_tool and fail_closed(root):
            action, text = "block", ("Déjà Vu's guard crashed, and fail_closed is on, so this call is blocked. "
                                     "Run `deja_vu.py doctor`; details in .deja-vu/logs/errors.log.")
            ev = ev or event("pre_tool", raw_event=name)
    if action and text:
        try:
            emit(ev, action, text)
        except SystemExit:
            raise
        except Exception:
            log_error(project_dir(None), f"hook.py {agent} emit")
            if agent == "cursor":
                cursor_allow(ev)
    elif agent == "cursor":
        cursor_allow(ev)


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in ADAPTERS:
        sys.stderr.write(f"usage: hook.py <{'|'.join(ADAPTERS)}>\n")
        sys.exit(0)
    if len(sys.argv) > 2:
        os.environ["DEJA_VU_EVENT"] = sys.argv[2]  # event hint for payloads without an event name (Copilot)
    run(sys.argv[1])
