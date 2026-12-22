# Machine-Failure Triage — product spec

For maintenance teams in small and mid-size plants who cannot inspect
every machine run. The product ranks runs by failure risk and turns the
riskiest ones into inspection work orders.

## Core workflow

1. A workspace holds its own machines, users and runs.
2. Runs arrive by CSV paste or the API and are scored on arrival.
3. The inspection queue shows runs riskiest first.
4. An operator turns a queued run into a work order and closes it
   with an outcome note. Every step lands in the audit history.

## Roles

- Admin: members, API keys, plan, plus everything below.
- Operator: machines, imports, queue, work orders.
- Viewer: read-only.

## Honest limits

- The model is trained on synthetic AI4I data. Demo workspaces and
  seeded runs are labelled demo; there are no customers yet.
- Pricing is shown for planning only. Checkout is paused — no live
  payments are taken.
- Storage is SQLite. On Vercel's free tier the file lives in /tmp and
  resets, so the hosted copy is a demo. A real deployment needs a
  managed Postgres database and a set SESSION_SECRET.
