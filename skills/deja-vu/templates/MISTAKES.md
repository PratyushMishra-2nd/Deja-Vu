# Agent mistakes on this project

Rules for almost every task, or ones that failed three times. Loaded every session. Narrower lessons live in
`.deja-vu/lessons.md`; record new mistakes the way the `deja-vu` skill says. Format: `- DD-MM-YY: rule (what
went wrong)`, a repeat adds its date (`05-12, 21-11-26: ...`). Keep under ~25 bullets.

## Check before you tell the user something
- DD-MM-YY: Trace the whole code path before explaining what a screen shows; start from the route's component, not a class comment (explained the wrong renderer).
- DD-MM-YY: Before calling a field, table or endpoint missing, grep the schema, the entity's fields and existing controllers (claimed a column didn't exist).

## Agents and process
- DD-MM-YY: Before briefing a discovery agent, list what is already established; delegate only the gaps (agent re-did known work).
- DD-MM-YY: After removing anything, search to confirm it is gone and diff the removal against intent.

## Talking to the user
- DD-MM-YY: A short "yes / do it" after a proposal is approval to build; never ship with an asked feature unbuilt without saying so.
