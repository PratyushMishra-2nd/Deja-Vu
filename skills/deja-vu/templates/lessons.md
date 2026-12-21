# Lessons (matched per prompt, file and command)

Not loaded every session. Déjà Vu's hooks add the best-matching lessons (up to 5, each once per
session) when the user's prompt, a file the agent touches, or a command it runs matches the tags. Rules that
apply to almost every task live in `MISTAKES.md`.

Record only a mistake that cost rework, a wrong answer or bad data, and could happen again.

Format, one line per lesson:
`- DD-MM-YY: rule (what went wrong) [kw: word, word!, two words] [path: *glob*] [cmd: text]`

- `kw` matches the prompt. Keywords match whole words, case-insensitive, ignoring simple endings ("repair" matches
  "repairs", "repaired", "repairing", but not "repairman").
  A lesson fires at score 2: a phrase or a word marked `!` scores 2 alone; a plain word scores 1 and needs a
  second hit. Mark `!` only on words that almost always mean this lesson applies, never on everyday words
  (`fix`, `save`, `error`). Pick words the user would type for that kind of task, not words from the fix.
- `path` is a glob matched against any file the agent reads or edits.
- `cmd` is plain text matched against shell commands the agent runs (good for SQL, deploy and migration commands).
- A lesson whose date list reaches three moves to `MISTAKES.md`, or into a guard rule.

Check a lesson fires: `python <skill>/scripts/deja_vu.py recall --explain "a prompt the user might type"`.

## Check before you tell the user something
- DD-MM-YY: Before calling an API "slow only on first load", read the cache's expiry and key; it may expire every few minutes (said cold-start only, users hit it all day). [kw: slow!, load time, first load, cache, takes long] [cmd: expireafterwrite]
- DD-MM-YY: Measure before naming where time goes: time the request at two data sizes and run EXPLAIN ANALYZE (blamed the wrong query). [kw: slow!, performance, latency!, timeout, explain analyze] [cmd: explain analyze]
- DD-MM-YY: Before saying what a re-upload does, read the importer's upsert key (said it overwrites; it skipped duplicates). [kw: upload, re-upload!, import, overwrite] [path: *import*]

## Data repairs
- DD-MM-YY: Every number in a repair proposal comes from query output, never hand-worked (totals were off by 40). [kw: repair!, backfill!, fix data, dry run] [cmd: psql, delete from]

## UI
- DD-MM-YY: No claims that a layout "saves space" until measured in the browser before and after. [kw: layout, compact, more space, density] [path: *.css, *.tsx]
