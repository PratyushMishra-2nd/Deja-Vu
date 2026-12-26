---
name: deja-vu
description: Project memory for coding agents that recalls past mistakes only when relevant and blocks the ones a script can catch. Use to set up or review lessons/mistakes/memory or a code map ("set up deja-vu", /deja-vu), when the user says "remember this", "don't do that again" or points out a mistake on a project with .deja-vu/, or to record one.
---

# Déjà Vu

Agents forget corrections between sessions, and a long instruction file full of past corrections costs tokens
on every prompt while most lines are irrelevant. Déjà Vu splits project memory into tiers by how often a rule
applies. It works with any agent that reads `AGENTS.md`; agents with hooks get automatic recall and blocking.

| Tier | File | Loaded when | Holds |
|---|---|---|---|
| Router | `AGENTS.md` (+ one per repo/module; `CLAUDE.md`/`GEMINI.md` import it) | every session | what the repos are, where rules live |
| Always | `MISTAKES.md` | every session (session-start hook, or `@import`) | ≤25 rules for almost any task, or failed 3× |
| Scoped | `<skills dir>/<area>/mistakes.md` | when that skill loads | mistakes about one area (UI, billing, deploys) |
| Matched | `.deja-vu/lessons.md` | when a hook matches prompt keywords, a file path or a command | narrow lessons |
| Enforced | `.deja-vu/guard-rules.json` | every tool call, by a blocking hook | anything a regex, path glob or repo check can catch |
| Map | `.deja-vu/maps/*.md` (optional) | grepped on demand; a hook flags when stale | feature → files → API → handler → tables |

A rule moves **up** to MISTAKES.md as it repeats (three dates) and **down** to the guard as soon as a script
can see it. Prose is the last resort.

`<SKILL>` below means this skill's folder; `<DV>` means `python <SKILL>/scripts/deja_vu.py`. In files you write
for the project (AGENTS.md), use the real path relative to the project root (for example
`python .agents/skills/deja-vu/scripts/deja_vu.py`). For plugin installs the skill lives in a versioned cache
folder that changes on upgrade: write `python <that path>` only in your own context, never into project files.

**Are hooks running?** At session start, working hooks add one line: `Déjà Vu hooks active (prompt recall:
yes|no, command guard: yes|no)`. No such line → no hooks: follow "Agents without hooks" below. `prompt recall:
no` (Cursor, Copilot) → run the prompt `recall` step yourself before each task.

## Always: back up before editing memory files

Before you restructure, trim or dedupe AGENTS.md, CLAUDE.md, MISTAKES.md, lessons.md or a map (anything beyond
adding or dating one line), copy it to `.deja-vu/backups/<name>.bak-<YYYY-MM-DD>-<reason>.md` first.

## Mode 1: set up a project (`deja-vu setup`)

1. Read the project's existing instruction files first (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.cursor/rules`,
   `.github/copilot-instructions.md`, per-repo ones). Do not overwrite anything.
2. Create `.deja-vu/` and copy from `<SKILL>/templates/`, skipping files that exist:
   `MISTAKES.md` → project root; `lessons.md` and `guard-rules.json` → `.deja-vu/`.
   Delete the templates' example bullets (dated `DD-MM-YY`) and example guard rules, and say so.
3. Instruction files. `AGENTS.md` is the shared router. New files you may create directly; **changes to the
   user's existing files are a proposal: show the diff and apply only after the user says yes.**
   - No `AGENTS.md`: create it from `templates/AGENTS.md`, filling placeholders from the code and `<DV>` with
     the skill's real project-relative path.
   - Existing `AGENTS.md`: propose adding the "Past mistakes" and "Déjà Vu without hooks" sections.
   - Claude Code needs `CLAUDE.md` to import it (`templates/CLAUDE.md`: `@AGENTS.md`, `@MISTAKES.md`); Gemini CLI
     needs `templates/GEMINI.md`. If `CLAUDE.md` has real content, propose adding the two import lines at its
     top, or moving its project rules into `AGENTS.md`. Other agents read `AGENTS.md` directly.
   - Optionally propose moving "don't do X" lines from the instruction files into MISTAKES.md / lessons.md
     (with keywords), and lines a script could enforce into guard rules, so the router stays short.
   - Back up every existing file before an approved change.
4. Hooks: run `python <SKILL>/scripts/install.py --agent <your agent> --project <project root>`
   (`claude`, `codex`, `gemini`, `antigravity`, `cursor`, `copilot`, `devin`; `--agent all` if the user
   uses several). It also adds `.deja-vu/logs/`, `.deja-vu/backups/` and `*.bak-20*` to `.gitignore`.
   Skip this if Déjà Vu was installed as a plugin (hooks are already active), but add those `.gitignore`
   lines yourself. Some agents (Codex) ask the user to review and trust new hooks; tell the user.
5. Verify: `<DV> doctor` must show no FAIL; `<DV> check-cmd "git push -f origin main"` must print BLOCKED;
   once a lesson exists, `<DV> recall --explain "<a realistic prompt>"` must show it scoring 2 or more
   (`--explain` doesn't count as a real injection in the logs). Report the results.
6. **Offer a code map.** Ask the user one question (use your question tool if you have one): *"Want me to
   build a feature map? It links each screen/route/command to its files, API calls, handlers and database
   tables, so I find the right code faster and trace bugs end to end. It takes one pass over the code now,
   and a hook tells me when it goes stale."* If yes, run Mode 4. If no, mention `deja-vu map` for later.

## Agents without hooks (Cline, OpenCode, Aider, or hooks not installed)

If no `Déjà Vu hooks active` line appeared at session start, the hooks are not running. Do their job yourself:
- Session start: read `MISTAKES.md`; run `<DV> maps`.
- Before starting a task: `<DV> recall "<the user's request>"`; apply what it prints.
- Before editing a file: `<DV> recall --path <file>`. Before a risky command: `<DV> recall --cmd "<cmd>"`.
- Before any shell command that pushes, deletes, resets, migrates or touches secrets: `<DV> check-cmd "<cmd>"`.
  If it prints BLOCKED, don't run it; follow the message.

## Mode 2: record a mistake (default, every time)

When the user points out a mistake, record it **in the same session, unasked**. A mistake you catch yourself
counts only if the user saw its cost (rework they asked for, a wrong answer they relied on); record at most two
of those per session, and never failed tests or wrong guesses you fixed on the spot.

1. **Worth recording?** Only if it cost rework, a wrong answer or bad data, and could recur. Skip typos, a wrong
   path fixed in the next call, and anything a linter, test or existing hook already catches.
2. **Can a script catch it?** (a command pattern, a file that must not be read or edited) → add a rule to
   `.deja-vu/guard-rules.json`: `{"tool": "Bash", "pattern": "<regex>", "message": "<what to do instead>"}` or
   `{"tool": "Read|Edit|Write|Grep", "path": "<glob>", "message": "..."}`. Patterns skip quoted text; add
   `"quoted": true` to match inside quotes and heredocs (SQL in `psql -c "..."`), and anchor on the program.
   Test with `<DV> check-cmd` / `check-path`: the bad case must print BLOCKED, a good case `ok`. You can add rules with your edit tool;
   the guard blocks removing or disabling one. Only the user does that.
3. **Already recorded?** Search lessons.md, MISTAKES.md and any scoped `mistakes.md`. If found, add today's date
   to that line (`05-12, 21-11-26: ...`). At three dates, move a lessons line into MISTAKES.md (drop its tags).
   **If it existed but didn't fire** (it never appeared in your context for that task), the keywords missed how
   the user actually talks: run `<DV> recall --explain "<the user's prompt>"` and add the user's own words from
   that prompt to its `kw` (a phrase from the prompt scores 2 and fires alone). Keyword matching can't catch
   paraphrases; this is how a lesson's vocabulary converges on the user's.
4. **Belongs to one area with its own skill** (UI, billing, deploys)? Put it in that skill's `mistakes.md`
   (create it, and add "Read `mistakes.md` before starting" to the skill) instead of the global files.
5. **Otherwise** add one line to `.deja-vu/lessons.md` under the best heading:
   `- DD-MM-YY: rule (what went wrong, a few words) [kw: ...] [path: ...] [cmd: ...]`
   - Write the rule as the check to do next time, not the story: "Before X, read Y".
   - Pick `kw` words the **user** would type for that kind of task, not words from the fix. Phrases and `word!`
     score 2 (fire alone); plain words score 1 (need two). `!` only on words that nearly always mean this lesson.
   - Add `path` when the lesson is about certain files, `cmd` when it is about certain commands (SQL, deploys).
   - `<DV> recall --explain "<realistic prompt>"` must show it scoring 2+; an unrelated prompt must not.
6. Only if it truly applies to almost every task, put it in MISTAKES.md instead. Keep MISTAKES.md under ~25
   bullets; archive old ones to `.deja-vu/MISTAKES.archive-<date>.md`.
7. Tell the user in one line where you recorded it.

## Mode 3: review (`deja-vu review`)

Back up first, then run both reports from the project root and act on them:
- `<DV> report`: lessons repeated **after** they first fired (the wording isn't working: rewrite them or make
  them guard rules); lessons never injected (fix keywords, or retire them); lessons injected on most prompts
  (keywords too broad).
- Paraphrase gaps: if lessons keep failing because the user words things differently, either add their phrasings
  as keywords, or turn on the lesson index (`.deja-vu/config.json`: `{"lesson_index": true}`). The index puts one
  short line per lesson in context at session start, so you can spot relevant lessons by meaning. It costs about
  20 tokens per lesson for the whole session, so suggest it only for small or paraphrase-heavy lesson sets.
- `<DV> stale`: backticked paths and identifiers in the instruction files, lessons, maps and skills that no longer
  exist in the code. Fix or delete each stale rule; real false positives go in `.deja-vu/check-memory-ignore.txt`.
- Lessons with three or more dates: promote. MISTAKES.md bullets a guard rule could catch: convert, then delete.
- Instruction-file lines the agent could infer from the code: propose removing them.
Report what you changed in a short list.

## Mode 4: code maps (`deja-vu map`)

A map is a grep-able index the agent writes once and keeps current. It replaces repeated rediscovery ("which
component renders this screen? which service writes this table?") with one grep.

**Build:**
1. Find the entry points: frontend routes / screens, API routes, CLI commands, scheduled jobs, queue consumers.
   For a big codebase, split the work by area across parallel read-only sub-agents if your agent has them;
   give each the row format below and ask for rows only. Tell the user first that a full map is one large
   read of the code (on a big repo, a large share of a session's token budget), and offer to map one area.
2. Write `.deja-vu/maps/feature-map.md` from `<SKILL>/templates/feature-map.md`: one row per entry point,
   `feature | entry | UI/entry file | API calls | handler | services | tables (W/R)`, then "Who writes each
   table", then "Naming seams". Use real paths and names; mark a guess `?`. Very large projects: one map per
   area (`.deja-vu/maps/billing.md`).
3. Set each `<!-- deja-vu-map repo=<path> commit=<sha> -->` marker to `git rev-parse --short HEAD` of that repo
   (one marker per repo for a multi-repo project).
4. Make sure `AGENTS.md` has the "Code map" line from the template.
5. Spot-check 5 random rows against the code and fix what is wrong. Run `<DV> stale --file <map>`.

**Keep current:** at session start the hook (or `<DV> maps`) lists the files changed since each marker's
commit. When you work in an area whose files changed, confirm those rows, update them, and move the marker to
the current HEAD. After a big refactor, rebuild the affected section rather than patching rows.
