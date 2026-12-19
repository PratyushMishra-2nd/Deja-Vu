# Agent mistakes on this project

Loaded every session (by the Déjà Vu session-start hook, or an `@MISTAKES.md` import in CLAUDE.md / GEMINI.md). Only rules that apply to almost any task,
or that have failed three times, live here. Narrower lessons live in `.deja-vu/lessons.md`; a hook adds the ones
matching each prompt, file or command.

How to record (do it the same session the user points a mistake out or you catch one, without being asked):
- Record only mistakes that cost rework, a wrong answer or bad data, and could recur. Skip one-off slips and
  anything a linter, test or existing hook already catches.
- Default: a new line in `.deja-vu/lessons.md` with keywords. Here only if it applies to almost every task.
- A repeat adds its date to the existing bullet. A lessons line that reaches three dates moves here.
- If a script can catch it (a command pattern, a protected file), add a rule to `.deja-vu/guard-rules.json`
  instead, test it against a bad and a good case, and keep its message saying what to do instead.
- Format: one line, `DD-MM-YY: rule (what went wrong, a few words)`, newest first. Keep under ~25 bullets;
  move stale ones to an archive file.

## Check before you tell the user something
- DD-MM-YY: Trace the whole code path before explaining what a screen shows; start from the route's component, not a class comment (explained the wrong renderer).
- DD-MM-YY: Before calling a field, table or endpoint missing, grep the schema, the entity's fields and existing controllers (claimed a column didn't exist).

## Agents and process
- DD-MM-YY: Before briefing a discovery agent, list what is already established; delegate only the gaps (agent re-did known work).
- DD-MM-YY: After removing anything, search to confirm it is gone and diff the removal against intent.

## Talking to the user
- DD-MM-YY: A short "yes / do it" after a proposal is approval to build; never ship with an asked feature unbuilt without saying so.
