<!-- deja-vu-map repo=. commit=0000000 -->
<!-- One marker per repo this map covers (repo= path relative to the project root, commit= HEAD when built).
     The Déjà Vu session-start hook compares these with HEAD at session start and lists what changed since. -->

# Feature map

Written by the agent with `deja-vu map`. **Grep this file, never read it whole.** Each row is a lead, not proof:
confirm a link in the code before you rely on it. Pass this note to any subagent that traces code.

Row format, one line per feature entry point:

`<feature> | <entry: route / screen / CLI command / job> | <UI or entry file> | <API calls> | <handler / controller> | <services> | <tables or stores: W=writes R=reads>`

## Example rows (delete these)

- Invoices list | `/invoices` | `src/pages/Invoices.tsx` | GET `/api/invoices` | `InvoiceController.list` | `InvoiceService.search` | R invoices, customers
- Create invoice | `/invoices/new` | `src/pages/InvoiceForm.tsx` | POST `/api/invoices` | `InvoiceController.create` | `InvoiceService.create`, `TaxService.compute` | W invoices, invoice_lines; R tax_rates
- Nightly overdue reminders | job `@Scheduled 02:00` | — | — | `OverdueJob.run` | `ReminderService.sendOverdue` | R invoices; W reminder_log

## Who writes each table

<!-- Optional but valuable: the fastest answer to "what changed this row?". -->
- invoices: `InvoiceService.create`, `InvoiceService.update`, `PaymentService.apply` (status)
- reminder_log: `ReminderService.sendOverdue`

## Naming seams

<!-- Things named differently per layer. An agent searching one name will miss the other. -->
- "Clients" in the UI = `customers` table = `CustomerService`
