#!/usr/bin/env python3
"""Deterministic Google Sheets task & review board CLI for Sluxia Labs agents.

Workflow:
  1. Founder / Nwachuya / Coordinator adds a task row (`TODO`) tagged to `@agent-*`.
  2. Specialist agent completes its single task and runs `submit` -> sets `PENDING_REVIEW`
     with its deliverable link (PR / file / URL) and optionally pings Slack `#agent-reviews`.
  3. Line Manager (`@mgr-reviewer`) inspects the deliverable and runs `review` -> sets
     `APPROVED` or `REJECTED` with a 1-5 quality score and review notes, updating live
     scorecards in `Agent_Roster` and optionally pinging Slack `#agent-ops`.
  4. Any `PAYMENT` or `RECRUITMENT` boundary triggers `gate` -> appends to `Founder_Gates`
     (`PENDING_FOUNDER`) and optionally pings Slack `#founder-gates`.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROSTER_PATH = HERE / "roster.json"

VALID_STATUSES = {"TODO", "IN_PROGRESS", "PENDING_REVIEW", "APPROVED", "REJECTED", "REWORK"}
VALID_DECISIONS = {"APPROVED", "REJECTED"}
VALID_GATE_TYPES = {"PAYMENT", "RECRUITMENT"}


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_roster(path: Path = ROSTER_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def valid_agent_tags(roster: dict[str, Any]) -> set[str]:
    tags = {a["tag"] for a in roster.get("agents", [])}
    tags.add("@nwachuya")
    tags.add("Founder")
    return tags


def validate_review_inputs(decision: str, score: int) -> None:
    if decision not in VALID_DECISIONS:
        raise ValueError(f"decision must be one of {sorted(VALID_DECISIONS)}, got {decision!r}")
    if not (1 <= score <= 5):
        raise ValueError(f"score must be between 1 and 5, got {score}")


def notify_slack(channel_env: str, text: str, username: str | None = None) -> bool:
    """Optional Slack ping via chat.postMessage; no-ops cleanly if SLACK_BOT_TOKEN is unset."""
    token = os.environ.get("SLACK_BOT_TOKEN", "").strip()
    channel = os.environ.get(channel_env, "").strip()
    if not token or not channel:
        return False
    payload: dict[str, Any] = {"channel": channel, "text": text}
    if username:
        payload["username"] = username
    req = urllib.request.Request(
        "https://slack.com/api/chat.postMessage",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return bool(body.get("ok"))
    except Exception:
        return False


def _run_gsheets(args: list[str]) -> str:
    proc = subprocess.run(["gsheets", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"gsheets {' '.join(args)} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc.stdout


def _batch_write(spreadsheet_id: str, ops: list[dict[str, Any]]) -> None:
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
        json.dump(ops, tmp)
        tmp_path = tmp.name
    try:
        _run_gsheets(["mutate", "batch", spreadsheet_id, "-f", tmp_path])
    finally:
        Path(tmp_path).unlink(missing_ok=True)


def fetch_tasks(spreadsheet_id: str) -> list[dict[str, Any]]:
    raw = _run_gsheets(["readonly", "read", spreadsheet_id, "Tasks!A1:L500", "--json"])
    rows = json.loads(raw)
    if not rows or len(rows) < 2:
        return []
    headers = rows[0]
    tasks: list[dict[str, Any]] = []
    for idx, row in enumerate(rows[1:], start=2):
        padded = row + [""] * (len(headers) - len(row))
        item = dict(zip(headers, padded))
        if not item.get("Task ID"):
            continue
        item["_row"] = idx
        tasks.append(item)
    return tasks


def cmd_list(args: argparse.Namespace, roster: dict[str, Any]) -> None:
    tasks = fetch_tasks(roster["ops_board_spreadsheet_id"])
    filtered = [
        t for t in tasks
        if (not args.agent or t.get("Assigned Agent") == args.agent)
        and (not args.status or t.get("Status") == args.status)
    ]
    if args.json:
        print(json.dumps(filtered, indent=2))
        return
    if not filtered:
        print("No matching tasks.")
        return
    for t in filtered:
        score = f" [score {t['Score (1-5)']}/5]" if t.get("Score (1-5)") else ""
        print(f"{t['Task ID']:14} | {t['Status']:14} | {t['Assigned Agent']:18} | {t['Task Title']}{score}")


def cmd_add(args: argparse.Namespace, roster: dict[str, Any]) -> None:
    allowed = valid_agent_tags(roster)
    if args.agent not in allowed:
        raise SystemExit(f"Unknown agent tag {args.agent!r}. Allowed: {sorted(allowed)}")
    sid = roster["ops_board_spreadsheet_id"]
    now = utc_now()
    row = [
        args.id,
        args.venture,
        args.dept,
        args.agent,
        args.title,
        args.spec,
        "",
        "TODO",
        "@mgr-reviewer",
        "",
        args.notes or "",
        now,
    ]
    _batch_write(sid, [{"op": "append", "range": "Tasks!A1", "data": [row]}])
    notify_slack("SLACK_CH_TASKS", f"📋 *{args.id}* assigned to `{args.agent}`: {args.title}", username="Coordinator")
    print(f"Added task {args.id} -> {args.agent} (TODO)")


def cmd_submit(args: argparse.Namespace, roster: dict[str, Any]) -> None:
    sid = roster["ops_board_spreadsheet_id"]
    tasks = fetch_tasks(sid)
    match = next((t for t in tasks if t["Task ID"] == args.id), None)
    if not match:
        raise SystemExit(f"Task {args.id!r} not found in Tasks tab.")
    row_num = match["_row"]
    now = utc_now()
    notes = args.notes if args.notes is not None else match.get("Review Notes", "")
    _batch_write(
        sid,
        [
            {"op": "write", "range": f"Tasks!G{row_num}:H{row_num}", "data": [[args.deliverable, "PENDING_REVIEW"]]},
            {"op": "write", "range": f"Tasks!K{row_num}:L{row_num}", "data": [[notes, now]]},
        ],
    )
    notify_slack(
        "SLACK_CH_REVIEWS",
        f"🔎 `{match['Assigned Agent']}` submitted *{args.id}* for `@mgr-reviewer`: {args.deliverable}",
        username=match["Assigned Agent"].lstrip("@"),
    )
    print(f"Submitted {args.id} -> PENDING_REVIEW (row {row_num})")


def cmd_review(args: argparse.Namespace, roster: dict[str, Any]) -> None:
    validate_review_inputs(args.decision, args.score)
    sid = roster["ops_board_spreadsheet_id"]
    tasks = fetch_tasks(sid)
    match = next((t for t in tasks if t["Task ID"] == args.id), None)
    if not match:
        raise SystemExit(f"Task {args.id!r} not found in Tasks tab.")
    row_num = match["_row"]
    now = utc_now()
    _batch_write(
        sid,
        [
            {
                "op": "write",
                "range": f"Tasks!H{row_num}:L{row_num}",
                "data": [[args.decision, args.reviewer, str(args.score), args.notes, now]],
            }
        ],
    )
    emoji = "✅" if args.decision == "APPROVED" else "❌"
    notify_slack(
        "SLACK_CH_OPS",
        f"{emoji} *{args.id}* ({match['Assigned Agent']}) — *{args.decision}* ({args.score}/5) by `{args.reviewer}`: {args.notes}",
        username="mgr-reviewer",
    )
    print(f"Reviewed {args.id} -> {args.decision} ({args.score}/5) on row {row_num}")


def cmd_gate(args: argparse.Namespace, roster: dict[str, Any]) -> None:
    if args.type not in VALID_GATE_TYPES:
        raise SystemExit(f"Gate type must be PAYMENT or RECRUITMENT, got {args.type!r}")
    sid = roster["ops_board_spreadsheet_id"]
    row = [
        args.id,
        args.type,
        args.venture,
        args.by,
        args.summary,
        f"{float(args.cost):.2f}",
        args.kill_rule,
        "PENDING_FOUNDER",
        "",
    ]
    _batch_write(sid, [{"op": "append", "range": "Founder_Gates!A1", "data": [row]}])
    notify_slack(
        "SLACK_CH_FOUNDER_GATES",
        f"🚨 *FOUNDER GATE ({args.type}) — {args.id}*: {args.summary} | Cost: ${float(args.cost):.2f} | Kill rule: {args.kill_rule}",
        username="mgr-reviewer",
    )
    print(f"Logged Founder Gate {args.id} ({args.type}) -> PENDING_FOUNDER")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Sluxia Labs Agent Ops Google Sheets Board CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="List tasks from Google Sheets")
    p_list.add_argument("--agent", help="Filter by Assigned Agent tag (e.g. @agent-uk-feed)")
    p_list.add_argument("--status", choices=sorted(VALID_STATUSES))
    p_list.add_argument("--json", action="store_true")

    p_add = sub.add_parser("add", help="Assign a new task row to a specialist")
    p_add.add_argument("--id", required=True)
    p_add.add_argument("--venture", default="tender-sniper")
    p_add.add_argument("--dept", required=True)
    p_add.add_argument("--agent", required=True)
    p_add.add_argument("--title", required=True)
    p_add.add_argument("--spec", required=True)
    p_add.add_argument("--notes", default="")

    p_sub = sub.add_parser("submit", help="Drop specialist deliverable and mark PENDING_REVIEW")
    p_sub.add_argument("--id", required=True)
    p_sub.add_argument("--deliverable", required=True)
    p_sub.add_argument("--notes")

    p_rev = sub.add_parser("review", help="Line Manager approve/reject with 1-5 score")
    p_rev.add_argument("--id", required=True)
    p_rev.add_argument("--decision", required=True, choices=sorted(VALID_DECISIONS))
    p_rev.add_argument("--score", required=True, type=int)
    p_rev.add_argument("--notes", required=True)
    p_rev.add_argument("--reviewer", default="@mgr-reviewer")

    p_gate = sub.add_parser("gate", help="Log a PAYMENT or RECRUITMENT Founder Gate")
    p_gate.add_argument("--id", required=True)
    p_gate.add_argument("--type", required=True, choices=sorted(VALID_GATE_TYPES))
    p_gate.add_argument("--venture", default="tender-sniper")
    p_gate.add_argument("--by", default="@mgr-reviewer")
    p_gate.add_argument("--summary", required=True)
    p_gate.add_argument("--cost", type=float, default=0.0)
    p_gate.add_argument("--kill-rule", required=True)

    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    roster = load_roster()
    dispatch = {
        "list": cmd_list,
        "add": cmd_add,
        "submit": cmd_submit,
        "review": cmd_review,
        "gate": cmd_gate,
    }
    dispatch[args.cmd](args, roster)


if __name__ == "__main__":
    main()
