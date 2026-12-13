#!/usr/bin/env python3
"""Deterministic governance ledger and founder approval gate for Sluxia Autonomous Labs.

All financial spend and recruitment actions are blocked by default unless explicitly
approved by the human founder. Every request is persisted to an append-only SQLite
database and can optionally open a structured GitHub Issue via `gh`.
"""

from __future__ import annotations

import argparse
import datetime
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
POLICY_PATH = ROOT_DIR / "policy.json"
DEFAULT_DB_PATH = ROOT_DIR / "ledger.sqlite3"


def load_policy(policy_path: Path = POLICY_PATH) -> dict[str, Any]:
    with policy_path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def init_db(db_path: Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS approval_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            gate_type TEXT NOT NULL CHECK(gate_type IN ('PAYMENT', 'RECRUITMENT')),
            venture TEXT NOT NULL,
            requesting_agent TEXT NOT NULL,
            title TEXT NOT NULL,
            amount_usd REAL NOT NULL DEFAULT 0.0,
            vendor_or_role TEXT NOT NULL,
            kill_rule TEXT NOT NULL,
            rationale TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING', 'APPROVED', 'REJECTED')),
            decided_at TEXT,
            github_issue_url TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ledger_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            venture TEXT NOT NULL,
            entry_type TEXT NOT NULL CHECK(entry_type IN ('REVENUE', 'EXPENSE', 'TOKEN_COST')),
            amount_usd REAL NOT NULL,
            description TEXT NOT NULL,
            approval_id INTEGER,
            FOREIGN KEY(approval_id) REFERENCES approval_requests(id)
        )
        """
    )
    conn.commit()
    return conn


def create_approval_request(
    *,
    gate_type: str,
    venture: str,
    agent: str,
    title: str,
    amount_usd: float,
    vendor_or_role: str,
    kill_rule: str,
    rationale: str,
    open_gh_issue: bool = False,
    db_path: Path = DEFAULT_DB_PATH,
    policy_path: Path = POLICY_PATH,
) -> dict[str, Any]:
    gate_type = gate_type.upper()
    policy = load_policy(policy_path)
    if gate_type not in policy.get("human_founder_gates", ["PAYMENT", "RECRUITMENT"]):
        raise ValueError(f"Unsupported gate_type: {gate_type}")
    if gate_type == "PAYMENT" and policy["spend_policy"].get("require_kill_rule_on_all_spend") and not kill_rule.strip():
        raise ValueError("Policy requires a concrete kill_rule on every PAYMENT request.")

    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    issue_url: str | None = None

    if open_gh_issue:
        issue_title = f"[APPROVAL: {gate_type}] {title}" + (f" (${amount_usd:.2f})" if amount_usd > 0 else "")
        issue_body = (
            f"## {gate_type.title()} Approval Request\n\n"
            f"- **Venture:** `{venture}`\n"
            f"- **Requesting Agent:** `{agent}`\n"
            f"- **Amount / Cap:** `${amount_usd:.2f}`\n"
            f"- **Vendor / Role:** {vendor_or_role}\n"
            f"- **Kill Rule:** {kill_rule}\n\n"
            f"### Rationale\n{rationale}\n\n"
            f"### Founder Decision\n- [ ] Approved\n- [ ] Rejected\n"
        )
        proc = subprocess.run(
            ["gh", "issue", "create", "--title", issue_title, "--body", issue_body],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            issue_url = proc.stdout.strip()

    conn = init_db(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO approval_requests (
                created_at, gate_type, venture, requesting_agent, title,
                amount_usd, vendor_or_role, kill_rule, rationale, status, github_issue_url
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
            """,
            (now, gate_type, venture, agent, title, amount_usd, vendor_or_role, kill_rule, rationale, issue_url),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM approval_requests WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def decide_request(
    request_id: int,
    decision: str,
    db_path: Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    decision = decision.upper()
    if decision not in ("APPROVED", "REJECTED"):
        raise ValueError("Decision must be APPROVED or REJECTED")
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    conn = init_db(db_path)
    try:
        conn.execute(
            "UPDATE approval_requests SET status = ?, decided_at = ? WHERE id = ?",
            (decision, now, request_id),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM approval_requests WHERE id = ?", (request_id,)).fetchone()
        if not row:
            raise ValueError(f"Request #{request_id} not found")
        return dict(row)
    finally:
        conn.close()


def record_expense(
    *,
    venture: str,
    amount_usd: float,
    description: str,
    approval_id: int | None = None,
    entry_type: str = "EXPENSE",
    db_path: Path = DEFAULT_DB_PATH,
    policy_path: Path = POLICY_PATH,
) -> dict[str, Any]:
    policy = load_policy(policy_path)
    limit = float(policy["spend_policy"]["autonomous_spend_limit_usd"])
    conn = init_db(db_path)
    try:
        if entry_type == "EXPENSE" and amount_usd > limit:
            if approval_id is None:
                raise PermissionError(
                    f"Blocked by policy: expense ${amount_usd:.2f} exceeds autonomous limit ${limit:.2f}. "
                    "Founder PAYMENT approval_id is required."
                )
            req = conn.execute(
                "SELECT * FROM approval_requests WHERE id = ? AND gate_type = 'PAYMENT'",
                (approval_id,),
            ).fetchone()
            if not req or req["status"] != "APPROVED":
                raise PermissionError(f"Blocked by policy: approval_id={approval_id} is not APPROVED.")
            if amount_usd > float(req["amount_usd"]):
                raise PermissionError(
                    f"Blocked by policy: expense ${amount_usd:.2f} exceeds approved cap ${float(req['amount_usd']):.2f}."
                )

        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        cur = conn.execute(
            """
            INSERT INTO ledger_entries (created_at, venture, entry_type, amount_usd, description, approval_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (now, venture, entry_type, amount_usd, description, approval_id),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM ledger_entries WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def get_status(db_path: Path = DEFAULT_DB_PATH) -> dict[str, Any]:
    conn = init_db(db_path)
    try:
        pending = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM approval_requests WHERE status = 'PENDING' ORDER BY id ASC"
            ).fetchall()
        ]
        totals = {
            r["entry_type"]: round(float(r["total"]), 2)
            for r in conn.execute(
                "SELECT entry_type, COALESCE(SUM(amount_usd), 0.0) AS total FROM ledger_entries GROUP BY entry_type"
            ).fetchall()
        }
        revenue = totals.get("REVENUE", 0.0)
        expenses = totals.get("EXPENSE", 0.0) + totals.get("TOKEN_COST", 0.0)
        return {
            "pending_approvals": pending,
            "revenue_usd": revenue,
            "total_cost_usd": round(expenses, 2),
            "net_pnl_usd": round(revenue - expenses, 2),
        }
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sluxia Autonomous Labs Governance Ledger")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="Path to SQLite ledger DB")
    sub = parser.add_subparsers(dest="cmd", required=True)

    req_p = sub.add_parser("request", help="Create a PAYMENT or RECRUITMENT approval request")
    req_p.add_argument("--type", required=True, choices=["PAYMENT", "RECRUITMENT"])
    req_p.add_argument("--venture", required=True)
    req_p.add_argument("--agent", required=True)
    req_p.add_argument("--title", required=True)
    req_p.add_argument("--amount", type=float, default=0.0)
    req_p.add_argument("--vendor", required=True)
    req_p.add_argument("--kill-rule", required=True)
    req_p.add_argument("--rationale", default="Requested per venture operating plan.")
    req_p.add_argument("--open-issue", action="store_true", help="Also open a GitHub Issue via gh")

    dec_p = sub.add_parser("decide", help="Approve or reject a pending request")
    dec_p.add_argument("request_id", type=int)
    dec_p.add_argument("decision", choices=["APPROVED", "REJECTED"])

    sub.add_parser("status", help="Show pending approvals and P&L summary")

    args = parser.parse_args(argv)
    if args.cmd == "request":
        res = create_approval_request(
            gate_type=args.type,
            venture=args.venture,
            agent=args.agent,
            title=args.title,
            amount_usd=args.amount,
            vendor_or_role=args.vendor,
            kill_rule=args.kill_rule,
            rationale=args.rationale,
            open_gh_issue=args.open_issue,
            db_path=args.db,
        )
        print(json.dumps(res, indent=2))
        return 0
    if args.cmd == "decide":
        res = decide_request(args.request_id, args.decision, db_path=args.db)
        print(json.dumps(res, indent=2))
        return 0
    if args.cmd == "status":
        print(json.dumps(get_status(db_path=args.db), indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
