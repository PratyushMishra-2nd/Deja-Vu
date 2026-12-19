---
name: deja-vu
description: Sets up and maintains a self-correcting memory for Claude Code on a project, made of a short router CLAUDE.md, an always-loaded MISTAKES.md, a lessons.md whose entries a hook injects only when the prompt, file or command matches, and a guard hook that blocks mistakes a script can catch. Use when the user asks to set up lessons, mistakes or memory for Claude, says "remember this mistake", "don't do that again", "record this", or types /deja-vu. Also use whenever a mistake is pointed out on a project that has .claude/lessons.md.
---

# Déjà Vu

Claude forgets corrections between sessions, and a long CLAUDE.md full of past corrections costs tokens on
every prompt while most lines are irrelevant. This skill splits project memory into four tiers, chosen by
how often the rule applies:

| Tier | File | Loaded when | Holds |
|---|---|---|---|
| Router | `CLAUDE.md` | every session | what the repos are, where rules live, standing rules |
| Always | `MISTAKES.md` | every session (`@MISTAKES.md`) | ≤25 rules that apply to almost any task, or failed 3× |
| Matched | `.claude/lessons.md` | when a hook matches prompt keywords, a file path or a command | narrow lessons |
| Enforced | `.claude/guard-rules.json` | every tool call, by a blocking hook | anything a regex or path glob can catch |

A rule moves **up** the table as it repeats (lesson → MISTAKES at three dates) and **down** to the guard as
soon as a script can see it. Prose is the last resort.

## Mode 1: set up a project (`/deja-vu setup`)

1. Read the project's existing `CLAUDE.md` (and any per-repo ones) first. Do not overwrite anything.
2. Copy templates from this skill's `templates/` folder, skipping any file that already exists:
   - `templates/MISTAKES.md` → `<project>/MISTAKES.md`
   - `templates/lessons.md` → `<project>/.claude/lessons.md`
   - `templates/guard-rules.json` → `<project>/.claude/guard-rules.json`
   Then delete the template's example bullets (the ones dated `DD-MM-YY`) and tell the user you did.
3. If the project has no `CLAUDE.md`, start from `templates/CLAUDE.md` and fill the placeholders from the code.
   If it has one, add only the "Past mistakes" section and the `@MISTAKES.md` import from the template.
   Move any existing "don't do X" / "past mistakes" lines out of CLAUDE.md into MISTAKES.md or lessons.md
   (with keywords), so CLAUDE.md stays a router. Show the user the diff.
4. Hooks:
   - **Installed as a plugin?** The hooks are already active; nothing to do.
   - **Installed as a plain skill?** Add the hooks below to `<project>/.claude/settings.json` (merge with
     existing `hooks`; never replace). `<SKILL>` is the absolute path of this skill's folder; use forward slashes.
     ```json
     {
       "hooks": {
         "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "python3 \"<SKILL>/scripts/lessons_match.py\"", "timeout": 10}]}],
         "SessionStart": [{"matcher": "compact|clear", "hooks": [{"type": "command", "command": "python3 \"<SKILL>/scripts/lessons_match.py\"", "timeout": 10}]}],
         "PostToolUse": [{"matcher": "Read|Edit|Write|Bash|PowerShell", "hooks": [{"type": "command", "command": "python3 \"<SKILL>/scripts/lessons_match.py\"", "timeout": 10}]}],
         "PreToolUse": [{"matcher": "Bash|PowerShell|Read|Edit|Write|Grep", "hooks": [{"type": "command", "command": "python3 \"<SKILL>/scripts/guard.py\"", "timeout": 10}]}]
       }
     }
     ```
     On Windows use `python` instead of `python3` if `python3` is not on PATH.
5. Verify: run `python3 <SKILL>/scripts/lessons_match.py --test "<a prompt>"` from the project root, and pipe a
   bad command into `guard.py` (see its docstring). Report both outputs.

## Mode 2: record a mistake (default, every time)

When the user points out a mistake, or you catch your own, record it **in the same session, unasked**:

1. **Worth recording?** Only if it cost rework, a wrong answer or bad data, and could recur. Skip typos, a wrong
   path fixed in the next call, and anything a linter, test or existing hook already catches.
2. **Can a script catch it?** (a command pattern, a file that must not be read or edited) → add a rule to
   `.claude/guard-rules.json`. Test it: pipe a bad call and a good call into `guard.py`; the bad one must exit 2,
   the good one 0. The message must say what to do instead.
3. **Already recorded?** Search lessons.md and MISTAKES.md. If found, add today's date to that line
   (`05-12, 21-11-26: ...`). At three dates, move a lessons line into MISTAKES.md (drop its tags).
4. **Otherwise** add one line to `.claude/lessons.md` under the best heading:
   `- DD-MM-YY: rule (what went wrong, a few words) [kw: ...] [path: ...] [cmd: ...]`
   - Write the rule as the check to do next time, not the story: "Before X, read Y".
   - Pick `kw` words the **user** would type for that kind of task, not words from the fix. Phrases and `word!`
     score 2 (fire alone); plain words score 1 (need two). `!` only on words that nearly always mean this lesson.
   - Add `path` when the lesson is about certain files, `cmd` when it is about certain commands (SQL, deploys).
   - Run `--test` with a realistic prompt; it must fire. Run it with an unrelated prompt; it must not.
5. Only if it truly applies to almost every task, put it in MISTAKES.md instead. Keep MISTAKES.md under ~25
   bullets; archive old ones to `.claude/MISTAKES.archive-<date>.md`.
6. Tell the user in one line where you recorded it.

## Mode 3: review (`/deja-vu review`)

- Run `python <SKILL>/scripts/lessons_report.py` from the project root. Lessons repeated after they first fired: rewrite them or make them guard rules. Lessons that never fired in weeks: fix their keywords or delete them.
  Lessons that fire on most prompts: their keywords are too broad.
- Lessons with three or more dates: promote.
- MISTAKES.md bullets a guard rule could catch: convert, then delete the bullet.
- CLAUDE.md lines Claude could infer from the code: propose removing them.
