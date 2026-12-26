<div align="center">

# Déjà Vu

### *"Wait… I've made this mistake before."*

**Your AI coding agent remembers your corrections, recalls them when they're relevant, and can't repeat the ones you've blocked.**

Claude Code · Codex · Gemini CLI · Antigravity · Cursor / Grok Build · GitHub Copilot · Devin · Cline · OpenCode

[![Agents](https://img.shields.io/badge/agents-9%20(1%20verified%20live)-8a63d2?style=flat-square)](#works-with)
[![AGENTS.md](https://img.shields.io/badge/AGENTS.md-ready-black?style=flat-square)](#works-with)
[![tests](https://github.com/PratyushMishra-2nd/Deja-Vu/actions/workflows/test.yml/badge.svg)](https://github.com/PratyushMishra-2nd/Deja-Vu/actions/workflows/test.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776ab?style=flat-square)](#install)
[![Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen?style=flat-square)](#install)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue?style=flat-square)](LICENSE)

</div>

---

## The problem

You correct your agent. It says *"You're right!"* Next session, it makes the same mistake again.

So you add the correction to `AGENTS.md` / `CLAUDE.md` / `.cursorrules`. Then another one, and another. Three months later:

- the file is 400 lines of *"NEVER do X"*
- every line is loaded on **every prompt**, so you pay for it in tokens
- 95% of those lines have nothing to do with the task at hand
- the rules that matter get lost in the noise, and the agent makes the mistake anyway

And if you switch agents, you start over.

## The fix

Déjà Vu sorts your project's memory into **four tiers**, by how often a rule applies:

```
                    ┌─────────────────────────────────────────────┐
   every session    │  AGENTS.md        short router              │
                    ├─────────────────────────────────────────────┤
   every session    │  MISTAKES.md      ≤ 25 rules for any task   │  ▲ promoted after 3 repeats
                    ├─────────────────────────────────────────────┤  │
   only on a match  │  lessons.md       unlimited narrow lessons  │  │
                    ├─────────────────────────────────────────────┤
   every tool call  │  guard-rules.json blocked before it runs    │  ◀ anything a script can catch
                    └─────────────────────────────────────────────┘
```

The always-loaded part stays small, the lessons file can grow without limit, and the rules a script can check
are enforced on every call instead of left to memory. The memory is plain files in your repo (`AGENTS.md`,
`MISTAKES.md`, `.deja-vu/`), so **every agent on your team shares the same lessons**, and switching agents
loses nothing.

> Grown out of daily use on a production multi-repo app: **52 tagged lessons**, while the always-loaded
> `MISTAKES.md` stayed at **16 bullets**. Real numbers [below](#measured).

## "Can't my agent just remember it?"

Built-in memory (`CLAUDE.md`, auto memory, rules files) writes the note down. Déjà Vu makes sure the note
**stops the mistake**.

| | Built-in memory | Déjà Vu |
|---|---|---|
| When a rule appears | every session; path-scoped rules (Claude `.claude/rules`, Cursor globs) when a matching file is opened | when your prompt, a file **or a command** matches |
| 100 rules | 100 rules on every prompt, unless you hand-scope them by path | ~5 relevant ones at a time |
| Enforcement | permission deny-lists block exact commands (e.g. Claude `permissions.deny`) | the same, plus checks a pattern can't do: push after an unchecked step, committing conflict markers, force-push while *on* main |
| Does the rule work? | no way to know | reports lessons repeated after they first fired, so they get rewritten or turned into blocks |
| Renamed files | stale notes quietly mislead | stale-rule checker flags them |
| Who has it | you, on one machine, one agent | the whole team, any agent, in the repo |

A handful of corrections? Built-in memory is enough. Dozens of lessons, mistakes that keep coming back
despite the note, a team, or more than one agent? That's what this is for. It doesn't replace memory, it keeps
memory short: the router file still loads every session.

---

## What it looks like

**You type:**

```
why is the orders page so slow?
```

**Your agent quietly receives:**

```
Past mistakes on this project that match this request (from .deja-vu/lessons.md); apply them:
- 27-11-26: Measure before naming where time goes: time the request at two data sizes and
  run EXPLAIN ANALYZE (blamed the wrong query).
- 17-12-26: Before calling an API "slow only on first load", read the cache's expiry; it
  expired every 30 min, so users hit the slow path all day.
```

**The agent tries:**

```bash
git push --force origin main
```

**Déjà Vu blocks it:**

```
Do not force-push main/master/production. Rebase and push normally, or ask the user.
```

**You correct the agent:**

```
no, that column exists, it's on the entity as `isActive`
```

**The agent, without being asked:**

```
Recorded in .deja-vu/lessons.md:
- 19-12-26: Before calling a field missing, grep the entity's fields and the schema
  (said `is_active` didn't exist). [kw: missing!, doesn't exist, no column] [path: *entity*]
Tested: fires on "is there a status column?", silent on "add a button".
```

---

## Works with

One engine, with a thin adapter for each agent's hook format.

| Agent | Verified live | Skill | Recall on prompt | Recall after file / command | Blocks bad calls | MISTAKES + map check at start |
|---|:-:|:-:|:-:|:-:|:-:|:-:|
| **Claude Code** | ✅ daily use | ✅ | ✅ | ✅ | ✅ | ✅ |
| **OpenAI Codex** | not yet | ✅ | 🔧 | 🔧 | 🔧 | 🔧 |
| **Gemini CLI** | not yet | ✅ | 🔧 | 🔧 | 🔧 | 🔧 |
| **Antigravity CLI** | not yet | ✅ | 🔧 | ➖ ¹ | 🔧 | 🔧 |
| **Cursor / Grok Build** | not yet | ✅ | 📋 ² | 🔧 | 🔧 | 🔧 |
| **GitHub Copilot** | not yet | ✅ | 📋 ² | 🔧 | 🔧 | 🔧 |
| **Devin** | not yet | ✅ | 🔧 | 🔧 | 🔧 | 🔧 |
| **Cline · OpenCode** | n/a | ✅ | 📋 | 📋 | 📋 | 📋 |
| **Aider** | n/a | ➖ | instruction files only ³ | | | |

✅ automatic via hooks, used daily · 🔧 automatic via hooks, built and tested against the agent's documented hook
format but not yet confirmed inside the real agent · 📋 instructions only: `AGENTS.md` tells the agent to run
`deja_vu.py recall` / `check-cmd` itself · ➖ not available

1. Antigravity's post-tool hook can't add context; lessons still come in on the prompt.
2. These hook systems can't add context on prompt submit. The session-start line says `prompt recall: no`, and
   `AGENTS.md` tells the agent to run `recall` itself in that case.
3. Add `AGENTS.md`, `MISTAKES.md` and `.deja-vu/lessons.md` to `read:` in `.aider.conf.yml`.

> Used one of the 🔧 agents? [Tell us whether it worked](https://github.com/PratyushMishra-2nd/Deja-Vu/issues);
> each adapter is ~20 lines in [`hook.py`](skills/deja-vu/scripts/hook.py).

## Measured

Everything here is reproducible: `python bench/run_bench.py`. The probe sets are written by the author, so read
them as "this is how the matcher behaves on these cases", not as an independent benchmark. Add cases; each is one line.

**Real project, 6 days, 21 sessions** (aggregate counts from the project this grew out of; no content published):

| | |
|---|---:|
| Tagged lessons | 52 |
| Tokens if all 52 were always loaded (tags included; ~2,000 without, estimated) | ~3,540 |
| Tokens per actual injection (median) | **56** |
| Injections | 110 |
| …triggered by a file or command the prompt never mentioned | **29%** (29 of 110) |
| Lessons that fired at least once | 36 of 52 |

**Retrieval quality** (`bench/retrieval_cases.py`: 24 lessons, 81 probes):

| Probe set | Probes | Recall | False hits |
|---|---:|---:|---:|
| Wording close to the keywords | 24 | 100% | 0 |
| **Paraphrases** ("takes forever" for "slow") | 24 | **0%** | 0 |
| Unrelated tasks | 12 | n/a | 0 |
| Unrelated, but sharing everyday words ("the CI pipeline **failed**", "**rename** the file") | 8 | n/a | **5** |
| File paths | 8 | 100% | 0 |
| Shell commands | 5 | 100% | 0 |

Those two bold rows are the honest limits of keyword matching: it is cheap and predictable, but it does not
understand meaning, so it misses paraphrases and sometimes fires on a shared everyday word (a stray lesson costs
~46 tokens and is shown once per session). Keywords match whole words plus simple endings (`price` ↔ `prices`,
not `import` ↔ `important`). Two mitigations for misses, both opt-in:
- **The learning loop.** When a lesson existed but didn't fire, the agent adds *your* words from that prompt
  to its keywords (`recall --explain` shows near-misses). Vocabulary converges on how you actually talk.
- **The lesson index** (`{"lesson_index": true}` in `.deja-vu/config.json`). One short line per lesson at session
  start, so the model can spot relevant lessons by meaning. Costs ~20 tokens per lesson, once per session.

**Token cost** (same 24 lessons):

| | Tokens |
|---|---:|
| All lessons pasted into the instruction file (no tags), in context all session | 530 |
| Déjà Vu's own fixed cost per session (its AGENTS.md sections, MISTAKES.md header, hooks line, skill description) | ~675 |
| Per injection, when a lesson matches | ~46 |

So Déjà Vu is **not** cheaper for a small lesson set: break-even is around 30 lessons. Above that, the
always-loaded file keeps growing while Déjà Vu stays at its fixed cost plus the ≤5 lessons that match. (Prompt
caching makes static text cheaper than raw counts, which moves the break-even up.) The bigger reason to use it is
the guard and the mid-task recall, not the tokens.

**Guard** (`tests/guard_cases.py`): **369 cases**, 194 that must block and 175 look-alikes that must not,
about half of them written by red-team agents trying to break it (`bash -c`, `eval`, `pwsh -Command`, `$(…)`,
heredocs, `\` line continuations, subshells, `HEAD:main` refspecs, `HUSKY=0`, `.env.local`, git aliases, and
false-block traps like `git commit -m "add .env to gitignore"` or `cp .env.example .env`): **0 missed, 0 false
blocks.** Pathological 10–100 KB inputs evaluate in milliseconds.

**Latency:** ~100 ms per hook call on a Windows laptop (a tool call runs a pre and a post hook), of which ~45 ms
is Python starting up; the guard logic itself takes ~0.1–0.2 ms.

## What the guard is, and isn't

The guard stops an agent's **accidents**: the force-push, the `--no-verify`, the `cat .env` it reaches for
while trying to be helpful. It is **not a security sandbox** against an agent (or person) deliberately
trying to get around it. Known gaps, kept as tests so they stay documented
([`KNOWN_GAPS`](tests/guard_cases.py)):

- a script that runs the dangerous command internally (`./deploy.sh` that force-pushes, `python -c "os.system(…)"`)
- commands built at runtime (`CMD="git push -f origin main"; $CMD`, base64 piped to `sh`, `cat $(echo .env)`)
- a custom rule on what a command is *given*, when that arrives through a file or a pipe (`psql -f drop.sql`,
  `cat drop.sql | psql`)
- look-alike Unicode, reading a secret through a symlink, hand-editing `.git/config`
- repo state is read *before* the command runs, so `git checkout -b x && git push -f` run from `main` is
  blocked (it errs on the side of blocking)
- anything outside the shell and file tools the agent's hooks report

For real isolation, use your agent's sandbox and permission settings, and branch protection on the server.

Failure behaviour: if a hook crashes, it **fails open** by default, so a bug in Déjà Vu never stops your agent.
It is never silent, though. The error goes to `.deja-vu/logs/errors.log`, the next session starts with a
warning, and `deja_vu.py doctor` reports it. Set `{"fail_closed": true}` in `.deja-vu/config.json` (or
`DEJA_VU_FAIL_CLOSED=1`) to block calls when the guard itself fails.

## Subagents in Claude Code

Claude Code's built-in Explore and Plan agents [start without `CLAUDE.md`](https://code.claude.com/docs/en/sub-agents),
so they don't get the router or `MISTAKES.md`. Checked live with an Explore agent (Claude Code 2.1.355):

| Inside an Explore agent | |
|---|:-:|
| Guard blocks a bad command | ✅ |
| Lessons for a file it reads | ✅ |
| `AGENTS.md` router and `MISTAKES.md` | ➖ |

The `AGENTS.md` template therefore tells the main agent to copy the rules that matter into the subagent's brief.
One more limit: "once per session" counts subagents too, so a lesson shown to a subagent isn't shown again to the
main agent in that session.

## Tested how

- **241 automated tests** ([`tests/`](tests/)), run by CI on Linux, macOS and Windows with Python 3.10 and 3.13:
  the 369-case guard matrix, pathological-input timing, lesson scoring, session state under parallel writers, garbage hook input, every agent adapter's input and
  output format, the installer (keeps your settings, idempotent, never deletes your edits), code-map staleness,
  the stale-rule checker, the CLI.
- **Adapters** are verified against payloads in each agent's documented format. Live use: Claude Code (the
  hook format the original setup has run on daily); the others are not yet confirmed inside the real agent.
  [Report a mismatch](https://github.com/PratyushMishra-2nd/Deja-Vu/issues). Each adapter is ~20 lines in
  [`hook.py`](skills/deja-vu/scripts/hook.py).

---

## Install

**Any agent: the installer** (recommended outside Claude Code)

```bash
git clone https://github.com/PratyushMishra-2nd/Deja-Vu.git
cd your-project
python ../Deja-Vu/install.py --agent codex            # or claude, gemini, antigravity, cursor, copilot, devin, cline, opencode
python ../Deja-Vu/install.py --agent all --scope user # every agent, all your projects
```

It copies the skill into the agent's skills folder (`.agents/skills/` for most, `.claude/skills/` for Claude),
and **merges** the hooks into that agent's config. Existing settings are kept and backed up, re-running replaces
only Déjà Vu's own entries, and per-machine files (`.deja-vu/logs/`, `.deja-vu/backups/`, `*.bak-*`) are added to
`.gitignore`. `--dry-run` shows what would change.

**Teams:** commit `AGENTS.md`, `MISTAKES.md`, `.deja-vu/` and the skill folder. Claude's hook config
(`.claude/settings.json`) uses `$CLAUDE_PROJECT_DIR` and is safe to commit. The other agents' hook configs hold
paths on your machine, so each teammate runs the installer once.

**Claude Code: as a plugin**

```
/plugin marketplace add PratyushMishra-2nd/Deja-Vu
/plugin install deja-vu@deja-vu
```

**Agent Plugins clients.** The repo root is also an [Agent Plugins](https://agent-plugins.org) package
(`plugin.json` + `hooks.json` + `skills/`), so clients that support the standard can install it as a plugin.
That route runs `python3` directly, so on Windows it needs a real `python3` on PATH (not the Microsoft Store
stub); the Claude plugin and the installer don't have this problem.

**Then, in your agent:** say *"set up deja-vu"* (or `/deja-vu setup`; as a Claude plugin, `/deja-vu:deja-vu setup`).
Setup creates `MISTAKES.md` and `.deja-vu/` and makes `AGENTS.md` the shared router (with `CLAUDE.md` /
`GEMINI.md` importing it). **Changes to your existing instruction files are shown as a diff and made only after
you say yes**, and the originals are backed up first. Then `deja_vu.py doctor` checks the install.

**Uninstall:** delete the skill folder, remove the entries whose command runs `deja-vu/scripts/hook.py` from
your agent's hook config (or `/plugin uninstall deja-vu`), and keep or delete `MISTAKES.md` and `.deja-vu/`
(they're plain notes). Don't install both the plugin and the installer's Claude hooks: every hook would run twice.

> Python 3.10+, standard library only. No server, no network calls, nothing leaves your machine.

---

## Features

### 🧠 Context-aware recall
Each lesson is **one line with tags**:

```markdown
- 05-12-26: Before deduping by phone, compare the vehicle too; one phone can own several cars. [kw: duplicate!, dedupe!, same phone] [path: *customer*] [cmd: delete from]
```

| Tag | Fires when… |
|---|---|
| `[kw: …]` | your **prompt** matches |
| `[path: …]` | the agent **reads or edits** a matching file |
| `[cmd: …]` | the agent **runs** a matching shell command |

Path and command tags catch work your prompt never mentioned. Phrases and `word!` count double, so everyday
words like *"fix"* or *"save"* don't flood the context. Each lesson appears **once per session**, and the list
resets after the session is cleared or compacted.

### 🛡️ Hard guardrails
Out of the box, Déjà Vu blocks:

- ❌ skipping git hooks: `--no-verify`, `commit -n`, `HUSKY=0`, `core.hooksPath` tricks, deleting `.git/hooks/*`
- ❌ force-pushing or deleting `main` / `master` / `production`, including a bare `git push -f` while on main
- ❌ `git stash` except `list`/`show`/`apply` (the stash stack is **shared across worktrees and parallel sessions**, so one session's pop can take another's work)
- ❌ reading secrets: `.env`, `.env.local`, `.env.production`, `.envrc` (not `.env.example`), with a file tool or `cat`/`grep`/`source`
- ❌ **weakening its own rules**: an agent can add guard rules but not remove or disable them
- ❌ **pushing after an unchecked step**: `npm test; git push` or `build | tee log && git push` push even when the build fails. Only `&&` chains pass
- ❌ **committing conflict markers**: `git commit` / `rebase --continue` is blocked while staged or unmerged files still hold `<<<<<<<`
- ❌ **`git worktree remove` on a worktree with links inside**: on Windows it follows a `node_modules` junction and empties the real folder

Commands are parsed the way a shell would (quotes, heredocs, `bash -c`, `$(…)`, pipes, subshells, `sudo`/`env`
wrappers, PowerShell quoting), and the built-in rules read the actual arguments. So a commit message that
*mentions* `--no-verify` or `.env` isn't mistaken for *using* it, and `docker --env-file .env` is fine because
it doesn't print the file. Custom `pattern` rules match each simple command with quoted text masked,
unless the rule sets `"quoted": true` (for SQL in `psql -c "..."` or
`psql <<EOF`, say). Custom `path` rules match file tools and the file operands of reading commands. A broken rule in
`guard-rules.json` is skipped and reported by `doctor`; the rest keep working.

Add your own rules in `.deja-vu/guard-rules.json`, with no code to write:

```json
[
  { "tool": "Bash", "pattern": "prisma\\s+migrate\\s+reset", "message": "Never reset the DB. Write a new migration." },
  { "tool": "Bash", "pattern": "^psql\\b.*\\bdrop\\s+table\\b", "quoted": true, "message": "Never drop tables by hand. Write a migration." },
  { "tool": "Read|Edit|Write|Grep", "path": "*/start-dev.sh", "message": "This file holds API keys. Run it, don't read it." },
  { "disable": "git-stash" }
]
```

Every block message tells the agent **what to do instead**, so it can correct course without asking you.

### ♻️ Self-maintaining
- **Records its own mistakes** the same session you point them out, unprompted
- **Promotes** a lesson to `MISTAKES.md` after 3 repeats
- **Converts** prose rules to guard rules as soon as a script can catch them
- **Tests every lesson** before saving it: it must fire on a realistic prompt and stay silent on an unrelated one
- **Flags lessons repeated after they first fired**: a hint that the wording isn't working (by date, not proof per session), so it gets rewritten or becomes a guard rule
- **Catches stale rules**: scans every `backticked` path and function name in your memory files against the code, so a rule pointing at a renamed file doesn't silently mislead the agent
- **Backs up** memory files before any restructure, so no hard-won wording is lost in a cleanup

### 🗺️ Code maps (optional)
During setup Déjà Vu asks: *want a feature map?* Say yes, and the agent goes through your codebase once and writes
`.deja-vu/maps/feature-map.md`, a grep-able index of every entry point:

```
Create invoice | /invoices/new | src/pages/InvoiceForm.tsx | POST /api/invoices | InvoiceController.create | InvoiceService.create | W invoices, invoice_lines
```

From then on, *"why is the invoice total wrong?"* starts with one grep instead of ten minutes of rediscovery,
and sub-agents get the map too. It also records **who writes each table** and **naming seams** (when the UI's
"Clients" is the database's `customers`).

Maps go stale, so each one stores the commit it was built from. At session start a hook checks it:

```
Code maps are out of date:
- .deja-vu/maps/feature-map.md (.): 12 commits behind; changed since: src/billing/tax.ts, src/pages/InvoiceForm.tsx
```

The agent confirms those rows in the code before trusting them, and updates them when it works in that area.
There's no regex generator to maintain, and it works with any language.

---

## Commands

| You say | The agent does |
|---|---|
| *"set up deja-vu"* | adds Déjà Vu to the current project, and offers to build a code map |
| *"that's wrong, X actually does Y"* | records a lesson, tests it, tells you where it went |
| *"never run `X` again"* | adds a guard rule, tests it against a bad and a good command |
| *"deja-vu review"* | runs the lessons report and stale-rule checker, prunes, promotes, slims `AGENTS.md` |
| *"deja-vu map"* | builds or refreshes the feature map |

The same engine works from any shell:

```bash
DV="python .agents/skills/deja-vu/scripts/deja_vu.py"   # .claude/skills/... for Claude installs
$DV recall "why is the dashboard slow"       # lessons for a task
$DV recall --path src/import/csvImporter.ts  # lessons for a file
$DV check-cmd "git push -f origin main"      # BLOCKED: … (exit 2)
$DV maps                                     # is the code map stale?
$DV report                                   # which lessons fire, never fire, or fail anyway
$DV stale                                    # memory rules naming files/functions that are gone
$DV recall --explain "the page takes forever" # keyword hits and near-misses, for tuning
$DV doctor                                   # self-test: guard works, hooks wired, recent errors
```

Settings live in `.deja-vu/config.json` (all optional): `{"fail_closed": false, "lesson_index": false}`.
`recall --explain` doesn't count as an injection in the logs, so use it when testing lessons.

---

## Writing lessons that actually fire

| ✅ Do | ❌ Don't |
|---|---|
| Write the **check**: *"Before calling a column missing, grep the entity"* | Write the story: *"I said the column was missing but…"* |
| Put the **cost** in brackets: *"(blamed the wrong query)"* | Leave out why it mattered |
| Use keywords **you'd type**: `slow!`, `takes long` | Use words from the fix: `n+1`, `fetch join` |
| Record **expensive** mistakes: rework, wrong answers, bad data | Record typos and anything a linter catches |

---

## How it works

```
                     ┌────────── hook.py <agent> ──────────┐
agent hook event ──▶ │ adapter: agent JSON → neutral event │
                     │ engine:  lessons · guard · maps     │ ──▶ adapter: neutral → agent JSON
                     └─────────────────────────────────────┘

prompt submitted ──▶ top 5 matching lessons            → context
file read/edited ──▶ lessons for that file / command   → context
before a tool    ──▶ guard rules + repo checks         → block with "do this instead"
session start    ──▶ "hooks active" line + MISTAKES.md + "map is N commits behind"
no hooks?        ──▶ deja_vu.py CLI, which AGENTS.md tells the agent to run
```

A handful of small Python scripts, standard library only. Read them in
[`skills/deja-vu/scripts/`](skills/deja-vu/scripts/).

---

<div align="center">

**Your agent gets one mistake. After that, it's déjà vu.**

MIT © Pratyush Mishra · Contributions welcome, especially adapter fixes for agents we can't test daily

</div>
