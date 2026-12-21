"""Idempotent asset bootstrapper for ThreadShort Studio.

Generates starter SFX, pleasant mood BGM loops, 9:16 looping backgrounds,
and context-tagged cutaway + green-screen starter memes so the studio works
out of the box on Day 1.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import (  # noqa: E402
    BACKGROUNDS_DIR,
    BGM_DIR,
    FFMPEG_BIN,
    MEME_CATALOG_PATH,
    MEME_CUTAWAY_DIR,
    MEME_GREENSCREEN_DIR,
    MEME_STICKERS_DIR,
    SFX_DIR,
    ensure_directories,
)

SAMPLE_RATE = 44100


def _write_wav(path: Path, samples: np.ndarray) -> None:
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(samples, -0.95, 0.95)
    pcm = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())


def generate_sfx() -> None:
    # 1. pop.wav
    t = np.linspace(0, 0.14, int(SAMPLE_RATE * 0.14), endpoint=False)
    freq = 420 + 520 * np.exp(-t * 35)
    env = np.exp(-t * 28)
    _write_wav(SFX_DIR / "pop.wav", 0.7 * np.sin(2 * np.pi * np.cumsum(freq) / SAMPLE_RATE) * env)

    # 2. ding.wav
    t = np.linspace(0, 0.7, int(SAMPLE_RATE * 0.7), endpoint=False)
    sig = 0.55 * np.sin(2 * np.pi * 1318.5 * t) * np.exp(-t * 5.5) + 0.25 * np.sin(2 * np.pi * 2637.0 * t) * np.exp(-t * 8.0)
    _write_wav(SFX_DIR / "ding.wav", sig)

    # 3. vine_boom.wav
    t = np.linspace(0, 1.0, int(SAMPLE_RATE * 1.0), endpoint=False)
    f = 135 * np.exp(-t * 4.5) + 38
    phase = 2 * np.pi * np.cumsum(f) / SAMPLE_RATE
    thump = np.tanh(2.2 * np.sin(phase)) * np.exp(-t * 3.8)
    _write_wav(SFX_DIR / "vine_boom.wav", 0.85 * thump)

    # 4. huh.wav (rising confused double-tone)
    t1 = np.linspace(0, 0.22, int(SAMPLE_RATE * 0.22), endpoint=False)
    f1 = 220 + 180 * (t1 / 0.22)
    part1 = 0.6 * np.sin(2 * np.pi * np.cumsum(f1) / SAMPLE_RATE) * np.sin(np.pi * t1 / 0.22)
    t2 = np.linspace(0, 0.28, int(SAMPLE_RATE * 0.28), endpoint=False)
    f2 = 340 + 210 * (t2 / 0.28)
    part2 = 0.7 * np.sin(2 * np.pi * np.cumsum(f2) / SAMPLE_RATE) * np.exp(-t2 * 4.0)
    _write_wav(SFX_DIR / "huh.wav", np.concatenate([part1, np.zeros(2200), part2]))

    # 5. explosion.wav
    t = np.linspace(0, 1.3, int(SAMPLE_RATE * 1.3), endpoint=False)
    rng = np.random.default_rng(42)
    noise = rng.normal(0, 1, len(t))
    # Simple low-pass via cumulative smoothing
    kernel = np.ones(18) / 18.0
    rumble = np.convolve(noise, kernel, mode="same")
    sub = np.sin(2 * np.pi * 52 * t) * np.exp(-t * 2.5)
    env = np.exp(-t * 2.8)
    _write_wav(SFX_DIR / "explosion.wav", np.tanh((rumble * 1.8 + sub * 0.8) * env))

    # 6. laugh.wav (bouncy staccato chuckle)
    chunks = []
    for pitch in [480, 440, 410, 380, 350]:
        tb = np.linspace(0, 0.11, int(SAMPLE_RATE * 0.11), endpoint=False)
        b = 0.55 * np.sin(2 * np.pi * pitch * tb) * np.sin(np.pi * tb / 0.11)
        chunks.extend([b, np.zeros(int(SAMPLE_RATE * 0.04))])
    _write_wav(SFX_DIR / "laugh.wav", np.concatenate(chunks))

    # 7. click.wav
    t = np.linspace(0, 0.06, int(SAMPLE_RATE * 0.06), endpoint=False)
    _write_wav(SFX_DIR / "click.wav", 0.75 * np.sin(2 * np.pi * 1800 * t) * np.exp(-t * 80))

    # 8. whoosh.wav
    t = np.linspace(0, 0.35, int(SAMPLE_RATE * 0.35), endpoint=False)
    rng = np.random.default_rng(7)
    n = rng.normal(0, 1, len(t))
    k = np.ones(12) / 12.0
    sw = np.convolve(n, k, mode="same") * np.sin(np.pi * t / 0.35) ** 1.5
    _write_wav(SFX_DIR / "whoosh.wav", 0.65 * sw)

    # 9. tv_static.wav
    t = np.linspace(0, 0.45, int(SAMPLE_RATE * 0.45), endpoint=False)
    rng = np.random.default_rng(99)
    static = rng.normal(0, 0.35, len(t)) + 0.25 * np.sin(2 * np.pi * 1000 * t)
    _write_wav(SFX_DIR / "tv_static.wav", static * 0.6)

    # 10. chime_soft.wav
    t = np.linspace(0, 1.1, int(SAMPLE_RATE * 1.1), endpoint=False)
    chime = (
        0.35 * np.sin(2 * np.pi * 523.25 * t)
        + 0.25 * np.sin(2 * np.pi * 659.25 * t)
        + 0.20 * np.sin(2 * np.pi * 783.99 * t)
    ) * np.exp(-t * 2.6) * (1 - np.exp(-t * 45))
    _write_wav(SFX_DIR / "chime_soft.wav", chime)


def _synth_chord_loop(path: Path, chords: list[list[float]], bpm: float, mode: str) -> None:
    if path.exists():
        return
    beat_sec = 60.0 / bpm
    total_beats = len(chords) * 4
    total_samples = int(total_beats * beat_sec * SAMPLE_RATE)
    buf = np.zeros(total_samples, dtype=np.float64)

    for idx, freqs in enumerate(chords):
        start_s = int(idx * 4 * beat_sec * SAMPLE_RATE)
        end_s = min(total_samples, int((idx + 1) * 4 * beat_sec * SAMPLE_RATE))
        t = np.linspace(0, (end_s - start_s) / SAMPLE_RATE, end_s - start_s, endpoint=False)
        if mode == "funny":
            # Bouncy arpeggiated plucks
            seg = np.zeros_like(t)
            for b in range(4):
                note = freqs[b % len(freqs)]
                b_start = int(b * beat_sec * SAMPLE_RATE)
                b_end = min(len(t), int((b + 1) * beat_sec * SAMPLE_RATE))
                tb = np.linspace(0, (b_end - b_start) / SAMPLE_RATE, b_end - b_start, endpoint=False)
                pluck = (0.45 * np.sin(2 * np.pi * note * tb) + 0.15 * np.sin(4 * np.pi * note * tb)) * np.exp(-tb * 5.0)
                seg[b_start:b_end] += pluck
            seg += 0.22 * np.sin(2 * np.pi * (freqs[0] / 2) * t) * np.exp(-t * 1.4)
        elif mode == "emotional":
            # Warm soft piano pad
            seg = np.zeros_like(t)
            for f in freqs:
                seg += (0.28 * np.sin(2 * np.pi * f * t) + 0.08 * np.sin(2 * np.pi * f * 2 * t))
            env = (1 - np.exp(-t * 8.0)) * np.exp(-t * 0.65)
            seg *= env
        else:
            # Drama pulse
            seg = np.zeros_like(t)
            for f in freqs:
                seg += 0.22 * np.sin(2 * np.pi * f * t)
            pulse = 0.55 + 0.45 * np.sin(2 * np.pi * (bpm / 60.0) * t)
            seg *= pulse * (1 - np.exp(-t * 12.0))
        buf[start_s:end_s] += seg

    _write_wav(path, buf * 0.65)


def generate_bgm() -> None:
    _synth_chord_loop(
        BGM_DIR / "funny" / "upbeat_plucky.wav",
        [[261.63, 329.63, 392.00, 523.25], [196.00, 246.94, 293.66, 392.00], [220.00, 261.63, 329.63, 440.00], [174.61, 220.00, 261.63, 349.23]],
        bpm=118,
        mode="funny",
    )
    _synth_chord_loop(
        BGM_DIR / "emotional" / "soft_piano_pad.wav",
        [[220.00, 261.63, 329.63], [174.61, 220.00, 261.63], [261.63, 329.63, 392.00], [196.00, 246.94, 293.66]],
        bpm=72,
        mode="emotional",
    )
    _synth_chord_loop(
        BGM_DIR / "drama" / "tension_pulse.wav",
        [[146.83, 174.61, 220.00], [130.81, 164.81, 196.00], [116.54, 146.83, 174.61], [110.00, 138.59, 164.81]],
        bpm=104,
        mode="drama",
    )


def _encode_frames_to_mp4(frames_bytes: list[bytes], width: int, height: int, fps: int, out_path: Path, audio_path: Path | None = None) -> None:
    cmd = [
        FFMPEG_BIN,
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "-",
    ]
    if audio_path and audio_path.exists():
        cmd.extend(["-i", str(audio_path)])
    cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "20"])
    if audio_path and audio_path.exists():
        cmd.extend(["-c:a", "aac", "-b:a", "160k", "-shortest"])
    else:
        cmd.append("-an")
    cmd.append(str(out_path))

    proc = subprocess.run(cmd, input=b"".join(frames_bytes), capture_output=True, check=False)
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="ignore")
        raise RuntimeError(f"FFmpeg failed encoding {out_path.name}: {stderr[-500:]}")


def generate_backgrounds() -> None:
    # Use 540x960 at 30fps and compositor scales cleanly to 1080x1920 — fast & crisp starter loops
    w, h, fps, sec = 540, 960, 30, 8
    total = fps * sec

    # 1. Funny voxel-parkour vibe loop
    funny_bg = BACKGROUNDS_DIR / "funny" / "minecraft_vibe_loop.mp4"
    if not funny_bg.exists():
        frames = []
        y_grid, x_grid = np.mgrid[0:h, 0:w]
        sky_top = np.array([72, 168, 255], dtype=np.float32)
        sky_bot = np.array([185, 232, 255], dtype=np.float32)
        t_sky = (y_grid / h)[:, :, None]
        base_sky = (sky_top * (1 - t_sky) + sky_bot * t_sky).astype(np.uint8)
        for i in range(total):
            p = i / total
            img = Image.fromarray(base_sky.copy())
            draw = ImageDraw.Draw(img)
            # Moving voxel clouds
            for c in range(5):
                cx = int(((c * 140 + p * 540) % 680) - 70)
                cy = 80 + (c % 3) * 70
                draw.rectangle([cx, cy, cx + 110, cy + 28], fill=(255, 255, 255))
            # Scrolling perspective parkour blocks
            for b in range(14):
                z = (b / 14.0 + p) % 1.0
                scale = 0.25 + z * 1.4
                by = int(380 + (z ** 1.45) * 580)
                bx = int(w / 2 + math.sin(b * 1.3) * 120 * scale)
                bw = int(75 * scale)
                bh = int(38 * scale)
                grass = (76, 187, 79) if b % 3 else (245, 198, 66)
                dirt = (128, 86, 54) if b % 3 else (196, 130, 32)
                draw.rectangle([bx - bw, by, bx + bw, by + bh], fill=grass)
                draw.rectangle([bx - bw, by + bh // 3, bx + bw, by + bh], fill=dirt)
            frames.append(img.tobytes())
        _encode_frames_to_mp4(frames, w, h, fps, funny_bg)

    # 2. Emotional night rain bokeh loop
    emo_bg = BACKGROUNDS_DIR / "emotional" / "night_rain_loop.mp4"
    if not emo_bg.exists():
        frames = []
        rng = np.random.default_rng(11)
        drops = [(rng.integers(0, w), rng.integers(0, h), rng.integers(14, 34), rng.uniform(0.8, 1.6)) for _ in range(75)]
        bokeh = [(rng.integers(20, w - 20), rng.integers(150, h - 100), rng.integers(18, 52), tuple(int(c) for c in col)) for col in [(55, 95, 155), (120, 75, 145), (45, 120, 140), (160, 110, 75)] for _ in range(4)]
        y_grid, _ = np.mgrid[0:h, 0:w]
        grad = np.zeros((h, w, 3), dtype=np.uint8)
        grad[:, :, 0] = (12 + 16 * (y_grid / h)).astype(np.uint8)
        grad[:, :, 1] = (16 + 22 * (y_grid / h)).astype(np.uint8)
        grad[:, :, 2] = (34 + 30 * (y_grid / h)).astype(np.uint8)
        for i in range(total):
            p = i / total
            img = Image.fromarray(grad.copy())
            draw = ImageDraw.Draw(img, "RGBA")
            for bx, by, br, col in bokeh:
                dx = int(bx + math.sin(p * 2 * math.pi + by) * 8)
                draw.ellipse([dx - br, by - br, dx + br, by + br], fill=(*col, 42))
            for rx, ry, rlen, spd in drops:
                dy = int((ry + p * h * spd) % h)
                draw.line([rx, dy, rx - 3, dy + rlen], fill=(175, 205, 255, 95), width=2)
            frames.append(img.convert("RGB").tobytes())
        _encode_frames_to_mp4(frames, w, h, fps, emo_bg)

    # 3. Drama neon tunnel loop
    drama_bg = BACKGROUNDS_DIR / "drama" / "neon_tunnel_loop.mp4"
    if not drama_bg.exists():
        frames = []
        for i in range(total):
            p = i / total
            img = Image.new("RGB", (w, h), (16, 14, 30))
            draw = ImageDraw.Draw(img)
            for ring in range(12):
                z = (ring / 12.0 + p) % 1.0
                rx = int(30 + z * 340)
                ry = int(50 + z * 620)
                color = (int(60 + 180 * z), int(35 + 45 * (1 - z)), int(140 + 110 * z))
                draw.rectangle([w // 2 - rx, h // 2 - ry, w // 2 + rx, h // 2 + ry], outline=color, width=4)
            frames.append(img.tobytes())
        _encode_frames_to_mp4(frames, w, h, fps, drama_bg)


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in [
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\arial.ttf",
    ]:
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def _render_meme_clip(
    out_path: Path,
    title: str,
    subtitle: str,
    bg_color: tuple[int, int, int],
    accent: tuple[int, int, int],
    face_mode: str,
    duration_sec: float,
    audio_path: Path | None = None,
    width: int = 560,
    height: int = 440,
) -> None:
    if out_path.exists():
        return
    fps = 30
    total = int(fps * duration_sec)
    font_big = _load_font(44)
    font_small = _load_font(26)
    frames = []
    for i in range(total):
        p = i / max(1, total - 1)
        img = Image.new("RGB", (width, height), bg_color)
        draw = ImageDraw.Draw(img)

        cx, cy = width // 2, height // 2 - 22
        bounce = int(math.sin(p * math.pi * 6) * 8)
        zoom = 1.0 + 0.08 * math.sin(p * math.pi * 2)
        r = int(105 * zoom)

        if face_mode == "explosion":
            # Starburst explosion graphic
            for k in range(16):
                ang = k * (2 * math.pi / 16) + p * 0.4
                r_outer = int((145 + (k % 2) * 45) * (0.7 + 0.5 * math.sin(p * math.pi)))
                pts = [
                    (cx, cy),
                    (cx + int(math.cos(ang - 0.14) * r_outer), cy + int(math.sin(ang - 0.14) * r_outer)),
                    (cx + int(math.cos(ang + 0.14) * r_outer), cy + int(math.sin(ang + 0.14) * r_outer)),
                ]
                draw.polygon(pts, fill=(255, 110 + (k % 2) * 90, 20))
            draw.ellipse([cx - 65, cy - 65, cx + 65, cy + 65], fill=(255, 240, 120))
        else:
            # Cute stylized cat/reaction badge (no green hues when greenscreen!)
            # Cat ears
            draw.polygon([(cx - r + 15, cy - r // 2), (cx - r + 5, cy - r - 32 + bounce), (cx - 25, cy - r + 10)], fill=accent)
            draw.polygon([(cx + r - 15, cy - r // 2), (cx + r - 5, cy - r - 32 + bounce), (cx + 25, cy - r + 10)], fill=accent)
            # Head
            draw.ellipse([cx - r, cy - r + bounce, cx + r, cy + r + bounce], fill=accent, outline=(25, 25, 30), width=5)

            if face_mode == "huh":
                # Big confused eyes + tilted "?"
                draw.ellipse([cx - 52, cy - 32 + bounce, cx - 14, cy + 6 + bounce], fill=(255, 255, 255))
                draw.ellipse([cx + 14, cy - 38 + bounce, cx + 56, cy + 4 + bounce], fill=(255, 255, 255))
                draw.ellipse([cx - 38, cy - 18 + bounce, cx - 22, cy - 2 + bounce], fill=(15, 15, 20))
                draw.ellipse([cx + 28, cy - 22 + bounce, cx + 44, cy - 6 + bounce], fill=(15, 15, 20))
                draw.ellipse([cx - 12, cy + 28 + bounce, cx + 12, cy + 48 + bounce], fill=(20, 20, 25))
            elif face_mode == "side_eye":
                draw.ellipse([cx - 54, cy - 28 + bounce, cx - 14, cy + 4 + bounce], fill=(255, 255, 255))
                draw.ellipse([cx + 14, cy - 28 + bounce, cx + 54, cy + 4 + bounce], fill=(255, 255, 255))
                draw.ellipse([cx - 26, cy - 18 + bounce, cx - 14, cy - 4 + bounce], fill=(15, 15, 20))
                draw.ellipse([cx + 42, cy - 18 + bounce, cx + 54, cy - 4 + bounce], fill=(15, 15, 20))
                draw.line([cx - 26, cy + 34 + bounce, cx + 26, cy + 30 + bounce], fill=(20, 20, 25), width=5)
            elif face_mode == "laugh":
                draw.arc([cx - 55, cy - 28 + bounce, cx - 15, cy + 2 + bounce], 180, 360, fill=(20, 20, 25), width=6)
                draw.arc([cx + 15, cy - 28 + bounce, cx + 55, cy + 2 + bounce], 180, 360, fill=(20, 20, 25), width=6)
                draw.chord([cx - 42, cy + 12 + bounce, cx + 42, cy + 62 + bounce], 0, 180, fill=(220, 65, 85), outline=(20, 20, 25), width=4)
            else:
                draw.ellipse([cx - 45, cy - 26 + bounce, cx - 19, cy + 2 + bounce], fill=(20, 20, 25))
                draw.ellipse([cx + 19, cy - 26 + bounce, cx + 45, cy + 2 + bounce], fill=(20, 20, 25))
                draw.arc([cx - 28, cy + 14 + bounce, cx + 28, cy + 48 + bounce], 0, 180, fill=(20, 20, 25), width=5)

        # Bottom label pill
        if title:
            tw = draw.textlength(title, font=font_big)
            tx = (width - tw) / 2
            ty = height - 96
            draw.rounded_rectangle([tx - 24, ty - 10, tx + tw + 24, ty + 52], radius=16, fill=(20, 20, 28))
            draw.text((tx, ty - 4), title, font=font_big, fill=(255, 230, 80))
        if subtitle:
            sw = draw.textlength(subtitle, font=font_small)
            draw.text(((width - sw) / 2, 22), subtitle, font=font_small, fill=(255, 255, 255))

        frames.append(img.tobytes())

    _encode_frames_to_mp4(frames, width, height, fps, out_path, audio_path=audio_path)


def generate_memes() -> None:
    # Cutaway memes (square reaction inserts with audio)
    _render_meme_clip(
        MEME_CUTAWAY_DIR / "huh_cat.mp4",
        title="HUH?!",
        subtitle="",
        bg_color=(32, 34, 48),
        accent=(242, 238, 225),
        face_mode="huh",
        duration_sec=1.35,
        audio_path=SFX_DIR / "huh.wav",
        width=600,
        height=600,
    )
    _render_meme_clip(
        MEME_CUTAWAY_DIR / "explosion_twist.mp4",
        title="TOANG!!",
        subtitle="",
        bg_color=(24, 18, 26),
        accent=(255, 190, 85),
        face_mode="explosion",
        duration_sec=1.35,
        audio_path=SFX_DIR / "explosion.wav",
        width=600,
        height=600,
    )
    _render_meme_clip(
        MEME_CUTAWAY_DIR / "ok_smooth.mp4",
        title="OKAY 10Đ",
        subtitle="",
        bg_color=(28, 42, 56),
        accent=(245, 210, 145),
        face_mode="ok",
        duration_sec=1.2,
        audio_path=SFX_DIR / "ding.wav",
        width=600,
        height=600,
    )
    _render_meme_clip(
        MEME_CUTAWAY_DIR / "mind_blown.mp4",
        title="HẾT CỨU",
        subtitle="",
        bg_color=(36, 22, 52),
        accent=(255, 180, 120),
        face_mode="explosion",
        duration_sec=1.3,
        audio_path=SFX_DIR / "vine_boom.wav",
        width=600,
        height=600,
    )

    # Green-screen memes (pure #00FF00 background so FFmpeg colorkey strips cleanly)
    _render_meme_clip(
        MEME_GREENSCREEN_DIR / "side_eye_cat.mp4",
        title="Nghi lắm nha",
        subtitle="",
        bg_color=(0, 255, 0),
        accent=(238, 170, 110),
        face_mode="side_eye",
        duration_sec=2.0,
        audio_path=None,
        width=520,
        height=420,
    )
    _render_meme_clip(
        MEME_GREENSCREEN_DIR / "shrug_relatable.mp4",
        title="Chịu luôn á",
        subtitle="",
        bg_color=(0, 255, 0),
        accent=(250, 240, 230),
        face_mode="huh",
        duration_sec=2.0,
        audio_path=None,
        width=520,
        height=420,
    )
    _render_meme_clip(
        MEME_GREENSCREEN_DIR / "laugh_roast.mp4",
        title="Cười xỉu =))",
        subtitle="",
        bg_color=(0, 255, 0),
        accent=(255, 200, 120),
        face_mode="laugh",
        duration_sec=2.0,
        audio_path=None,
        width=520,
        height=420,
    )

    catalog = [
        {
            "id": "huh_cat",
            "name": "Mèo Huh?! (Ngơ ngác / Bất ngờ)",
            "file": "memes/cutaway/huh_cat.mp4",
            "type": "cutaway",
            "placement": "after",
            "intent_tags": ["shock", "confused", "absurd", "what", "ngac_nhien", "vo_tri", "kho_hieu", "bat_on"],
            "context_examples": ["Ủa gì vậy", "tóc bết hay bị sét đánh", "bị ngáo à", "translated from chinese absurd"],
            "default_sfx": "huh",
            "duration_sec": 1.35,
            "scale_width": 620,
        },
        {
            "id": "explosion_twist",
            "name": "Nổ Plot Twist / Toang",
            "file": "memes/cutaway/explosion_twist.mp4",
            "type": "cutaway",
            "placement": "after",
            "intent_tags": ["twist", "breakup", "savage", "chia_tay", "toang", "khét", "drama"],
            "context_examples": ["mình chia tay nha em", "kết quả của phép chia", "plot twist chấn động"],
            "default_sfx": "explosion",
            "duration_sec": 1.35,
            "scale_width": 620,
        },
        {
            "id": "side_eye_cat",
            "name": "Mèo Liếc Mắt (Phông xanh)",
            "file": "memes/greenscreen/side_eye_cat.mp4",
            "type": "greenscreen",
            "placement": "during",
            "intent_tags": ["sus", "dirty", "flirt", "dam", "nghi_ngo", "ca_khia", "pick_me"],
            "context_examples": ["dư thừa năng lượng", "8 chuyện với em chút", "mặt 10đ", "khá dâm"],
            "default_sfx": "vine_boom",
            "duration_sec": 2.0,
            "greenscreen_color": "0x00FF00",
            "greenscreen_similarity": 0.28,
            "greenscreen_blend": 0.12,
            "scale_width": 460,
        },
        {
            "id": "shrug_relatable",
            "name": "Nhún Vai Chịu Thua (Phông xanh)",
            "file": "memes/greenscreen/shrug_relatable.mp4",
            "type": "greenscreen",
            "placement": "during",
            "intent_tags": ["relatable", "shrug", "bat_luc", "diff", "khac_biet", "chiu"],
            "context_examples": ["nói chung khá khác biệt", "không biết nữa", "hết nói nổi"],
            "default_sfx": "pop",
            "duration_sec": 2.0,
            "greenscreen_color": "0x00FF00",
            "greenscreen_similarity": 0.28,
            "greenscreen_blend": 0.12,
            "scale_width": 460,
        },
        {
            "id": "laugh_roast",
            "name": "Cười Khịa / Bể Bụng (Phông xanh)",
            "file": "memes/greenscreen/laugh_roast.mp4",
            "type": "greenscreen",
            "placement": "during",
            "intent_tags": ["laugh", "funny", "roast", "buon_cuoi", "hai_huoc", "sunsilk", "haha"],
            "context_examples": ["mượt hơn sunsilk", "buồn cười thật", "câu này cũ rồi", "không có máy tính à"],
            "default_sfx": "laugh",
            "duration_sec": 2.0,
            "greenscreen_color": "0x00FF00",
            "greenscreen_similarity": 0.28,
            "greenscreen_blend": 0.12,
            "scale_width": 460,
        },
        {
            "id": "ok_smooth",
            "name": "Okay 10 Điểm / Mượt",
            "file": "memes/cutaway/ok_smooth.mp4",
            "type": "cutaway",
            "placement": "after",
            "intent_tags": ["smooth", "agree", "10d", "chuan", "chinh_xac", "duyet"],
            "context_examples": ["chấm điểm", "chuẩn không cần chỉnh", "thật ra học hết rồi"],
            "default_sfx": "ding",
            "duration_sec": 1.2,
            "scale_width": 600,
        },
        {
            "id": "mind_blown",
            "name": "Hết Cứu / Chấn Động (X CN)",
            "file": "memes/cutaway/mind_blown.mp4",
            "type": "cutaway",
            "placement": "after",
            "intent_tags": ["unhinged", "crazy", "chan_dong", "grok", "insane", "mind_blown"],
            "context_examples": ["Translated from Chinese by Grok", "unhinged tweet", "văn thơ bất ổn"],
            "default_sfx": "vine_boom",
            "duration_sec": 1.3,
            "scale_width": 620,
        },
    ]

    if not MEME_CATALOG_PATH.exists():
        MEME_CATALOG_PATH.write_text(json.dumps(catalog, indent=2, ensure_ascii=False), encoding="utf-8")


def bootstrap_all() -> None:
    ensure_directories()
    generate_sfx()
    generate_bgm()
    generate_backgrounds()
    generate_memes()


if __name__ == "__main__":
    bootstrap_all()
    print("Bootstrap complete!")
