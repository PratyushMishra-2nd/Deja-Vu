# <Project> — Claude Code instructions

<!-- Keep this file a short router. Facts Claude can infer from the code don't belong here.
     Every line should be something Claude got wrong, or would get wrong, without it. -->

<One paragraph: what the repos/folders are, their stacks, and the one or two build quirks that bite.>

Repo-specific rules live in `<repo-a>/CLAUDE.md` and `<repo-b>/CLAUDE.md`. Read the matching file before
changing a repo. Before <push / deploy / migration>, load the `<project>-gates` skill; never run gates from memory.

## Past mistakes (standing rule)

When the user points out a mistake or you catch one of your own, record it in the same session, without being
asked: in `.claude/lessons.md` with keywords (a hook adds matching lessons to each prompt), or in `MISTAKES.md`
if it applies to almost every task. `MISTAKES.md` says how. Its contents load below; follow them every session.

Enforce before you write: if a mistake can be caught mechanically (a command pattern, a file path), add a rule to
`.claude/guard-rules.json` instead of a `MISTAKES.md` line. Test it against the bad case and a good case, and keep
its message saying what to do instead. A written rule is only for judgment calls no script can see.

@MISTAKES.md

**Code map (optional, from `/deja-vu map`):** `.claude/maps/` maps each feature → files → API → handler →
tables. Grep it, never read it whole; confirm a link in the code. Pass this to subagents that trace code.

## Naming seams
<!-- Modules named differently across layers. Claude will search one name and miss the other. -->
- **<UI name>** in the frontend is **<backend name>** in the backend and database. Search both.

## Shared helpers
Never re-implement a shared helper (dates, money, CSV, modals). If one falls short, extend it.
The lists are in each repo's `CLAUDE.md`.

## Never do
- <Things that are expensive to undo: commit generated folders, touch prod without the user's go, ...>
