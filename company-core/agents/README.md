# Sluxia Labs — Single-Task Agent Workforce & Google Sheets Ops Board

Operating model: **1 Specialist Agent = 1 Single Task → Drops Deliverable in Google Sheets (`PENDING_REVIEW`) → Line Manager (`@mgr-reviewer`) Evaluates (`APPROVED` / `REJECTED`, Score 1–5).**

- **Live Ops Board:** [Sluxia Labs — Agent Ops Board](https://docs.google.com/spreadsheets/d/146IS2SJF00z4y5pFMFoW-q5HAyuH3u9naxx_xok7pbo/edit)
- **Phase Lock:** `phase-1-rich-english` (UK Find a Tender + Contracts Finder, Ireland, Australia AusTender, Canada CanadaBuys, EU/TED English-only).
- **Roster Registry:** [`roster.json`](./roster.json)

## CLI Commands (`sheets_board.py`)

```bash
# List all tasks (or filter by specialist / status)
python3 company-core/agents/sheets_board.py list
python3 company-core/agents/sheets_board.py list --agent @agent-uk-feed --status TODO

# Assign a new task
python3 company-core/agents/sheets_board.py add \
  --id TS-004 --venture tender-sniper --dept Product \
  --agent @agent-mcp --title "Add UK FTS source filter to MCP" \
  --spec "Support country_code=GB and source filter in search_tenders."

# Specialist submits deliverable for review
python3 company-core/agents/sheets_board.py submit \
  --id TS-001 --deliverable "https://github.com/sluxia/labs/pull/9"

# Line Manager approves or rejects with 1-5 quality score
python3 company-core/agents/sheets_board.py review \
  --id TS-001 --decision APPROVED --score 5 --notes "All unit tests & live UK FTS checks pass."

# Escalate a PAYMENT or RECRUITMENT Founder Gate
python3 company-core/agents/sheets_board.py gate \
  --id GATE-002 --type PAYMENT --summary "Register tendersniper.io domain" \
  --cost 35.00 --kill-rule "Kill if <30 signups or <2 paid trials in 14 days"
```

## Optional Slack Pings

When `SLACK_BOT_TOKEN` and the 4 channel IDs (`SLACK_CH_TASKS`, `SLACK_CH_REVIEWS`, `SLACK_CH_OPS`, `SLACK_CH_FOUNDER_GATES`) are configured (see Issue #8), `sheets_board.py` automatically posts live `@tag` notifications to Slack on every `add`, `submit`, `review`, and `gate` call.
