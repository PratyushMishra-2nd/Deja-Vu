import os
import unittest

import helpers
from helpers import ProjectCase, make_git_repo, git, write, run_script

import map_check


class MapCheck(ProjectCase):
    def setUp(self):
        super().setUp()
        make_git_repo(self.root)
        write(self.root, "a.txt", "one\n")
        write(self.root, "b.txt", "one\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "first")
        self.head = git(self.root, "rev-parse", "HEAD").stdout.strip()

    def write_map(self, commit):
        write(self.root, ".deja-vu/maps/feature-map.md",
              f"<!-- deja-vu-map repo=. commit={commit} -->\n# Feature map\n")

    def test_up_to_date(self):
        self.write_map(self.head[:7])
        self.assertIsNone(map_check.status(self.root))

    def test_full_sha_marker_up_to_date(self):
        self.write_map(self.head)
        self.assertIsNone(map_check.status(self.root))

    def test_stale_after_commit(self):
        self.write_map(self.head[:7])
        write(self.root, "b.txt", "two\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "second")
        msg = map_check.status(self.root)
        self.assertIsNotNone(msg)
        self.assertIn("b.txt", msg)
        self.assertNotIn("a.txt", msg)
        self.assertIn("1 commits behind", msg)

    def test_unknown_commit_flagged(self):
        self.write_map("deadbeef")
        msg = map_check.status(self.root)
        self.assertIn("not in this checkout", msg)

    def test_no_maps_dir(self):
        self.assertIsNone(map_check.status(self.root))


class CheckMemory(ProjectCase):
    def setUp(self):
        super().setUp()
        make_git_repo(self.root)
        write(self.root, "src/exists.ts", "export function realFunc() { return 1 }\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")

    def check(self):
        return run_script("check_memory.py", env={"DEJA_VU_PROJECT_DIR": self.root}, cwd=self.root)

    def test_fresh_names_pass(self):
        write(self.root, "AGENTS.md", "See `src/exists.ts` and `realFunc` for details.\n")
        code, out, err = self.check()
        self.assertEqual(code, 0, out + err)
        self.assertIn("0 stale", out)

    def test_stale_names_reported(self):
        write(self.root, "AGENTS.md", "See `src/gone.ts` and `missingFunc` and `src/exists.ts`.\n")
        code, out, err = self.check()
        self.assertEqual(code, 1, out + err)
        self.assertIn("src/gone.ts", out)
        self.assertIn("missingFunc", out)
        self.assertNotIn("`src/exists.ts`  not found", out)
        self.assertIn("2 stale", out)

    def test_ignore_file(self):
        write(self.root, "AGENTS.md", "See `src/gone.ts` and `missingFunc`.\n")
        write(self.root, ".deja-vu/check-memory-ignore.txt", "missingFunc\n")
        code, out, _ = self.check()
        self.assertEqual(code, 1)
        self.assertNotIn("missingFunc", out)
        self.assertIn("src/gone.ts", out)
        write(self.root, ".deja-vu/check-memory-ignore.txt", "missingFunc\nsrc/gone.ts\n")
        code, out, _ = self.check()
        self.assertEqual(code, 0, out)

    def test_fenced_blocks_not_checked(self):
        write(self.root, "AGENTS.md", "```\n`missingFunc`\n```\n")
        self.assertEqual(self.check()[0], 0)


if __name__ == "__main__":
    unittest.main()
