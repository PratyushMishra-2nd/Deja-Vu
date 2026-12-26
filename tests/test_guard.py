import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import helpers
from helpers import ProjectCase, make_git_repo, git, write
from guard_cases import CASES, KNOWN_GAPS, PS_CASES

import guard


def make_main_repo(root):
    """A git repo whose only branch is `main`, with one commit."""
    repo = make_git_repo(root)
    write(repo, "f.txt", "base\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "-M", "main")
    return repo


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

    def test_powershell_cases(self):
        for command, should_block, note in PS_CASES:
            with self.subTest(command=command, note=note):
                msg = guard.evaluate("PowerShell", command=command, cwd=self.root, root=self.root)
                if should_block:
                    self.assertIsNotNone(msg, "expected BLOCK")
                else:
                    self.assertIsNone(msg, f"expected ALLOW, got: {msg}")

    def test_known_gaps_documented(self):
        for command, note in KNOWN_GAPS:
            with self.subTest(command=command[:80], note=note):
                self.assertIsNone(guard.evaluate("Bash", command=command, cwd=self.root, root=self.root))

    def test_powershell_tool_is_shell(self):
        self.assertIsNotNone(guard.evaluate("PowerShell", command="git stash", cwd=self.root, root=self.root))

    def test_messages_say_what_to_do(self):
        for command in ("git stash", "git push -f origin main", "git commit --no-verify -m x", "cat .env",
                        "npm test; git push", "git config core.hooksPath x"):
            with self.subTest(command=command):
                msg = guard.evaluate("Bash", command=command, cwd=self.root, root=self.root)
                self.assertGreater(len(msg), 40)


class GuardPaths(ProjectCase):
    def test_blocked_paths(self):
        for p in ("/p/.env", ".env", "C:\\p\\.env", "/p/.env.local", "/p/.ENV", "/p/.envrc", "/p/prod.env",
                  "/p/.env.production", "/p/.env::$DATA", "/p/.env."):
            with self.subTest(path=p):
                self.assertIsNotNone(guard.evaluate("Read", path=p, cwd=self.root, root=self.root))

    def test_allowed_paths(self):
        for p in (".env.example", "src/env.ts", "/p/.env.sample", "/p/.env.template", "/p/.env.dist",
                  "/p/.env.defaults", "/p/environment.py", "/p/.gitignore", "/p/.venv/pyvenv.cfg"):
            with self.subTest(path=p):
                self.assertIsNone(guard.evaluate("Read", path=p, cwd=self.root, root=self.root))

    def test_edit_and_grep_tools_also_guarded(self):
        for tool in ("Edit", "Write", "MultiEdit", "Grep"):
            with self.subTest(tool=tool):
                self.assertIsNotNone(guard.evaluate(tool, path="app/.env", cwd=self.root, root=self.root))


class GuardProjectRules(ProjectCase):
    def rules(self, text):
        write(self.root, ".deja-vu/guard-rules.json", text if isinstance(text, str) else json.dumps(text))

    def ev(self, command, tool="Bash", **kw):
        return guard.evaluate(tool, command=command, root=self.root, cwd=self.root, **kw)

    def test_project_command_rule_added(self):
        self.rules([{"tool": "Bash", "pattern": r"\bdrop\s+table\b", "message": "no drops"}])
        self.assertEqual(self.ev("psql -c 'x'; drop table users"), "no drops")
        self.assertIsNone(self.ev("echo hi"))

    def test_project_pattern_ignores_quoted_text(self):
        self.rules([{"tool": "Bash", "pattern": r"\bdrop\s+table\b", "message": "no drops"}])
        self.assertIsNone(self.ev('git commit -m "never drop table users"'))
        self.assertEqual(self.ev('sudo bash -c "drop table users"'), "no drops")

    def test_quoted_rule_sees_quoted_text(self):
        self.rules([{"tool": "Bash", "pattern": r"^psql\b.*\bdrop\s+table\b", "message": "no drops",
                     "quoted": True}])
        for cmd in ('psql -c "DROP TABLE users"', "psql -c 'drop  table users'", "psql -c 'select 1;\ndrop\ntable users'",
                    "sudo -u postgres psql -c 'drop table users'", "cd db && psql -c 'drop table users'",
                    "bash -c \"psql -c 'drop table users'\"", "psql <<< 'drop table users'"):
            with self.subTest(cmd):
                self.assertEqual(self.ev(cmd), "no drops")
        self.assertEqual(self.ev("psql -c 'drop table users'", tool="PowerShell"), "no drops")
        for cmd in ("psql -c 'select 1'", 'git commit -m "never drop table users"',
                    "psql -c 'select 1' && echo 'drop table users'"):
            with self.subTest(cmd):
                self.assertIsNone(self.ev(cmd))

    def test_quoted_rule_sees_heredoc(self):
        rule = {"tool": "Bash", "pattern": r"^psql\b.*\bdrop\s+table\b", "message": "no drops", "quoted": True}
        self.rules([rule])
        for cmd in ("psql mydb <<EOF\nselect 1;\ndrop table users;\nEOF", "psql <<'SQL'\nDROP TABLE users;\nSQL\necho ok",
                    "sudo psql <<-EOF\n\tdrop\n\ttable users;\n\tEOF"):
            with self.subTest(cmd):
                self.assertEqual(self.ev(cmd), "no drops")
        for cmd in ("cat > m.sql <<EOF\ndrop table users;\nEOF", "psql <<EOF\nselect 1;\nEOF\necho drop table x",
                    "psql -c 'select 1'; cat <<EOF\ndrop table users\nEOF"):
            with self.subTest(cmd):
                self.assertIsNone(self.ev(cmd))
        self.rules([{**rule, "quoted": False}])
        self.assertIsNone(self.ev("psql <<EOF\ndrop table users;\nEOF"))

    def test_quoted_rule_sees_commit_message(self):
        self.rules([{"tool": "Bash", "pattern": r"^git\b.*\bcommit\b.*\bWIP\b", "message": "no WIP commits",
                     "quoted": True}])
        self.assertEqual(self.ev('git commit -m "WIP: parser"'), "no WIP commits")
        self.assertIsNone(self.ev('git commit -m "feat: parser"'))

    def test_quoted_false_is_the_default(self):
        self.rules([{"tool": "Bash", "pattern": r"\bdrop\s+table\b", "message": "no drops", "quoted": False}])
        self.assertIsNone(self.ev("psql -c 'drop table users'"))
        self.assertEqual(self.ev("drop table users"), "no drops")

    def test_project_pattern_sees_wrappers_removed(self):
        self.rules([{"tool": "Bash", "pattern": r"^npm publish\b", "message": "no publish"}])
        self.assertEqual(self.ev("sudo npm publish"), "no publish")
        self.assertEqual(self.ev("FOO=1 npm publish --tag x"), "no publish")

    def test_project_path_rule_added(self):
        self.rules([{"tool": "Read|Edit|Write|Grep", "path": "*/secrets/*", "message": "no secrets dir"}])
        self.assertEqual(guard.evaluate("Read", path="/a/secrets/k.txt", root=self.root, cwd=self.root),
                         "no secrets dir")
        self.assertEqual(guard.evaluate("MultiEdit", path="/a/secrets/k.txt", root=self.root, cwd=self.root),
                         "no secrets dir")

    def test_project_path_rule_guards_shell_reads_only_by_operand(self):
        self.rules([{"tool": "Read", "path": "*/secrets/*", "message": "no secrets dir"}])
        self.assertEqual(self.ev("cat /a/secrets/k.txt"), "no secrets dir")
        self.assertEqual(self.ev("grep x /a/secrets/k.txt"), "no secrets dir")
        self.assertIsNone(self.ev('git commit -m "moved /a/secrets/k.txt"'))
        self.assertIsNone(self.ev("echo /a/secrets/k.txt"))

    def test_disable_builtin(self):
        self.assertIsNotNone(self.ev("git stash"))
        self.rules([{"disable": "git-stash"}])
        self.assertIsNone(self.ev("git stash"))
        # other rules still active
        self.assertIsNotNone(self.ev("git push -f origin main"))

    def test_disable_check(self):
        self.rules([{"disable": "push-after-unchecked-step"}])
        self.assertIsNone(self.ev("npm test; git push"))

    def test_disable_new_rule_id(self):
        self.rules([{"disable": "guard-rules-edit"}])
        self.assertIsNone(self.ev("echo [] > .deja-vu/guard-rules.json"))

    def test_broken_rules_file_ignored(self):
        self.rules("{not json")
        self.assertIsNotNone(self.ev("git stash"))

    def test_load_project_rules_clean(self):
        self.rules([{"tool": "Bash", "pattern": "x", "message": "m"}, {"disable": "git-stash"}])
        rules, disabled, problems = guard.load_project_rules(self.root)
        self.assertEqual((len(rules), disabled, problems), (1, {"git-stash"}, []))

    def test_load_project_rules_missing_file(self):
        self.assertEqual(guard.load_project_rules(self.root), ([], set(), []))

    def test_load_project_rules_reports_problems(self):
        bad = {
            "top level object": ('{"a": 1}', 0),
            "non-dict entry": ('["x"]', 0),
            "bad regex": ('[{"tool": "Bash", "pattern": "(", "message": "m"}]', 0),
            "missing message": ('[{"tool": "Bash", "pattern": "x"}]', 0),
            "trailing comma": ('[{"tool": "Bash", "pattern": "x", "message": "m"},]', 0),
            "no pattern or path": ('[{"tool": "Bash", "message": "m"}]', 0),
            "quoted not a boolean": ('[{"pattern": "x", "message": "m", "quoted": "yes"}]', 0),
            "quoted without a pattern": ('[{"path": "x", "message": "m", "quoted": true}]', 1),
            "disable not a string": ('[{"disable": 3}]', 0),
        }
        for name, (text, good) in bad.items():
            with self.subTest(name):
                self.rules(text)
                rules, disabled, problems = guard.load_project_rules(self.root)
                self.assertEqual(len(rules), good)
                self.assertTrue(problems, name)
                self.assertTrue(all(isinstance(p, str) and p for p in problems))
                # built-in rules and checks still run
                self.assertIsNotNone(self.ev("git stash"))
                self.assertIsNotNone(self.ev("npm test; git push"))
                self.assertIsNone(self.ev("git status"))

    def test_unknown_key_reported_but_rule_applies(self):
        self.rules([{"tool": "Bash", "pattern": "zzz", "message": "m", "colour": "red"}])
        rules, _d, problems = guard.load_project_rules(self.root)
        self.assertEqual(len(rules), 1)
        self.assertTrue(any("colour" in p for p in problems))

    def test_good_rules_survive_bad_neighbours(self):
        self.rules([{"tool": "Bash", "pattern": "(", "message": "m"}, "oops",
                    {"tool": "Bash", "pattern": r"\bzzz\b", "message": "no zzz"}, {"disable": "git-stash"}])
        rules, disabled, problems = guard.load_project_rules(self.root)
        self.assertEqual(len(rules), 1)
        self.assertEqual(disabled, {"git-stash"})
        self.assertEqual(len(problems), 2)
        self.assertEqual(self.ev("echo zzz"), "no zzz")
        self.assertIsNone(self.ev("git stash"))

    def test_problems_are_logged(self):
        self.rules("[1]")
        guard.load_project_rules(self.root)
        log = os.path.join(self.root, ".deja-vu", "logs", "errors.log")
        self.assertTrue(os.path.exists(log))
        with open(log, encoding="utf-8") as f:
            self.assertIn("guard-rules.json", f.read())


class GuardRulesEdit(ProjectCase):
    """Agents may add guard rules, never weaken them."""
    RULE = {"tool": "Bash", "pattern": "zzz", "message": "no zzz"}
    NEW = {"tool": "Bash", "pattern": "yyy", "message": "no yyy"}

    def setUp(self):
        super().setUp()
        self.path = write(self.root, ".deja-vu/guard-rules.json", json.dumps([self.RULE]))

    def ev(self, tool, tool_input):
        return guard.evaluate(tool, path=self.path, cwd=self.root, root=self.root, tool_input=tool_input)

    def test_write_adding_a_rule_allowed(self):
        content = json.dumps([self.RULE, self.NEW], indent=2)
        self.assertIsNone(self.ev("Write", {"file_path": self.path, "content": content}))

    def test_edit_adding_a_rule_allowed(self):
        new = json.dumps(self.NEW)
        self.assertIsNone(self.ev("Edit", {"file_path": self.path, "old_string": "}]",
                                           "new_string": "}," + new + "]"}))

    def test_multiedit_adding_a_rule_allowed(self):
        new = json.dumps(self.NEW)
        self.assertIsNone(self.ev("MultiEdit", {"file_path": self.path, "edits": [
            {"old_string": "}]", "new_string": "}," + new + "]"}]}))

    def test_removing_a_rule_blocked(self):
        for tool, ti in (("Write", {"content": "[]"}),
                         ("Edit", {"old_string": json.dumps([self.RULE]), "new_string": "[]"}),
                         ("MultiEdit", {"edits": [{"old_string": "zzz", "new_string": "other"}]})):
            with self.subTest(tool=tool):
                msg = self.ev(tool, dict(ti, file_path=self.path))
                self.assertIsNotNone(msg)
                self.assertIn("user", msg)

    def test_adding_a_disable_blocked(self):
        content = json.dumps([self.RULE, {"disable": "force-push-main"}])
        self.assertIsNotNone(self.ev("Write", {"file_path": self.path, "content": content}))
        self.assertIsNotNone(self.ev("Edit", {"file_path": self.path, "old_string": "}]",
                                              "new_string": '},{"disable":"git-stash"}]'}))

    def test_disable_smuggled_inside_a_rule_blocked(self):
        sneaky = dict(self.NEW, disable="git-stash")
        content = json.dumps([self.RULE, sneaky])
        self.assertIsNotNone(self.ev("Write", {"file_path": self.path, "content": content}))

    def test_existing_disable_may_stay(self):
        write(self.root, ".deja-vu/guard-rules.json", json.dumps([self.RULE, {"disable": "git-stash"}]))
        content = json.dumps([self.RULE, {"disable": "git-stash"}, self.NEW])
        self.assertIsNone(self.ev("Write", {"file_path": self.path, "content": content}))

    def test_invalid_result_blocked(self):
        self.assertIsNotNone(self.ev("Write", {"file_path": self.path, "content": "[{"}))
        self.assertIsNotNone(self.ev("Write", {"file_path": self.path, "content": '{"a": 1}'}))

    def test_unverifiable_edit_blocked(self):
        self.assertIsNotNone(self.ev("Edit", None))
        self.assertIsNotNone(self.ev("Edit", {"patch": "*** Update File: x"}))
        self.assertIsNotNone(self.ev("Edit", {"file_path": self.path, "old_string": "nope", "new_string": "x"}))

    def test_modified_rule_counts_as_removed(self):
        content = json.dumps([dict(self.RULE, pattern="zzzz")])
        self.assertIsNotNone(self.ev("Write", {"file_path": self.path, "content": content}))

    def test_other_files_not_affected(self):
        other = write(self.root, "notes/guard-rules.json", "[]")
        self.assertIsNone(guard.evaluate("Write", path=other, cwd=self.root, root=self.root,
                                         tool_input={"file_path": other, "content": "[]"}))
        self.assertIsNone(guard.evaluate("Edit", path=os.path.join(self.root, ".deja-vu", "lessons.md"),
                                         cwd=self.root, root=self.root,
                                         tool_input={"old_string": "a", "new_string": "b"}))

    def test_legacy_claude_dir_protected_too(self):
        legacy = write(self.root, ".claude/guard-rules.json", "[]")
        self.assertIsNotNone(guard.evaluate("Write", path=legacy, cwd=self.root, root=self.root,
                                            tool_input={"content": '[{"disable": "x"}]'}))

    def test_new_file_may_be_created(self):
        os.remove(self.path)
        self.assertIsNone(self.ev("Write", {"file_path": self.path, "content": json.dumps([self.NEW])}))

    def test_reading_the_file_is_fine(self):
        self.assertIsNone(guard.evaluate("Read", path=self.path, cwd=self.root, root=self.root))

    def test_shell_writes_blocked(self):
        for cmd in ("echo [] > .deja-vu/guard-rules.json", "echo '{\"disable\":\"x\"}' >> .deja-vu/guard-rules.json",
                    "cat x | tee .deja-vu/guard-rules.json", "rm .deja-vu/guard-rules.json",
                    "sed -i 's/zzz/q/' .deja-vu/guard-rules.json", "cp /tmp/r .deja-vu/guard-rules.json",
                    "mv /tmp/r .claude/guard-rules.json", f'echo [] > "{self.path}"', "rm -rf .deja-vu"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(guard.evaluate("Bash", command=cmd, cwd=self.root, root=self.root))
        for cmd in ("Set-Content .deja-vu/guard-rules.json '[]'", "'[]' | Out-File .deja-vu\\guard-rules.json",
                    "Remove-Item .deja-vu\\guard-rules.json"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(guard.evaluate("PowerShell", command=cmd, cwd=self.root, root=self.root))

    def test_shell_inside_the_memory_dir(self):
        cwd = os.path.join(self.root, ".deja-vu")
        self.assertIsNotNone(guard.evaluate("Bash", command="echo [] > guard-rules.json", cwd=cwd, root=self.root))
        self.assertIsNone(guard.evaluate("Bash", command="echo [] > lessons.md", cwd=cwd, root=self.root))


class GuardGitChecks(ProjectCase):
    def _commit_all(self, repo, msg):
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", msg)

    def _conflicted_repo(self):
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
        return repo

    def test_conflict_markers_block_then_allow(self):
        repo = self._conflicted_repo()
        cmd = "git add f.txt && git commit -m m"
        msg = guard.evaluate("Bash", command=cmd, cwd=repo, root=repo)
        self.assertIsNotNone(msg)
        self.assertIn("f.txt", msg)
        write(repo, "f.txt", "resolved\n")
        self.assertIsNone(guard.evaluate("Bash", command=cmd, cwd=repo, root=repo))

    def test_conflict_markers_on_continue_and_with_C(self):
        repo = self._conflicted_repo()
        for cmd in ("git merge --continue", "git rebase --continue", "git cherry-pick --continue"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(guard.evaluate("Bash", command=cmd, cwd=repo, root=repo))
        elsewhere = tempfile.mkdtemp(prefix="dejavu-elsewhere-")
        self.addCleanup(shutil.rmtree, elsewhere, True)
        for cmd in (f'git -C "{repo}" commit -m m', f'cd "{repo}" && git commit -m m'):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(guard.evaluate("Bash", command=cmd, cwd=elsewhere, root=repo))
        self.assertIsNone(guard.evaluate("Bash", command="git commit -m m", cwd=elsewhere, root=repo))

    def test_markers_in_unstaged_file_caught_by_commit_a(self):
        repo = make_git_repo(self.root)
        write(repo, "g.txt", "ok\n")
        self._commit_all(repo, "base")
        write(repo, "g.txt", "a\n<<<<<<< HEAD\nx\n=======\ny\n>>>>>>> other\n")
        for cmd in ("git commit -am x", "git add g.txt && git commit -m x", "git add -A && git commit -m x",
                    "git commit -m x g.txt"):
            with self.subTest(cmd=cmd):
                msg = guard.evaluate("Bash", command=cmd, cwd=repo, root=repo)
                self.assertIsNotNone(msg)
                self.assertIn("g.txt", msg)
        self.assertIsNone(guard.evaluate("Bash", command="git commit -m x", cwd=repo, root=repo))

    def test_markers_in_untracked_file_caught_after_add_all(self):
        repo = make_git_repo(self.root)
        write(repo, "g.txt", "ok\n")
        self._commit_all(repo, "base")
        write(repo, "new.txt", "<<<<<<< HEAD\nx\n=======\ny\n>>>>>>> other\n")
        msg = guard.evaluate("Bash", command="git add -A && git commit -m x", cwd=repo, root=repo)
        self.assertIsNotNone(msg)
        self.assertIn("new.txt", msg)
        self.assertIsNone(guard.evaluate("Bash", command="git add g.txt && git commit -m x", cwd=repo, root=repo))

    def test_marker_lookalikes_ignored(self):
        repo = make_git_repo(self.root)
        write(repo, "g.txt", "ok\n")
        self._commit_all(repo, "base")
        write(repo, "g.txt", "ok\n  <<<<<<< not at line start\n<<<<<<<x\n")
        self.assertIsNone(guard.evaluate("Bash", command="git commit -am x", cwd=repo, root=repo))

    def _link(self, link, target):
        try:
            os.symlink(target, link, target_is_directory=True)
        except (OSError, NotImplementedError) as e:
            if os.name != "nt":
                self.skipTest(f"cannot create symlink: {e}")
            # Windows without symlink rights: a directory junction is the real-world case anyway.
            r = subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True)
            if r.returncode != 0:
                self.skipTest(f"cannot create symlink or junction: {e}")
            self.addCleanup(lambda: subprocess.run(["cmd", "/c", "rmdir", link], capture_output=True))

    def test_worktree_links_block(self):
        wt = os.path.join(self.root, "wt")
        target = os.path.join(self.root, "target")
        os.makedirs(wt)
        os.makedirs(target)
        self._link(os.path.join(wt, "node_modules"), target)
        cmd = f'git worktree remove --force "{wt}"'
        msg = guard.evaluate("Bash", command=cmd, cwd=self.root, root=self.root)
        self.assertIsNotNone(msg)
        self.assertIn("node_modules", msg)

    def test_worktree_links_nested_relative_and_windows_paths(self):
        wt = os.path.join(self.root, "wt1")
        target = os.path.join(self.root, "target")
        os.makedirs(os.path.join(wt, "packages", "app"))
        os.makedirs(target)
        self._link(os.path.join(wt, "packages", "app", "node_modules"), target)
        sub = os.path.join(self.root, "sub")
        os.makedirs(sub)
        for cmd in ("git worktree remove wt1", "git worktree remove -f wt1/", "git -C . worktree remove wt1",
                    f'cd "{self.root}" && git worktree remove wt1'):
            with self.subTest(cmd=cmd):
                msg = guard.evaluate("Bash", command=cmd, cwd=self.root, root=self.root)
                self.assertIsNotNone(msg)
                self.assertIn("node_modules", msg)
        # an unquoted Windows path: bash would eat the backslashes, the guard also reads the raw text
        msg = guard.evaluate("Bash", command="git worktree remove ..\\wt1", cwd=sub, root=self.root)
        self.assertIsNotNone(msg)

    def test_worktree_links_inside_node_modules_not_walked(self):
        wt = os.path.join(self.root, "wt")
        target = os.path.join(self.root, "target")
        os.makedirs(os.path.join(wt, "node_modules", "pkg"))
        os.makedirs(target)
        self._link(os.path.join(wt, "node_modules", "pkg", "dep"), target)
        self.assertIsNone(guard.evaluate("Bash", command=f'git worktree remove "{wt}"', cwd=self.root,
                                         root=self.root))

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

    def test_git_shell_alias_is_lexed(self):
        repo = make_git_repo(self.root)
        git(repo, "config", "alias.zap", "!git stash")
        guard._ALIASES.clear()
        self.assertIsNotNone(guard.evaluate("Bash", command="git zap", cwd=repo, root=repo))
        guard._ALIASES.clear()

    def test_bare_force_push_on_main_blocked_on_other_branch_allowed(self):
        repo = make_main_repo(self.root)
        for cmd in ("git push -f", "git push --force origin", "git push --force-with-lease",
                    "git push -f origin HEAD", "git push -f origin @", "git push origin HEAD --force",
                    "git push --delete origin", f'git -C "{repo}" push -f', "git push -f origin :main"):
            with self.subTest(cmd=cmd, branch="main"):
                if cmd == "git push --delete origin":
                    continue  # no refspec: git itself refuses
                self.assertIsNotNone(guard.evaluate("Bash", command=cmd, cwd=repo, root=repo))
        git(repo, "checkout", "-q", "-b", "feature/x")
        for cmd in ("git push -f", "git push --force origin", "git push -f origin HEAD", "git push"):
            with self.subTest(cmd=cmd, branch="feature/x"):
                self.assertIsNone(guard.evaluate("Bash", command=cmd, cwd=repo, root=repo))
        # an explicit main refspec still blocks, whatever the current branch is
        self.assertIsNotNone(guard.evaluate("Bash", command="git push -f origin main", cwd=repo, root=repo))

    def test_force_push_resolves_branch_through_cd_and_C(self):
        repo = make_main_repo(self.root)
        other = tempfile.mkdtemp(prefix="dejavu-elsewhere-")
        self.addCleanup(shutil.rmtree, other, True)
        self.assertIsNotNone(guard.evaluate("Bash", command=f'cd "{repo}" && git push -f', cwd=other, root=repo))
        self.assertIsNotNone(guard.evaluate("Bash", command=f'git -C "{repo}" push -f', cwd=other, root=repo))
        self.assertIsNone(guard.evaluate("Bash", command="git push -f", cwd=other, root=repo))

    def test_dry_run_force_push_on_main_allowed(self):
        repo = make_main_repo(self.root)
        self.assertIsNone(guard.evaluate("Bash", command="git push -f --dry-run", cwd=repo, root=repo))
        self.assertIsNone(guard.evaluate("Bash", command="git push -nf", cwd=repo, root=repo))

    def test_plain_push_on_main_allowed(self):
        repo = make_main_repo(self.root)
        self.assertIsNone(guard.evaluate("Bash", command="git push", cwd=repo, root=repo))
        self.assertIsNone(guard.evaluate("Bash", command="git push -u origin HEAD", cwd=repo, root=repo))


class GuardLexer(unittest.TestCase):
    """The parsing layer on its own."""

    def cmds(self, text, ps=False):
        chains = guard.lex(text, ps)
        return [[[w.text for w in c.words] for c in ch.cmds] for ch in chains]

    def test_quotes_and_escapes(self):
        self.assertEqual(self.cmds("echo 'a b' \"c d\" e\\ f $'g\\x41'")[0], [["echo", "a b", "c d", "e f", "gA"]])
        self.assertEqual(self.cmds('echo "a\\"b" "c\\d"')[0], [["echo", 'a"b', "c\\d"]])
        self.assertEqual(self.cmds("git \\\nstash")[0], [["git", "stash"]])
        self.assertEqual(self.cmds("g'i't")[0], [["git"]])

    def test_masked_text_hides_quoted_parts(self):
        w = guard.lex('git commit -m "no --verify here"')[0].cmds[0].words
        self.assertEqual([x.masked for x in w], ["git", "commit", "-m", "''"])

    def test_separators_recorded(self):
        ch = guard.lex("a && b || c; d | e & f\ng")[0]
        self.assertEqual([c.seps for c in ch.cmds], [[], ["&&"], ["||"], [";"], ["|"], ["&"], ["\n"]])

    def test_redirects_are_not_words(self):
        ch = guard.lex("cmd a 2>&1 >out.txt <in.txt &>all 3>&- b")[0]
        c = ch.cmds[0]
        self.assertEqual([w.text for w in c.words], ["cmd", "a", "b"])
        self.assertEqual([(op, t) for op, t, _m in c.redirs], [(">", "out.txt"), ("<", "in.txt"), ("&>", "all")])

    def test_heredoc_body_is_skipped_and_here_string_is_not_a_file(self):
        out = self.cmds("cat <<EOF\ngit stash\nEOF\necho after")[0]
        self.assertEqual(out, [["cat"], ["echo", "after"]])
        c = guard.lex("cat <<< .env")[0].cmds[0]
        self.assertEqual([op for op, _t, _m in c.redirs], ["<<<"])
        self.assertEqual([w.text for w in c.words], ["cat"])

    def test_heredoc_variants(self):
        self.assertEqual(self.cmds("cat <<-EOF\n\tx\n\tEOF\necho a")[0], [["cat"], ["echo", "a"]])
        self.assertEqual(self.cmds("cat << 'EOF'\nx\nEOF\necho a")[0], [["cat"], ["echo", "a"]])
        self.assertEqual(self.cmds("cat <<EOF\nnever closed\necho a")[0], [["cat"]])
        self.assertEqual(self.cmds("x=$((1<<3)); echo $x")[0], [[], ["echo", "$x"]])

    def test_substitutions_become_nested_chains(self):
        chains = self.cmds("echo $(git stash) `git push` <(cat .env) \"$(a; b)\"")
        flat = [c for ch in chains[1:] for c in ch]
        self.assertIn(["git", "stash"], flat)
        self.assertIn(["git", "push"], flat)
        self.assertIn(["cat", ".env"], flat)
        self.assertIn(["a"], flat)

    def test_groups_and_keywords(self):
        ch = guard.lex("if true; then git push; fi")[0]
        self.assertEqual([c.kws for c in ch.cmds], [["if"], ["then"], []])
        ch = guard.lex("{ a; }; ( b )")[0]
        self.assertEqual([[w.text for w in c.words] for c in ch.cmds], [["a"], ["b"]])

    def test_env_assignments(self):
        c = guard.lex("A=1 B='x y' git status")[0].cmds[0]
        self.assertEqual(c.env, [("A", "1"), ("B", "x y")])
        self.assertEqual([w.text for w in c.words], ["git", "status"])

    def test_powershell_mode(self):
        ch = guard.lex("& 'C:\\Program Files\\Git\\cmd\\git.exe' push `\n -f; x", ps=True)[0]
        self.assertEqual([[w.text for w in c.words] for c in ch.cmds],
                         [["C:\\Program Files\\Git\\cmd\\git.exe", "push", "-f"], ["x"]])
        ch = guard.lex("git commit -m @'\na; b\n'@ ; c", ps=True)[0]
        self.assertEqual([[w.text for w in c.words] for c in ch.cmds], [["git", "commit", "-m", "a; b"], ["c"]])

    def test_progname_and_unwrap(self):
        self.assertEqual(guard.progname('C:\\Program Files\\Git\\cmd\\git.exe'), "git")
        self.assertEqual(guard.progname("/usr/bin/GIT"), "git")
        k, env, prog = guard.unwrap(["sudo", "-u", "bob", "env", "A=1", "timeout", "-s", "KILL", "5", "git", "stash"])
        self.assertEqual((k, env, prog), (9, {"A": "1"}, "git"))
        self.assertEqual(guard.unwrap(["xargs", "-n", "1", "-I", "{}", "git", "x"])[0], 5)
        self.assertEqual(guard.unwrap(["command", "-v", "git"])[2], "command")

    def test_split_args(self):
        flags, pos = guard.split_args(["-am", "msg", "--no-edit", "file"], short_val="m")
        self.assertEqual(flags, [("-a", None), ("-m", "msg"), ("--no-edit", None)])
        self.assertEqual(pos, ["file"])
        flags, pos = guard.split_args(["-m", "-n"], short_val="m")
        self.assertEqual(flags, [("-m", "-n")])


class GuardRobustness(ProjectCase):
    ODD = ["git stash\x00", "git\x00 stash", "git stash \udcff", "'", '"', "`", "$(", "$((", "${", "<<", "<<EOF",
           "<<-", "<(", ">", "&>", "2>&", "(((((", ")))))", "{ { {", "\\", "$'", "$'\\", "@'\n", "eval", "bash -c",
           "bash -c '", "pwsh -c", "pwsh -enc !!!", "cmd /c", "git -C", "git -c", "git push -f origin", "git push +",
           "git push :", "git push --repo", "git worktree remove", "git config", "git config core.hooksPath",
           "git stash -", "; ; ;", "| | |", "&& ||", "\n\n\n", "#", "# git stash", "A=", "= =", "-", "--"]

    def test_odd_input_never_raises(self):
        for tool in ("Bash", "PowerShell"):
            for cmd in self.ODD:
                with self.subTest(tool=tool, cmd=cmd):
                    guard.evaluate(tool, command=cmd, cwd=self.root, root=self.root)

    def test_odd_arguments_never_raise(self):
        guard.evaluate("Bash", command=None, cwd=None, root=self.root)
        guard.evaluate(None, command="git stash", root=self.root)
        guard.evaluate("Edit", path=None, root=self.root, tool_input="not a dict")
        guard.evaluate("Edit", path=".deja-vu/guard-rules.json", cwd=self.root, root=self.root, tool_input=[1, 2])
        guard.evaluate("Edit", path=".deja-vu/guard-rules.json", cwd=self.root, root=self.root,
                       tool_input={"edits": [1, "x", None]})
        guard.evaluate("Read", path="\x00", root=self.root)

    def test_deep_nesting_does_not_blow_the_stack(self):
        guard.evaluate("Bash", command="echo " + "$(" * 500 + "git stash" + ")" * 500, cwd=self.root, root=self.root)
        guard.evaluate("Bash", command="bash -c " + "\"bash -c " * 10 + "git stash" + "\"" * 10, cwd=self.root,
                       root=self.root)
        guard.evaluate("Bash", command="(" * 5000 + "git stash" + ")" * 5000, cwd=self.root, root=self.root)

    def test_one_crashing_rule_does_not_skip_the_others(self):
        original = guard.DEFAULT_RULES[0]["fn"]
        guard.DEFAULT_RULES[0]["fn"] = lambda ctx: 1 / 0
        try:
            self.assertIsNotNone(guard.evaluate("Bash", command="git stash", cwd=self.root, root=self.root))
        finally:
            guard.DEFAULT_RULES[0]["fn"] = original
        self.assertTrue(os.path.exists(os.path.join(self.root, ".deja-vu", "logs", "errors.log")))

    def test_one_crashing_check_does_not_skip_the_others(self):
        original = guard.CHECKS["conflict-markers"]
        guard.CHECKS["conflict-markers"] = lambda ctx: 1 / 0
        try:
            self.assertIsNotNone(guard.evaluate("Bash", command="npm test; git push", cwd=self.root,
                                                root=self.root))
        finally:
            guard.CHECKS["conflict-markers"] = original

    def test_builtin_ids_are_stable(self):
        self.assertEqual([r["id"] for r in guard.DEFAULT_RULES],
                         ["no-verify", "hooks-path", "force-push-main", "git-stash", "env-files",
                          "guard-rules-edit"])
        self.assertEqual(list(guard.CHECKS), ["push-after-unchecked-step", "conflict-markers", "worktree-links"])


class GuardTiming(ProjectCase):
    """Everything is one linear pass: pathological input must stay fast."""
    LIMIT = 0.5          # the shapes that broke the regex guard
    STRESS_LIMIT = 1.5   # absurd 100 KB inputs: only has to stay linear, not snappy

    def test_regex_killers_are_fast(self):
        for name, cmd in {
            "shift operators": "python x.py " + "y = 1 << n\n" * 800,
            "heredoc starts": "cat <<EOF\n" * 400,
            "unterminated heredoc": "cat <<EOF\n" + "line of text\n" * 3000,
            "escaped quotes": '"' + '\\"' * 4000,
            "many pushes": "git " + "push " * 20000,
        }.items():
            with self.subTest(name):
                self.assertLess(self.elapsed(cmd), self.LIMIT, name)

    def elapsed(self, command, tool="Bash"):
        t = time.perf_counter()
        guard.evaluate(tool, command=command, cwd=self.root, root=self.root)
        return time.perf_counter() - t

    def test_pathological_inputs_are_fast(self):
        cases = {
            "many commits": "git " + "commit " * 20000,
            "many flags": "git push " + "-x " * 20000 + "origin",
            "many substitutions": "echo " + "$(echo a) " * 3000,
            "many backticks": "`" * 5001,
            "many quotes": "'" * 50001,
            "deep parens": "(" * 5000 + "git stash" + ")" * 5000,
            "sudo prefixes": "sudo " * 20000 + "git stash",
            "many cd": "cd a && " * 6000 + "git push",
            "many pushes chained": "git push && " * 4000,
            "many commands": "a;" * 20000 + "git push",
            "heredoc in substitution": "x=$(cat <<EOF\n" + "text (\n" * 3000 + "EOF\n)",
        }
        for name, cmd in cases.items():
            with self.subTest(name):
                self.assertLess(self.elapsed(cmd), self.STRESS_LIMIT, name)

    def test_huge_input_is_capped(self):
        self.assertLess(self.elapsed("echo " + "a " * 400_000), self.STRESS_LIMIT)
        self.assertLess(self.elapsed("echo " + "$(" * 100_000), self.STRESS_LIMIT)

    def test_powershell_pathological_inputs_are_fast(self):
        cases = ["git push " + "`\n" * 5000, "git commit -m @'\n" + "x\n" * 5000, "{ " * 5000 + "git push", "@(" * 500]
        for cmd in cases:
            with self.subTest(cmd=cmd[:30]):
                self.assertLess(self.elapsed(cmd, "PowerShell"), self.STRESS_LIMIT)


if __name__ == "__main__":
    unittest.main()
