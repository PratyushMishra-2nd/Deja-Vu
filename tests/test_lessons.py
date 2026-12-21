import json
import os
import threading
import unittest

import helpers
from helpers import ProjectCase, write, unique_session

import lessons_match as lm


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
