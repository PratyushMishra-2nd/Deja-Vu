# <Project>: instructions for AI coding agents

<!-- Read by Codex, Copilot, Cursor/Grok Build, Devin, Antigravity, Cline, OpenCode and others.
     Claude Code reads it through CLAUDE.md (`@AGENTS.md`), Gemini CLI through GEMINI.md.
     Keep this file a short router. Every line should be something an agent got wrong, or would get
     wrong, without it. Facts an agent can infer from the code don't belong here. -->

<One paragraph: what the repos/folders are, their stacks, and the one or two build quirks that bite.>

Repo-specific rules live in `<repo-a>/AGENTS.md` and `<repo-b>/AGENTS.md`. Read the matching file before
changing a repo.

## Past mistakes (standing rule)

`MISTAKES.md` holds the rules that apply to almost every task. Hooks load it at session start; if it is not
already in your context, read it now and follow it all session.

When the user points out a mistake or you catch one of your own, record it in the same session, without being
asked: in `.deja-vu/lessons.md` with keywords (hooks add matching lessons when they're relevant), or in
`MISTAKES.md` if it applies to almost every task. The `deja-vu` skill says how.

Enforce before you write: if a mistake can be caught mechanically (a command pattern, a file path), add a rule
to `.deja-vu/guard-rules.json` instead of a `MISTAKES.md` line. Test it against the bad case and a good case.
A written rule is only for judgment calls no script can see.

Briefing a subagent: it may start without this file or `MISTAKES.md` (Claude Code's Explore and Plan do). Copy
the rules and lessons that matter for its task into the brief.

## Déjà Vu without hooks

Working hooks add `Déjà Vu hooks active (prompt recall: yes|no, ...)` at session start. If that line is
missing, do the hooks' job yourself; if it says `prompt recall: no`, do the first step yourself.
`<DV>` is `python <path to the skill>/scripts/deja_vu.py`:
- Before starting a task: `<DV> recall "<the user's request>"` and apply what it prints.
- Before editing a file or running a risky command: `<DV> recall --path <file>` / `recall --cmd "<cmd>"`.
- Before running a shell command: `<DV> check-cmd "<cmd>"`. If it prints BLOCKED, don't run it;
  do what the message says instead. Before reading a sensitive-looking file: `<DV> check-path <file>`.
- At the start of a session: read `MISTAKES.md`, and run `<DV> maps` to see if the code map is stale.

**Code map (optional, from `deja-vu map`):** `.deja-vu/maps/` maps each feature → files → API → handler → tables.
Grep it, never read it whole; confirm a link in the code. Pass this to subagents that trace code.

## Naming seams
<!-- Modules named differently across layers. An agent will search one name and miss the other. -->
- **<UI name>** in the frontend is **<backend name>** in the backend and database. Search both.

## Shared helpers
Never re-implement a shared helper (dates, money, CSV, modals). If one falls short, extend it.

## Never do
- <Things that are expensive to undo: commit generated folders, touch prod without the user's go, ...>
