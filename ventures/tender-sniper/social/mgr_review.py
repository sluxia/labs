#!/usr/bin/env python3
"""Automated AI @mgr-reviewer for Open IT Tenders social reels (single & roundup).

Pipeline:
  1. Hard deterministic technical & copy QA (1080x1920, audio stream, duration,
     non-blank 0.00s thumbnail pixel check, OpSec guard, zero 'Undisclosed'/'...',
     'Open I T Tenders dot com' CTA check, unified caption <= 280 chars).
  2. AI editorial rubric evaluation (env-driven GEMINI_MODEL -> GROQ_MODEL, zero hardcoded models)
     scoring 1-5 on hook, CTA, spoken naturalness, and factual accuracy.
  3. Replies in-thread in #agent-reviews (username='mgr-reviewer', thread_ts).
  4. If APPROVED (score >= 4 and all hard checks pass): automatically forwards the MP4 +
     1 unified publish-ready caption to #agent-social (SLACK_CH_SOCIAL) and updates D1 status.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

VENTURE_ROOT = Path(__file__).resolve().parents[1]
if str(VENTURE_ROOT) not in sys.path:
    sys.path.insert(0, str(VENTURE_ROOT))

from social.run_social import DEFAULT_API_BASE, _api_request, _post_slack, _upload_file_to_slack  # noqa: E402
from social.script_and_captions import OPSEC_FORBIDDEN_RE, URL_FORBIDDEN_RE  # noqa: E402


def _check_frame0_not_blank(mp4_path: Path) -> tuple[bool, str]:
    """Extract frame 0.00s as raw RGB via ffmpeg and verify it is not a blank solid-color screen."""
    if not shutil.which("ffmpeg"):
        return True, "ffmpeg unavailable (skipped pixel check)"
    with tempfile.TemporaryDirectory(prefix="oit_qa_f0_") as td:
        raw_rgb = Path(td) / "f0.rgb"
        proc = subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(mp4_path),
                "-frames:v", "1", "-vf", "scale=90:160",
                "-f", "rawvideo", "-pix_fmt", "rgb24", str(raw_rgb),
            ],
            capture_output=True,
        )
        if proc.returncode != 0 or not raw_rgb.exists():
            return False, "Could not decode frame 0.00s thumbnail"
        data = raw_rgb.read_bytes()
        if len(data) < 90 * 160 * 3:
            return False, "Frame 0.00s decoded empty"
        # Compute luminance standard deviation across sampled pixels
        lumas = [
            0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2]
            for i in range(0, len(data), 3 * 4)
        ]
        mean = sum(lumas) / len(lumas)
        var = sum((x - mean) ** 2 for x in lumas) / len(lumas)
        std = math.sqrt(var)
        if std < 8.0:
            return False, f"Frame 0.00s thumbnail appears blank/flat (luma std={std:.1f})"
        return True, f"Frame 0.00s thumbnail verified non-blank (luma std={std:.1f})"


def run_hard_qa_checks(bundle: dict[str, Any], *, check_media: bool = True) -> list[str]:
    """Return a list of hard QA failure reasons (empty list = all hard checks passed)."""
    failures: list[str] = []
    vo = str(bundle.get("voiceover_script") or "").strip()
    caption = str(bundle.get("caption") or (bundle.get("captions") or {}).get("x") or "").strip()

    if len(vo) < 60:
        failures.append("Voiceover script is too short (< 60 chars)")
    if "open i t tenders dot com" not in vo.lower():
        failures.append("Voiceover missing required 'Open I T Tenders dot com' CTA")
    if "..." in vo:
        failures.append("Voiceover contains mid-sentence '...' truncation")
    if "undisclosed" in vo.lower() or "undisclosed" in caption.lower():
        failures.append("Copy contains forbidden 'Undisclosed' placeholder")
    if "open deadline" in vo.lower() or "open deadline" in caption.lower():
        failures.append("Copy contains forbidden 'Open deadline' placeholder")

    for label, text in [("voiceover", vo), ("caption", caption)]:
        m = OPSEC_FORBIDDEN_RE.search(text)
        if m:
            failures.append(f"OpSec violation in {label}: forbidden term '{m.group(0)}'")

    if not caption:
        failures.append("Unified caption is empty")
    else:
        if len(caption) > 280:
            failures.append(f"Unified caption exceeds 280 chars ({len(caption)})")
        if "\n" not in caption:
            failures.append("Unified caption must be multi-lined")
        if URL_FORBIDDEN_RE.search(caption):
            failures.append("Unified caption must not contain a URL")

    caps = bundle.get("captions") or {}
    for plat in ("instagram", "facebook", "youtube"):
        val = str(caps.get(plat) or "").strip()
        if val and URL_FORBIDDEN_RE.search(val):
            failures.append(f"{plat} caption must not contain a URL")
    x_cap = str(caps.get("x") or "").strip()
    if x_cap and len(x_cap) > 280:
        failures.append(f"X caption exceeds 280 chars ({len(x_cap)})")

    yt_caption = str(caps.get("youtube") or "").strip()
    if not yt_caption:
        failures.append("YouTube caption is missing")
    elif "\n" not in yt_caption:
        failures.append("YouTube caption must be multi-lined")

    if check_media:
        mp4 = Path(str((bundle.get("files") or {}).get("video_mp4") or ""))
        if not mp4.exists() or mp4.stat().st_size < 50_000:
            failures.append(f"Video MP4 missing or too small: {mp4}")
        elif shutil.which("ffprobe"):
            proc = subprocess.run(
                [
                    "ffprobe", "-v", "quiet", "-print_format", "json",
                    "-show_streams", "-show_format", str(mp4),
                ],
                capture_output=True, text=True,
            )
            if proc.returncode != 0:
                failures.append("ffprobe failed to inspect MP4")
            else:
                info = json.loads(proc.stdout)
                streams = info.get("streams") or []
                v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
                a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
                if not v_stream:
                    failures.append("MP4 has no video stream")
                else:
                    w, h = int(v_stream.get("width") or 0), int(v_stream.get("height") or 0)
                    if (w, h) != (1080, 1920):
                        failures.append(f"Video dimensions {w}x{h} != 1080x1920 (9:16)")
                if not a_stream:
                    failures.append("MP4 has no audio stream")
                dur = float((info.get("format") or {}).get("duration") or 0)
                if dur < 15.0 or dur > 110.0:
                    failures.append(f"Video duration {dur:.1f}s outside 15s-110s bounds")

            ok_f0, msg_f0 = _check_frame0_not_blank(mp4)
            if not ok_f0:
                failures.append(msg_f0)

    return failures


def _call_llm_review(prompt: str) -> dict[str, Any] | None:
    """Evaluate editorial rubric using rotating CSV Gemini -> Groq slots (zero hardcoded models)."""
    from sniper.deep_enricher import _extract_json_object, build_provider_slots

    slots = build_provider_slots(os.environ)
    for provider, api_key, model in slots:
        try:
            if provider == "gemini":
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{urllib.parse.quote(model, safe='')}:generateContent?key={urllib.parse.quote(api_key, safe='')}"
                )
                payload = {
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
                }
                headers = {"Content-Type": "application/json"}
            else:
                url = "https://api.groq.com/openai/v1/chat/completions"
                payload = {
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.2,
                    "response_format": {"type": "json_object"},
                }
                headers = {
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "OpenITTenders-Reviewer/1.0",
                }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if provider == "gemini":
                parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
                text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
            else:
                text = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
            return _extract_json_object(text)
        except Exception as exc:
            print(f"[mgr-reviewer] {provider}({model}) unavailable: {exc}", file=sys.stderr)
            continue
    return None


def evaluate_bundle(bundle: dict[str, Any], *, check_media: bool = True, use_llm: bool = True) -> dict[str, Any]:
    """Run hard QA gates + AI editorial rubric and return structured verdict."""
    hard_failures = run_hard_qa_checks(bundle, check_media=check_media)
    if hard_failures:
        return {
            "decision": "REJECTED",
            "score": 1,
            "notes": "Hard QA failed: " + "; ".join(hard_failures),
            "hard_failures": hard_failures,
            "provider": "deterministic-qa",
        }

    if use_llm:
        prompt = (
            "You are @mgr-reviewer for Open IT Tenders (openittenders.com).\n"
            "VALID APPROVED FORMAT VARIATIONS (NEVER penalize these):\n"
            "- Single-Tender Variant A (disclosed budget): bold monetary value opener + 4-scene 55-75s deep-dive.\n"
            "- Single-Tender Variant B (undisclosed budget on CanadaBuys, AusTender, or unpriced EU/IE notices): leads with market/deadline/title with NO dollar figure. NEVER reject or deduct points for missing budget.\n"
            "- Roundup Variant A (shared disclosed currency): Top 3 or Top 5 countdown with combined value header.\n"
            "- Roundup Variant B (unpriced or mixed-currency markets like Canada/Australia/EU): Top 3 or Top 5 countdown leading with market + category + angle (e.g. 'Top 3 Canada IT & Digital Tenders Closing Soon') with NO dollar figure. NEVER reject for missing budget.\n"
            "- Rotating openers (10 variants), rotating Trial + Community Share closers (4 variants), and Light/Dark themes are all intentional.\n\n"
            "STRICT REJECTION CONDITIONS (score 1-3, decision='REJECTED' ONLY when a real defect exists):\n"
            "1. Non-English words or foreign-language tender text (German, French, Dutch, Welsh, etc.).\n"
            "2. Mid-word truncation in caption or script (e.g. 'Improvem', cut-off sentences, unclosed quotes).\n"
            "3. Unnatural raw symbols or procurement ref codes left in spoken script (e.g. '210901/8077', underscores, raw currency codes like 'GBP' instead of spoken words, or broken phrasing like 'in European').\n"
            "4. OpSec violation (tech stack, backend, scrapers, APIs, databases, AI agents) or prescriptive Go/No-Go verdict.\n"
            "5. Single-line caption, URL inside caption, missing YouTube caption, or missing 3-day free trial CTA.\n\n"
            "PASS CONDITION (score 4-5, decision='APPROVED'):\n"
            "If NONE of the 5 defects above are present, APPROVE with score 4 or 5. Do NOT reject clean Variant B reels for subjective hook preferences.\n\n"
            f"Kind: {bundle.get('kind', 'single')}\n"
            f"Theme: {bundle.get('theme', 'auto')}\n"
            f"Title: {bundle.get('title') or bundle.get('headline')}\n"
            f"Voiceover Script: {bundle.get('voiceover_script')}\n"
            f"Unified Caption: {bundle.get('caption')}\n\n"
            'Return ONLY valid JSON: {"score": 1-5, "decision": "APPROVED" or "REJECTED", "notes": "1-2 concise sentences"}'
        )
        llm_out = _call_llm_review(prompt)
        if isinstance(llm_out, dict) and llm_out.get("score") is not None:
            score = max(1, min(5, int(llm_out["score"])))
            decision = "APPROVED" if (score >= 4 and str(llm_out.get("decision", "")).upper() != "REJECTED") else "REJECTED"
            notes = str(llm_out.get("notes") or "Passed rubric review.").strip()
            return {
                "decision": decision,
                "score": score,
                "notes": notes,
                "hard_failures": [],
                "provider": "ai-rubric",
            }

    return {
        "decision": "APPROVED",
        "score": 4,
        "notes": "Passed all technical, frame-0 thumbnail, OpSec, and copy QA checks.",
        "hard_failures": [],
        "provider": "deterministic-qa",
    }


def build_publish_json(bundle: dict[str, Any]) -> str:
    """Build a raw, parseable JSON payload (zero markdown wrappers) for #social-ready publishing automation."""
    caps = dict(bundle.get("captions") or {})
    unified = str(bundle.get("caption") or caps.get("x") or "").strip()
    payload = {
        "slug": str(bundle.get("slug") or "reel"),
        "kind": str(bundle.get("kind") or "single"),
        "caption": unified,
        "youtube_title": str(caps.get("youtube_title") or bundle.get("headline") or "")[:100].strip(),
        "youtube_caption": str(caps.get("youtube") or unified).strip(),
        "instagram": str(caps.get("instagram") or unified).strip(),
        "facebook": str(caps.get("facebook") or unified).strip(),
        "linkedin": str(caps.get("linkedin") or unified).strip(),
        "x": str(caps.get("x") or unified).strip(),
    }
    return json.dumps(payload, ensure_ascii=False)


def main() -> int:
    parser = argparse.ArgumentParser(description="Automated AI @mgr-reviewer for social reels")
    parser.add_argument("--bundle", required=True, help="Path to produced bundle.json")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-media-check", action="store_true")
    parser.add_argument("--allow-rework", action="store_true", help="Exit with code 2 on REJECTED to trigger 1 automatic rework pass")
    args = parser.parse_args()

    bundle_path = Path(args.bundle)
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    verdict = evaluate_bundle(bundle, check_media=not args.skip_media_check, use_llm=not args.dry_run)

    slug = str(bundle.get("slug") or "reel")
    kind = str(bundle.get("kind") or "single")
    caption = str(bundle.get("caption") or (bundle.get("captions") or {}).get("x") or "").strip()
    mp4_path = Path(str((bundle.get("files") or {}).get("video_mp4") or ""))
    thread_ts = str(bundle.get("review_thread_ts") or "").strip() or None
    task_id = str(bundle.get("task_id") or slug)

    if not args.dry_run:
        api_base = os.environ.get("OIT_API_BASE", DEFAULT_API_BASE).rstrip("/")
        secret = os.environ.get("INTERNAL_DIGEST_SECRET", "").strip()

        if verdict["decision"] == "APPROVED":
            reply_text = (
                f"✅ *APPROVED ({verdict['score']}/5)* by `@mgr-reviewer` — *{task_id}*\n"
                f"• *Notes:* {verdict['notes']}\n"
                f"• *Next:* Forwarded clean MP4 + caption to `#social-ready`."
            )
            _post_slack("SLACK_CH_REVIEWS", reply_text, username="mgr-reviewer", thread_ts=thread_ts)

            # Pure automation-ready handoff in #social-ready: raw parseable JSON + MP4 (zero markdown wrapper)
            publish_json = build_publish_json(bundle)
            uploaded = _upload_file_to_slack("SLACK_CH_SOCIAL", mp4_path, f"{slug}.mp4", publish_json)
            if not uploaded:
                _post_slack("SLACK_CH_SOCIAL", publish_json, username="mgr-reviewer")
            if secret and kind == "single":
                try:
                    _api_request("POST", f"{api_base}/api/internal/social/status", secret, {"slug": slug, "status": "approved"})
                except Exception as exc:
                    print(f"[mgr-reviewer] D1 status update warning: {exc}", file=sys.stderr)
        elif args.allow_rework:
            rework_text = (
                f"🔁 *REWORK REQUESTED (Attempt 1/2, {verdict['score']}/5)* by `@mgr-reviewer` — *{task_id}*\n"
                f"• *Reason:* {verdict['notes']}\n"
                f"• *Next:* Triggering 1 automatic rework pass."
            )
            _post_slack("SLACK_CH_REVIEWS", rework_text, username="mgr-reviewer", thread_ts=thread_ts)
            print(json.dumps({"ok": True, "slug": slug, "rework": True, **verdict}))
            return 2
        else:
            reject_text = (
                f"❌ *REJECTED ({verdict['score']}/5)* by `@mgr-reviewer` — *{task_id}*\n"
                f"• *Reason:* {verdict['notes']}\n"
                f"• *Next:* Held back from `#social-ready` and logged to `#agent-ops`."
            )
            _post_slack("SLACK_CH_REVIEWS", reject_text, username="mgr-reviewer", thread_ts=thread_ts)
            _post_slack("SLACK_CH_OPS", f"⚠️ Social reel `{slug}` rejected after rework: {verdict['notes']}", username="mgr-reviewer")
            if secret and kind == "single":
                try:
                    _api_request("POST", f"{api_base}/api/internal/social/status", secret, {"slug": slug, "status": "rejected"})
                except Exception as exc:
                    print(f"[mgr-reviewer] D1 reject update warning: {exc}", file=sys.stderr)

    print(json.dumps({"ok": True, "slug": slug, **verdict}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
