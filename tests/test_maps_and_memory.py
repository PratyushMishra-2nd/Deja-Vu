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

    def write_map(self, commit, body="# Feature map\n`b.txt` does the thing.\n"):
        write(self.root, ".deja-vu/maps/feature-map.md", f"<!-- deja-vu-map repo=. commit={commit} -->\n{body}")

    def commit_change(self, name="b.txt"):
        write(self.root, name, "two\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "second")

    def test_up_to_date(self):
        self.write_map(self.head[:7])
        self.assertIsNone(map_check.status(self.root))

    def test_full_sha_marker_up_to_date(self):
        self.write_map(self.head)
        self.assertIsNone(map_check.status(self.root))

    def test_stale_after_commit(self):
        self.write_map(self.head[:7])
        self.commit_change("b.txt")
        msg = map_check.status(self.root)
        self.assertIsNotNone(msg)
        self.assertIn("b.txt", msg)
        self.assertNotIn("a.txt", msg)
        self.assertIn("1 commits behind", msg)

    def test_unknown_commit_flagged(self):
        self.write_map("deadbeef")
        msg = map_check.status(self.root)
        self.assertIn("not in this checkout", msg)

    def test_only_changed_files_the_map_mentions(self):
        self.write_map(self.head[:7], "# Map\nonly `b.txt` is described\n")
        self.commit_change("a.txt")
        self.assertIsNone(map_check.status(self.root))
        self.commit_change("b.txt")
        msg = map_check.status(self.root)
        self.assertIn("b.txt", msg)
        self.assertNotIn("a.txt", msg)

    def test_markers_found_past_4000_bytes(self):
        self.write_map("deadbeef", "x" * 6000 + "\n")
        self.assertIn("not in this checkout", map_check.status(self.root))

    def test_marker_cap_per_run(self):
        calls = []
        real = map_check.git
        map_check.git = lambda *a: (calls.append(a), None)[1]
        self.addCleanup(lambda: setattr(map_check, "git", real))
        write(self.root, ".deja-vu/maps/m.md",
              "\n".join(f"<!-- deja-vu-map repo=. commit=abcdef{i % 10} -->" for i in range(50)))
        map_check.status(self.root)
        self.assertEqual(len(calls), map_check.MAX_MARKERS)

    def test_repo_outside_project_ignored(self):
        outside = os.path.dirname(self.root)
        write(self.root, ".deja-vu/maps/m.md", "<!-- deja-vu-map repo=.. commit=abcdef1 -->\n"
                                                f"<!-- deja-vu-map repo={outside} commit=abcdef1 -->\n")
        calls = []
        real = map_check.git
        map_check.git = lambda *a: (calls.append(a), None)[1]
        self.addCleanup(lambda: setattr(map_check, "git", real))
        self.assertIsNone(map_check.status(self.root))
        self.assertEqual(calls, [])

    def test_git_failures_return_none(self):
        saved = os.environ["PATH"]
        os.environ["PATH"] = ""
        self.addCleanup(lambda: os.environ.__setitem__("PATH", saved))
        self.assertIsNone(map_check.git(self.root, "rev-parse", "HEAD"))
        self.write_map("abcdef1")
        self.assertIsNone(map_check.status(self.root))  # no exception either

    def test_directory_named_like_a_map(self):
        os.makedirs(os.path.join(self.root, ".deja-vu", "maps", "dir.md"))
        self.write_map("deadbeef")
        self.assertIn("not in this checkout", map_check.status(self.root))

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

    def test_bad_bytes_and_bom_do_not_crash(self):
        with open(os.path.join(self.root, "AGENTS.md"), "wb") as f:
            f.write(b"\xef\xbb\xbfSee `src/exists.ts` caf\xe9 \xff `realFunc`.\n")
        os.makedirs(os.path.join(self.root, ".deja-vu"), exist_ok=True)
        with open(os.path.join(self.root, ".deja-vu", "check-memory-ignore.txt"), "wb") as f:
            f.write(b"\xff\xfe")
        code, out, err = self.check()
        self.assertEqual(code, 0, out + err)

    def test_fenced_blocks_not_checked(self):
        write(self.root, "AGENTS.md", "```\n`missingFunc`\n```\n")
        self.assertEqual(self.check()[0], 0)


if __name__ == "__main__":
    unittest.main()
