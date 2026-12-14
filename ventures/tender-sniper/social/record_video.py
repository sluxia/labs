"""Record 9:16 vertical (1080x1920) tender walkthrough videos with edge-tts voiceover."""

from __future__ import annotations

import asyncio
import html
import json
import math
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

DEFAULT_VOICE = "en-US-AvaMultilingualNeural"
DEFAULT_VOICE_RATE = "-4%"
DEFAULT_VOICE_PITCH = "-2Hz"
HERO_HOLD_SECONDS = 5.0
CTA_HOLD_SECONDS = 6.0
VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920


def _polish_script_for_tts(script_text: str) -> str:
    """Make spoken text sound natural and conversational instead of robotic."""
    from social.script_and_captions import normalize_voiceover_for_speech

    return normalize_voiceover_for_speech(script_text)


async def _synthesize_edge_tts(
    script_text: str,
    mp3_path: Path,
    voice: str,
    rate: str = DEFAULT_VOICE_RATE,
    pitch: str = DEFAULT_VOICE_PITCH,
) -> list[dict[str, float | str]]:
    """Synthesize MP3 via edge-tts and capture exact SentenceBoundary timestamps (seconds)."""
    import edge_tts

    spoken = _polish_script_for_tts(script_text)
    communicate = edge_tts.Communicate(spoken, voice, rate=rate, pitch=pitch, boundary="SentenceBoundary")
    boundaries: list[dict[str, float | str]] = []
    with mp3_path.open("wb") as out_f:
        async for chunk in communicate.stream():
            ctype = chunk.get("type")
            if ctype == "audio":
                out_f.write(chunk["data"])
            elif ctype == "SentenceBoundary":
                boundaries.append(
                    {
                        "offset_sec": float(chunk.get("offset", 0)) / 10_000_000.0,
                        "duration_sec": float(chunk.get("duration", 0)) / 10_000_000.0,
                        "text": str(chunk.get("text") or ""),
                    }
                )
    return boundaries


def _find_cta_start_sec(boundaries: list[dict[str, float | str]], duration_sec: float) -> float:
    """Return exact start second of the closing upsell sentence, or a safe fallback."""
    for item in reversed(boundaries):
        txt = str(item.get("text") or "").lower()
        if "three-day trial" in txt or "open i t tenders" in txt or "hundreds" in txt:
            offset = float(item.get("offset_sec", 0.0))
            if offset > HERO_HOLD_SECONDS + 2.0:
                return offset
    if len(boundaries) >= 2:
        last_offset = float(boundaries[-1].get("offset_sec", 0.0))
        if last_offset > HERO_HOLD_SECONDS + 2.0:
            return last_offset
    return max(duration_sec - CTA_HOLD_SECONDS, HERO_HOLD_SECONDS + 4.0)


def synthesize_voiceover_with_timings(
    script_text: str,
    mp3_path: Path,
    voice: str = DEFAULT_VOICE,
) -> tuple[float, float]:
    """Generate MP3 via edge-tts and return (duration_sec, cta_start_sec)."""
    mp3_path.parent.mkdir(parents=True, exist_ok=True)
    boundaries = asyncio.run(_synthesize_edge_tts(script_text, mp3_path, voice))
    duration = measure_audio_duration(mp3_path, fallback_words=len(script_text.split()))
    cta_start = _find_cta_start_sec(boundaries, duration)
    return duration, cta_start


def synthesize_voiceover(script_text: str, mp3_path: Path, voice: str = DEFAULT_VOICE) -> float:
    """Generate MP3 voiceover via edge-tts and return its duration in seconds."""
    duration, _ = synthesize_voiceover_with_timings(script_text, mp3_path, voice=voice)
    return duration


def measure_audio_duration(audio_path: Path, fallback_words: int = 75) -> float:
    """Return audio duration in seconds via ffprobe, or a safe WPM fallback."""
    if shutil.which("ffprobe") and audio_path.exists():
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            try:
                dur = float(json.loads(proc.stdout)["format"]["duration"])
                if dur > 1.0:
                    return dur
            except Exception:
                pass
    return max(18.0, round(fallback_words / 2.4, 1))


def record_screen_and_mux(
    *,
    tender_url: str,
    voiceover_mp3: Path,
    output_mp4: Path,
    duration_sec: float,
    theme: str = "dark",
    cta_start_sec: float | None = None,
) -> Path:
    """Record a 9:16 (1080x1920) smooth-scroll walkthrough of tender_url and mux audio."""
    from playwright.sync_api import sync_playwright

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    # Match viewport & record_video_size 1:1 (exact 9:16 mobile ratio, DPR=1)
    # so Playwright fills 100% of the frame with zero grey margins; ffmpeg upscales to 1080x1920.
    vp_w, vp_h = 450, 800
    chosen_theme = "light" if theme == "light" else "dark"

    with tempfile.TemporaryDirectory(prefix="oit_social_vid_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context(
                viewport={"width": vp_w, "height": vp_h},
                device_scale_factor=1,
                color_scheme=chosen_theme,
                locale="en-GB",
                user_agent=(
                    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
                    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
                ),
                record_video_dir=str(tmp_path),
                record_video_size={"width": vp_w, "height": vp_h},
            )
            context.add_init_script(f"try {{ localStorage.setItem('ts-theme', '{chosen_theme}'); }} catch (e) {{}}")
            rec_started_at = time.monotonic()
            page = context.new_page()
            page.goto(tender_url, wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_selector("main h1", timeout=15000)
            except Exception:
                pass
            page.evaluate(f"document.documentElement.setAttribute('data-theme', '{chosen_theme}')")
            page.wait_for_timeout(350)
            # Trim all initial about:blank / loading frames so frame 0.00s is ALWAYS the rendered tender hero
            load_offset_sec = round(max(0.0, time.monotonic() - rec_started_at), 3)

            # Guard against Cloudflare Pages SPA fallback serving the homepage instead of the tender
            h1_text = (page.evaluate("() => (document.querySelector('main h1')?.innerText || '').trim()") or "")
            if not h1_text or "open public it tenders, curated daily" in h1_text.lower():
                context.close()
                browser.close()
                raise RuntimeError(
                    f"Target URL {tender_url} rendered homepage fallback instead of tender brief (h1={h1_text!r})"
                )

            # Clean visible pointer cursor + single click-ripple ring (zero glow/zoom/layout effects)
            page.add_style_tag(
                content="""
                #oitReelCursor {
                    position: fixed;
                    left: 0;
                    top: 0;
                    width: 40px;
                    height: 40px;
                    pointer-events: none;
                    z-index: 99999;
                    opacity: 0;
                    transform: translate(340px, 760px);
                    transition: transform 0.75s cubic-bezier(0.22, 1, 0.36, 1), opacity 0.25s ease;
                    filter: drop-shadow(0 3px 6px rgba(0, 0, 0, 0.45));
                }
                #oitReelRipple {
                    position: fixed;
                    width: 24px;
                    height: 24px;
                    margin-left: -12px;
                    margin-top: -12px;
                    border-radius: 9999px;
                    border: 3px solid #f5b82e;
                    pointer-events: none;
                    z-index: 99998;
                    opacity: 0;
                    transform: scale(0.4);
                }
                @keyframes oitRipplePulse {
                    0% { opacity: 0.95; transform: scale(0.4); }
                    100% { opacity: 0; transform: scale(2.8); }
                }
                .oit-ripple-go {
                    animation: oitRipplePulse 0.85s ease-out forwards;
                }
                """
            )
            page.evaluate(
                """() => {
                    const cur = document.createElement('div');
                    cur.id = 'oitReelCursor';
                    cur.innerHTML = `<svg viewBox="0 0 28 28" width="40" height="40" xmlns="http://www.w3.org/2000/svg">
                      <path d="M4 2 L4 23 L9.8 17.8 L13.8 26 L17.1 24.4 L13.1 16.2 L21 16.2 Z"
                            fill="#ffffff" stroke="#111111" stroke-width="2" stroke-linejoin="round"/>
                    </svg>`;
                    const rip = document.createElement('div');
                    rip.id = 'oitReelRipple';
                    document.body.appendChild(rip);
                    document.body.appendChild(cur);
                }"""
            )

            def _smooth_scroll(start_y: int, end_y: int, seconds: float) -> None:
                if seconds <= 0.1 or start_y == end_y:
                    page.evaluate(f"window.scrollTo(0, {end_y})")
                    return
                fps = 24
                frames = max(int(seconds * fps), 24)
                frame_ms = int((seconds * 1000) / frames)
                for idx in range(1, frames + 1):
                    p = idx / frames
                    eased = p * p * (3.0 - 2.0 * p)
                    y = int(start_y + (end_y - start_y) * eased)
                    page.evaluate(f"window.scrollTo(0, {y})")
                    page.wait_for_timeout(frame_ms)

            # Beat 1 (0–5s): Hold completely static & clean on the primary title / hero
            page.evaluate("window.scrollTo(0, 0)")
            page.wait_for_timeout(int(HERO_HOLD_SECONDS * 1000))

            # Locate the yellow trial CTA button (a.btn-primary[href*="#access"])
            cta_y = int(
                page.evaluate(
                    """() => {
                        const maxScroll = Math.max(document.body.scrollHeight - window.innerHeight, 0);
                        const cta = document.querySelector('a.btn-primary[href*="#access"]')
                            || document.querySelector('a.btn-primary');
                        if (!cta) return Math.min(480, maxScroll);
                        const absTop = cta.getBoundingClientRect().top + window.scrollY;
                        return Math.min(Math.max(0, Math.round(absTop - window.innerHeight * 0.60)), maxScroll);
                    }"""
                )
            )

            # Beat 2: Smooth continuous scroll arriving at the yellow CTA button right when the upsell starts
            upsell_start = cta_start_sec if (cta_start_sec and cta_start_sec > HERO_HOLD_SECONDS + 2.0) else max(
                duration_sec - CTA_HOLD_SECONDS, HERO_HOLD_SECONDS + 4.0
            )
            scroll_sec = max(upsell_start - HERO_HOLD_SECONDS, 3.5)
            _smooth_scroll(0, cta_y, scroll_sec)

            # Beat 3: Glide the big pointer cursor onto the yellow CTA button + single click ripple during upsell
            page.evaluate(
                """() => {
                    const cta = document.querySelector('a.btn-primary[href*="#access"]')
                        || document.querySelector('a.btn-primary');
                    const cur = document.getElementById('oitReelCursor');
                    if (!cta || !cur) return;
                    const r = cta.getBoundingClientRect();
                    const cx = Math.round(r.left + r.width * 0.55);
                    const cy = Math.round(r.top + r.height * 0.55);
                    cur.style.opacity = '1';
                    requestAnimationFrame(() => {
                        cur.style.transform = `translate(${cx}px, ${cy}px)`;
                    });
                }"""
            )
            page.wait_for_timeout(850)
            page.evaluate(
                """() => {
                    const cta = document.querySelector('a.btn-primary[href*="#access"]')
                        || document.querySelector('a.btn-primary');
                    const rip = document.getElementById('oitReelRipple');
                    if (!cta || !rip) return;
                    const r = cta.getBoundingClientRect();
                    const cx = Math.round(r.left + r.width * 0.55);
                    const cy = Math.round(r.top + r.height * 0.55);
                    rip.style.left = `${cx}px`;
                    rip.style.top = `${cy}px`;
                    rip.classList.add('oit-ripple-go');
                }"""
            )
            remaining_hold = max(duration_sec - (HERO_HOLD_SECONDS + scroll_sec) + 0.4, 3.2)
            page.wait_for_timeout(int(remaining_hold * 1000))
            video = page.video
            context.close()
            browser.close()
            raw_webm = Path(video.path())

        if not shutil.which("ffmpeg"):
            raise RuntimeError("ffmpeg is required to mux screen recording and voiceover MP3")

        audio_filter = (
            "highpass=f=80,"
            "lowpass=f=12500,"
            "acompressor=threshold=-18dB:ratio=2.4:attack=15:release=140,"
            "loudnorm=I=-14:TP=-1.5:LRA=9"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            f"{load_offset_sec:.3f}",
            "-i",
            str(raw_webm),
            "-i",
            str(voiceover_mp3),
            "-vf",
            f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:flags=lanczos",
            "-af",
            audio_filter,
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "22",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(output_mp4),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg mux failed: {proc.stderr.strip()}")

    return output_mp4


def render_single_editorial_video(
    tender: dict[str, Any],
    *,
    copy_bundle: dict[str, Any],
    output_mp4: Path,
    voice: str = DEFAULT_VOICE,
) -> float:
    """Render Option 2 Pure Editorial 9:16 single-tender deep-dive reel with continuous Pexels B-roll & karaoke captions."""
    from playwright.sync_api import sync_playwright
    from social.run_roundup import (
        LOGO_SVG,
        MARKET_META,
        _fetch_pexels_portrait_video,
        _prep_spoken_text,
        _synth_segments_with_words,
        _tender_days_left,
        clean_full_roundup_title,
    )
    from social.script_and_captions import (
        _clean_spoken_summary,
        _format_budget,
        _format_budget_spoken,
        _iso_date_to_words,
        select_social_variant,
    )

    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is required to render single-tender editorial video")

    payload = tender.get("payload") or tender
    analysis = tender.get("analysis") or {}
    if isinstance(analysis, str):
        try:
            analysis = json.loads(analysis)
        except Exception:
            analysis = {}

    buyer = str(tender.get("buyer_name") or (payload.get("buyer") or {}).get("name") or "Public Buyer").strip()
    if buyer.isupper() and len(buyer) > 6:
        buyer = buyer.title()
    raw_title = str(tender.get("title") or payload.get("title") or "Public Sector IT Opportunity").strip()
    full_title = clean_full_roundup_title(raw_title, buyer)
    title_font = 24 if len(full_title) > 64 else (28 if len(full_title) > 42 else 32)

    region = str(tender.get("region") or payload.get("region") or "UK").strip().upper()
    m_meta = MARKET_META.get(region, MARKET_META["ALL"])
    region_loc = {
        "UK": "in the United Kingdom",
        "GB": "in the United Kingdom",
        "IE": "in Ireland",
        "CA": "in Canada",
        "AU": "in Australia",
        "EU": "across Europe",
    }.get(region, "in the public sector")

    budget_disp = _format_budget(tender)
    budget_spoken = _format_budget_spoken(tender)
    has_budget = bool(budget_disp)
    dl = str(tender.get("deadline_at") or payload.get("deadline_at") or "").strip()[:10]
    spoken_dl = _iso_date_to_words(dl) if dl else ""
    days = _tender_days_left(tender)
    days_badge = "1 day left" if days == 1 else (f"{days} days left" if days is not None and days > 1 else "Open now")
    contract_term = str((analysis.get("key_dates") or {}).get("contract_duration") or "").strip()

    def _short_item(txt: str, max_len: int = 78) -> str:
        s = re.sub(r"\s+", " ", (txt or "").strip())
        if len(s) <= max_len:
            return s
        return s[:max_len].rsplit(" ", 1)[0].rstrip(",;:-")

    exec_sum = _clean_spoken_summary(
        str(analysis.get("executive_summary") or payload.get("summary") or ""),
        buyer,
        max_chars=160,
    )
    if not exec_sum:
        exec_sum = _clean_spoken_summary(str(payload.get("summary") or ""), buyer, max_chars=200)

    deliverables = [_short_item(str(d), 76) for d in (analysis.get("deliverables") or [])[:3] if str(d).strip()]
    raw_cats = (payload.get("taxonomy") or {}).get("categories") or []
    cat_labels = [str(c).replace("-", " ").title() for c in raw_cats[:3] if c]
    stack_tags = [str(s).strip() for s in (analysis.get("tech_stack_signals") or [])[:5] if str(s).strip()]
    if not stack_tags:
        stack_tags = list(cat_labels)
    reqs = [_short_item(str(r), 76) for r in (analysis.get("mandatory_requirements") or [])[:2] if str(r).strip()]
    ideal_profile = _short_item(str((analysis.get("bid_strategy") or {}).get("ideal_agency_profile") or ""), 130)
    awards = analysis.get("award_criteria") or []
    award_str = " / ".join(
        f"{int(a['weight_pct'])}% {a['name']}"
        for a in awards[:3]
        if isinstance(a, dict) and a.get("weight_pct") and a.get("name")
    )

    variant = select_social_variant()
    theme = "light" if (copy_bundle.get("theme") or variant["theme"]) == "light" else "dark"

    # Build 4-Scene ~58-64s spoken script (Variant A: Money Hook vs Variant B: Title/Scope Hook)
    if has_budget:
        s1_text = _prep_spoken_text(
            f"A {budget_spoken} public sector technology contract is open right now {region_loc}. "
            f"{buyer} is procuring {full_title}" + (f", with proposals due {spoken_dl}." if spoken_dl else ".")
        )
    else:
        s1_text = _prep_spoken_text(
            f"{variant['opener']} {buyer} {region_loc} is procuring {full_title}"
            + (f", with proposals due {spoken_dl}." if spoken_dl else ".")
        )

    deliv_spoken = "; ".join(deliverables[:2]) if deliverables else ""
    s2_text = _prep_spoken_text(
        f"{exec_sum} " + (f"Core deliverables include {deliv_spoken}." if deliv_spoken else "")
    )

    s3_bits: list[str] = []
    if stack_tags:
        s3_bits.append(f"Key technical signals include {', '.join(stack_tags[:4])}.")
    if award_str:
        s3_bits.append(f"Evaluation weighting is {award_str.replace('/', 'and')}.")
    if reqs:
        s3_bits.append(f"Bidders need {reqs[0]}.")
    elif ideal_profile:
        s3_bits.append(ideal_profile + ("" if ideal_profile.endswith(".") else "."))
    s3_text = _prep_spoken_text(" ".join(s3_bits)) if s3_bits else ""

    s4_text = _prep_spoken_text(variant["closer"])

    segments: list[tuple[str, str]] = [("hook", s1_text), ("deliverables", s2_text)]
    if s3_text:
        segments.append(("stack", s3_text))
    segments.append(("cta", s4_text))
    copy_bundle["voiceover_script"] = " ".join(s for _, s in segments)

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="oit_single_ed_") as td:
        tmp = Path(td)
        timings, all_words, mp3_paths, total_audio = asyncio.run(
            _synth_segments_with_words(segments, tmp, voice)
        )
        total_sec = total_audio + 1.4

        af = "highpass=f=80,lowpass=f=12500,acompressor=threshold=-18dB:ratio=2.4:attack=15:release=140,loudnorm=I=-14:TP=-1.5:LRA=9"
        wavs: list[Path] = []
        for i, (p, target_dur) in enumerate(mp3_paths):
            w = tmp / f"seg_{i}.wav"
            subprocess.run(
                ["ffmpeg", "-y", "-i", str(p), "-af", f"apad=whole_dur={target_dur:.3f}", "-t", f"{target_dur:.3f}", str(w)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            wavs.append(w)
        concat_txt = tmp / "concat.txt"
        concat_txt.write_text("\n".join(f"file '{w}'" for w in wavs), encoding="utf-8")
        master_mp3 = tmp / "master.mp3"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-af", f"{af},apad=pad_dur=1.4", "-c:a", "libmp3lame", "-b:a", "192k", str(master_mp3)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

        # Option B: single continuous Pexels portrait video >= narration + 2s (static flat brand fallback if none)
        required_sec = math.ceil(total_sec) + 2
        broll_mp4 = _fetch_pexels_portrait_video(m_meta["pexels"], required_sec, tmp / "broll.mp4")
        broll_tag = f'<video id="brollVideo" src="{broll_mp4.as_uri()}" autoplay muted playsinline></video>' if broll_mp4 else ""

        chunks = [
            {
                "start": all_words[i]["t"],
                "end": round(all_words[min(i + 3, len(all_words) - 1)]["t"] + all_words[min(i + 3, len(all_words) - 1)]["d"] + 0.15, 3),
                "words": all_words[i : i + 4],
            }
            for i in range(0, len(all_words), 4)
        ]

        kicker_parts = [p for p in (contract_term.upper() if len(contract_term) <= 22 else "", days_badge.upper()) if p]
        kicker_str = " · ".join(kicker_parts) if kicker_parts else f"LIVE {m_meta['label'].upper()} TENDER"

        if has_budget:
            cover_inner = f"""
            <div style="font-size:12px;font-weight:800;letter-spacing:0.14em;color:var(--accent);text-transform:uppercase;margin-bottom:10px;">
              ESTIMATED CONTRACT VALUE
            </div>
            <div style="font-family:'Newsreader',Georgia,serif;font-size:64px;font-weight:700;line-height:0.98;letter-spacing:-0.03em;color:var(--signal);margin-bottom:18px;">
              {html.escape(budget_disp)}
            </div>
            <div style="font-size:12px;font-weight:800;letter-spacing:0.12em;color:var(--ink-muted);text-transform:uppercase;margin-bottom:18px;padding-bottom:16px;border-bottom:1px solid var(--border);">
              {html.escape(kicker_str)}
            </div>
            <h1 style="font-size:{min(34, title_font + 4)}px;line-height:1.1;margin-bottom:14px;">{html.escape(full_title)}</h1>
            <p style="font-size:15px;font-weight:700;color:var(--accent);">{html.escape(buyer)} · {html.escape(m_meta['spoken'])}</p>
            """
        else:
            cover_inner = f"""
            <div style="font-size:12px;font-weight:800;letter-spacing:0.14em;color:var(--signal);text-transform:uppercase;margin-bottom:14px;">
              {html.escape(kicker_str)}
            </div>
            <h1 style="font-size:{min(38, title_font + 6)}px;line-height:1.08;margin-bottom:16px;">{html.escape(full_title)}</h1>
            <p style="font-size:16px;font-weight:700;color:var(--accent);margin-bottom:14px;">{html.escape(buyer)} · {html.escape(m_meta['spoken'])}</p>
            <p style="font-size:15px;line-height:1.5;color:var(--ink-muted);">Full technical deliverables, stack signals, and bid criteria up next.</p>
            """

        deliv_items_html = "".join(
            f'<li style="padding:10px 0;border-top:1px solid var(--border);font-size:14px;line-height:1.4;color:var(--ink);display:flex;gap:10px;"><span style="color:var(--accent);font-weight:800;">0{i}</span><span>{html.escape(d)}</span></li>'
            for i, d in enumerate(deliverables, 1)
        )
        stack_pills_html = "".join(f'<span class="pill-tag">{html.escape(s)}</span>' for s in stack_tags)
        award_block = (
            f'<div style="padding:12px 0;border-top:1px solid var(--border);border-bottom:1px solid var(--border);margin-bottom:16px;">'
            f'<div style="font-size:11px;font-weight:800;letter-spacing:0.1em;text-transform:uppercase;color:var(--ink-muted);margin-bottom:4px;">EVALUATION SPLIT</div>'
            f'<div style="font-size:18px;font-weight:800;color:var(--accent);">{html.escape(award_str)}</div></div>'
            if award_str
            else ""
        )
        reqs_html = "".join(
            f'<li style="padding:8px 0;border-top:1px solid var(--border);font-size:14px;line-height:1.4;color:var(--ink-muted);">{html.escape(r)}</li>'
            for r in reqs
        )
        reqs_section = (
            f'<div style="font-size:11px;font-weight:800;letter-spacing:0.1em;text-transform:uppercase;color:var(--accent);margin-bottom:6px;">KEY BIDDER REQUIREMENTS</div><ul style="list-style:none;">{reqs_html}</ul>'
            if reqs_html
            else (
                f'<div style="font-size:11px;font-weight:800;letter-spacing:0.1em;text-transform:uppercase;color:var(--accent);margin-bottom:6px;">IDEAL BIDDER PROFILE</div><p style="font-size:14.5px;line-height:1.45;color:var(--ink-muted);">{html.escape(ideal_profile)}</p>'
                if ideal_profile
                else ""
            )
        )

        stage_html = f"""<!doctype html><html lang="en" data-theme="{theme}"><head><meta charset="utf-8">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Newsreader:opsz,wght@6..72,600;6..72,700&family=Plus+Jakarta+Sans:wght@500;600;700;800&display=swap" rel="stylesheet">
<style>
  [data-theme="dark"] {{
    --bg: #0b0f17; --scrim: rgba(11, 15, 23, 0.58); --border: rgba(243, 244, 246, 0.18);
    --ink: #f9fafb; --ink-muted: #e5e7eb; --accent: #38bdf8; --signal: #f59e0b;
    --kw-dim: #9ca3af; --kw-spoken: #ffffff; --kw-active: #f59e0b;
    --cap-shadow: 0 2px 12px rgba(0, 0, 0, 0.92);
  }}
  [data-theme="light"] {{
    --bg: #f6f5f1; --scrim: rgba(246, 245, 241, 0.72); --border: rgba(17, 24, 39, 0.18);
    --ink: #111827; --ink-muted: #1f2937; --accent: #0b4f6c; --signal: #b45309;
    --kw-dim: #6b7280; --kw-spoken: #111827; --kw-active: #0b4f6c;
    --cap-shadow: 0 1px 10px rgba(246, 245, 241, 0.95);
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{ width: 450px; height: 800px; overflow: hidden; background: var(--bg); color: var(--ink); font-family: 'Plus Jakarta Sans', -apple-system, sans-serif; }}
  #brollVideo {{ position: fixed; inset: 0; width: 450px; height: 800px; object-fit: cover; z-index: 0; opacity: 1; }}
  .scrim {{ position: fixed; inset: 0; background: var(--scrim); z-index: 1; }}
  .stage {{ position: relative; z-index: 2; width: 450px; height: 800px; padding: 36px 32px 30px; display: flex; flex-direction: column; justify-content: space-between; }}
  .masthead {{ display: flex; align-items: center; justify-content: space-between; padding-bottom: 14px; border-bottom: 1px solid var(--border); }}
  .wordmark {{ display: inline-flex; align-items: center; gap: 8px; font-family: 'Newsreader', Georgia, serif; font-weight: 600; font-size: 16px; letter-spacing: 0.055em; text-transform: uppercase; color: var(--ink); white-space: nowrap; }}
  .wordmark-mark {{ width: 22px; height: 16.5px; flex-shrink: 0; display: block; }}
  .tag {{ font-size: 11px; font-weight: 700; letter-spacing: 0.12em; text-transform: uppercase; color: var(--accent); }}
  .scene {{ position: absolute; left: 32px; right: 32px; top: 92px; bottom: 158px; display: flex; flex-direction: column; justify-content: center; opacity: 0; pointer-events: none; transition: opacity 0.35s ease; }}
  .scene.active {{ opacity: 1; }}
  h1, h2 {{ font-family: 'Newsreader', Georgia, serif; font-weight: 700; letter-spacing: -0.02em; color: var(--ink); }}
  .reveal {{ opacity: 0; transform: translateY(14px); transition: opacity 0.42s cubic-bezier(0.22,1,0.36,1), transform 0.42s cubic-bezier(0.22,1,0.36,1); }}
  .reveal.in {{ opacity: 1; transform: translateY(0); }}
  .pill-tag {{ font-size: 12px; font-weight: 700; padding: 5px 10px; border: 1px solid var(--border); border-radius: 6px; }}
  .btn-cta {{ display: inline-block; background: #f59e0b; color: #0b0f17; font-size: 18px; font-weight: 800; padding: 16px 26px; border-radius: 8px; }}
  .caption-zone {{ position: absolute; left: 26px; right: 26px; bottom: 68px; height: 74px; display: flex; align-items: center; justify-content: center; text-align: center; z-index: 10; }}
  .caption-pill {{ display: inline-flex; flex-wrap: wrap; justify-content: center; gap: 6px; padding: 4px 8px; background: transparent; border: none; font-size: 19px; font-weight: 800; line-height: 1.25; text-shadow: var(--cap-shadow); }}
  .kw {{ color: var(--kw-dim); transition: color 0.08s ease; }} .kw.spoken {{ color: var(--kw-spoken); }} .kw.active {{ color: var(--kw-active); }}
  .footer {{ display: flex; align-items: center; justify-content: space-between; padding-top: 12px; border-top: 1px solid var(--border); font-size: 12px; font-weight: 700; color: var(--ink-muted); }}
  .progress-track {{ width: 110px; height: 4px; background: var(--border); border-radius: 2px; overflow: hidden; }}
  .progress-fill {{ height: 100%; width: 0%; background: var(--accent); transition: width 0.25s linear; }}
  #cursor {{ position: fixed; left: 0; top: 0; width: 38px; height: 38px; z-index: 99; opacity: 0; transform: translate(330px, 700px); transition: transform 0.7s cubic-bezier(0.22,1,0.36,1), opacity 0.25s ease; filter: drop-shadow(0 3px 6px rgba(0,0,0,0.45)); }}
  #ripple {{ position: fixed; width: 22px; height: 22px; margin: -11px 0 0 -11px; border-radius: 999px; border: 3px solid #f59e0b; z-index: 98; opacity: 0; }}
  @keyframes rip {{ 0% {{ opacity: 0.95; transform: scale(0.4); }} 100% {{ opacity: 0; transform: scale(2.8); }} }}
  .rip-go {{ animation: rip 0.8s ease-out forwards; }}
</style></head><body>
{broll_tag}
<div class="scrim"></div>
<div class="stage">
  <div class="masthead"><div class="wordmark">{LOGO_SVG}<span>Open IT Tenders</span></div><div class="tag" id="topTag">LIVE {html.escape(m_meta['label'].upper())} TENDER</div></div>

  <div class="scene active" id="scene_hook">{cover_inner}</div>

  <div class="scene" id="scene_deliverables">
    <div class="reveal" data-step="d_kicker" style="font-size:12px;font-weight:800;letter-spacing:0.12em;color:var(--signal);text-transform:uppercase;margin-bottom:8px;">SCOPE &amp; DELIVERABLES</div>
    <h2 class="reveal" data-step="d_head" style="font-size:28px;line-height:1.12;margin-bottom:14px;">What {html.escape(buyer)} Needs Built</h2>
    <p class="reveal" data-step="d_sum" style="font-size:14.5px;line-height:1.48;color:var(--ink-muted);margin-bottom:16px;">{html.escape(exec_sum)}</p>
    <ul class="reveal" data-step="d_list" style="list-style:none;">{deliv_items_html}</ul>
  </div>

  <div class="scene" id="scene_stack">
    <div class="reveal" data-step="s_kicker" style="font-size:12px;font-weight:800;letter-spacing:0.12em;color:var(--signal);text-transform:uppercase;margin-bottom:8px;">STACK &amp; QUALIFICATION SIGNALS</div>
    <h2 class="reveal" data-step="s_head" style="font-size:28px;line-height:1.12;margin-bottom:14px;">Tech Stack &amp; Good-to-Haves</h2>
    <div class="reveal" data-step="s_tags" style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:18px;">{stack_pills_html}</div>
    <div class="reveal" data-step="s_award">{award_block}</div>
    <div class="reveal" data-step="s_reqs">{reqs_section}</div>
  </div>

  <div class="scene" id="scene_cta">
    <div class="reveal" data-step="c_kicker" style="font-size:12px;font-weight:700;letter-spacing:0.14em;text-transform:uppercase;color:var(--accent);margin-bottom:12px;">FULL BRIEF &amp; DOCUMENTS</div>
    <h1 class="reveal" data-step="c_head" style="font-size:37px;line-height:1.08;margin-bottom:16px;">Access official documents &amp; bid criteria</h1>
    <p class="reveal" data-step="c_sub" style="font-size:15px;line-height:1.48;color:var(--ink-muted);margin-bottom:24px;">Submission portal links, qualification checklists, and matched tenders across UK, Ireland, Canada, Australia, and Europe.</p>
    <div class="reveal" data-step="c_btn">
      <span class="btn-cta" id="ctaBtn">Start 3-day free trial</span>
      <div style="margin-top:16px;font-size:16px;font-weight:700;color:var(--ink);">openittenders.com</div>
      <div style="margin-top:8px;font-size:13px;font-weight:600;color:var(--ink-muted);">Share with someone in your community who bids on contracts like this</div>
    </div>
  </div>

  <div class="caption-zone"><div class="caption-pill" id="captionPill" style="opacity:0;"></div></div>
  <div class="footer"><span>openittenders.com</span><div class="progress-track"><div class="progress-fill" id="prog"></div></div></div>
</div>
<div id="ripple"></div>
<div id="cursor"><svg viewBox="0 0 28 28" width="38" height="38" xmlns="http://www.w3.org/2000/svg"><path d="M4 2 L4 23 L9.8 17.8 L13.8 26 L17.1 24.4 L13.1 16.2 L21 16.2 Z" fill="#ffffff" stroke="#111111" stroke-width="2" stroke-linejoin="round"/></svg></div>
<script>
window.__CHUNKS = {json.dumps(chunks)};
window.__TIMINGS = {json.dumps(timings)};
window.__TOTAL = {round(total_sec, 3)};
window.__START_ANIM = () => {{
  const t0 = performance.now();
  const pill = document.getElementById('captionPill');
  const prog = document.getElementById('prog');
  const fired = new Set();
  function tick() {{
    const sec = (performance.now() - t0) / 1000.0;
    prog.style.width = Math.min(100, (sec / window.__TOTAL) * 100).toFixed(1) + '%';
    let activeChunk = null;
    for (const ch of window.__CHUNKS) {{ if (sec >= ch.start && sec <= ch.end) {{ activeChunk = ch; break; }} }}
    if (activeChunk) {{
      pill.style.opacity = '1';
      pill.innerHTML = activeChunk.words.map(w => {{
        let cls = 'kw';
        if (sec >= w.t && sec <= w.t + Math.max(w.d, 0.16)) cls = 'kw active';
        else if (sec > w.t) cls = 'kw spoken';
        return `<span class="${{cls}}">${{w.w}}</span>`;
      }}).join(' ');
    }} else {{ pill.style.opacity = '0'; }}
    for (const seg of window.__TIMINGS) {{
      if (seg.key === 'deliverables' && sec >= seg.start && !fired.has('d0')) {{
        fired.add('d0');
        document.querySelectorAll('.scene').forEach(e => e.classList.remove('active'));
        const sc = document.getElementById('scene_deliverables');
        sc.classList.add('active');
        document.getElementById('topTag').textContent = 'DELIVERABLES';
        sc.querySelector('[data-step="d_kicker"]')?.classList.add('in');
        sc.querySelector('[data-step="d_head"]')?.classList.add('in');
        sc.querySelector('[data-step="d_sum"]')?.classList.add('in');
      }}
      if (seg.key === 'deliverables' && sec >= seg.start + 2.6 && !fired.has('d1')) {{
        fired.add('d1');
        document.getElementById('scene_deliverables')?.querySelector('[data-step="d_list"]')?.classList.add('in');
      }}
      if (seg.key === 'stack' && sec >= seg.start && !fired.has('s0')) {{
        fired.add('s0');
        document.querySelectorAll('.scene').forEach(e => e.classList.remove('active'));
        const sc = document.getElementById('scene_stack');
        sc.classList.add('active');
        document.getElementById('topTag').textContent = 'GOOD-TO-HAVES';
        sc.querySelector('[data-step="s_kicker"]')?.classList.add('in');
        sc.querySelector('[data-step="s_head"]')?.classList.add('in');
        sc.querySelector('[data-step="s_tags"]')?.classList.add('in');
      }}
      if (seg.key === 'stack' && sec >= seg.start + 2.2 && !fired.has('s1')) {{
        fired.add('s1');
        const sc = document.getElementById('scene_stack');
        sc.querySelector('[data-step="s_award"]')?.classList.add('in');
        sc.querySelector('[data-step="s_reqs"]')?.classList.add('in');
      }}
      if (seg.key === 'cta' && sec >= seg.start && !fired.has('c0')) {{
        fired.add('c0');
        document.querySelectorAll('.scene').forEach(e => e.classList.remove('active'));
        const sc = document.getElementById('scene_cta');
        sc.classList.add('active');
        document.getElementById('topTag').textContent = '3-DAY FREE TRIAL';
        sc.querySelector('[data-step="c_kicker"]')?.classList.add('in');
        sc.querySelector('[data-step="c_head"]')?.classList.add('in');
      }}
      if (seg.key === 'cta' && sec >= seg.start + 0.9 && !fired.has('c1')) {{
        fired.add('c1');
        const sc = document.getElementById('scene_cta');
        sc.querySelector('[data-step="c_sub"]')?.classList.add('in');
        sc.querySelector('[data-step="c_btn"]')?.classList.add('in');
      }}
      if (seg.key === 'cta' && sec >= seg.start + 2.8 && !fired.has('c_cur')) {{
        fired.add('c_cur');
        const r = document.getElementById('ctaBtn').getBoundingClientRect();
        const cur = document.getElementById('cursor');
        cur.style.opacity = '1';
        requestAnimationFrame(() => {{ cur.style.transform = `translate(${{Math.round(r.left + r.width*0.55)}}px, ${{Math.round(r.top + r.height*0.55)}}px)`; }});
      }}
      if (seg.key === 'cta' && sec >= seg.start + 3.6 && !fired.has('c_rip')) {{
        fired.add('c_rip');
        const r = document.getElementById('ctaBtn').getBoundingClientRect();
        const rip = document.getElementById('ripple');
        rip.style.left = Math.round(r.left + r.width*0.55) + 'px';
        rip.style.top = Math.round(r.top + r.height*0.55) + 'px';
        rip.classList.add('rip-go');
      }}
    }}
    if (sec < window.__TOTAL + 0.5) requestAnimationFrame(tick);
  }}
  requestAnimationFrame(tick);
}};
</script></body></html>"""

        html_path = tmp / "single_stage.html"
        html_path.write_text(stage_html, encoding="utf-8")

        with sync_playwright() as pw:
            b = pw.chromium.launch(headless=True)
            ctx = b.new_context(
                viewport={"width": 450, "height": 800},
                device_scale_factor=1,
                record_video_dir=str(tmp),
                record_video_size={"width": 450, "height": 800},
            )
            t0 = time.monotonic()
            p = ctx.new_page()
            p.goto(html_path.as_uri(), wait_until="domcontentloaded", timeout=30000)
            try:
                p.evaluate("() => document.fonts.ready")
            except Exception:
                pass
            p.wait_for_timeout(400)
            load_offset = round(time.monotonic() - t0, 3)
            p.evaluate("window.__START_ANIM()")
            p.wait_for_timeout(int((total_sec + 0.4) * 1000))
            raw_webm = Path(p.video.path())
            ctx.close()
            b.close()

        subprocess.run(
            [
                "ffmpeg", "-y",
                "-ss", f"{load_offset:.3f}", "-i", str(raw_webm),
                "-i", str(master_mp3),
                "-vf", f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:flags=lanczos",
                "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k",
                "-shortest", "-movflags", "+faststart",
                str(output_mp4),
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    return round(total_sec, 2)
