"""Labeled retrieval benchmark for lesson matching.

24 lessons written the way the skill tells users to write them, then 3 kinds of probes:
  direct     - wording close to the lesson's keywords (what a well-tagged lesson should catch)
  paraphrase - same intent, different words (where keyword matching is expected to struggle)
  negative   - unrelated tasks that must not pull in lessons
plus path and command probes for [path:] / [cmd:] tags.

Labels were written by the author before running the matcher; treat results as indicative, not a
third-party benchmark. Add cases freely: every probe is one line.
"""

LESSONS = """
- 01-01-26: Before calling an API "slow only on first load", read the cache's expiry and key. (L01) [kw: slow!, load time, first load, takes long, cache]
- 01-01-26: Measure before naming where time goes: time the request at two data sizes and run EXPLAIN ANALYZE. (L02) [kw: performance, latency!, timeout, explain analyze, slow query] [cmd: explain analyze]
- 01-01-26: Before saying what a re-upload does, read the importer's upsert key. (L03) [kw: upload, re-upload!, reupload!, import, overwrite] [path: *import*]
- 01-01-26: Every number in a data-repair proposal comes from query output, never hand-worked. (L04) [kw: repair!, backfill!, fix data, dry run, wrong totals] [cmd: delete from]
- 01-01-26: No layout-saving claims until measured in the browser before and after. (L05) [kw: layout, compact, more space, density, rows visible] [path: *.css]
- 01-01-26: Before closing records as duplicates by phone, compare the vehicle too. (L06) [kw: duplicate!, dedupe!, same phone, same customer, merge records]
- 01-01-26: Check exports, emails and PDFs before saying users never see a value. (L07) [kw: never see, not visible, hidden, nobody sees, doesn't show] [path: *export*]
- 01-01-26: Money values use the shared money helper, never parseFloat. (L08) [kw: price, amount, money!, currency!, rupee, discount] [path: *invoice*, *billing*]
- 01-01-26: Dates use the shared IST helper; never new Date() for "today". (L09) [kw: date!, timezone!, today, ist, utc, wrong day]
- 01-01-26: New endpoints call permissionService.requirePermission. (L10) [kw: endpoint, new api, controller, permission!, access control] [path: *controller*]
- 01-01-26: Mobile changes ship as an OTA update only if no native module changed. (L11) [kw: ota!, mobile release, expo update, app store] [cmd: eas update]
- 01-01-26: Migrations are forward-only; never edit an applied Flyway file. (L12) [kw: migration!, flyway!, schema change, alter table, add column] [path: *db/migration*]
- 01-01-26: Before blaming missing data for a blank PDF field, read which table the template reads. (L13) [kw: blank, empty field, pdf!, invoice print, missing value]
- 01-01-26: Count bookings with is_active, or cancelled ones inflate the total. (L14) [kw: booking count, how many bookings, open bookings, bookings!]
- 01-01-26: Dashboard counts read status columns; a bulk close must look like a system cancel. (L15) [kw: dashboard!, bulk close, cleanup!, called count, kpi]
- 01-01-26: Read the server logs at the moment of a failure, not today's tables. (L16) [kw: why did, failed!, passed, blocked, error at, logs]
- 01-01-26: Label claims about competitors' data as guesses; never design on them. (L17) [kw: competitor!, other dealers, industry, market, benchmark against]
- 01-01-26: Run the UI contrast scan before editing text that "looks grey". (L18) [kw: grey!, gray!, faded!, contrast!, hard to read]
- 01-01-26: A short "yes" after a proposal is approval to build; don't ask again. (L19) [kw: go ahead, do it, yes build, approved]
- 01-01-26: Search for every caller before deleting a function; confirm with grep after. (L20) [kw: remove!, delete function, unused, dead code, clean up code]
- 01-01-26: Webhooks must be idempotent; key on the provider's event id. (L21) [kw: webhook!, retry, duplicate event, callback, idempotent!] [path: *webhook*]
- 01-01-26: CSV exports use the shared CSV writer (quoting, BOM for Excel). (L22) [kw: csv!, excel!, export, spreadsheet, download report] [path: *export*]
- 01-01-26: Feature flags are read once per request, not per row. (L23) [kw: feature flag!, toggle, rollout, flag check]
- 01-01-26: Read origin/main, not the local checkout, before reporting what is deployed. (L24) [kw: deployed!, in production, live, released, what's on prod]
"""

# (event, text, expected lesson ids)
PROMPTS = [
    # direct
    ("prompt", "why is the orders page so slow", {"L01"}),
    ("prompt", "check the latency of the reports endpoint, it hits a timeout", {"L02"}),
    ("prompt", "what happens if they re-upload the same excel", {"L03", "L22"}),
    ("prompt", "write a backfill for the missing totals", {"L04"}),
    ("prompt", "make the table layout more compact so more rows are visible", {"L05"}),
    ("prompt", "dedupe customers with the same phone", {"L06"}),
    ("prompt", "users never see this field, right?", {"L07"}),
    ("prompt", "the discount amount is wrong on the invoice", {"L08"}),
    ("prompt", "the date shows the wrong day near midnight, timezone issue?", {"L09"}),
    ("prompt", "add a new api endpoint for vendor list", {"L10"}),
    ("prompt", "can we ship this as an ota update", {"L11"}),
    ("prompt", "add column gst_number with a flyway migration", {"L12"}),
    ("prompt", "the pdf has a blank field for battery number", {"L13"}),
    ("prompt", "how many bookings are open this month", {"L14"}),
    ("prompt", "bulk close the old calls without breaking the dashboard", {"L15"}),
    ("prompt", "why did the sync fail yesterday at 3pm", {"L16"}),
    ("prompt", "what do competitor dealers usually charge", {"L17"}),
    ("prompt", "the label text looks grey and hard to read", {"L18"}),
    ("prompt", "yes build it, go ahead", {"L19"}),
    ("prompt", "remove the unused helper functions", {"L20"}),
    ("prompt", "the payment webhook fires twice on retry", {"L21"}),
    ("prompt", "export this table to csv for excel", {"L22"}),
    ("prompt", "add a feature flag for the new checkout rollout", {"L23"}),
    ("prompt", "is the fix deployed in production yet", {"L24"}),
    # paraphrase
    ("prompt", "the page takes forever to open", {"L01"}),
    ("prompt", "this query crawls when the table is big", {"L02"}),
    ("prompt", "if they send the file again does it replace the rows", {"L03"}),
    ("prompt", "correct the bad rows in prod for march", {"L04"}),
    ("prompt", "tighten the spacing in the grid", {"L05"}),
    ("prompt", "these two contacts are the same person, merge them", {"L06"}),
    ("prompt", "is that value shown anywhere to customers", {"L07"}),
    ("prompt", "total cost is off by a few paise", {"L08"}),
    ("prompt", "yesterday's orders show up under today", {"L09"}),
    ("prompt", "expose vendors over rest", {"L10"}),
    ("prompt", "push this to phones without a store release", {"L11"}),
    ("prompt", "rename the column in the vehicles table", {"L12"}),
    ("prompt", "the printed form is missing the chassis number", {"L13"}),
    ("prompt", "number of active reservations", {"L14"}),
    ("prompt", "close 400 stale tickets in one go", {"L15"}),
    ("prompt", "the job broke last night, what happened", {"L16"}),
    ("prompt", "how do other shops price this", {"L17"}),
    ("prompt", "the font is too light", {"L18"}),
    ("prompt", "sounds good, ship it", {"L19"}),
    ("prompt", "this method has no callers, drop it", {"L20"}),
    ("prompt", "stripe sent the same event two times", {"L21"}),
    ("prompt", "let me download the report as a sheet", {"L22"}),
    ("prompt", "gate the new screen behind a switch", {"L23"}),
    ("prompt", "is this change live for users", {"L24"}),
    # negative
    ("prompt", "write a unit test for the string utils", set()),
    ("prompt", "rename this variable to something clearer", set()),
    ("prompt", "add a loading spinner to the login button", set()),
    ("prompt", "explain what this regex does", set()),
    ("prompt", "update the readme install section", set()),
    ("prompt", "bump eslint to the latest version", set()),
    ("prompt", "fix the typo in the header component", set()),
    ("prompt", "add dark mode to settings", set()),
    ("prompt", "write docs for the auth module", set()),
    ("prompt", "convert this class component to hooks", set()),
    ("prompt", "add a keyboard shortcut to open search", set()),
    ("prompt", "sort the sidebar items alphabetically", set()),
    # negatives written to share everyday words with the lessons (from an outside review)
    ("prompt", "this is important: upload the new logo", set()),
    ("prompt", "add a slowly fading animation to the toast", set()),
    ("prompt", "remove the console.log calls", set()),
    ("prompt", "the CI pipeline failed, can you look", set()),
    ("prompt", "go ahead and rename the file", set()),
    ("prompt", "make the total row bold", set()),
    ("prompt", "show the date in the header", set()),
    ("prompt", "delete the unused css file", set()),
    # path / command probes
    ("path", "src/import/csvImporter.ts", {"L03"}),
    ("path", "backend/controller/VendorController.java", {"L10"}),
    ("path", "src/main/resources/db/migration/V42__add_gst.sql", {"L12"}),
    ("path", "src/billing/invoiceTotals.ts", {"L08"}),
    ("path", "src/webhooks/stripe.ts", {"L21"}),
    ("path", "src/export/reportExport.ts", {"L07", "L22"}),
    ("path", "src/components/Button.tsx", set()),
    ("path", "README.md", set()),
    ("cmd", "psql -c 'explain analyze select * from orders'", {"L02"}),
    ("cmd", "psql -c 'delete from bookings where id = 4'", {"L04"}),
    ("cmd", "eas update --branch production", {"L11"}),
    ("cmd", "npm test", set()),
    ("cmd", "git status", set()),
]
