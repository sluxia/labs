"""Record 9:16 vertical (1080x1920) tender walkthrough videos with edge-tts voiceover."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

DEFAULT_VOICE = "en-GB-RyanNeural"
VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920


async def _synthesize_edge_tts(script_text: str, mp3_path: Path, voice: str) -> None:
    import edge_tts

    communicate = edge_tts.Communicate(script_text, voice)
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
            page.wait_for_timeout(2000)

            # Smoothly scroll down the tender brief over the voiceover duration
            total_height = page.evaluate("() => Math.max(document.body.scrollHeight - window.innerHeight, 400)")
            steps = max(20, int(duration_sec * 2))
            step_ms = int((max(duration_sec - 2.5, 8.0) * 1000) / steps)
            for i in range(1, steps + 1):
                y = int((total_height * i) / steps)
                page.evaluate(f"window.scrollTo({{ top: {y}, behavior: 'smooth' }})")
                page.wait_for_timeout(step_ms)

            page.wait_for_timeout(1200)
            video = page.video
            context.close()
            browser.close()
            raw_webm = Path(video.path())

        if not shutil.which("ffmpeg"):
            raise RuntimeError("ffmpeg is required to mux screen recording and voiceover MP3")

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
            "160k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(output_mp4),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg mux failed: {proc.stderr.strip()}")

    return output_mp4
