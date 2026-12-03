# Daily automation and the command view

The template is no longer only spreadsheets. A small engine runs every day on GitHub, recalculates everything and publishes a command view for the director.

```
data/*.csv  ──►  engine/run.py  ──►  app/data/state.json  ──►  app/index.html (command view)
  (you edit)      (GitHub Actions,        history.json              alerts, tasks, posts, compliance
                   every day 07:00 AR)    briefing.txt  ──►  e-mail · Telegram · GitHub Issues
```

## What the engine produces

| Output | Rule |
|---|---|
| Readiness index per zone and company-wide | As in `readiness_index.md`; trend against the last run and 7 days ago |
| Alerts (critical / warning / info) | Zone with no supervisor, unfilled posts, expired or expiring credentials, overdue and unassigned orders, open violations, slow response, overloaded supervisors. Each alert keeps its first-seen date |
| What changed | New and resolved alerts since the previous run (the first run only records a baseline) |
| Suggested assignments | Orders with no owner, or owned by someone outside the zone, go to the least-loaded supervisor who covers the zone and holds valid credentials |
| Posts and rotation | `data/posts.csv` defines the posts. A 4-week roster is built: eligible = covers the zone and holds the required credential until the end of the week; night and on-call posts rotate, day posts stay stable; fairness counts posts held. Gaps and double-booking are flagged, including future gaps caused by a credential that will expire |
| Compliance | Every credential with days left |

## Tables added

`data/posts.csv`: `id, zone, name, shift (Day | On call), min_staff, required_credential, priority`.
Optional `data/roster_overrides.csv`: `week_start (Monday), post_id, technician_id` to fix a person to a post.
`data/config.json`: weights, thresholds, targets, warning days, rotation length.

## Going live with real data

1. In `data/config.json` set `"mode": "live"` (demo mode shifts the sample dates so they look current).
2. Replace the CSVs in `data/` with your own (same columns as `data_dictionary.md`).
3. **Privacy:** a public repository publishes the data too. For real people and sites use a private repository, or keep names as codes.
4. Optional secrets (Settings → Secrets and variables → Actions): `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `MAIL_TO` for the daily e-mail; `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` for an instant message when a new critical alert appears. Channels without secrets are skipped.
5. Critical alerts open and close GitHub Issues automatically (live mode only).

## Run it yourself

```
python engine/run.py                 # today
python engine/run.py --as-of 2026-12-01
python -m unittest discover -s tests
```
