---
name: deja-vu
description: Sets up and maintains a self-correcting memory for Claude Code on a project, made of a short router CLAUDE.md, an always-loaded MISTAKES.md, a lessons.md whose entries a hook injects only when the prompt, file or command matches, a guard hook that blocks mistakes a script can catch, and optional AI-written code maps that flag themselves when stale. Use when the user asks to set up lessons, mistakes or memory for Claude, a feature map or code map, says "remember this mistake", "don't do that again", "record this", or types /deja-vu. Also use whenever a mistake is pointed out on a project that has .claude/lessons.md.
---

# Déjà Vu

Claude forgets corrections between sessions, and a long CLAUDE.md full of past corrections costs tokens on
every prompt while most lines are irrelevant. Déjà Vu splits project memory into tiers, chosen by how often
the rule applies:

| Tier | File | Loaded when | Holds |
|---|---|---|---|
| Router | `CLAUDE.md` (+ one per repo/module) | every session / when working in that folder | what the repos are, where rules live, standing rules |
| Always | `MISTAKES.md` | every session (`@MISTAKES.md`) | ≤25 rules that apply to almost any task, or failed 3× |
| Scoped | `.claude/skills/<area>/mistakes.md` | when that skill loads | mistakes about one area (UI, billing, deploys) |
| Matched | `.claude/lessons.md` | when a hook matches prompt keywords, a file path or a command | narrow lessons |
| Enforced | `.claude/guard-rules.json` | every tool call, by a blocking hook | anything a regex, path glob or repo check can catch |
| Map | `.claude/maps/*.md` (optional) | grepped on demand; a hook flags when stale | feature → files → API → handler → tables |

A rule moves **up** to MISTAKES.md as it repeats (three dates) and **down** to the guard as soon as a script
can see it. Prose is the last resort.

`<SKILL>` below means the absolute path of this skill's folder (forward slashes).

## Always: back up before editing memory files

Before you restructure, trim or dedupe CLAUDE.md, MISTAKES.md, lessons.md or a map (anything beyond adding or
dating one line), copy the file to `.claude/backups/<name>.bak-<YYYY-MM-DD>-<reason>.md` first. Wording lost in
a trim is otherwise gone for good.

## Mode 1: set up a project (`/deja-vu setup`)

1. Read the project's existing `CLAUDE.md` files (root and per repo) first. Do not overwrite anything.
2. Copy templates from `<SKILL>/templates/`, skipping any file that already exists:
   - `MISTAKES.md` → `<project>/MISTAKES.md`
   - `lessons.md` → `<project>/.claude/lessons.md`
   - `guard-rules.json` → `<project>/.claude/guard-rules.json`
   Delete the templates' example bullets (dated `DD-MM-YY`) and the example guard rules, and say so.
3. If the project has no `CLAUDE.md`, start from `templates/CLAUDE.md` and fill the placeholders from the code.
   If it has one, back it up, then add only the "Past mistakes" section and the `@MISTAKES.md` import. Move
   existing "don't do X" / "past mistakes" lines out of CLAUDE.md into MISTAKES.md or lessons.md (with
   keywords), and lines a script could enforce into guard rules, so CLAUDE.md stays a router. Show the diff.
4. Hooks:
   - **Installed as a plugin?** The hooks are already active; nothing to do.
   - **Installed as a plain skill?** Merge these into `<project>/.claude/settings.json` (never replace existing
     `hooks`). Use `python` instead of `python3` on Windows if `python3` is not on PATH.
     ```json
     {
       "hooks": {
         "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "python3 \"<SKILL>/scripts/lessons_match.py\"", "timeout": 10}]}],
         "SessionStart": [
           {"matcher": "compact|clear", "hooks": [{"type": "command", "command": "python3 \"<SKILL>/scripts/lessons_match.py\"", "timeout": 10}]},
           {"matcher": "startup", "hooks": [{"type": "command", "command": "python3 \"<SKILL>/scripts/map_check.py\"", "timeout": 10}]}
         ],
         "PostToolUse": [{"matcher": "Read|Edit|Write|Bash|PowerShell", "hooks": [{"type": "command", "command": "python3 \"<SKILL>/scripts/lessons_match.py\"", "timeout": 10}]}],
         "PreToolUse": [{"matcher": "Bash|PowerShell|Read|Edit|Write|Grep", "hooks": [{"type": "command", "command": "python3 \"<SKILL>/scripts/guard.py\"", "timeout": 10}]}]
       }
     }
     ```
5. Verify: from the project root run `python3 <SKILL>/scripts/lessons_match.py --test "<a prompt>"`, and pipe a
   bad command into `guard.py` (see its docstring). Report both outputs.
6. **Offer a code map.** Ask the user one question (use the question tool if you have one): *"Want me to build
   a feature map? It's a file that links each screen/route/command to its files, API calls, handlers and
   database tables, so I find the right code faster and trace bugs end to end. It takes one pass over the
   code now, and a hook tells me when it goes stale."* If yes, run Mode 4. If no, mention `/deja-vu map` for later.

## Mode 2: record a mistake (default, every time)

When the user points out a mistake, or you catch your own, record it **in the same session, unasked**:

1. **Worth recording?** Only if it cost rework, a wrong answer or bad data, and could recur. Skip typos, a wrong
   path fixed in the next call, and anything a linter, test or existing hook already catches.
2. **Can a script catch it?** (a command pattern, a file that must not be read or edited) → add a rule to
   `.claude/guard-rules.json`. Test it: pipe a bad call and a good call into `guard.py`; the bad one must exit 2,
   the good one 0. The message must say what to do instead. If it needs more than a regex (repo state, file
   contents), write a small check in a project hook and say so.
3. **Already recorded?** Search lessons.md, MISTAKES.md and any scoped `mistakes.md`. If found, add today's date
   to that line (`05-12, 21-11-26: ...`). At three dates, move a lessons line into MISTAKES.md (drop its tags).
4. **Belongs to one area with its own skill** (UI, billing, deploys)? Put it in that skill's `mistakes.md`
   (create it, and add "Read `mistakes.md` before starting" to the skill) instead of the global files.
5. **Otherwise** add one line to `.claude/lessons.md` under the best heading:
   `- DD-MM-YY: rule (what went wrong, a few words) [kw: ...] [path: ...] [cmd: ...]`
   - Write the rule as the check to do next time, not the story: "Before X, read Y".
   - Pick `kw` words the **user** would type for that kind of task, not words from the fix. Phrases and `word!`
     score 2 (fire alone); plain words score 1 (need two). `!` only on words that nearly always mean this lesson.
   - Add `path` when the lesson is about certain files, `cmd` when it is about certain commands (SQL, deploys).
   - Run `--test` with a realistic prompt; it must fire. Run it with an unrelated prompt; it must not.
6. Only if it truly applies to almost every task, put it in MISTAKES.md instead. Keep MISTAKES.md under ~25
   bullets; archive old ones to `.claude/MISTAKES.archive-<date>.md`.
7. Tell the user in one line where you recorded it.

## Mode 3: review (`/deja-vu review`)

Run both reports from the project root, then act on them (back up first):

- `python3 <SKILL>/scripts/lessons_report.py` shows:
  - lessons that repeated **after** they first fired: the wording is not working. Rewrite them or make them guard rules;
  - lessons never injected: fix their keywords (`--test` with prompts the user would type), or retire them;
  - lessons injected on most prompts: keywords too broad.
- `python3 <SKILL>/scripts/check_memory.py` lists backticked paths and identifiers in the memory files and maps
  that no longer exist in the code. Fix or delete each stale rule. Real false positives go in
  `.claude/check-memory-ignore.txt`.
- Lessons with three or more dates: promote. MISTAKES.md bullets a guard rule could catch: convert, then delete.
- CLAUDE.md lines Claude could infer from the code: propose removing them.
Report what you changed in a short list.

## Mode 4: code maps (`/deja-vu map`)

A map is a grep-able index Claude writes once and keeps current. It replaces repeated rediscovery ("which
component renders this screen? which service writes this table?") with one grep.

**Build:**
1. Find the entry points: frontend routes / screens, API routes, CLI commands, scheduled jobs, queue consumers.
   For a big codebase, split the work by area across parallel read-only exploration agents; give each the row
   format below and ask for rows only.
2. Write `.claude/maps/feature-map.md` from `<SKILL>/templates/feature-map.md`: one row per entry point,
   `feature | entry | UI/entry file | API calls | handler | services | tables (W/R)`, then "Who writes each
   table", then "Naming seams" (things named differently per layer). Use real paths and names; mark a guess `?`.
   Very large projects: one map per area (`.claude/maps/billing.md`).
3. Set each `<!-- deja-vu-map repo=<path> commit=<sha> -->` marker to `git rev-parse --short HEAD` of that repo
   (one marker per repo for a multi-repo project).
4. Add to the root CLAUDE.md: "**Code map:** `.claude/maps/` maps features → files → API → handlers → tables.
   Grep it, never read it whole; confirm a link in the code. Pass this to subagents that trace code."
5. Spot-check 5 random rows against the code and fix what is wrong. Run `check_memory.py --file <map>`.

**Keep current:** at session start `map_check.py` lists the files changed since each marker's commit. When you
work in an area whose files changed, confirm those rows, update them, and move the marker to the current HEAD.
After a big refactor, rebuild the affected section rather than patching rows.
