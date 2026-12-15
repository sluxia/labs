#!/usr/bin/env python3
"""@agent-social-media orchestrator:
1. `produce`: Select 1 random latest enriched tender, record 9:16 video + AI voiceover + 4 captions,
   save files, update live_tenders.social_status='pending_review', and submit to Agent Ops Board.
2. `push-approved`: Push an @mgr-reviewer APPROVED item to the dedicated Slack social channel.
3. `mark-published`: Mark a tender's social_status='published' in D1 after founder publishes & gives feedback.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
VENTURE_ROOT = HERE.parent
REPO_ROOT = VENTURE_ROOT.parent.parent
SHEETS_BOARD = REPO_ROOT / "company-core" / "agents" / "sheets_board.py"
DEFAULT_OUT_DIR = VENTURE_ROOT / "output" / "social"
DEFAULT_API_BASE = "https://openittenders.com"


def _api_request(method: str, url: str, secret: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {secret}", "User-Agent": "OpenITTenders-SocialAgent/1.0"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _post_slack(
    channel_env: str,
    text: str,
    username: str | None = None,
    thread_ts: str | None = None,
) -> str | None:
    """Post a Slack message and return its ts on success (truthy), or None on failure."""
    token = os.environ.get("SLACK_BOT_TOKEN", "").strip()
    channel = os.environ.get(channel_env, "").strip()
    if not token or not channel:
        return None
    payload: dict[str, Any] = {"channel": channel, "text": text}
    if username:
        payload["username"] = username
    if thread_ts:
        payload["thread_ts"] = thread_ts
    req = urllib.request.Request(
        "https://slack.com/api/chat.postMessage",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            if not body.get("ok"):
                print(f"[slack] chat.postMessage error: {body.get('error')}", file=sys.stderr)
                return None
            return str(body.get("ts") or "ok")
    except Exception as exc:
        print(f"[slack] chat.postMessage exception: {exc}", file=sys.stderr)
        return None


def _is_live_tender_page(url: str) -> bool:
    """Verify the live URL renders a real tender page and not the homepage SPA fallback."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
            ),
            "Accept": "text/html,application/xhtml+xml",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status != 200:
                return False
            html = resp.read(32768).decode("utf-8", errors="ignore").lower()
            if "open public it tenders, curated daily" in html:
                return False
            return "<h1" in html
    except Exception:
        return False


def _upload_file_to_slack(channel_env: str, file_path: Path, title: str, initial_comment: str = "") -> bool:
    """Upload a binary file (e.g. .mp4) directly into a Slack channel via files.getUploadURLExternal."""
    token = os.environ.get("SLACK_BOT_TOKEN", "").strip()
    channel = os.environ.get(channel_env, "").strip()
    if not token or not channel or not file_path.exists():
        print(
            f"[slack] skipping upload: token={bool(token)} channel={bool(channel)} exists={file_path.exists()}",
            file=sys.stderr,
        )
        return False
    raw_bytes = file_path.read_bytes()
    try:
        import urllib.parse

        form = urllib.parse.urlencode({"filename": file_path.name, "length": len(raw_bytes)}).encode("utf-8")
        req1 = urllib.request.Request(
            "https://slack.com/api/files.getUploadURLExternal",
            data=form,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        with urllib.request.urlopen(req1, timeout=15) as resp1:
            info = json.loads(resp1.read().decode("utf-8"))
        if not info.get("ok"):
            print(
                f"[slack] files.getUploadURLExternal failed: {info.get('error')} needed={info.get('needed')}",
                file=sys.stderr,
            )
            return False

        req2 = urllib.request.Request(
            info["upload_url"],
            data=raw_bytes,
            headers={"Content-Type": "application/octet-stream"},
            method="POST",
        )
        with urllib.request.urlopen(req2, timeout=60) as resp2:
            if resp2.status >= 400:
                print(f"[slack] binary upload HTTP {resp2.status}", file=sys.stderr)
                return False

        payload: dict[str, Any] = {
            "files": [{"id": info["file_id"], "title": title}],
            "channel_id": channel,
        }
        if initial_comment:
            payload["initial_comment"] = initial_comment
        req3 = urllib.request.Request(
            "https://slack.com/api/files.completeUploadExternal",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(req3, timeout=15) as resp3:
            res3 = json.loads(resp3.read().decode("utf-8"))
            if not res3.get("ok"):
                print(f"[slack] files.completeUploadExternal failed: {res3.get('error')}", file=sys.stderr)
                return ""
            # Try to extract the posted message ts for threaded @mgr-reviewer replies
            try:
                files_list = res3.get("files") or []
                shares = (files_list[0].get("shares") or {}) if files_list else {}
                for vis in ("public", "private"):
                    ch_shares = (shares.get(vis) or {}).get(channel) or []
                    if ch_shares and ch_shares[0].get("ts"):
                        return str(ch_shares[0]["ts"])
            except Exception:
                pass
            # Fallback: wait briefly for Slack async file indexing and match exact file_id
            import time

            target_file_id = str(info.get("file_id") or "")
            for _attempt in range(4):
                time.sleep(1.5)
                try:
                    hist_req = urllib.request.Request(
                        f"https://slack.com/api/conversations.history?channel={channel}&limit=8",
                        headers={"Authorization": f"Bearer {token}"},
                        method="GET",
                    )
                    with urllib.request.urlopen(hist_req, timeout=10) as hresp:
                        hdata = json.loads(hresp.read().decode("utf-8"))
                    for msg in hdata.get("messages") or []:
                        msg_files = msg.get("files") or []
                        if target_file_id and any(str(f.get("id") or "") == target_file_id for f in msg_files):
                            if msg.get("ts"):
                                return str(msg["ts"])
                        if initial_comment and initial_comment[:40] in str(msg.get("text") or ""):
                            if msg.get("ts"):
                                return str(msg["ts"])
                except Exception:
                    pass
            return "ok"
    except Exception as exc:
        print(f"[slack] file upload exception: {exc}", file=sys.stderr)
        return ""


def _pick_local_tender(path: Path) -> dict[str, Any] | None:
    items = json.loads(path.read_text(encoding="utf-8"))
    if not items:
        return None
    pool = [t for t in items if t.get("slug") and t.get("title")][:25]
    if not pool:
        return None
    chosen = random.choice(pool)
    return {
        "slug": chosen["slug"],
        "uid": chosen.get("uid") or chosen["slug"],
        "region": chosen.get("region") or "UK",
        "country_code": chosen.get("country_code") or "GB",
        "title": chosen["title"],
        "buyer_name": (chosen.get("buyer") or {}).get("name") or "Public Buyer",
        "deadline_at": chosen.get("deadline_at"),
        "budget_eur": (chosen.get("budget") or {}).get("amount_eur"),
        "payload": chosen,
    }


def _submit_to_ops_board(slug: str, title: str, artifact_note: str) -> None:
    if not SHEETS_BOARD.exists():
        return
    task_id = f"SOC-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M')}"
    add_cmd = [
        sys.executable,
        str(SHEETS_BOARD),
        "add",
        "--id",
        task_id,
        "--venture",
        "tender-sniper",
        "--dept",
        "Growth",
        "--agent",
        "@agent-social-media",
        "--title",
        f"Social video & captions: {title[:70]}",
        "--spec",
        (
            f"9:16 video + AI voiceover + 4 captions for {slug}. "
            "Goal: grab attention & drive signups to openittenders.com. "
            "@mgr-reviewer evaluate 1-5 on: (1) 3s hook/attention, (2) signup CTA, "
            "(3) 9:16 mobile readability & audio sync, (4) OpSec & factual accuracy."
        ),
    ]
    submit_cmd = [
        sys.executable,
        str(SHEETS_BOARD),
        "submit",
        "--id",
        task_id,
        "--deliverable",
        artifact_note,
    ]
    try:
        subprocess.run(add_cmd, check=False, capture_output=True, text=True)
        subprocess.run(submit_cmd, check=False, capture_output=True, text=True)
    except Exception:
        pass


def cmd_produce(args: argparse.Namespace) -> int:
    from social.record_video import render_single_editorial_video
    from social.script_and_captions import generate_social_copy

    api_base = os.environ.get("OIT_API_BASE", DEFAULT_API_BASE).rstrip("/")
    secret = os.environ.get("INTERNAL_DIGEST_SECRET", "").strip()

    if args.local_json:
        tender = _pick_local_tender(Path(args.local_json))
    elif getattr(args, "slug", None):
        if not secret:
            raise RuntimeError("INTERNAL_DIGEST_SECRET is required when using --slug")
        target_slug = str(args.slug).strip()
        pool_res = _api_request("GET", f"{api_base}/api/internal/social/pool?limit=250", secret)
        tender = next((t for t in (pool_res.get("tenders") or []) if t.get("slug") == target_slug), None)
        if not tender:
            # Fallback to local active.json if not in top 250 pool
            active_path = REPO_ROOT / "output" / "data" / "v1" / "active.json"
            if active_path.exists():
                for item in json.loads(active_path.read_text(encoding="utf-8")):
                    if item.get("slug") == target_slug:
                        tender = {
                            "slug": item["slug"],
                            "uid": item.get("uid") or item["slug"],
                            "region": item.get("region") or "UK",
                            "country_code": item.get("country_code") or "GB",
                            "title": item["title"],
                            "buyer_name": (item.get("buyer") or {}).get("name") or "Public Buyer",
                            "deadline_at": item.get("deadline_at"),
                            "budget_eur": (item.get("budget") or {}).get("amount_eur"),
                            "payload": item,
                        }
                        break
    else:
        if not secret:
            raise RuntimeError("INTERNAL_DIGEST_SECRET is required when not using --local-json")
        from social.run_roundup import _is_english_tender

        tender = None
        for _attempt in range(6):
            res = _api_request("GET", f"{api_base}/api/internal/social/next", secret)
            cand = res.get("tender")
            if not cand:
                break
            if _is_english_tender(cand):
                tender = cand
                break
            print(f"[social] skipping non-English tender {cand.get('slug')}", file=sys.stderr)

    if not tender:
        print(json.dumps({"ok": True, "skipped": True, "reason": "No unfilmed tenders available in 7-60d window"}))
        return 0

    slug = tender["slug"]
    tender_url = f"{api_base}/tender/{slug}/"
    out_dir = Path(args.out_dir) / slug
    out_dir.mkdir(parents=True, exist_ok=True)

    copy_bundle = generate_social_copy(tender)
    script_path = out_dir / "voiceover_script.txt"
    captions_path = out_dir / "captions.json"
    mp3_path = out_dir / "voiceover.mp3"
    mp4_path = out_dir / f"{slug}.mp4"
    meta_path = out_dir / "bundle.json"

    duration_sec = 0.0
    theme = copy_bundle.get("theme", "dark")
    if not args.skip_media:
        duration_sec = render_single_editorial_video(
            tender,
            copy_bundle=copy_bundle,
            output_mp4=mp4_path,
            voice=args.voice,
        )

    script_path.write_text(copy_bundle["voiceover_script"], encoding="utf-8")
    captions_path.write_text(json.dumps(copy_bundle["captions"], indent=2), encoding="utf-8")

    bundle = {
        "kind": "single",
        "slug": slug,
        "uid": tender.get("uid"),
        "title": tender.get("title"),
        "tender_url": tender_url,
        "theme": theme,
        "aspect_ratio": "9:16 (1080x1920)",
        "duration_sec": duration_sec,
        "voiceover_script": copy_bundle["voiceover_script"],
        "caption": copy_bundle.get("caption") or copy_bundle["captions"]["x"],
        "captions": copy_bundle["captions"],
        "files": {
            "video_mp4": str(mp4_path),
            "voiceover_mp3": str(mp3_path),
            "script_txt": str(script_path),
            "captions_json": str(captions_path),
        },
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    if secret and not args.dry_run:
        _api_request(
            "POST",
            f"{api_base}/api/internal/social/status",
            secret,
            {"slug": slug, "status": "pending_review"},
        )

    if not args.dry_run:
        run_url = os.environ.get("GITHUB_RUN_URL", str(out_dir))
        task_id = f"SOC-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M')}"
        _submit_to_ops_board(slug, tender.get("title", slug), run_url)
        review_msg = (
            f"🔎 `@agent-social-media` submitted *{task_id}* for `@mgr-reviewer`: *{tender.get('title')}*\n"
            f"• *Slug:* `{slug}`\n"
            f"• *URL:* {tender_url}\n"
            f"• *Artifacts:* {run_url}\n\n"
            f"*Unified Caption:*\n```{bundle['caption']}```"
        )
        thread_ts = _upload_file_to_slack("SLACK_CH_REVIEWS", mp4_path, f"{slug}.mp4", review_msg)
        if not thread_ts:
            thread_ts = _post_slack("SLACK_CH_REVIEWS", review_msg, username="agent-social-media") or ""
        if thread_ts and thread_ts != "ok":
            bundle["review_thread_ts"] = thread_ts
            bundle["task_id"] = task_id

    meta_path.write_text(json.dumps(bundle, indent=2), encoding="utf-8")

    print(json.dumps({"ok": True, "slug": slug, "out_dir": str(out_dir), "bundle_path": str(meta_path), "duration_sec": duration_sec}))
    return 0


def cmd_push_approved(args: argparse.Namespace) -> int:
    api_base = os.environ.get("OIT_API_BASE", DEFAULT_API_BASE).rstrip("/")
    secret = os.environ.get("INTERNAL_DIGEST_SECRET", "").strip()
    bundle = json.loads(Path(args.bundle).read_text(encoding="utf-8"))
    slug = bundle["slug"]
    captions = bundle["captions"]
    mp4_path = Path(bundle.get("files", {}).get("video_mp4", ""))

    msg = (
        f"*[APPROVED — Ready to Publish]* `{slug}`\n"
        f"*Tender:* {bundle.get('title')}\n"
        f"*Link:* {bundle.get('tender_url')}\n\n"
        f"*Voiceover Script:*\n```{bundle.get('voiceover_script')}```\n"
        f"*LinkedIn:*\n```{captions.get('linkedin')}```\n"
        f"*Instagram:*\n```{captions.get('instagram')}```\n"
        f"*Facebook:*\n```{captions.get('facebook')}```\n"
        f"*X:*\n```{captions.get('x')}```\n"
        f"*YouTube Shorts:*\n```{captions.get('youtube')}```\n"
        f"_Reply in thread with `published` + any feedback to update the DB._"
    )
    uploaded = _upload_file_to_slack("SLACK_CH_SOCIAL", mp4_path, f"{slug}.mp4", msg)
    if not uploaded:
        _post_slack("SLACK_CH_SOCIAL", msg)

    if secret and not args.dry_run:
        _api_request(
            "POST",
            f"{api_base}/api/internal/social/status",
            secret,
            {"slug": slug, "status": "approved"},
        )
    print(json.dumps({"ok": True, "slug": slug, "status": "approved"}))
    return 0


def cmd_mark_published(args: argparse.Namespace) -> int:
    api_base = os.environ.get("OIT_API_BASE", DEFAULT_API_BASE).rstrip("/")
    secret = os.environ.get("INTERNAL_DIGEST_SECRET", "").strip()
    if not secret:
        raise RuntimeError("INTERNAL_DIGEST_SECRET is required")

    res = _api_request(
        "POST",
        f"{api_base}/api/internal/social/status",
        secret,
        {"slug": args.slug, "status": "published"},
    )
    if args.feedback:
        _post_slack("SLACK_CH_SOCIAL", f"Marked `{args.slug}` as `published` in D1. Feedback logged: {args.feedback}")
    print(json.dumps(res))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Open IT Tenders @agent-social-media CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_prod = sub.add_parser("produce", help="Select 1 random enriched tender, record 9:16 video + captions, submit for review")
    p_prod.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    p_prod.add_argument("--local-json", help="Optional local active.json for offline/dry testing")
    p_prod.add_argument("--slug", help="Optional specific tender slug to produce")
    p_prod.add_argument("--voice", default="en-US-AvaMultilingualNeural")
    p_prod.add_argument("--skip-media", action="store_true", help="Skip TTS/Playwright (copy generation only)")
    p_prod.add_argument("--dry-run", action="store_true", help="Do not update D1, Sheets, or Slack")

    p_push = sub.add_parser("push-approved", help="Push an approved bundle to SLACK_CH_SOCIAL and mark approved in D1")
    p_push.add_argument("--bundle", required=True, help="Path to bundle.json")
    p_push.add_argument("--dry-run", action="store_true")

    p_pub = sub.add_parser("mark-published", help="Mark tender social_status=published in D1")
    p_pub.add_argument("--slug", required=True)
    p_pub.add_argument("--feedback", default="")

    args = parser.parse_args()
    if args.cmd == "produce":
        return cmd_produce(args)
    if args.cmd == "push-approved":
        return cmd_push_approved(args)
    if args.cmd == "mark-published":
        return cmd_mark_published(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
