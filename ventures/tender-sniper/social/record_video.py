"""Record 9:16 vertical (1080x1920) tender walkthrough videos with edge-tts voiceover."""

from __future__ import annotations

import asyncio
import html
import json
import math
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
    buyer = str(tender.get("buyer_name") or (payload.get("buyer") or {}).get("name") or "Public Buyer").strip()
    if buyer.isupper() and len(buyer) > 6:
        buyer = buyer.title()
    raw_title = str(tender.get("title") or payload.get("title") or "Public Sector IT Opportunity").strip()
    full_title = clean_full_roundup_title(raw_title, buyer)
    title_font = 25 if len(full_title) > 72 else (28 if len(full_title) > 48 else 32)

    region = str(tender.get("region") or payload.get("region") or "UK").strip().upper()
    m_meta = MARKET_META.get(region, MARKET_META["ALL"])
    budget_disp = _format_budget(tender)
    budget_spoken = _format_budget_spoken(tender)
    dl = str(tender.get("deadline_at") or payload.get("deadline_at") or "").strip()[:10]
    spoken_dl = _iso_date_to_words(dl) if dl else ""
    days = _tender_days_left(tender)
    days_badge = "1 day left" if days == 1 else (f"{days} days left" if days is not None and days > 1 else "Open now")

    scope = _clean_spoken_summary(str(payload.get("summary") or ""), buyer, max_chars=185)
    if not scope:
        scope = _clean_spoken_summary(str(payload.get("summary") or ""), buyer, max_chars=240)

    raw_cats = (payload.get("taxonomy") or {}).get("categories") or []
    cat_labels = [str(c).replace("-", " ").title() for c in raw_cats[:3] if c]
    if days is not None and days >= 1:
        cat_labels.append(days_badge)

    variant = select_social_variant()
    theme = "light" if (copy_bundle.get("theme") or variant["theme"]) == "light" else "dark"

    # Build crisp 3-scene spoken beats synced to Hook -> Brief -> CTA
    hook_spoken = _prep_spoken_text(variant["opener"])
    region_loc = {
        "UK": "in the United Kingdom",
        "GB": "in the United Kingdom",
        "IE": "in Ireland",
        "CA": "in Canada",
        "AU": "in Australia",
        "EU": "across Europe",
    }.get(region, "in the public sector")
    brief_parts = [f"{buyer} {region_loc}"]
    if budget_spoken:
        brief_parts.append(f"just opened a {budget_spoken} contract for {full_title}")
    else:
        brief_parts.append(f"just opened a public sector contract for {full_title}")
    if spoken_dl:
        brief_parts[-1] += f", with bids due {spoken_dl}."
    else:
        brief_parts[-1] += "."
    if scope:
        brief_parts.append(scope)
    brief_spoken = _prep_spoken_text(" ".join(brief_parts))
    cta_spoken = _prep_spoken_text(variant["closer"])

    segments = [("hook", hook_spoken), ("brief", brief_spoken), ("cta", cta_spoken)]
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

        kicker_bits = [b for b in (budget_disp, days_badge.upper()) if b]
        kicker_line = " · ".join(kicker_bits) if kicker_bits else f"LIVE {m_meta['label'].upper()} TENDER"

        metrics_cells = []
        if budget_disp:
            metrics_cells.append(f'<div><div class="m-label">Estimated Value</div><div class="m-val accent">{html.escape(budget_disp)}</div></div>')
        if dl:
            metrics_cells.append(f'<div><div class="m-label">Deadline</div><div class="m-val">{html.escape(dl)}</div></div>')
        metrics_html = (
            f'<div class="rule" data-step="rule1"></div><div class="metrics reveal" data-step="metrics">{"".join(metrics_cells)}</div><div class="rule" data-step="rule2" style="margin-bottom:18px;"></div>'
            if metrics_cells
            else '<div class="rule" data-step="rule1" style="margin-bottom:18px;"></div>'
        )
        tags_html = "".join(f'<span class="pill-tag">{html.escape(lbl)}</span>' for lbl in cat_labels)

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
  .rule {{ height: 1px; background: var(--border); width: 0%; transition: width 0.5s cubic-bezier(0.22,1,0.36,1); }}
  .rule.in {{ width: 100%; }}
  .metrics {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 16px; padding: 14px 0; }}
  .m-label {{ font-size: 11px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; color: var(--ink-muted); margin-bottom: 4px; }}
  .m-val {{ font-size: 21px; font-weight: 800; color: var(--ink); }}
  .m-val.accent {{ color: var(--accent); }}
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

  <div class="scene active" id="scene_hook">
    <div style="font-size:12px;font-weight:800;letter-spacing:0.14em;color:var(--signal);text-transform:uppercase;margin-bottom:14px;">{html.escape(kicker_line)}</div>
    <h1 style="font-size:{min(40, title_font + 8)}px;line-height:1.08;margin-bottom:16px;">{html.escape(full_title)}</h1>
    <p style="font-size:16px;font-weight:700;color:var(--accent);margin-bottom:12px;">{html.escape(buyer)} · {html.escape(m_meta['spoken'])}</p>
    <p style="font-size:15px;line-height:1.5;color:var(--ink-muted);">Public-sector technology contract open for agency proposals right now.</p>
  </div>

  <div class="scene" id="scene_brief">
    <div class="reveal" data-step="buyer" style="font-size:12px;font-weight:800;letter-spacing:0.1em;color:var(--accent);text-transform:uppercase;margin-bottom:8px;">{html.escape(buyer)} · {html.escape(region)}</div>
    <h2 class="reveal" data-step="title" style="font-size:{title_font}px;line-height:1.13;margin-bottom:18px;">{html.escape(full_title)}</h2>
    {metrics_html}
    <div class="reveal" data-step="scope">
      <div style="font-size:11px;font-weight:800;letter-spacing:0.1em;text-transform:uppercase;color:var(--signal);margin-bottom:8px;">WHAT THEY NEED</div>
      <p style="font-size:15px;line-height:1.52;color:var(--ink-muted);margin-bottom:16px;">{html.escape(scope)}</p>
    </div>
    <div class="reveal" data-step="tags" style="display:flex;flex-wrap:wrap;gap:8px;">{tags_html}</div>
  </div>

  <div class="scene" id="scene_cta">
    <div class="reveal" data-step="kicker" style="font-size:12px;font-weight:700;letter-spacing:0.14em;text-transform:uppercase;color:var(--accent);margin-bottom:12px;">DAILY MATCHED BRIEFINGS</div>
    <h1 class="reveal" data-step="headline" style="font-size:38px;line-height:1.08;margin-bottom:16px;">Get matched public-sector briefs delivered daily</h1>
    <p class="reveal" data-step="sub" style="font-size:15px;line-height:1.48;color:var(--ink-muted);margin-bottom:26px;">Structured requirements, buyer context, and deadlines across UK, Ireland, Canada, Australia, and Europe.</p>
    <div class="reveal" data-step="btn">
      <span class="btn-cta" id="ctaBtn">Start 3-day free trial</span>
      <div style="margin-top:16px;font-size:16px;font-weight:700;color:var(--ink);">openittenders.com</div>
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
      if (seg.key === 'brief' && sec >= seg.start && !fired.has('b0')) {{
        fired.add('b0');
        document.querySelectorAll('.scene').forEach(e => e.classList.remove('active'));
        const sc = document.getElementById('scene_brief');
        sc.classList.add('active');
        document.getElementById('topTag').textContent = 'TENDER BRIEF';
        sc.querySelector('[data-step="buyer"]')?.classList.add('in');
        sc.querySelector('[data-step="title"]')?.classList.add('in');
      }}
      if (seg.key === 'brief' && sec >= seg.start + 1.1 && !fired.has('b1')) {{
        fired.add('b1');
        const sc = document.getElementById('scene_brief');
        sc.querySelector('[data-step="rule1"]')?.classList.add('in');
        sc.querySelector('[data-step="metrics"]')?.classList.add('in');
        sc.querySelector('[data-step="rule2"]')?.classList.add('in');
      }}
      if (seg.key === 'brief' && sec >= seg.start + 3.6 && !fired.has('b2')) {{
        fired.add('b2');
        const sc = document.getElementById('scene_brief');
        sc.querySelector('[data-step="scope"]')?.classList.add('in');
        sc.querySelector('[data-step="tags"]')?.classList.add('in');
      }}
      if (seg.key === 'cta' && sec >= seg.start && !fired.has('c0')) {{
        fired.add('c0');
        document.querySelectorAll('.scene').forEach(e => e.classList.remove('active'));
        const sc = document.getElementById('scene_cta');
        sc.classList.add('active');
        document.getElementById('topTag').textContent = '3-DAY FREE TRIAL';
        sc.querySelector('[data-step="kicker"]')?.classList.add('in');
        sc.querySelector('[data-step="headline"]')?.classList.add('in');
      }}
      if (seg.key === 'cta' && sec >= seg.start + 0.9 && !fired.has('c1')) {{
        fired.add('c1');
        const sc = document.getElementById('scene_cta');
        sc.querySelector('[data-step="sub"]')?.classList.add('in');
        sc.querySelector('[data-step="btn"]')?.classList.add('in');
      }}
      if (seg.key === 'cta' && sec >= seg.start + 2.6 && !fired.has('c_cur')) {{
        fired.add('c_cur');
        const r = document.getElementById('ctaBtn').getBoundingClientRect();
        const cur = document.getElementById('cursor');
        cur.style.opacity = '1';
        requestAnimationFrame(() => {{ cur.style.transform = `translate(${{Math.round(r.left + r.width*0.55)}}px, ${{Math.round(r.top + r.height*0.55)}}px)`; }});
      }}
      if (seg.key === 'cta' && sec >= seg.start + 3.4 && !fired.has('c_rip')) {{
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
