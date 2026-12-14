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
VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920


def _polish_script_for_tts(script_text: str) -> str:
    """Make spoken text sound natural and conversational instead of robotic."""
    text = " ".join((script_text or "").split())
    text = text.replace("openittenders.com", "Open I T Tenders dot com")
    text = text.replace(" — ", ", ").replace(" – ", ", ")
    text = text.replace(" / ", " or ")
    return text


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
) -> Path:
    """Record a 9:16 (1080x1920) smooth-scroll walkthrough of tender_url and mux audio."""
    from playwright.sync_api import sync_playwright

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    # 540x960 @ 2x DPR gives crisp mobile typography scaled cleanly to 1080x1920
    vp_w, vp_h = 540, 960

    with tempfile.TemporaryDirectory(prefix="oit_social_vid_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context(
                viewport={"width": vp_w, "height": vp_h},
                device_scale_factor=2,
                locale="en-GB",
                user_agent=(
                    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
                    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
                ),
                record_video_dir=str(tmp_path),
                record_video_size={"width": VIDEO_WIDTH, "height": VIDEO_HEIGHT},
            )
            page = context.new_page()
            page.goto(tender_url, wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_selector("main h1", timeout=15000)
            except Exception:
                pass

            # Guard against Cloudflare Pages SPA fallback serving the homepage instead of the tender
            h1_text = (page.evaluate("() => (document.querySelector('main h1')?.innerText || '').trim()") or "")
            if not h1_text or "open public it tenders, curated daily" in h1_text.lower():
                context.close()
                browser.close()
                raise RuntimeError(
                    f"Target URL {tender_url} rendered homepage fallback instead of tender brief (h1={h1_text!r})"
                )

            # Hold static on the primary title / hero for the first 5 seconds (zero scrolling)
            page.evaluate("window.scrollTo(0, 0)")
            page.wait_for_timeout(int(HERO_HOLD_SECONDS * 1000))

            # Cap scroll depth to the tender brief (stop before Related Tenders / footer)
            scroll_target = int(
                page.evaluate(
                    """() => {
                        const footer = document.querySelector('footer');
                        const related = document.querySelector('#relatedTendersSection, .related-tenders, [data-related-tenders]');
                        const stopEl = related || footer;
                        const maxBriefY = stopEl
                            ? Math.max(stopEl.offsetTop - window.innerHeight + 120, 300)
                            : Math.max(document.body.scrollHeight - window.innerHeight, 300);
                        return Math.min(maxBriefY, 2200);
                    }"""
                )
            )

            # Calm, linear, human-readable scroll over the remaining voiceover duration
            scroll_duration = max(duration_sec - HERO_HOLD_SECONDS - 1.5, 8.0)
            fps = 24
            total_frames = max(int(scroll_duration * fps), 60)
            frame_ms = int((scroll_duration * 1000) / total_frames)
            for i in range(1, total_frames + 1):
                progress = i / total_frames
                # Gentle ease-in-out so start/stop feel natural
                eased = progress * progress * (3.0 - 2.0 * progress)
                y = int(scroll_target * eased)
                page.evaluate(f"window.scrollTo(0, {y})")
                page.wait_for_timeout(frame_ms)

            page.wait_for_timeout(1500)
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
            f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:force_original_aspect_ratio=decrease,"
            f"pad={VIDEO_WIDTH}:{VIDEO_HEIGHT}:(ow-iw)/2:(oh-ih)/2",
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
