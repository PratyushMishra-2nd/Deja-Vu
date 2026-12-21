import os
import shutil
import unittest

import helpers
from helpers import ProjectCase, TEMPLATES, run_script, write


class CliCase(ProjectCase):
    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(self.root, ".deja-vu"))
        shutil.copy(os.path.join(TEMPLATES, "lessons.md"), os.path.join(self.root, ".deja-vu", "lessons.md"))

    def cli(self, *args):
        return run_script("deja_vu.py", *args, env={"DEJA_VU_PROJECT_DIR": self.root}, cwd=self.root)


class CheckCommands(CliCase):
    def test_check_cmd_blocked(self):
        code, out, _ = self.cli("check-cmd", "git push -f origin main")
        self.assertEqual(code, 2)
        self.assertIn("BLOCKED", out)

    def test_check_cmd_allowed(self):
        code, out, _ = self.cli("check-cmd", "git status")
        self.assertEqual(code, 0)
        self.assertIn("ok", out)

    def test_check_path_env(self):
        code, out, _ = self.cli("check-path", ".env")
        self.assertEqual(code, 2)
        self.assertIn("BLOCKED", out)
        self.assertEqual(self.cli("check-path", "src/env.ts")[0], 0)


class Recall(CliCase):
    def test_recall_prompt(self):
        code, out, _ = self.cli("recall", "why is the page so slow")
        self.assertEqual(code, 0)
        self.assertIn("Measure before naming where time goes", out)

    def test_recall_twice_not_filtered(self):
        self.cli("recall", "why is the page so slow")
        self.assertIn("Measure before", self.cli("recall", "why is the page so slow")[1])

    def test_recall_path_and_cmd(self):
        self.assertIn("upsert key", self.cli("recall", "--path", "src/import/x.ts")[1])
        self.assertIn("EXPLAIN ANALYZE", self.cli("recall", "--cmd", "psql -c 'explain analyze select 1'")[1])

    def test_recall_no_match(self):
        self.assertIn("no matching lessons", self.cli("recall", "hello world")[1])


class MiscCommands(CliCase):
    def test_doctor_healthy(self):
        code, out, err = self.cli("doctor")
        self.assertEqual(code, 0, out + err)
        self.assertIn("healthy", out)
        self.assertIn("5 tagged lessons", out)

    def test_maps_without_maps(self):
        code, out, _ = self.cli("maps")
        self.assertEqual(code, 0)
        self.assertIn("up to date", out)

    def test_unknown_command(self):
        self.assertEqual(self.cli("bogus")[0], 1)

    def test_help(self):
        self.assertEqual(self.cli("--help")[0], 0)


if __name__ == "__main__":
    unittest.main()
