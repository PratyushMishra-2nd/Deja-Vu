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


class DoctorRobust(CliCase):
    def lessons(self, text):
        with open(os.path.join(self.root, ".deja-vu", "lessons.md"), "w", encoding="utf-8") as f:
            f.write(text)

    def test_warns_about_degenerate_and_unparsed_tags(self):
        self.lessons("# L\n- 01-01-26: a [kw: !]\n- 01-01-26: b [kw: a!, ok!]\n- 01-01-26: c [path: *]\n"
                     "- 01-01-26: d [KW: boom!]\n- 01-01-26: e [ path: src] [cmd: rm]\n- 01-01-26: f [kw: fine!]\n")
        code, out, err = self.cli("doctor")
        self.assertEqual(code, 0, out + err)
        for needle in ("keyword '!'", "keyword 'a!'", "path '*'", "lessons.md:5: looks tagged", "lessons.md:6: looks tagged"):
            self.assertIn(needle, out)
        self.assertNotIn("traceback", (out + err).lower())

    def test_bad_utf8_lessons_do_not_crash(self):
        with open(os.path.join(self.root, ".deja-vu", "lessons.md"), "wb") as f:
            f.write(b"- 01-01-26: caf\xe9 [kw: slow!]\n\xff\xfe\xfa\n")
        code, out, err = self.cli("doctor")
        self.assertIn("1 tagged lessons", out)
        self.assertEqual(self.cli("recall", "--explain", "slow")[0], 0)

    def test_broken_pieces_become_fail_lines(self):
        os.makedirs(os.path.join(self.root, "MISTAKES.md"))
        write(self.root, ".deja-vu/guard-rules.json", "{not json")
        code, out, err = self.cli("doctor")
        self.assertIn("FAIL MISTAKES.md is a directory", out)
        self.assertNotIn("Traceback", err)
        self.assertEqual(code, 1)

    def test_a_crashing_check_is_a_fail_line_and_others_still_run(self):
        script = ("import sys; sys.path.insert(0, sys.argv[1]); import deja_vu, map_check\n"
                  "def boom(*a, **k): raise RuntimeError('kaboom')\n"
                  "map_check.status = boom\n"
                  "sys.exit(deja_vu.doctor(sys.argv[2]))\n")
        import subprocess, sys
        from helpers import SCRIPTS, child_env
        p = subprocess.run([sys.executable, "-c", script, SCRIPTS, self.root], capture_output=True, env=child_env())
        out = p.stdout.decode("utf-8", "replace")
        self.assertIn("FAIL code maps: RuntimeError: kaboom", out)
        self.assertIn("tagged lessons", out)
        self.assertEqual(p.returncode, 1)

    def test_guard_rule_problems_shown_when_guard_reports_them(self):
        script = ("import sys; sys.path.insert(0, sys.argv[1]); import deja_vu, guard\n"
                  "guard.load_project_rules = lambda root: ([], set(), ['rule 3: bad regex'])\n"
                  "sys.exit(deja_vu.doctor(sys.argv[2]))\n")
        import subprocess, sys
        from helpers import SCRIPTS, child_env
        p = subprocess.run([sys.executable, "-c", script, SCRIPTS, self.root], capture_output=True, env=child_env())
        self.assertIn("FAIL guard-rules.json: rule 3: bad regex", p.stdout.decode("utf-8", "replace"))


class ReportRobust(CliCase):
    def log(self, *lines):
        write(self.root, ".deja-vu/logs/lessons.jsonl", "\n".join(lines) + "\n")

    def test_malformed_log_lines_skipped(self):
        good = '{"ts": "2026-12-01T10:00:00", "trigger": "prompt", "lesson": "Measure before naming where time goes"}'
        self.log("[1,2]", '"str"', "5", "null", "{}", '{"ts": 5, "lesson": "x", "trigger": "t"}',
                 '{"ts": "2026-12-01T10:00:00", "lesson": ["x"], "trigger": "prompt"}', "not json", good)
        with open(os.path.join(self.root, ".deja-vu", "logs", "lessons.jsonl"), "ab") as f:
            f.write(b'\xff\xfe\xfd garbage\n')
        code, out, err = self.cli("report")
        self.assertEqual(code, 0, out + err)
        self.assertIn("1 injections logged", out)
        self.assertNotIn("Traceback", err)

    def test_days_validation(self):
        for bad in (["--days"], ["--days", "abc"], ["--days", "99999999999999"], ["--days", "0"], ["--days", "-3"]):
            with self.subTest(args=bad):
                code, out, err = self.cli("report", *bad)
                self.assertEqual(code, 2)
                self.assertIn("--days", err)
                self.assertNotIn("Traceback", err)
        self.assertEqual(self.cli("report", "--days", "30")[0], 0)

    def test_bom_and_bad_bytes_in_lessons_and_mistakes(self):
        with open(os.path.join(self.root, "MISTAKES.md"), "wb") as f:
            f.write(b"\xef\xbb\xbf- 01-01-26: first core rule\n- 02-01-26: caf\xe9 rule\n")
        code, out, err = self.cli("report")
        self.assertEqual(code, 0, err)
        self.assertIn("lessons,", out)


if __name__ == "__main__":
    unittest.main()
