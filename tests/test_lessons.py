import json
import os
import shutil
import tempfile
import threading
import time
import unittest

import helpers
from helpers import ProjectCase, write, unique_session

import common
import lessons_match as lm
import lessons_report


def L(*lines):
    return "# Lessons\n\n" + "\n".join(lines) + "\n"


class Scoring(unittest.TestCase):
    def lessons(self, *lines):
        return [(r, t) for r, t in self._load(L(*lines))]

    def _load(self, text):
        import tempfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "lessons.md")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        return lm.load_lessons(p)

    def test_bang_word_fires_alone(self):
        ls = self.lessons("- 01-01-26: r [kw: slow!]")
        self.assertEqual(len(lm.match_prompt(ls, "the page is slow today")), 1)

    def test_phrase_fires_alone(self):
        ls = self.lessons("- 01-01-26: r [kw: first load]")
        self.assertEqual(len(lm.match_prompt(ls, "why is the first load so long")), 1)

    def test_single_plain_word_does_not_fire(self):
        ls = self.lessons("- 01-01-26: r [kw: cache, expiry]")
        self.assertEqual(lm.match_prompt(ls, "clear the cache please"), [])

    def test_two_plain_words_fire(self):
        ls = self.lessons("- 01-01-26: r [kw: cache, expiry]")
        self.assertEqual(len(lm.match_prompt(ls, "the cache expiry is wrong")), 1)

    def test_word_start_matching(self):
        ls = self.lessons("- 01-01-26: r [kw: repair!]")
        self.assertEqual(len(lm.match_prompt(ls, "do repairs now")), 1)
        self.assertEqual(lm.match_prompt(ls, "unrepairable"), [])

    def test_untagged_lines_ignored(self):
        ls = self.lessons("- 01-01-26: no tags here", "plain text [kw: slow!]")
        self.assertEqual(ls, [])

    def test_path_glob(self):
        ls = self.lessons("- 01-01-26: r [path: *import*]", "- 01-01-26: s [path: *.css]")
        self.assertEqual([r for r, _ in lm.match_path(ls, "src\\Import\\run.ts")], ["01-01-26: r"])
        self.assertEqual([r for r, _ in lm.match_path(ls, "a/b/site.css")], ["01-01-26: s"])
        self.assertEqual(lm.match_path(ls, "src/other.ts"), [])

    def test_cmd_text(self):
        ls = self.lessons("- 01-01-26: r [cmd: delete from]")
        self.assertEqual(len(lm.match_cmd(ls, "psql -c 'DELETE   FROM orders'")), 1)
        self.assertEqual(lm.match_cmd(ls, "ls"), [])

    def test_top5_cap(self):
        ls = self.lessons(*[f"- 01-01-26: rule{i} [kw: boom!]" for i in range(9)])
        self.assertEqual(len(lm.match_prompt(ls, "boom")), lm.MAX_LESSONS)
        self.assertEqual(lm.MAX_LESSONS, 5)

    def test_higher_score_first(self):
        ls = self.lessons("- 01-01-26: low [kw: boom!]", "- 01-01-26: high [kw: boom!, bang!]")
        self.assertEqual(lm.match_prompt(ls, "boom bang")[0][0].split(" [")[0], "01-01-26: high")

    def test_seen_filter(self):
        ls = self.lessons("- 01-01-26: r [kw: boom!]")
        seen = {lm.lesson_key(ls[0][0])}
        self.assertEqual(lm.match_prompt(ls, "boom", seen), [])

    def test_word_must_not_prefix_match(self):
        ls = self.lessons("- 01-01-26: r [kw: import!]", "- 01-01-26: s [kw: slow!]")
        self.assertEqual(lm.match_prompt(ls, "this is important and slowly done"), [])
        self.assertEqual(len(lm.match_prompt(ls, "imports are slow")), 2)

    def test_common_suffixes_both_directions(self):
        ls = self.lessons("- 01-01-26: a [kw: prices!]", "- 01-01-26: b [kw: cache!]", "- 01-01-26: c [kw: loading!]")
        self.assertEqual(len(lm.match_prompt(ls, "what is the price")), 1)       # keyword plural, prompt singular
        self.assertEqual(len(lm.match_prompt(ls, "the cached value, caching")), 1)
        self.assertEqual(len(lm.match_prompt(ls, "it loads and loaded")), 1)
        self.assertEqual(lm.match_prompt(ls, "cacheless"), [])

    def test_hyphen_and_joined_phrase(self):
        ls = self.lessons("- 01-01-26: r [kw: re-upload!]", "- 01-01-26: s [kw: e-mail!]")
        self.assertEqual(len(lm.match_prompt(ls, "a re upload happens")), 1)
        self.assertEqual(len(lm.match_prompt(ls, "send an email")), 1)

    def test_degenerate_keywords_never_fire(self):
        ls = self.lessons("- 01-01-26: r [kw: !]", "- 01-01-26: s [kw: -!]", "- 01-01-26: t [kw: a!]",
                          "- 01-01-26: u [kw: !, a!, -!, ok!]")
        for prompt in ("a ! - a! -! hello", "! a -", "ok"):
            self.assertEqual([r for r, _ in lm.match_prompt(ls, prompt) if "u" not in r.split(":")[1]], [])
        self.assertEqual(ls[0][1]["kw"], [])
        self.assertEqual(ls[3][1]["kw"], ["ok!"])

    def test_wildcard_only_paths_ignored(self):
        ls = self.lessons(*[f"- 01-01-26: r{i} [path: {g}]" for i, g in enumerate(["*", "?", "**", "*/*", "*.*"])])
        self.assertEqual(lm.match_path(ls, "src/a/b.ts"), [])

    def test_path_matches_whole_segments(self):
        ls = self.lessons("- 01-01-26: r [path: src]", "- 01-01-26: s [path: src/api]")
        self.assertEqual(len(lm.match_path(ls, "lib/src/x.ts")), 1)
        self.assertEqual(lm.match_path(ls, "lib/src2/x.ts"), [])
        self.assertEqual(lm.match_path(ls, "lib/mysrc/x.ts"), [])
        self.assertEqual(len(lm.match_path(ls, "a\\src\\api\\b.ts")), 2)

    def test_path_glob_tails(self):
        ls = self.lessons("- 01-01-26: r [path: src/*.ts]")
        self.assertEqual(len(lm.match_path(ls, "app/src/a.ts")), 1)
        self.assertEqual(lm.match_path(ls, "app/lib/a.ts"), [])

    def test_cmd_matches_words_not_substrings(self):
        ls = self.lessons("- 01-01-26: r [cmd: rm]", "- 01-01-26: s [cmd: drop table]")
        self.assertEqual(lm.match_cmd(ls, "npm run format"), [])
        self.assertEqual(len(lm.match_cmd(ls, "sudo rm -rf /tmp/x")), 1)
        self.assertEqual(len(lm.match_cmd(ls, "psql -c 'DROP   TABLE users;'")), 1)
        self.assertEqual(lm.match_cmd(ls, "drop the table"), [])

    def test_10k_lessons_fast(self):
        text = L(*[f"- 01-01-26: rule {i} [kw: alpha{i}, beta{i}!, gamma{i} delta]" for i in range(10000)])
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        p = os.path.join(d, "lessons.md")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        ls = lm.load_lessons(p)
        self.assertEqual(len(ls), 10000)
        t = time.perf_counter()
        for _ in range(3):
            self.assertEqual(lm.match_prompt(ls, "please rename the button on the settings page"), [])
        self.assertLess((time.perf_counter() - t) / 3, 1.5)


class Encoding(unittest.TestCase):
    def load(self, data):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        p = os.path.join(d, "lessons.md")
        with open(p, "wb") as f:
            f.write(data)
        return lm.load_lessons(p)

    def test_utf8_bom_keeps_first_lesson(self):
        ls = self.load("\ufeff- 01-01-26: first [kw: boom!]\n- 01-01-26: second [kw: bang!]\n".encode("utf-8"))
        self.assertEqual([r.split(": ")[1] for r, _ in ls], ["first", "second"])

    def test_utf16_bom(self):
        for enc in ("utf-16", "utf-16-be"):
            text = "- 01-01-26: first [kw: boom!]\n- 01-01-26: second [kw: bang!]\n"
            data = text.encode("utf-16") if enc == "utf-16" else b"\xfe\xff" + text.encode("utf-16-be")
            self.assertEqual(len(self.load(data)), 2, enc)

    def test_bad_utf8_does_not_raise(self):
        ls = self.load(b"- 01-01-26: caf\xe9 [kw: boom!]\n\xff\xfe\x00 junk\n- 01-01-26: ok [kw: bang!]\n")
        self.assertGreaterEqual(len(ls), 1)


class Caps(ProjectCase):
    def test_lesson_truncated_to_500(self):
        write(self.root, ".deja-vu/lessons.md", L("- 01-01-26: " + "x" * 2000 + " [kw: boom!]"))
        out = lm.recall(self.root, self.session, "prompt", "boom")
        line = [x for x in out.splitlines() if x.startswith("- ")][0]
        self.assertLessEqual(len(line), 2 + lm.MAX_LESSON_CHARS)
        self.assertTrue(line.endswith("…"))

    def test_index_capped_at_60_lines(self):
        write(self.root, ".deja-vu/lessons.md", L(*[f"- 01-01-26: rule {i} [kw: boom{i}!]" for i in range(100)]))
        text = lm.index_text(self.root)
        self.assertEqual(len([x for x in text.splitlines() if x.startswith("- ")]), 60)
        self.assertIn("(+40 more", text)


class SessionState(ProjectCase):
    def test_no_collisions(self):
        a = lm.state_path("a/b", self.root)
        self.assertNotEqual(a, lm.state_path("ab", self.root))
        self.assertNotEqual(lm.state_path("été", self.root), lm.state_path("ete", self.root))
        self.assertNotEqual(lm.state_path("s1", self.root), lm.state_path("s1", self.root + "-other"))
        self.assertEqual(lm.state_path("", self.root), lm.state_path(None, self.root))
        self.assertNotEqual(lm.state_path("", self.root), lm.state_path("s1", self.root))
        self.assertTrue(os.path.basename(a).endswith(".json") and "/" not in os.path.basename(a))

    def test_two_projects_same_session_id(self):
        other = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(other, ignore_errors=True))
        write(other, ".deja-vu/lessons.md", L("- 01-01-26: Other rule [kw: slow!]"))
        write(self.root, ".deja-vu/lessons.md", L("- 01-01-26: Mine rule [kw: slow!]"))
        self.addCleanup(lambda: lm.reset(self.session, other))
        self.assertIn("Mine", lm.recall(self.root, self.session, "prompt", "slow"))
        self.assertIn("Other", lm.recall(other, self.session, "prompt", "slow"))

    def test_read_seen_validates(self):
        path = lm.state_path(self.session, self.root)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        for bad in ('{"a": 1}', "[1, 2]", '"str"', "null", "not json", ""):
            with open(path, "w", encoding="utf-8") as f:
                f.write(bad)
            self.assertEqual(lm.read_seen(self.session, self.root), set(), bad)
        with open(path, "w", encoding="utf-8") as f:
            f.write('["a", "b"]')
        self.assertEqual(lm.read_seen(self.session, self.root), {"a", "b"})

    def test_cleanup_state_skips_dirs_and_survives_bad_files(self):
        folder = os.path.dirname(lm.state_path("x"))
        os.makedirs(os.path.join(folder, "adir-test"), exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(os.path.join(folder, "adir-test"), ignore_errors=True))
        old = os.path.join(folder, "old-test.json")
        with open(old, "w") as f:
            f.write("[]")
        os.utime(old, (1, 1))
        os.utime(os.path.join(folder, "adir-test"), (1, 1))
        lm.cleanup_state()
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.isdir(os.path.join(folder, "adir-test")))

    def test_log_never_raises(self):
        lm.log(os.path.join(self.root, "nope", "\0bad"), self.session, "prompt", [("r", ["k"])])
        os.makedirs(os.path.join(self.root, "d"))
        lm.log(os.path.join(self.root, "d"), self.session, "prompt", [("r", ["k"])])


class MemoryPathFallback(ProjectCase):
    def test_per_file_fallback_to_claude_dir(self):
        write(self.root, ".claude/lessons.md", L("- 01-01-26: Old rule [kw: slow!]"))
        write(self.root, ".deja-vu/backups/x.txt", "x")  # upgrading creates .deja-vu/, which must not hide the old file
        self.assertEqual(common.memory_path(self.root, "lessons.md"), os.path.join(self.root, ".claude", "lessons.md"))
        self.assertIn("Old rule", lm.recall(self.root, self.session, "prompt", "slow"))
        write(self.root, ".deja-vu/lessons.md", L("- 01-01-26: New rule [kw: slow!]"))
        self.assertEqual(common.memory_path(self.root, "lessons.md"), os.path.join(self.root, ".deja-vu", "lessons.md"))


class ErrorLog(ProjectCase):
    def log_one(self, msg="boom", where="t"):
        try:
            raise RuntimeError(msg)
        except RuntimeError:
            common.log_error(self.root, where)

    def log_path(self):
        return os.path.join(self.root, ".deja-vu", "logs", "errors.log")

    def test_same_traceback_written_once_a_minute(self):
        for _ in range(3):
            self.log_one()
        with open(self.log_path(), encoding="utf-8") as f:
            self.assertEqual(f.read().count("=== "), 1)

    def test_different_traceback_is_written(self):
        self.log_one("a")
        try:
            {}["k"]
        except KeyError:
            common.log_error(self.root, "other")
        with open(self.log_path(), encoding="utf-8") as f:
            self.assertEqual(f.read().count("=== "), 2)

    def test_rotation(self):
        os.makedirs(os.path.dirname(self.log_path()))
        with open(self.log_path(), "w", encoding="utf-8") as f:
            f.write("=== 2020-01-01T00:00:00 old\n" + "x" * (common.LOG_MAX_BYTES + 10) + "\n")
        with open(self.log_path() + ".1", "w") as f:
            f.write("older")
        self.log_one()
        with open(self.log_path(), encoding="utf-8") as f:
            self.assertEqual(f.read().count("=== "), 1)
        with open(self.log_path() + ".1", encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("=== 2020"))

    def test_never_raises(self):
        for root in (5, None, ["x"], "\0", os.path.join(self.root, "a\0b")):
            try:
                raise ValueError("x")
            except ValueError:
                common.log_error(root, "t")
        self.assertEqual(common.recent_errors(5, 0), 0)


class StrictBooleans(ProjectCase):
    def cfg(self, value):
        write(self.root, ".deja-vu/config.json", json.dumps({"fail_closed": value}))
        return common.fail_closed(self.root)

    def test_only_true_values(self):
        saved = os.environ.pop("DEJA_VU_FAIL_CLOSED", None)
        self.addCleanup(lambda: saved is None or os.environ.__setitem__("DEJA_VU_FAIL_CLOSED", saved))
        for v in (True, "true", "TRUE", "1", "yes", "Yes"):
            self.assertTrue(self.cfg(v), v)
        for v in (False, "false", "False", "0", 0, 1, "no", "", None, [], {}):
            self.assertFalse(self.cfg(v), v)

    def test_config_with_bom(self):
        os.makedirs(os.path.join(self.root, ".deja-vu"), exist_ok=True)
        with open(os.path.join(self.root, ".deja-vu", "config.json"), "wb") as f:
            f.write(b"\xef\xbb\xbf" + json.dumps({"lesson_index": True}).encode())
        self.assertTrue(common.load_config(self.root).get("lesson_index"))


class ReportDates(unittest.TestCase):
    def test_new_year_boundary(self):
        d = lessons_report.lesson_dates("03-01, 28-12-26")
        self.assertEqual(sorted(x.strftime("%Y-%m-%d") for x in d), ["2026-12-28", "2027-01-03"])
        d = lessons_report.lesson_dates("14-12 (x2), 11-12, 04-12-26")
        self.assertTrue(all(x.year == 2026 for x in d))


class Recall(ProjectCase):
    LESSONS = L("- 01-01-26: Alpha rule [kw: slow!]",
                "- 01-01-26: Beta rule [path: *import*]",
                "- 01-01-26: Gamma rule [cmd: expireafterwrite]")

    def test_once_per_session(self):
        first = lm.recall(self.root, self.session, "prompt", "it is slow")
        self.assertIn("Alpha rule", first)
        self.assertIsNone(lm.recall(self.root, self.session, "prompt", "still slow"))
        other = unique_session()
        self.addCleanup(lambda: lm.reset(other))
        self.assertIsNotNone(lm.recall(self.root, other, "prompt", "slow"))

    def test_reset_clears(self):
        lm.recall(self.root, self.session, "prompt", "slow")
        lm.reset(self.session)
        self.assertIsNotNone(lm.recall(self.root, self.session, "prompt", "slow"))

    def test_path_and_cmd_recall(self):
        self.assertIn("Beta rule", lm.recall(self.root, self.session, "path", "src/import/a.ts"))
        self.assertIn("Gamma rule", lm.recall(self.root, self.session, "cmd", "grep expireAfterWrite x"))

    def test_task_notification_ignored(self):
        self.assertIsNone(lm.recall(self.root, self.session, "prompt", "<task-notification>slow</task-notification>"))
        self.assertIsNone(lm.recall(self.root, self.session, "prompt", "<agent-message from=x>slow"))
        # and it must not have marked the lesson as seen
        self.assertIsNotNone(lm.recall(self.root, self.session, "prompt", "slow"))

    def test_notification_tag_only_ignored_at_start(self):
        out = lm.recall(self.root, self.session, "prompt", "why is it slow? see <task-notification>x</task-notification>")
        self.assertIn("Alpha rule", out)
        self.assertIsNone(lm.recall(self.root, unique_session(), "prompt", "  \n <task-notification>slow"))

    def test_empty_value(self):
        self.assertIsNone(lm.recall(self.root, self.session, "prompt", ""))

    def test_log_written(self):
        lm.recall(self.root, self.session, "prompt", "slow")
        log = os.path.join(self.root, ".deja-vu", "logs", "lessons.jsonl")
        with open(log, encoding="utf-8") as f:
            rec = json.loads(f.readline())
        self.assertEqual(rec["trigger"], "prompt")


class BackCompat(ProjectCase):
    def test_claude_dir_fallback(self):
        write(self.root, ".claude/lessons.md", L("- 01-01-26: Old rule [kw: slow!]"))
        out = lm.recall(self.root, self.session, "prompt", "slow")
        self.assertIn("Old rule", out)

    def test_deja_vu_dir_preferred(self):
        write(self.root, ".claude/lessons.md", L("- 01-01-26: Old rule [kw: slow!]"))
        write(self.root, ".deja-vu/lessons.md", L("- 01-01-26: New rule [kw: slow!]"))
        out = lm.recall(self.root, self.session, "prompt", "slow")
        self.assertIn("New rule", out)
        self.assertNotIn("Old rule", out)

    def test_missing_lessons_file(self):
        self.assertIsNone(lm.recall(self.root, self.session, "prompt", "slow"))




class Concurrency(unittest.TestCase):
    def test_parallel_write_seen(self):
        session = unique_session("conc")
        self.addCleanup(lambda: lm.reset(session))
        errors = []
        barrier = threading.Barrier(8)

        def work(n):
            try:
                barrier.wait()
                for i in range(25):
                    lm.write_seen(session, {f"k{n}-{j}" for j in range(i + 1)})
            except BaseException as e:  # noqa: BLE001
                errors.append(repr(e))

        threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        with open(lm.state_path(session), encoding="utf-8") as f:
            data = json.load(f)
        self.assertIsInstance(data, list)


if __name__ == "__main__":
    unittest.main()
