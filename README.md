<div align="center">

# Déjà Vu

### *"Wait… I've made this mistake before."*

**Claude Code remembers your corrections, recalls them when they're relevant, and can't repeat the ones you've blocked.**

[![Claude Code](https://img.shields.io/badge/Claude%20Code-plugin-d97757?style=flat-square)](https://docs.claude.com/en/docs/claude-code)
[![Python](https://img.shields.io/badge/python-3.8%2B-3776ab?style=flat-square)](#install)
[![Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen?style=flat-square)](#install)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue?style=flat-square)](LICENSE)

</div>

---

## The problem

You correct Claude. It says *"You're right!"* Next session, it makes the same mistake again.

So you add the correction to `CLAUDE.md`. Then another one, and another. Three months later:

- `CLAUDE.md` is 400 lines of *"NEVER do X"*
- every line is loaded on **every prompt**, so you pay for it in tokens
- 95% of those lines have nothing to do with the task in front of Claude
- the rules that matter get lost in the noise, and Claude makes the mistake anyway

## The fix

Déjà Vu sorts your project's memory into **four tiers**, by how often a rule applies:

```
                    ┌─────────────────────────────────────────────┐
   every session    │  CLAUDE.md        short router              │
                    ├─────────────────────────────────────────────┤
   every session    │  MISTAKES.md      ≤ 25 rules for any task   │  ▲ promoted after 3 repeats
                    ├─────────────────────────────────────────────┤  │
   only on a match  │  lessons.md       unlimited narrow lessons  │  │
                    ├─────────────────────────────────────────────┤
   every tool call  │  guard-rules.json BLOCKED. no exceptions.   │  ◀ anything a regex can catch
                    └─────────────────────────────────────────────┘
```

The always-loaded part stays small, the lessons file can grow without limit, and the rules a script can check
are enforced on every call instead of left to memory.

> Built and battle-tested on a production multi-repo app. **70+ lessons recorded**, while the always-loaded
> part stayed **under 25 lines**.

---

## What it looks like

**You type:**

```
why is the orders page so slow?
```

**Claude quietly receives:**

```
Past mistakes on this project that match this request (from .claude/lessons.md); apply them:
- 27-11-26: Measure before naming where time goes: time the request at two data sizes and
  run EXPLAIN ANALYZE (blamed the wrong query).
- 17-12-26: Before calling an API "slow only on first load", read the cache's expiry; it
  expired every 30 min, so users hit the slow path all day.
```

**Claude tries:**

```bash
git push --force origin main
```

**Déjà Vu blocks it:**

```
Do not force-push main/master/production. Rebase and push normally, or ask the user.
```

**You correct Claude:**

```
no, that column exists, it's on the entity as `isActive`
```

**Claude, without being asked:**

```
Recorded in .claude/lessons.md:
- 19-12-26: Before calling a field missing, grep the entity's fields and the schema
  (said `is_active` didn't exist). [kw: missing!, doesn't exist, no column] [path: *entity*]
Tested: fires on "is there a status column?", silent on "add a button".
```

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
| `[path: …]` | Claude **reads or edits** a matching file |
| `[cmd: …]` | Claude **runs** a matching shell command |

Path and command tags catch work your prompt never mentioned. Phrases and `word!` count double, so everyday
words like *"fix"* or *"save"* don't flood the context. Each lesson appears **once per session**, and the list
resets after `/clear` or compaction.

### 🛡️ Hard guardrails
Out of the box, Déjà Vu blocks:

- ❌ `git commit --no-verify` and `core.hooksPath` tricks to skip git hooks
- ❌ force-push to `main` / `master` / `production`
- ❌ `git stash` push/pop (the stash stack is **shared across worktrees and parallel sessions**, so one session's pop can take another's work)
- ❌ reading `.env`, whether through Read or `cat .env`
- ❌ **pushing after an unchecked step**: `npm test; git push` or `build | tee log && git push` push even when the build fails. Only `&&` chains pass
- ❌ **committing conflict markers**: `git commit` / `rebase --continue` is blocked while staged or unmerged files still hold `<<<<<<<`
- ❌ **`git worktree remove` on a worktree with links inside**: on Windows it follows a `node_modules` junction and empties the real folder

Patterns are checked per command, with quoted text and heredocs removed, so a commit message that *mentions*
`--no-verify` isn't mistaken for *using* it.

Add your own rules in JSON, with no code to write:

```json
[
  { "tool": "Bash", "pattern": "prisma\\s+migrate\\s+reset", "message": "Never reset the DB. Write a new migration." },
  { "tool": "Read|Edit|Write|Grep", "path": "*/start-dev.sh", "message": "This file holds API keys. Run it, don't read it." },
  { "disable": "git-stash" }
]
```

Every block message tells Claude **what to do instead**, so it can correct course without asking you.

### ♻️ Self-maintaining
- **Records its own mistakes** the same session you point them out, unprompted
- **Promotes** a lesson to `MISTAKES.md` after 3 repeats
- **Converts** prose rules to guard rules as soon as a script can catch them
- **Tests every lesson** before saving it: it must fire on a realistic prompt and stay silent on an unrelated one
- **Logs** every injection, so `/deja-vu review` can prune dead lessons and tighten noisy ones
- **Flags lessons that fired and failed anyway**: a lesson that keeps repeating after Claude was shown it isn't working, so it gets rewritten or becomes a guard rule
- **Catches stale rules**: `check_memory.py` scans every `backticked` path and function name in your memory files against the code, so a rule pointing at a renamed file doesn't silently mislead Claude
- **Backs up** memory files before any restructure, so no hard-won wording is lost in a cleanup

### 🗺️ Code maps (optional)
During setup Déjà Vu asks: *want a feature map?* Say yes, and Claude goes through your codebase once and writes
`.claude/maps/feature-map.md`, a grep-able index of every entry point:

```
Create invoice | /invoices/new | src/pages/InvoiceForm.tsx | POST /api/invoices | InvoiceController.create | InvoiceService.create | W invoices, invoice_lines
```

From then on, *"why is the invoice total wrong?"* starts with one grep instead of ten minutes of rediscovery,
and subagents get the map too. It also records **who writes each table** and **naming seams** (when the UI's
"Clients" is the database's `customers`).

Maps go stale, so each one stores the commit it was built from. At session start a hook checks it:

```
Code maps are out of date:
- .claude/maps/feature-map.md (.): 12 commits behind; changed since: src/billing/tax.ts, src/pages/InvoiceForm.tsx
```

Claude confirms those rows in the code before trusting them, and updates them when it works in that area.
There's no regex generator to maintain, and it works with any language. Build one any time with `/deja-vu map`.

---

## Install

**As a plugin (recommended: hooks are wired up automatically)**

```
/plugin marketplace add PratyushMishra-2nd/Deja-Vu
/plugin install deja-vu@deja-vu
```

Then, in your project:

```
/deja-vu setup
```

Setup **never overwrites** your files. It adds `MISTAKES.md`, `.claude/lessons.md` and
`.claude/guard-rules.json`, and moves the scattered "don't do X" lines out of your existing `CLAUDE.md`.

**As a plain skill.** Copy `skills/deja-vu/` into `~/.claude/skills/`, then run `/deja-vu setup`. Claude will
register the hooks in your project's `.claude/settings.json`.

> Requires Python 3.8+ on PATH. Zero dependencies. Plain Python + POSIX sh hooks, so it runs anywhere Claude Code does.

---

## Commands

| You say | Claude does |
|---|---|
| `/deja-vu setup` | adds Déjà Vu to the current project |
| *"that's wrong, X actually does Y"* | records a lesson, tests it, tells you where it went |
| *"never run `X` again"* | adds a guard rule, tests it against a bad and a good command |
| `/deja-vu review` | runs the lessons report and stale-rule checker, prunes, promotes, slims `CLAUDE.md` |
| `/deja-vu map` | builds or refreshes the feature map |

Test matching yourself:

```bash
python3 skills/deja-vu/scripts/lessons_match.py --test "why is the dashboard slow"
python3 skills/deja-vu/scripts/lessons_match.py --test-path "src/import/csvImporter.ts"
echo '{"tool_name":"Bash","tool_input":{"command":"git push -f origin main"}}' | python3 skills/deja-vu/scripts/guard.py
```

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
your prompt ───▶ UserPromptSubmit ──▶ lessons_match.py ──▶ top 5 matching lessons → context
Claude edits ──▶ PostToolUse ───────▶ lessons_match.py ──▶ lessons for that file / command
Claude acts ───▶ PreToolUse ────────▶ guard.py ─────────▶ exit 2 + "do this instead"
/clear ────────▶ SessionStart ──────▶ lessons_match.py ──▶ reset "already shown" list
new session ───▶ SessionStart ──────▶ map_check.py ──────▶ "map is N commits behind: these files changed"
/deja-vu review ─────────────────────▶ lessons_report.py + check_memory.py
```

A handful of small Python scripts, standard library only, with no server and nothing sent anywhere. Read them in
[`skills/deja-vu/scripts/`](skills/deja-vu/scripts/).

---

<div align="center">

**Claude gets one mistake. After that, it's déjà vu.**

MIT © Pratyush Mishra · Contributions welcome

</div>
