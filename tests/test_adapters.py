import json
import os
import subprocess
import sys
import unittest

import helpers
from helpers import ProjectCase, run_hook, write, SCRIPTS, child_env

LESSONS = """# Lessons
- 01-01-26: Alpha rule [kw: slow!]
- 01-01-26: Beta rule [path: *import*]
"""
FORCE = "git push -f origin main"
ALL_AGENTS = ["claude", "codex", "devin", "gemini", "antigravity", "cursor", "copilot", "agent-plugins"]


class Base(ProjectCase):
    LESSONS = LESSONS

    def hook(self, agent, payload, event=None):
        payload = dict(payload)
        payload.setdefault("cwd", self.root)
        return run_hook(agent, payload, event=event)

    def jout(self, out):
        return json.loads(out)


class PromptContext(Base):
    def sid(self):
        return {"session_id": self.session}

    def test_claude_family(self):
        for agent in ("claude", "codex", "devin"):
            with self.subTest(agent=agent):
                p = {"hook_event_name": "UserPromptSubmit", "prompt": "it is slow", "session_id": self.session + agent}
                code, out, err = self.hook(agent, p)
                self.assertEqual(code, 0, err)
                o = self.jout(out)["hookSpecificOutput"]
                self.assertEqual(o["hookEventName"], "UserPromptSubmit")
                self.assertIn("Alpha rule", o["additionalContext"])

    def test_gemini(self):
        p = {"hook_event_name": "BeforeAgent", "prompt": "it is slow", "session_id": self.session}
        code, out, _ = self.hook("gemini", p)
        self.assertEqual(code, 0)
        self.assertIn("Alpha rule", self.jout(out)["hookSpecificOutput"]["additionalContext"])

    def test_antigravity(self):
        p = {"hookEventName": "PreInvocation", "lastUserInput": "it is slow", "conversationId": self.session}
        code, out, _ = self.hook("antigravity", p)
        self.assertEqual(code, 0)
        self.assertIn("Alpha rule", self.jout(out)["injectSteps"][0]["systemMessage"])

    def test_agent_plugins(self):
        p = {"hook_event_name": "UserPromptSubmit", "prompt": "it is slow", "session_id": self.session}
        code, out, _ = self.hook("agent-plugins", p)
        self.assertEqual(code, 0)
        self.assertIn("Alpha rule", self.jout(out)["additional_context"])

    def test_no_match_no_output(self):
        p = {"hook_event_name": "UserPromptSubmit", "prompt": "hello there", "session_id": self.session}
        code, out, _ = self.hook("claude", p)
        self.assertEqual((code, out), (0, ""))

    def test_once_per_session_across_processes(self):
        p = {"hook_event_name": "UserPromptSubmit", "prompt": "it is slow", "session_id": self.session}
        self.assertIn("Alpha", self.hook("claude", p)[1])
        self.assertEqual(self.hook("claude", p)[1], "")


class PostToolContext(Base):
    def test_cursor_post_tool(self):
        p = {"hook_event_name": "postToolUse", "tool_name": "Read",
             "tool_input": {"file_path": "src/import/a.ts"}, "conversation_id": self.session}
        code, out, _ = self.hook("cursor", p)
        self.assertEqual(code, 0)
        self.assertIn("Beta rule", self.jout(out)["additional_context"])

    def test_claude_post_tool_path(self):
        p = {"hook_event_name": "PostToolUse", "tool_name": "Edit",
             "tool_input": {"file_path": "src/import/a.ts"}, "session_id": self.session}
        code, out, _ = self.hook("claude", p)
        self.assertIn("Beta rule", self.jout(out)["hookSpecificOutput"]["additionalContext"])

    def test_copilot_camel_post_tool(self):
        p = {"toolName": "view", "toolArgs": {"path": "src/import/a.ts"}, "toolResult": {}, "sessionId": self.session}
        code, out, _ = self.hook("copilot", p, event="postToolUse")
        self.assertEqual(code, 0)
        self.assertIn("Beta rule", self.jout(out)["additionalContext"])

    def test_codex_apply_patch_path_extracted(self):
        patch = "*** Begin Patch\n*** Update File: src/import/a.ts\n@@\n-a\n+b\n*** End Patch\n"
        p = {"hook_event_name": "PostToolUse", "tool_name": "apply_patch",
             "tool_input": {"command": patch}, "session_id": self.session}
        code, out, _ = self.hook("codex", p)
        self.assertEqual(code, 0)
        self.assertIn("Beta rule", self.jout(out)["hookSpecificOutput"]["additionalContext"])

    def test_codex_apply_patch_guarded_path(self):
        patch = "*** Begin Patch\n*** Update File: config/.env\n@@\n-a\n+b\n*** End Patch\n"
        p = {"hook_event_name": "PreToolUse", "tool_name": "apply_patch",
             "tool_input": {"command": patch}, "session_id": self.session}
        code, _, err = self.hook("codex", p)
        self.assertEqual(code, 2)
        self.assertIn(".env", err)


class PreToolBlock(Base):
    def test_claude_family_and_gemini_exit2(self):
        shapes = {
            "claude": {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": FORCE}},
            "codex": {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": FORCE}},
            "devin": {"hook_event_name": "PreToolUse", "tool_name": "exec", "tool_input": {"command": FORCE}},
            "gemini": {"hook_event_name": "BeforeTool", "tool_name": "run_shell_command",
                       "tool_input": {"command": FORCE}},
        }
        for agent, p in shapes.items():
            with self.subTest(agent=agent):
                code, out, err = self.hook(agent, dict(p, session_id=self.session))
                self.assertEqual(code, 2)
                self.assertIn("force-push", err.lower())
                self.assertEqual(out, "")

    def test_claude_read_env_blocked(self):
        p = {"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": "/p/.env"}}
        self.assertEqual(self.hook("claude", p)[0], 2)

    def test_claude_allowed(self):
        p = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "git status"}}
        self.assertEqual(self.hook("claude", p), (0, "", ""))

    def test_antigravity_deny(self):
        p = {"hookEventName": "PreToolUse", "conversationId": self.session,
             "toolCall": {"name": "run_command", "args": {"CommandLine": FORCE}}}
        code, out, _ = self.hook("antigravity", p)
        self.assertEqual(code, 0)
        o = self.jout(out)
        self.assertEqual(o["decision"], "deny")
        self.assertTrue(o["reason"])

    def test_agent_plugins_deny(self):
        p = {"hook_event_name": "PreToolUse", "session_id": self.session,
             "tool_profile": {"name": "shell", "input": {"command": FORCE}}}
        code, out, _ = self.hook("agent-plugins", p)
        self.assertEqual(code, 0)
        self.assertEqual(self.jout(out)["decision"], "deny")

    def test_agent_plugins_mcp_ignored(self):
        p = {"hook_event_name": "PreToolUse", "tool_profile": {"name": "mcp", "input": {"command": FORCE}}}
        self.assertEqual(self.hook("agent-plugins", p), (0, "", ""))

    def test_cursor_deny_and_allow(self):
        code, out, _ = self.hook("cursor", {"hook_event_name": "beforeShellExecution", "command": FORCE,
                                            "conversation_id": self.session})
        self.assertEqual(code, 0)
        o = self.jout(out)
        self.assertEqual(o["permission"], "deny")
        self.assertTrue(o["agent_message"])
        for ev, extra in (("beforeShellExecution", {"command": "git status"}),
                          ("beforeReadFile", {"file_path": "src/a.ts"}),
                          ("preToolUse", {"tool_name": "Shell", "tool_input": {"command": "ls"}})):
            with self.subTest(event=ev):
                code, out, _ = self.hook("cursor", dict(extra, hook_event_name=ev))
                self.assertEqual(code, 0)
                self.assertEqual(self.jout(out), {"permission": "allow"})

    def test_cursor_read_env_denied(self):
        code, out, _ = self.hook("cursor", {"hook_event_name": "beforeReadFile", "file_path": "/p/.env"})
        self.assertEqual(self.jout(out)["permission"], "deny")

    def test_copilot_camel_deny(self):
        p = {"toolName": "bash", "toolArgs": {"command": FORCE}, "sessionId": self.session}
        code, out, _ = self.hook("copilot", p, event="preToolUse")
        self.assertEqual(code, 0)
        o = self.jout(out)
        self.assertEqual(o["permissionDecision"], "deny")
        self.assertTrue(o["permissionDecisionReason"])

    def test_copilot_args_as_json_string(self):
        p = {"toolName": "bash", "toolArgs": json.dumps({"command": FORCE}), "sessionId": self.session}
        code, out, _ = self.hook("copilot", p, event="preToolUse")
        self.assertEqual(self.jout(out)["permissionDecision"], "deny")

    def test_copilot_pascal_uses_exit2(self):
        p = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": FORCE}}
        self.assertEqual(self.hook("copilot", p)[0], 2)


class SessionStart(Base):
    MISTAKES = "Never do the thing XYZZY-RULE."

    def setUp(self):
        super().setUp()
        write(self.root, "MISTAKES.md", self.MISTAKES)

    def payload(self, agent):
        return {
            "claude": {"hook_event_name": "SessionStart", "source": "startup"},
            "codex": {"hook_event_name": "SessionStart", "source": "startup"},
            "devin": {"hook_event_name": "SessionStart", "source": "startup"},
            "gemini": {"hook_event_name": "SessionStart", "source": "startup"},
            "antigravity": {"hookEventName": "SessionStart"},
            "cursor": {"hook_event_name": "sessionStart"},
            "copilot": {"sessionId": self.session},
            "agent-plugins": {"hook_event_name": "SessionStart"},
        }[agent]

    def test_injects_for_agents_without_imports(self):
        for agent in ("codex", "cursor", "copilot", "devin", "antigravity", "agent-plugins"):
            with self.subTest(agent=agent):
                event = "sessionStart" if agent == "copilot" else None
                code, out, err = self.hook(agent, self.payload(agent), event=event)
                self.assertEqual(code, 0, err)
                self.assertIn("XYZZY-RULE", out)
                self.assertIn("MISTAKES.md", out)

    def test_not_injected_for_claude_and_gemini(self):
        for agent in ("claude", "gemini"):
            with self.subTest(agent=agent):
                code, out, _ = self.hook(agent, self.payload(agent))
                self.assertEqual(code, 0)
                self.assertNotIn("XYZZY-RULE", out)

    def test_output_fields(self):
        _, out, _ = self.hook("cursor", self.payload("cursor"))
        self.assertIn("XYZZY", self.jout(out)["additional_context"])
        _, out, _ = self.hook("antigravity", self.payload("antigravity"))
        self.assertIn("XYZZY", self.jout(out)["injectSteps"][0]["systemMessage"])
        _, out, _ = self.hook("copilot", self.payload("copilot"), event="sessionStart")
        self.assertIn("XYZZY", self.jout(out)["additionalContext"])
        _, out, _ = self.hook("codex", self.payload("codex"))
        self.assertIn("XYZZY", self.jout(out)["hookSpecificOutput"]["additionalContext"])

    def test_clear_resets_seen_state(self):
        p = {"hook_event_name": "UserPromptSubmit", "prompt": "it is slow", "session_id": self.session}
        self.assertIn("Alpha", self.hook("claude", p)[1])
        self.assertEqual(self.hook("claude", p)[1], "")
        self.hook("claude", {"hook_event_name": "SessionStart", "source": "clear", "session_id": self.session})
        self.assertIn("Alpha", self.hook("claude", p)[1])


class Robustness(Base):
    def test_garbage_stdin_every_agent(self):
        for agent in ALL_AGENTS:
            for garbage in ("not json at all", "", "[1,2,3]", "null", '{"hook_event_name": 5}', b"\xff\xfe\x00"):
                with self.subTest(agent=agent, garbage=garbage):
                    code, out, err = run_hook(agent, garbage)
                    self.assertEqual(code, 0, err)
                    self.assertNotIn("Traceback", err)

    def test_unknown_event_is_silent(self):
        for agent in ALL_AGENTS:
            with self.subTest(agent=agent):
                code, out, _ = self.hook(agent, {"hook_event_name": "Nope", "hookEventName": "Nope"})
                self.assertEqual(code, 0)

    def test_unknown_agent_exits_zero(self):
        p = subprocess.run([sys.executable, os.path.join(SCRIPTS, "hook.py"), "bogus"], input=b"{}",
                           capture_output=True, env=child_env())
        self.assertEqual(p.returncode, 0)


class ErrorVisibility(Base):
    def test_error_is_logged(self):
        os.remove(os.path.join(self.root, ".deja-vu", "lessons.md"))
        os.mkdir(os.path.join(self.root, ".deja-vu", "lessons.md"))
        p = {"hook_event_name": "UserPromptSubmit", "prompt": "it is slow", "session_id": self.session}
        code, out, _ = self.hook("claude", p)
        self.assertEqual(code, 0)
        self.assertEqual(out, "")
        log = os.path.join(self.root, ".deja-vu", "logs", "errors.log")
        self.assertTrue(os.path.isfile(log))
        with open(log, encoding="utf-8") as f:
            self.assertIn("hook.py claude prompt", f.read())

    def test_session_start_warns_after_error(self):
        os.remove(os.path.join(self.root, ".deja-vu", "lessons.md"))
        os.mkdir(os.path.join(self.root, ".deja-vu", "lessons.md"))
        self.hook("claude", {"hook_event_name": "UserPromptSubmit", "prompt": "slow", "session_id": self.session})
        code, out, _ = self.hook("claude", {"hook_event_name": "SessionStart", "source": "startup"})
        self.assertIn("internal error", json.loads(out)["hookSpecificOutput"]["additionalContext"])


class FailClosed(Base):
    SCRIPT = (
        "import sys; sys.path.insert(0, sys.argv[1]); import guard, hook\n"
        "def boom(*a, **k): raise RuntimeError('boom')\n"
        "guard.evaluate = boom\n"
        "hook.run('claude')\n"
    )
    PAYLOAD = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}}

    def run_crashing(self):
        payload = dict(self.PAYLOAD, cwd=self.root)
        return subprocess.run([sys.executable, "-c", self.SCRIPT, SCRIPTS], input=json.dumps(payload).encode(),
                              capture_output=True, env=child_env())

    def test_fail_open_by_default(self):
        p = self.run_crashing()
        self.assertEqual(p.returncode, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.root, ".deja-vu", "logs", "errors.log")))

    def test_fail_closed_blocks(self):
        write(self.root, ".deja-vu/config.json", json.dumps({"fail_closed": True}))
        p = self.run_crashing()
        self.assertEqual(p.returncode, 2)
        self.assertIn("fail_closed", p.stderr.decode("utf-8", "replace"))

    def test_fail_closed_env(self):
        p = subprocess.run([sys.executable, "-c", self.SCRIPT, SCRIPTS],
                           input=json.dumps(dict(self.PAYLOAD, cwd=self.root)).encode(),
                           capture_output=True, env=child_env({"DEJA_VU_FAIL_CLOSED": "1"}))
        self.assertEqual(p.returncode, 2)


class CursorAlwaysAllows(Base):
    JUNK = ["", "null", "[]", '"a string"', "5", b"\xef\xbb\xbf{}", b"\xff\xfe\x00\x01", '{"hook_event_name": "preToolUse"',
            '{"hook_event_name": "beforeShellExecution", "command": 5, "cwd": 5}',
            '{"hook_event_name": "preToolUse", "tool_name": 5, "tool_input": 7, "cwd": 5}',
            '{"hook_event_name": "beforeReadFile", "file_path": ["x"], "workspace_roots": 3}',
            '{"hook_event_name": 5}', '{"cwd": {"a": 1}, "conversation_id": 9}']

    def test_junk_still_allows(self):
        for junk in self.JUNK:
            with self.subTest(junk=junk):
                code, out, err = run_hook("cursor", junk)
                self.assertEqual(code, 0, err)
                self.assertNotIn("Traceback", err)
                self.assertEqual(json.loads(out), {"permission": "allow"})

    def test_bom_payload_is_parsed(self):
        payload = b"\xef\xbb\xbf" + json.dumps({"hook_event_name": "beforeShellExecution", "command": FORCE,
                                                 "cwd": self.root}).encode()
        code, out, _ = run_hook("cursor", payload)
        self.assertEqual(json.loads(out)["permission"], "deny")

    def test_other_agents_never_traceback_on_wrong_types(self):
        for agent in ALL_AGENTS:
            for junk in ('{"hook_event_name": "PreToolUse", "tool_name": 5, "tool_input": [], "cwd": 5, "session_id": []}',
                         '{"hookEventName": "PreToolUse", "toolCall": 5, "cwd": 5}',
                         '{"toolName": 5, "toolArgs": 5, "cwd": 5, "sessionId": 5}'):
                with self.subTest(agent=agent, junk=junk):
                    code, _, err = run_hook(agent, junk)
                    self.assertEqual(code, 0, err)
                    self.assertNotIn("Traceback", err)


class FailClosedParsing(Base):
    SCRIPT = (
        "import sys; sys.path.insert(0, sys.argv[1]); import hook\n"
        "def boom(*a, **k): raise RuntimeError('boom')\n"
        "hook.ADAPTERS['claude'] = (boom, hook.claude_emit)\n"
        "hook.run('claude')\n"
    )

    def crash(self, payload, config=None):
        if config is not None:
            write(self.root, ".deja-vu/config.json", json.dumps(config))
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        p = subprocess.run([sys.executable, "-c", self.SCRIPT, SCRIPTS], input=data, capture_output=True, env=child_env())
        return p.returncode

    def pre(self, **extra):
        return dict({"hook_event_name": "PreToolUse", "cwd": self.root, "tool_name": "Bash"}, **extra)

    def test_parse_crash_on_pre_tool_blocks_when_fail_closed(self):
        self.assertEqual(self.crash(self.pre(), {"fail_closed": True}), 2)

    def test_parse_crash_on_other_events_never_blocks(self):
        self.assertEqual(self.crash({"hook_event_name": "PostToolUse", "cwd": self.root}, {"fail_closed": True}), 0)
        self.assertEqual(self.crash({"hook_event_name": "UserPromptSubmit", "cwd": self.root}, {"fail_closed": True}), 0)

    def test_truncated_json_pre_tool_blocks_when_fail_closed(self):
        write(self.root, ".deja-vu/config.json", json.dumps({"fail_closed": True}))
        env = {"DEJA_VU_PROJECT_DIR": self.root}
        code, _, err = run_hook("claude", b'{"hook_event_name": "PreToolUse", "tool_name": "Ba', env=env)
        self.assertEqual(code, 2, err)

    def test_fail_closed_is_strict(self):
        for v in ("false", "0", 0, "no", None):
            with self.subTest(v=v):
                self.assertEqual(self.crash(self.pre(), {"fail_closed": v}), 0)
        for v in (True, "true", "1", "YES"):
            with self.subTest(v=v):
                self.assertEqual(self.crash(self.pre(), {"fail_closed": v}), 2)


class HooksActiveMarker(Base):
    EXPECT = {"claude": "yes, command guard: yes", "codex": "yes, command guard: yes", "devin": "yes, command guard: yes",
              "gemini": "yes, command guard: yes", "antigravity": "yes, command guard: yes",
              "agent-plugins": "yes, command guard: yes", "cursor": "no, command guard: yes",
              "copilot": "no, command guard: yes"}

    def test_every_agent_emits_the_line_first(self):
        write(self.root, "MISTAKES.md", "Rule ZZZ.")
        payloads = SessionStart.payload(self, "claude")  # noqa: F841 (shape reference)
        for agent, tail in self.EXPECT.items():
            with self.subTest(agent=agent):
                p = SessionStart.payload(self, agent)
                code, out, err = self.hook(agent, p, event="sessionStart" if agent == "copilot" else None)
                self.assertEqual(code, 0, err)
                text = json.dumps(json.loads(out), ensure_ascii=False)
                self.assertIn(f"Déjà Vu hooks active (prompt recall: {tail}).", text)
                self.assertLess(text.index("hooks active"), text.index("MISTAKES.md") if "MISTAKES.md" in text else 10 ** 9)

    def test_capability_table_is_one_dict(self):
        import hook
        self.assertEqual(set(hook.CAPABILITIES), set(ALL_AGENTS))
        self.assertEqual(set(hook.ADAPTERS), set(ALL_AGENTS))


class SessionStartRobust(Base):
    def run_script(self, body, payload):
        script = "import sys; sys.path.insert(0, sys.argv[1]); import hook, lessons_match, map_check\n" + body
        return subprocess.run([sys.executable, "-c", script, SCRIPTS], input=json.dumps(payload).encode(),
                              capture_output=True, env=child_env())

    def test_one_failing_part_keeps_the_rest(self):
        write(self.root, "MISTAKES.md", "Rule KEEPME.")
        write(self.root, ".deja-vu/config.json", json.dumps({"lesson_index": True}))
        p = self.run_script("def boom(*a, **k): raise RuntimeError('boom')\n"
                            "lessons_match.index_text = boom\nmap_check.status = boom\nhook.run('codex')\n",
                            {"hook_event_name": "SessionStart", "source": "startup", "cwd": self.root})
        out = p.stdout.decode("utf-8")
        self.assertEqual(p.returncode, 0)
        self.assertIn("KEEPME", out)
        self.assertIn("hooks active", out)
        with open(os.path.join(self.root, ".deja-vu", "logs", "errors.log"), encoding="utf-8") as f:
            log = f.read()
        self.assertIn("session_start lesson index", log)
        self.assertIn("session_start map check", log)

    def test_bad_bytes_lessons_with_index(self):
        with open(os.path.join(self.root, ".deja-vu", "lessons.md"), "wb") as f:
            f.write(b"- 01-01-26: caf\xe9 rule [kw: slow!]\n\xff\xfe\n")
        write(self.root, ".deja-vu/config.json", json.dumps({"lesson_index": True}))
        code, out, _ = self.hook("codex", {"hook_event_name": "SessionStart", "source": "startup"})
        self.assertIn("Lesson index", out)

    def test_map_marker_with_git_missing_and_dir_map(self):
        write(self.root, "MISTAKES.md", "Rule KEEPME.")
        write(self.root, ".deja-vu/maps/a.md", "<!-- deja-vu-map repo=. commit=abcdef1 -->\n")
        os.makedirs(os.path.join(self.root, ".deja-vu", "maps", "dir.md"))
        code, out, _ = run_hook("codex", {"hook_event_name": "SessionStart", "source": "startup", "cwd": self.root},
                                env={"PATH": os.path.dirname(sys.executable) if os.name != "nt" else ""})
        self.assertEqual(code, 0)
        self.assertIn("KEEPME", out)

    def test_context_is_capped(self):
        write(self.root, "MISTAKES.md", "M" * 50000)
        write(self.root, ".deja-vu/config.json", json.dumps({"lesson_index": True}))
        write(self.root, ".deja-vu/lessons.md", "\n".join(f"- 01-01-26: {'w ' * 14}{i} [kw: k{i}!]" for i in range(100)))
        _, out, _ = self.hook("codex", {"hook_event_name": "SessionStart", "source": "startup"})
        text = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertLessEqual(len(text), 12000)
        self.assertTrue(text.startswith("Déjà Vu hooks active"))
        self.assertIn("Project rules from MISTAKES.md", text)


class SessionReset(Base):
    def setUp(self):
        super().setUp()
        write(self.root, "MISTAKES.md", "Never do the thing XYZZY-RULE.")

    def test_codex_devin_reemit_mistakes_after_compact_and_clear(self):
        for agent in ("codex", "devin"):
            for source in ("compact", "clear"):
                with self.subTest(agent=agent, source=source):
                    code, out, _ = self.hook(agent, {"hook_event_name": "SessionStart", "source": source,
                                                     "session_id": self.session})
                    self.assertEqual(code, 0)
                    self.assertIn("XYZZY-RULE", out)

    def test_claude_gemini_reset_does_not_inject_mistakes(self):
        for agent in ("claude", "gemini"):
            code, out, _ = self.hook(agent, {"hook_event_name": "SessionStart", "source": "compact",
                                             "session_id": self.session})
            self.assertNotIn("XYZZY", out)

    def test_resume_is_a_normal_start(self):
        code, out, _ = self.hook("codex", {"hook_event_name": "SessionStart", "source": "resume", "session_id": self.session})
        self.assertIn("XYZZY-RULE", out)

    def test_every_adapter_resets_seen_state(self):
        cases = {
            "antigravity": ({"hookEventName": "PreInvocation", "lastUserInput": "it is slow", "conversationId": self.session},
                            {"hookEventName": "SessionStart", "source": "clear", "conversationId": self.session}, "Alpha"),
            "agent-plugins": ({"hook_event_name": "UserPromptSubmit", "prompt": "it is slow", "session_id": self.session},
                              {"hook_event_name": "SessionStart", "source": "compact", "session_id": self.session}, "Alpha"),
            "gemini": ({"hook_event_name": "BeforeAgent", "prompt": "it is slow", "session_id": self.session},
                       {"hook_event_name": "SessionStart", "source": "clear", "session_id": self.session}, "Alpha"),
            "cursor": ({"hook_event_name": "postToolUse", "tool_name": "Read", "tool_input": {"file_path": "src/import/a.ts"},
                        "conversation_id": self.session},
                       {"hook_event_name": "sessionStart", "source": "clear", "conversation_id": self.session}, "Beta"),
            "copilot": ({"toolName": "view", "toolArgs": {"path": "src/import/a.ts"}, "toolResult": {}, "sessionId": self.session},
                        {"sessionId": self.session, "source": "compact"}, "Beta"),
        }
        for agent, (use, reset, word) in cases.items():
            with self.subTest(agent=agent):
                use, reset = ({k: (f"{self.session}-{agent}" if v == self.session else v) for k, v in d.items()}
                              for d in (use, reset))
                ev_use = "postToolUse" if agent == "copilot" else None
                ev_reset = "sessionStart" if agent == "copilot" else None
                self.assertIn(word, self.hook(agent, use, event=ev_use)[1])
                self.assertNotIn(word, self.hook(agent, use, event=ev_use)[1])
                self.hook(agent, reset, event=ev_reset)
                self.assertIn(word, self.hook(agent, use, event=ev_use)[1])


class ToolInputPassedToGuard(Base):
    def test_tool_input_reaches_guard(self):
        script = (
            "import sys, json; sys.path.insert(0, sys.argv[1]); import guard, hook\n"
            "seen = []\n"
            "def rec(tool, command='', path='', cwd='', root=None, tool_input=None):\n"
            "    seen.append(tool_input); return None\n"
            "guard.evaluate = rec\n"
            "hook.run('claude')\n"
            "sys.stderr.write(json.dumps(seen))\n"
        )
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.root,
                   "tool_input": {"command": "ls", "run_in_background": True}}
        p = subprocess.run([sys.executable, "-c", script, SCRIPTS], input=json.dumps(payload).encode(),
                           capture_output=True, env=child_env())
        self.assertEqual(json.loads(p.stderr.decode()), [{"command": "ls", "run_in_background": True}])

    def test_old_guard_signature_still_works(self):
        script = (
            "import sys; sys.path.insert(0, sys.argv[1]); import guard, hook\n"
            "def old(tool, command='', path='', cwd='', root=None): return 'nope'\n"
            "guard.evaluate = old\n"
            "hook.run('claude')\n"
        )
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.root, "tool_input": {"command": "ls"}}
        p = subprocess.run([sys.executable, "-c", script, SCRIPTS], input=json.dumps(payload).encode(),
                           capture_output=True, env=child_env())
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
