"""Create custom 9:16 video backgrounds from gradients, local images/videos, or video URLs."""
from __future__ import annotations

import os
import random
import re
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from app.config import BACKGROUNDS_DIR, CHROME_BIN, FFMPEG_BIN, WORK_DIR

VALID_MOODS = ("funny", "drama", "emotional")
FitMode = Literal["crop", "blur_pad"]


def _safe_mood(mood: str) -> str:
    return mood if mood in VALID_MOODS else "funny"


def _safe_bg_filename(name: str, prefix: str = "custom_bg") -> str:
    raw = re.sub(r"[^0-9A-Za-zÀ-ỹ_-]+", "_", (name or "").strip()).strip("_")
    stem = (raw or f"{prefix}_{uuid.uuid4().hex[:6]}")[:48]
    return f"{stem}.mp4"


def _parse_hex_rgb(hex_color: str, default: tuple[int, int, int] = (15, 23, 42)) -> tuple[int, int, int]:
    s = (hex_color or "").strip().lstrip("#")
    if len(s) == 6:
        try:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
        except ValueError:
            pass
    return default


def _run_ffmpeg(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg error ({res.returncode}): {res.stderr[-700:]}")


def _append_fx_filters(base: str, blur_sigma: float = 0.0, dim_amount: float = 0.0) -> str:
    parts = [base]
    b = max(0.0, min(30.0, float(blur_sigma or 0.0)))
    d = max(0.0, min(0.65, float(dim_amount or 0.0)))
    if b > 0.2:
        parts.append(f"gblur=sigma={b:.1f}")
    if d > 0.01:
        parts.append(f"eq=brightness={-d:.2f}")
    return ",".join(parts)


def create_gradient_background(
    name: str,
    mood: str = "funny",
    color1: str = "#1e1b4b",
    color2: str = "#312e81",
    accent: str = "#ec4899",
    duration_sec: float = 15.0,
    blur_sigma: float = 0.0,
    dim_amount: float = 0.0,
    add_particles: bool = True,
) -> Path:
    """Synthesize a smooth animated 1080x1920 gradient + radial bokeh MP4."""
    dest_mood = _safe_mood(mood)
    out_dir = BACKGROUNDS_DIR / dest_mood
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / _safe_bg_filename(name, "gradient")

    dur = max(4.0, min(60.0, float(duration_sec or 15.0)))
    w, h = 1400, 2480
    c1 = np.array(_parse_hex_rgb(color1, (30, 27, 75)), dtype=np.float32)
    c2 = np.array(_parse_hex_rgb(color2, (49, 46, 129)), dtype=np.float32)
    ca = np.array(_parse_hex_rgb(accent, (236, 72, 153)), dtype=np.float32)

    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    t = 0.65 * yy + 0.35 * xx

    canvas = (1.0 - t[:, :, None]) * c1 + t[:, :, None] * c2
    dist2 = ((xx - 0.72) ** 2) / 0.28 + ((yy - 0.34) ** 2) / 0.22
    glow = np.exp(-dist2 * 1.9)[:, :, None] * 0.62
    canvas = canvas * (1.0 - glow) + ca * glow
    img = Image.fromarray(np.clip(canvas, 0, 255).astype(np.uint8), mode="RGB").convert("RGBA")

    if add_particles:
        rng = random.Random(f"{color1}{color2}{accent}")
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        for _ in range(36):
            r = rng.randint(18, 95)
            cx = rng.randint(60, w - 60)
            cy = rng.randint(60, h - 60)
            alpha = rng.randint(24, 72)
            col = (*[int(x) for x in ca], alpha) if rng.random() > 0.45 else (255, 255, 255, alpha)
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col)
        overlay = overlay.filter(ImageFilter.GaussianBlur(radius=16))
        img = Image.alpha_composite(img, overlay)

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    tmp_png = WORK_DIR / f"grad_{uuid.uuid4().hex[:8]}.png"
    img.convert("RGB").save(tmp_png, quality=92)

    vf_base = "crop=1080:1920:x='(iw-1080)/2*(1+sin(t*0.42))':y='(ih-1920)/2*(1+cos(t*0.33))',setsar=1,fps=30"
    vf = _append_fx_filters(vf_base, blur_sigma=blur_sigma, dim_amount=dim_amount) + ",format=yuv420p"

    try:
        _run_ffmpeg([
            FFMPEG_BIN,
            "-y",
            "-loop",
            "1",
            "-i",
            str(tmp_png),
            "-t",
            f"{dur:.2f}",
            "-vf",
            vf,
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-movflags",
            "+faststart",
            str(out_path),
        ])
    finally:
        tmp_png.unlink(missing_ok=True)

    return out_path


def create_image_background(
    src_image: Path,
    name: str,
    mood: str = "funny",
    fit_mode: FitMode = "crop",
    duration_sec: float = 15.0,
    blur_sigma: float = 0.0,
    dim_amount: float = 0.0,
) -> Path:
    """Animate any local image into a 1080x1920 30fps MP4 background."""
    if not src_image.exists():
        raise FileNotFoundError(f"Source image not found: {src_image}")
    dest_mood = _safe_mood(mood)
    out_dir = BACKGROUNDS_DIR / dest_mood
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / _safe_bg_filename(name, "img_bg")

    dur = max(4.0, min(60.0, float(duration_sec or 15.0)))
    frames = int(round(dur * 30))

    if fit_mode == "blur_pad":
        fc_parts = [
            "[0:v]split=2[bg_raw][fg_raw]",
            "[bg_raw]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,gblur=sigma=28,eq=brightness=-0.12[bg]",
            "[fg_raw]scale=1040:1840:force_original_aspect_ratio=decrease[fg]",
            "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30[base]",
        ]
        last = "base"
        b = max(0.0, min(30.0, float(blur_sigma or 0.0)))
        d = max(0.0, min(0.65, float(dim_amount or 0.0)))
        post_fx = []
        if b > 0.2:
            post_fx.append(f"gblur=sigma={b:.1f}")
        if d > 0.01:
            post_fx.append(f"eq=brightness={-d:.2f}")
        post_fx.append("format=yuv420p")
        fc_parts.append(f"[{last}]{','.join(post_fx)}[outv]")
        _run_ffmpeg([
            FFMPEG_BIN,
            "-y",
            "-loop",
            "1",
            "-i",
            str(src_image),
            "-t",
            f"{dur:.2f}",
            "-filter_complex",
            ";".join(fc_parts),
            "-map",
            "[outv]",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-movflags",
            "+faststart",
            str(out_path),
        ])
    else:
        vf_base = (
            f"scale=1240:2204:force_original_aspect_ratio=increase,"
            f"crop=1240:2204,setsar=1,"
            f"zoompan=z='min(zoom+0.0005,1.12)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30"
        )
        vf = _append_fx_filters(vf_base, blur_sigma=blur_sigma, dim_amount=dim_amount) + ",format=yuv420p"
        _run_ffmpeg([
            FFMPEG_BIN,
            "-y",
            "-i",
            str(src_image),
            "-vf",
            vf,
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-movflags",
            "+faststart",
            str(out_path),
        ])
    return out_path


def create_video_background(
    src_video: Path,
    name: str,
    mood: str = "funny",
    fit_mode: FitMode = "crop",
    start_sec: float = 0.0,
    duration_sec: float = 45.0,
    blur_sigma: float = 0.0,
    dim_amount: float = 0.0,
) -> Path:
    """Normalize, trim, strip audio, and convert any video into a 1080x1920 30fps MP4."""
    if not src_video.exists():
        raise FileNotFoundError(f"Source video not found: {src_video}")
    dest_mood = _safe_mood(mood)
    out_dir = BACKGROUNDS_DIR / dest_mood
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / _safe_bg_filename(name, "vid_bg")

    st = max(0.0, float(start_sec or 0.0))
    dur = max(3.0, min(120.0, float(duration_sec or 45.0)))
    b = max(0.0, min(30.0, float(blur_sigma or 0.0)))
    d = max(0.0, min(0.65, float(dim_amount or 0.0)))

    cmd = [FFMPEG_BIN, "-y"]
    if st > 0.01:
        cmd.extend(["-ss", f"{st:.2f}"])
    cmd.extend(["-i", str(src_video), "-t", f"{dur:.2f}"])

    if fit_mode == "blur_pad":
        post_fx = []
        if b > 0.2:
            post_fx.append(f"gblur=sigma={b:.1f}")
        if d > 0.01:
            post_fx.append(f"eq=brightness={-d:.2f}")
        post_fx.append("format=yuv420p")
        fc = (
            "[0:v]split=2[bg_raw][fg_raw];"
            "[bg_raw]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,gblur=sigma=26,eq=brightness=-0.12[bg];"
            "[fg_raw]scale=1060:1900:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30,{','.join(post_fx)}[outv]"
        )
        cmd.extend(["-filter_complex", fc, "-map", "[outv]"])
    else:
        vf_base = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30"
        vf = _append_fx_filters(vf_base, blur_sigma=blur_sigma, dim_amount=dim_amount) + ",format=yuv420p"
        cmd.extend(["-vf", vf])

    cmd.extend([
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "20",
        "-movflags",
        "+faststart",
        str(out_path),
    ])
    _run_ffmpeg(cmd)
    return out_path


def create_url_background(
    url: str,
    name: str,
    mood: str = "funny",
    fit_mode: FitMode = "crop",
    start_sec: float = 0.0,
    duration_sec: float = 45.0,
    blur_sigma: float = 0.0,
    dim_amount: float = 0.0,
) -> Path:
    """Download a clip from YouTube/TikTok/etc via yt-dlp and convert it to a clean 9:16 background."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL không hợp lệ (chỉ hỗ trợ http/https)")

    st = max(0.0, float(start_sec or 0.0))
    dur = max(3.0, min(120.0, float(duration_sec or 45.0)))
    end = st + dur

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    tmp_id = uuid.uuid4().hex[:8]
    out_tpl = str(WORK_DIR / f"dl_bg_{tmp_id}.%(ext)s")

    yt_dlp_exe = Path(sys.executable).parent / "yt-dlp.exe"
    yt_cmd_prefix = [str(yt_dlp_exe)] if yt_dlp_exe.exists() else [sys.executable, "-m", "yt_dlp"]
    ffmpeg_dir = str(Path(FFMPEG_BIN).parent) if os.path.sep in FFMPEG_BIN or "/" in FFMPEG_BIN else ""

    common_flags = [
        "--no-playlist",
        "--no-warnings",
        "-f",
        "bv*[height<=1920]+ba/b[height<=1920]/best",
        "--merge-output-format",
        "mp4",
        "-o",
        out_tpl,
    ]
    if ffmpeg_dir and Path(ffmpeg_dir).exists():
        common_flags.extend(["--ffmpeg-location", ffmpeg_dir])

    downloaded_path: Path | None = None
    try:
        # Try sectioned download first so long YouTube gameplay videos finish fast
        sec_cmd = [*yt_cmd_prefix, *common_flags, "--download-sections", f"*{st:.1f}-{end:.1f}", url.strip()]
        res = subprocess.run(sec_cmd, capture_output=True, text=True, timeout=180, check=False)
        cands = list(WORK_DIR.glob(f"dl_bg_{tmp_id}.*"))
        if res.returncode == 0 and cands:
            downloaded_path = cands[0]
            local_start = 0.0
        else:
            for c in cands:
                c.unlink(missing_ok=True)
            full_cmd = [*yt_cmd_prefix, *common_flags, url.strip()]
            res2 = subprocess.run(full_cmd, capture_output=True, text=True, timeout=240, check=False)
            cands2 = list(WORK_DIR.glob(f"dl_bg_{tmp_id}.*"))
            if res2.returncode != 0 or not cands2:
                err_msg = (res2.stderr or res.stderr or "Không tải được video từ link này")[-400:]
                raise RuntimeError(err_msg)
            downloaded_path = cands2[0]
            local_start = st

        return create_video_background(
            src_video=downloaded_path,
            name=name,
            mood=mood,
            fit_mode=fit_mode,
            start_sec=local_start,
            duration_sec=dur,
            blur_sigma=blur_sigma,
            dim_amount=dim_amount,
        )
    finally:
        for leftover in WORK_DIR.glob(f"dl_bg_{tmp_id}.*"):
            leftover.unlink(missing_ok=True)


def create_webpage_background(
    url: str,
    name: str = "Web 3D Background",
    mood: str = "funny",
    duration_sec: float = 20.0,
    wait_sec: float = 5.0,
    hide_ui: bool = True,
    blur_sigma: float = 0.0,
    dim_amount: float = 0.0,
) -> Path:
    """Record a live animated 3D/WebGL/Canvas webpage (e.g. umadle.me) at 1080x1920 into an MP4 background."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL không hợp lệ (chỉ hỗ trợ http/https)")

    from playwright.sync_api import sync_playwright

    dur = max(5.0, min(60.0, float(duration_sec or 20.0)))
    load_wait = max(1.5, min(15.0, float(wait_sec or 5.0)))

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    tmp_id = uuid.uuid4().hex[:8]
    raw_webm = WORK_DIR / f"web_bg_{tmp_id}.webm"
    rec_dir = WORK_DIR / f"web_rec_{tmp_id}"
    rec_dir.mkdir(parents=True, exist_ok=True)

    launch_kwargs: dict = {
        "headless": True,
        "args": [
            "--no-sandbox",
            "--use-gl=angle",
            "--enable-webgl",
            "--ignore-gpu-blocklist",
            "--autoplay-policy=no-user-gesture-required",
        ],
    }
    if CHROME_BIN:
        launch_kwargs["executable_path"] = CHROME_BIN

    captured_file: Path | None = None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            ctx = browser.new_context(
                viewport={"width": 540, "height": 960},
                device_scale_factor=2,
                accept_downloads=True,
            )
            page = ctx.new_page()
            page.goto(url.strip(), wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(int(load_wait * 1000))

            # Dismiss common "Click to start" overlays if visible
            for txt in ("Click to start", "Start", "Play"):
                try:
                    loc = page.locator(f"text={txt}").first
                    if loc.count() > 0 and loc.is_visible():
                        loc.click(force=True, timeout=1500)
                        page.wait_for_timeout(800)
                        break
                except Exception:
                    pass

            # Optionally hide surrounding UI buttons/HUD leaving only the 3D/Canvas stage
            has_canvas = page.evaluate(
                """(hideUi) => {
                  const canvases = Array.from(document.querySelectorAll('canvas'));
                  let stage = document.querySelector('canvas#stage') || canvases.sort((a,b) => (b.width*b.height)-(a.width*a.height))[0];
                  if (!stage || stage.width < 200 || stage.height < 200) return false;
                  if (hideUi) {
                    for (const child of Array.from(document.body.children)) {
                      if (child !== stage && !child.contains(stage)) child.style.display = 'none';
                    }
                    let cur = stage;
                    while (cur && cur.parentElement && cur.parentElement !== document.body) {
                      for (const sib of Array.from(cur.parentElement.children)) {
                        if (sib !== cur) sib.style.display = 'none';
                      }
                      cur = cur.parentElement;
                    }
                  }
                  return true;
                }""",
                hide_ui,
            )

            if has_canvas:
                page.wait_for_timeout(500)
                with page.expect_download(timeout=int((dur + 25) * 1000)) as dl_info:
                    page.evaluate(
                        """(ms) => {
                          const canvases = Array.from(document.querySelectorAll('canvas'));
                          const stage = document.querySelector('canvas#stage') || canvases.sort((a,b) => (b.width*b.height)-(a.width*a.height))[0];
                          const stream = stage.captureStream(30);
                          const mime = MediaRecorder.isTypeSupported('video/webm;codecs=vp9')
                            ? 'video/webm;codecs=vp9'
                            : 'video/webm;codecs=vp8';
                          const rec = new MediaRecorder(stream, { mimeType: mime, videoBitsPerSecond: 6000000 });
                          const chunks = [];
                          rec.ondataavailable = (e) => { if (e.data && e.data.size > 0) chunks.push(e.data); };
                          rec.onstop = () => {
                            const blob = new Blob(chunks, { type: 'video/webm' });
                            const u = URL.createObjectURL(blob);
                            const a = document.createElement('a');
                            a.href = u;
                            a.download = 'capture.webm';
                            document.body.appendChild(a);
                            a.click();
                          };
                          rec.start(250);
                          setTimeout(() => rec.stop(), ms);
                        }""",
                        int(dur * 1000),
                    )
                dl = dl_info.value
                dl.save_as(str(raw_webm))
                if raw_webm.exists() and raw_webm.stat().st_size > 2000:
                    captured_file = raw_webm
            ctx.close()

            # Fallback: full viewport recording if page had no big <canvas>
            if captured_file is None:
                ctx2 = browser.new_context(
                    viewport={"width": 540, "height": 960},
                    record_video_dir=str(rec_dir),
                    record_video_size={"width": 1080, "height": 1920},
                )
                page2 = ctx2.new_page()
                page2.goto(url.strip(), wait_until="domcontentloaded", timeout=30000)
                page2.wait_for_timeout(int((load_wait + dur) * 1000))
                vid_path = Path(page2.video.path()) if page2.video else None
                ctx2.close()
                if vid_path and vid_path.exists():
                    captured_file = vid_path
            browser.close()

        if not captured_file or not captured_file.exists():
            raise RuntimeError("Không quay được video từ trang web này.")

        return create_video_background(
            src_video=captured_file,
            name=name,
            mood=mood,
            fit_mode="crop",
            start_sec=0.0 if captured_file == raw_webm else load_wait,
            duration_sec=dur,
            blur_sigma=blur_sigma,
            dim_amount=dim_amount,
        )
    finally:
        raw_webm.unlink(missing_ok=True)
        for f in rec_dir.glob("*"):
            f.unlink(missing_ok=True)
        try:
            rec_dir.rmdir()
        except Exception:
            pass
