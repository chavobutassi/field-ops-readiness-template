# Reference database schema (Supabase / Postgres)

The five-table standard, as a multi-organization database with row level security. Use it when the spreadsheet is no longer enough: several people working on the same data, roles, a history of changes.

It is optional. The spreadsheet workflow in the rest of this repository does not need it.

## What is here

| File | What it is |
|---|---|
| `schema.sql` | Tables, roles, security rules and the `area_readiness` view |
| `tests/isolation_test.sql` | A test you paste in the SQL editor. It checks who can see and change what, then rolls everything back |

## What the schema gives you

- **One organization per customer.** Every row carries `org_id`. Nobody sees or writes another organization's rows.
- **Four roles.** `admin` and `manager` edit everything. A `supervisor` sees the organization and updates only their own work orders. A `viewer` reads. Without a session nothing is visible.
- **Numbers that do not collide.** Work orders are numbered by the database, so two users creating orders at once never get the same number.
- **An append-only log** of what happened to each work order.
- **The readiness index in SQL.** The `area_readiness` view applies the formula in `docs/readiness_index.md`. Weights, the response target and the penalties are per organization in `org_settings`.
- **Import history.** `import_batches` records each load, so you can audit it.

## How to use it

1. Create an empty Supabase project.
2. Run `schema.sql` in the SQL editor.
3. Run `tests/isolation_test.sql`. It ends with an error on purpose: that is how it discards its test data. The lines it prints are the result, and each one should match its "expected" value.
4. Create your organization, then its first user and membership.

## Known limits

- A supervisor can change the priority or due date of their own work orders. Restricting that needs a column rule or a function.
- "Today" uses the server clock. For several time zones, use each organization's zone.
- Soft delete and a change history for master data are not included.
- The test covers isolation and roles. It has not been run with large volumes.
- Free Supabase projects pause after a week without activity and have no backups. Do not keep real operational data on one.

Review the schema before using it with real data. It is MIT licensed like the rest of this repository, with no warranty.
