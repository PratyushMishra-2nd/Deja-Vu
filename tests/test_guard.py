import json
import os
import shutil
import unittest

import helpers
from helpers import ProjectCase, make_git_repo, git, write
from guard_cases import CASES, KNOWN_GAPS

import guard


class GuardTable(ProjectCase):
    def test_cases_table(self):
        for command, should_block, note in CASES:
            with self.subTest(command=command, note=note):
                msg = guard.evaluate("Bash", command=command, cwd=self.root, root=self.root)
                if should_block:
                    self.assertIsNotNone(msg, "expected BLOCK")
                    self.assertTrue(msg.strip())
                else:
                    self.assertIsNone(msg, f"expected ALLOW, got: {msg}")

    def test_known_gaps_documented(self):
        for command, note in KNOWN_GAPS:
            with self.subTest(command=command, note=note):
                self.assertIsNone(guard.evaluate("Bash", command=command, cwd=self.root, root=self.root))

    def test_powershell_tool_is_shell(self):
        self.assertIsNotNone(guard.evaluate("PowerShell", command="git stash", cwd=self.root, root=self.root))


class GuardPaths(ProjectCase):
    def test_blocked_paths(self):
        for p in ("/p/.env", ".env", "C:\\p\\.env"):
            with self.subTest(path=p):
                self.assertIsNotNone(guard.evaluate("Read", path=p, cwd=self.root, root=self.root))

    def test_allowed_paths(self):
        for p in (".env.example", "src/env.ts"):
            with self.subTest(path=p):
                self.assertIsNone(guard.evaluate("Read", path=p, cwd=self.root, root=self.root))

    def test_edit_and_grep_tools_also_guarded(self):
        for tool in ("Edit", "Write", "Grep"):
            with self.subTest(tool=tool):
                self.assertIsNotNone(guard.evaluate(tool, path="app/.env", cwd=self.root, root=self.root))


class GuardProjectRules(ProjectCase):
    def test_project_command_rule_added(self):
        write(self.root, ".deja-vu/guard-rules.json", json.dumps(
            [{"tool": "Bash", "pattern": r"\bdrop\s+table\b", "message": "no drops"}]))
        self.assertEqual(guard.evaluate("Bash", command="psql -c 'x'; drop table users", root=self.root, cwd=self.root), "no drops")
        self.assertIsNone(guard.evaluate("Bash", command="echo hi", root=self.root, cwd=self.root))

    def test_project_path_rule_added(self):
        write(self.root, ".deja-vu/guard-rules.json", json.dumps(
            [{"tool": "Read|Edit|Write|Grep", "path": "*/secrets/*", "message": "no secrets dir"}]))
        self.assertEqual(guard.evaluate("Read", path="/a/secrets/k.txt", root=self.root, cwd=self.root), "no secrets dir")

    def test_disable_builtin(self):
        self.assertIsNotNone(guard.evaluate("Bash", command="git stash", root=self.root, cwd=self.root))
        write(self.root, ".deja-vu/guard-rules.json", json.dumps([{"disable": "git-stash"}]))
        self.assertIsNone(guard.evaluate("Bash", command="git stash", root=self.root, cwd=self.root))
        # other rules still active
        self.assertIsNotNone(guard.evaluate("Bash", command="git push -f origin main", root=self.root, cwd=self.root))

    def test_disable_check(self):
        write(self.root, ".deja-vu/guard-rules.json", json.dumps([{"disable": "push-after-unchecked-step"}]))
        self.assertIsNone(guard.evaluate("Bash", command="npm test; git push", root=self.root, cwd=self.root))

    def test_broken_rules_file_ignored(self):
        write(self.root, ".deja-vu/guard-rules.json", "{not json")
        self.assertIsNotNone(guard.evaluate("Bash", command="git stash", root=self.root, cwd=self.root))


class GuardGitChecks(ProjectCase):
    def _commit_all(self, repo, msg):
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", msg)

    def test_conflict_markers_block_then_allow(self):
        repo = make_git_repo(self.root)
        write(repo, "f.txt", "base\n")
        self._commit_all(repo, "base")
        git(repo, "checkout", "-q", "-b", "other")
        write(repo, "f.txt", "other\n")
        self._commit_all(repo, "other")
        git(repo, "checkout", "-q", "-")
        write(repo, "f.txt", "mine\n")
        self._commit_all(repo, "mine")
        merged = git(repo, "merge", "other", check=False)
        self.assertNotEqual(merged.returncode, 0, "merge should conflict")
        cmd = "git add f.txt && git commit -m m"
        msg = guard.evaluate("Bash", command=cmd, cwd=repo, root=repo)
        self.assertIsNotNone(msg)
        self.assertIn("f.txt", msg)
        write(repo, "f.txt", "resolved\n")
        self.assertIsNone(guard.evaluate("Bash", command=cmd, cwd=repo, root=repo))

    def test_worktree_links_block(self):
        wt = os.path.join(self.root, "wt")
        target = os.path.join(self.root, "target")
        os.makedirs(wt)
        os.makedirs(target)
        link = os.path.join(wt, "node_modules")
        try:
            os.symlink(target, link, target_is_directory=True)
        except (OSError, NotImplementedError) as e:
            if os.name != "nt":
                self.skipTest(f"cannot create symlink: {e}")
            # Windows without symlink rights: a directory junction is the real-world case anyway.
            import subprocess
            r = subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True)
            if r.returncode != 0:
                self.skipTest(f"cannot create symlink or junction: {e}")
            self.addCleanup(lambda: subprocess.run(["cmd", "/c", "rmdir", link], capture_output=True))
        cmd = f'git worktree remove --force "{wt}"'
        msg = guard.evaluate("Bash", command=cmd, cwd=self.root, root=self.root)
        self.assertIsNotNone(msg)
        self.assertIn("node_modules", msg)

    def test_worktree_without_links_allowed(self):
        wt = os.path.join(self.root, "wt")
        os.makedirs(wt)
        write(wt, "a.txt", "x")
        cmd = f'git worktree remove --force "{wt}"'
        self.assertIsNone(guard.evaluate("Bash", command=cmd, cwd=self.root, root=self.root))

    def test_git_alias_expansion(self):
        repo = make_git_repo(self.root)
        git(repo, "config", "alias.pf", "push -f")
        guard._ALIASES.clear()
        msg = guard.evaluate("Bash", command="git pf origin main", cwd=repo, root=repo)
        self.assertIsNotNone(msg)
        self.assertIn("force-push", msg.lower())
        guard._ALIASES.clear()


class GuardHelpers(unittest.TestCase):
    def test_expand_nested(self):
        found = guard.expand('bash -c "git stash"')
        self.assertTrue(any(c.strip() == "git stash" for c in found), found)

    def test_normalize_strips_prefixes(self):
        self.assertEqual(guard.normalize("sudo git stash"), "git stash")
        self.assertEqual(guard.normalize("\\git stash"), "git stash")
        self.assertEqual(guard.normalize("FOO=1 git stash"), "git stash")


if __name__ == "__main__":
    unittest.main()
