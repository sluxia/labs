"""Record 9:16 vertical (1080x1920) tender walkthrough videos with edge-tts voiceover."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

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
