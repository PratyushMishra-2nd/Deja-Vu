import glob
import json
import os
import shutil
import subprocess
import sys
import unittest

import helpers
from helpers import SCRIPTS, child_env, make_project, write

INSTALL = os.path.join(SCRIPTS, "install.py")


def install(project, agents, *extra):
    p = subprocess.run([sys.executable, INSTALL, "--agent", agents, "--project", project, *extra],
                       capture_output=True, env=child_env(), timeout=120)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def ours(entries):
    return [e for e in entries if "hook.py" in json.dumps(e) and "deja-vu" in json.dumps(e)]


class InstallerCase(unittest.TestCase):
    def setUp(self):
        self.root = make_project()
        self.addCleanup(shutil.rmtree, self.root, True)

    def p(self, *parts):
        return os.path.join(self.root, *parts)


class ClaudeInstall(InstallerCase):
    USER_HOOK = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo mine"}]}

    def setUp(self):
        super().setUp()
        write(self.root, ".claude/settings.json",
              json.dumps({"model": "opus", "hooks": {"PreToolUse": [self.USER_HOOK]}}))

    def test_merge_preserves_user_config(self):
        code, out, err = install(self.root, "claude")
        self.assertEqual(code, 0, err)
        cfg = read_json(self.p(".claude", "settings.json"))
        self.assertEqual(cfg["model"], "opus")
        pre = cfg["hooks"]["PreToolUse"]
        self.assertIn(self.USER_HOOK, pre)
        self.assertEqual(len(ours(pre)), 1)
        for ev in ("UserPromptSubmit", "SessionStart", "PostToolUse", "PreToolUse"):
            self.assertEqual(len(ours(cfg["hooks"][ev])), 1, ev)
        self.assertTrue(glob.glob(self.p(".claude", "settings.json.bak-*")))
        self.assertTrue(os.path.isfile(self.p(".claude", "skills", "deja-vu", "scripts", "hook.py")))

    def test_hook_command_uses_this_python(self):
        install(self.root, "claude")
        cfg = json.dumps(read_json(self.p(".claude", "settings.json")))
        self.assertIn(sys.executable.replace("\\", "/"), cfg.replace("\\\\", "/").replace("\\", "/"))

    def test_idempotent(self):
        for _ in range(3):
            self.assertEqual(install(self.root, "claude")[0], 0)
        cfg = read_json(self.p(".claude", "settings.json"))
        for ev, entries in cfg["hooks"].items():
            self.assertEqual(len(ours(entries)), 1, ev)
        self.assertEqual(cfg["hooks"]["PreToolUse"].count(self.USER_HOOK), 1)
        self.assertEqual(cfg["model"], "opus")

    def test_devin_skipped_after_claude(self):
        install(self.root, "claude")
        code, out, _ = install(self.root, "devin")
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(self.p(".devin", "hooks.v1.json")))
        self.assertIn("skipped", out)


class OtherAgents(InstallerCase):
    def test_all_hook_configs(self):
        code, out, err = install(self.root, "cursor,copilot,codex,gemini,antigravity")
        self.assertEqual(code, 0, err)
        for rel in (".cursor/hooks.json", ".github/hooks/deja-vu.json", ".codex/hooks.json",
                    ".gemini/settings.json", ".agents/hooks.json"):
            with self.subTest(config=rel):
                path = self.p(*rel.split("/"))
                self.assertTrue(os.path.isfile(path))
                with open(path, encoding="utf-8") as f:
                    text = f.read()
                json.loads(text)
                self.assertIn("hook.py", text)

    def test_config_shapes(self):
        install(self.root, "cursor,copilot,antigravity")
        cur = read_json(self.p(".cursor", "hooks.json"))
        self.assertEqual(cur["version"], 1)
        self.assertIn("beforeShellExecution", cur["hooks"])
        cop = read_json(self.p(".github", "hooks", "deja-vu.json"))
        self.assertIn("preToolUse", cop["hooks"])
        self.assertIn("copilot preToolUse", cop["hooks"]["preToolUse"][0]["bash"])
        ag = read_json(self.p(".agents", "hooks.json"))
        self.assertIn("PreToolUse", ag["deja-vu"])

    def test_devin_alone_gets_hooks(self):
        code, _, err = install(self.root, "devin")
        self.assertEqual(code, 0, err)
        cfg = read_json(self.p(".devin", "hooks.v1.json"))
        self.assertIn("hook.py", json.dumps(cfg))

    def test_no_hook_agents(self):
        code, out, _ = install(self.root, "aider")
        self.assertEqual(code, 0)
        self.assertIn("AGENTS.md", out)

    def test_unknown_agent_rejected(self):
        self.assertNotEqual(install(self.root, "bogus")[0], 0)

    def test_existing_cursor_hooks_preserved(self):
        write(self.root, ".cursor/hooks.json", json.dumps(
            {"version": 1, "hooks": {"preToolUse": [{"command": "echo user"}]}}))
        install(self.root, "cursor")
        install(self.root, "cursor")
        pre = read_json(self.p(".cursor", "hooks.json"))["hooks"]["preToolUse"]
        self.assertIn({"command": "echo user"}, pre)
        self.assertEqual(len(ours(pre)), 1)


class SkillBackup(InstallerCase):
    def test_old_copy_moved_not_deleted(self):
        install(self.root, "claude")
        marker = self.p(".claude", "skills", "deja-vu", "scripts", "my_edit.txt")
        with open(marker, "w", encoding="utf-8") as f:
            f.write("precious local edit")
        code, out, err = install(self.root, "claude")
        self.assertEqual(code, 0, err)
        backups = glob.glob(self.p(".deja-vu", "backups", "skill-*"))
        self.assertEqual(len(backups), 1)
        kept = os.path.join(backups[0], "scripts", "my_edit.txt")
        with open(kept, encoding="utf-8") as f:
            self.assertEqual(f.read(), "precious local edit")
        self.assertFalse(os.path.exists(marker))
        self.assertTrue(os.path.isfile(self.p(".claude", "skills", "deja-vu", "scripts", "hook.py")))
        # the backup must not sit inside a skills folder, or agents would load a second skill
        self.assertNotIn("skills", os.path.relpath(backups[0], self.root).split(os.sep))


class DryRun(InstallerCase):
    def test_dry_run_writes_nothing(self):
        code, out, err = install(self.root, "claude,cursor,copilot,codex,gemini,antigravity,devin", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertEqual(os.listdir(self.root), [])
        self.assertIn("[dry-run]", out)

    def test_dry_run_leaves_existing_config_untouched(self):
        original = json.dumps({"model": "opus"})
        write(self.root, ".claude/settings.json", original)
        install(self.root, "claude", "--dry-run")
        with open(self.p(".claude", "settings.json"), encoding="utf-8") as f:
            self.assertEqual(f.read(), original)
        self.assertEqual(glob.glob(self.p(".claude", "*.bak-*")), [])


if __name__ == "__main__":
    unittest.main()
