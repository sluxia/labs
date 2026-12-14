"""Record 9:16 vertical (1080x1920) tender walkthrough videos with edge-tts voiceover."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import tempfile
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
) -> None:
    import edge_tts

    spoken = _polish_script_for_tts(script_text)
    communicate = edge_tts.Communicate(spoken, voice, rate=rate, pitch=pitch)
    await communicate.save(str(mp3_path))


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


def synthesize_voiceover(script_text: str, mp3_path: Path, voice: str = DEFAULT_VOICE) -> float:
    """Generate MP3 voiceover via edge-tts and return its duration in seconds."""
    mp3_path.parent.mkdir(parents=True, exist_ok=True)
    asyncio.run(_synthesize_edge_tts(script_text, mp3_path, voice))
    return measure_audio_duration(mp3_path, fallback_words=len(script_text.split()))


def record_screen_and_mux(
    *,
    tender_url: str,
    voiceover_mp3: Path,
    output_mp4: Path,
    duration_sec: float,
    theme: str = "dark",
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
            page = context.new_page()
            page.goto(tender_url, wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_selector("main h1", timeout=15000)
            except Exception:
                pass
            page.evaluate(f"document.documentElement.setAttribute('data-theme', '{chosen_theme}')")

            # Guard against Cloudflare Pages SPA fallback serving the homepage instead of the tender
            h1_text = (page.evaluate("() => (document.querySelector('main h1')?.innerText || '').trim()") or "")
            if not h1_text or "open public it tenders, curated daily" in h1_text.lower():
                context.close()
                browser.close()
                raise RuntimeError(
                    f"Target URL {tender_url} rendered homepage fallback instead of tender brief (h1={h1_text!r})"
                )

            # Inject vector CSS spotlight & gentle zoom styles (stays razor-sharp unlike ffmpeg zoompan)
            page.add_style_tag(
                content="""
                .oit-reel-focus {
                    position: relative;
                    z-index: 20;
                    border-radius: 10px;
                    padding: 8px 10px !important;
                    margin-left: -10px !important;
                    margin-right: -10px !important;
                    box-shadow: 0 0 0 2px rgba(245, 184, 46, 0.92), 0 12px 32px rgba(0, 0, 0, 0.28);
                    transform: scale(1.028);
                    transform-origin: center center;
                    transition: transform 0.55s cubic-bezier(0.22, 1, 0.36, 1), box-shadow 0.55s ease;
                }
                .oit-reel-cta-focus {
                    position: relative;
                    z-index: 25;
                    box-shadow: 0 0 0 4px rgba(245, 184, 46, 0.45), 0 0 28px rgba(245, 184, 46, 0.72) !important;
                    transform: scale(1.06);
                    transition: transform 0.55s cubic-bezier(0.22, 1, 0.36, 1), box-shadow 0.55s ease;
                }
                """
            )

            def _smooth_scroll(start_y: int, end_y: int, seconds: float) -> None:
                fps = 24
                frames = max(int(seconds * fps), 24)
                frame_ms = int((seconds * 1000) / frames)
                for idx in range(1, frames + 1):
                    p = idx / frames
                    eased = p * p * (3.0 - 2.0 * p)
                    y = int(start_y + (end_y - start_y) * eased)
                    page.evaluate(f"window.scrollTo(0, {y})")
                    page.wait_for_timeout(frame_ms)

            # Beat 1 (0–5s): Hold static on primary title / hero; spotlight title then key facts
            page.evaluate("window.scrollTo(0, 0)")
            page.evaluate("document.querySelector('article.sheet h1')?.classList.add('oit-reel-focus')")
            page.wait_for_timeout(int((HERO_HOLD_SECONDS * 0.55) * 1000))
            page.evaluate(
                """() => {
                    document.querySelector('article.sheet h1')?.classList.remove('oit-reel-focus');
                    document.querySelector('article.sheet dl')?.classList.add('oit-reel-focus');
                }"""
            )
            page.wait_for_timeout(int((HERO_HOLD_SECONDS * 0.45) * 1000))

            # Locate Beat 2 (Public overview) and Beat 3 (Yellow trial CTA button)
            targets = page.evaluate(
                """() => {
                    const maxScroll = Math.max(document.body.scrollHeight - window.innerHeight, 0);
                    const h2s = Array.from(document.querySelectorAll('article.sheet h2'));
                    const overviewH2 = h2s.find(el => (el.innerText || '').toLowerCase().includes('overview')) || h2s[0];
                    const overviewP = overviewH2 ? overviewH2.nextElementSibling : null;
                    if (overviewP) overviewP.setAttribute('data-oit-overview', '1');
                    const overviewY = overviewH2
                        ? Math.min(Math.max(0, Math.round(overviewH2.getBoundingClientRect().top + window.scrollY - 120)), maxScroll)
                        : Math.min(320, maxScroll);

                    const cta = document.querySelector('a.btn-primary[href*="#access"]')
                        || document.querySelector('a.btn-primary');
                    const ctaY = cta
                        ? Math.min(Math.max(0, Math.round(cta.getBoundingClientRect().top + window.scrollY - window.innerHeight * 0.60)), maxScroll)
                        : Math.min(overviewY + 320, maxScroll);
                    return { overviewY, ctaY };
                }"""
            )
            overview_y = int(targets.get("overviewY", 0))
            cta_y = int(targets.get("ctaY", overview_y))

            # Beat 2 (Middle): Scroll to Public Overview & spotlight the scope paragraph while Ava reads it
            middle_budget = max(duration_sec - HERO_HOLD_SECONDS - CTA_HOLD_SECONDS, 8.0)
            scroll1_sec = min(3.0, middle_budget * 0.25)
            scroll2_sec = min(3.5, middle_budget * 0.25)
            overview_hold_sec = max(middle_budget - scroll1_sec - scroll2_sec, 3.0)

            page.evaluate("document.querySelector('article.sheet dl')?.classList.remove('oit-reel-focus')")
            _smooth_scroll(0, overview_y, scroll1_sec)
            page.evaluate("document.querySelector('[data-oit-overview=\"1\"]')?.classList.add('oit-reel-focus')")
            page.wait_for_timeout(int(overview_hold_sec * 1000))
            page.evaluate("document.querySelector('[data-oit-overview=\"1\"]')?.classList.remove('oit-reel-focus')")

            # Beat 3 (Closing ~6s): Scroll to the yellow trial CTA button, zoom & glow, and hold for the upsell
            _smooth_scroll(overview_y, cta_y, scroll2_sec)
            page.evaluate(
                """() => {
                    const cta = document.querySelector('a.btn-primary[href*="#access"]')
                        || document.querySelector('a.btn-primary');
                    if (cta) cta.classList.add('oit-reel-cta-focus');
                }"""
            )
            page.wait_for_timeout(int((CTA_HOLD_SECONDS + 1.0) * 1000))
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
