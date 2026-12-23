from __future__ import annotations

import asyncio
import os
import random
import shutil
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageDraw

from app.config import (
    ASSETS_DIR,
    BACKGROUNDS_DIR,
    BGM_DIR,
    FFMPEG_BIN,
    FFPROBE_BIN,
    FONTS_DIR,
    OUTPUT_DIR,
    SFX_DIR,
    WORK_DIR,
)
from app.director.meme_matcher import get_meme_by_id, resolve_meme_path
from app.models import ChainCommentItem, MemeAsset, ProjectScript, SceneItem
from app.presets import MOOD_PRESETS
from app.renderer.card_renderer import (
    build_chat_reveal_html,
    build_comment_chain_html,
    build_cover_overlay_html,
    build_hook_banner_html,
    build_meme_card_html,
    build_threads_comment_html,
    build_threads_post_html,
    build_threads_stack_html,
    build_watermark_html,
    build_x_tweet_html,
    render_html_batch,
)
from app.renderer.privacy_mask import mask_text_for_tts
from app.renderer.subtitles import TimedWordChunk, generate_ass_subtitles
from app.tts.normalizer import normalize_for_tts
from app.tts.providers import TTSResult, synthesize_batch_specs, synthesize_text


@dataclass
class AudioEvent:
    path: Path
    start_sec: float
    volume: float = 1.0
    is_speech: bool = False
    audio_fx: str = "none"
    max_dur_sec: Optional[float] = None
    fade_out_sec: float = 0.08


# Short UI/card-entrance SFX that belong at scene start (t=0); all other SFX are reaction/punchline SFX
_TRANSITION_SFX_STEMS = {
    "pop",
    "click",
    "whoosh",
    "chime_soft",
    "ding",
    "boing",
    "cartoon_slip",
    "cash_register",
    "record_scratch",
    "error_xp",
    "tv_static",
}


def _is_transition_sfx(sfx_name: Optional[str]) -> bool:
    if not sfx_name:
        return False
    stem = Path(str(sfx_name).strip()).stem.lower()
    return stem in _TRANSITION_SFX_STEMS


_DETECTED_ENCODER: Optional[str] = None


def _get_video_encoder() -> str:
    """Detect fastest working H.264 hardware encoder once (NVENC > AMF > QSV > libx264)."""
    global _DETECTED_ENCODER
    if _DETECTED_ENCODER is not None:
        return _DETECTED_ENCODER
    for enc in ("h264_nvenc", "h264_amf", "h264_qsv"):
        try:
            r = subprocess.run(
                [
                    FFMPEG_BIN, "-y", "-f", "lavfi", "-i", "color=c=black:s=320x180:d=0.2:r=30",
                    "-c:v", enc, "-pix_fmt", "yuv420p", "-f", "null", "-",
                ],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            if r.returncode == 0:
                _DETECTED_ENCODER = enc
                return enc
        except Exception:
            continue
    _DETECTED_ENCODER = "libx264"
    return _DETECTED_ENCODER


def _video_encode_args(quality: str = "segment", force_cpu: bool = False) -> list[str]:
    enc = "libx264" if force_cpu else _get_video_encoder()
    cfr = ["-r", "30", "-fps_mode", "cfr", "-video_track_timescale", "30000", "-pix_fmt", "yuv420p"]
    if enc == "h264_nvenc":
        if quality == "final":
            return ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "22", "-b:v", "0", "-maxrate", "6500k", "-bufsize", "13000k", "-g", "60", *cfr]
        return ["-c:v", "h264_nvenc", "-preset", "p2", "-rc", "vbr", "-cq", "23", "-b:v", "0", "-maxrate", "5500k", "-bufsize", "11000k", "-g", "30", "-keyint_min", "30", "-bf", "0", *cfr]
    if enc == "h264_amf":
        return ["-c:v", "h264_amf", "-quality", "speed" if quality != "final" else "balanced", "-g", "30", *cfr]
    if enc == "h264_qsv":
        return ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", "22", "-g", "30", *cfr]
    if quality == "final":
        return ["-c:v", "libx264", "-preset", "superfast", "-crf", "21", "-maxrate", "6500k", "-bufsize", "13000k", "-g", "60", *cfr]
    return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-g", "30", "-bf", "0", *cfr]


def _run_ffmpeg(cmd: list[str], cwd: Optional[Path] = None) -> None:
    res = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg error ({res.returncode}): {res.stderr[-900:]}")


def _run_ffmpeg_video(cmd_builder: Callable[[bool], list[str]], cwd: Optional[Path] = None) -> None:
    """Run GPU-accelerated FFmpeg command with transparent CPU libx264 fallback if GPU fails."""
    try:
        _run_ffmpeg(cmd_builder(False), cwd=cwd)
    except RuntimeError:
        if _get_video_encoder() == "libx264":
            raise
        _run_ffmpeg(cmd_builder(True), cwd=cwd)


def _has_audio_stream(media_path: Path) -> bool:
    cmd = [
        FFPROBE_BIN,
        "-v",
        "error",
        "-select_streams",
        "a",
        "-show_entries",
        "stream=index",
        "-of",
        "csv=p=0",
        str(media_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return bool(res.stdout.strip())


def _snap_fps(dur: float, fps: float = 30.0) -> float:
    """Snap segment duration to exact 30fps frame boundary so video, audio, and subtitles stay frame-locked."""
    return max(0.30, round(dur * fps) / fps)


def _probe_duration(media_path: Path, fallback: float = 1.5) -> float:
    cmd = [
        FFPROBE_BIN,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(media_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    try:
        return max(0.25, float(res.stdout.strip()))
    except Exception:
        return fallback


def _pick_background(script: ProjectScript) -> Path:
    if script.background_file:
        p = Path(script.background_file)
        if not p.is_absolute():
            p = ASSETS_DIR / p
        if p.exists():
            return p
    preset = MOOD_PRESETS[script.mood]
    folder = BACKGROUNDS_DIR / preset.background_folder
    files = [f for f in folder.glob("*") if f.suffix.lower() in (".mp4", ".mov", ".mkv", ".webm")]
    if not files:
        files = [f for f in BACKGROUNDS_DIR.rglob("*.mp4")]
    if not files:
        raise FileNotFoundError("No background video found in assets/backgrounds/")
    return random.choice(files)


def _pick_bgm(script: ProjectScript) -> Optional[Path]:
    if script.bgm_file == "none":
        return None
    if script.bgm_file:
        p = Path(script.bgm_file)
        if not p.is_absolute():
            p = ASSETS_DIR / p
        if p.exists():
            return p
    preset = MOOD_PRESETS[script.mood]
    folder = BGM_DIR / preset.bgm_folder
    files = [f for f in folder.glob("*") if f.suffix.lower() in (".wav", ".mp3", ".m4a", ".ogg")]
    return random.choice(files) if files else None


def _resolve_sfx(sfx_name: Optional[str]) -> Optional[Path]:
    if not sfx_name:
        return None
    norm = str(sfx_name).strip()
    if not norm or norm.lower() in ("none", "null", "off"):
        return None
    p = Path(norm)
    if p.exists():
        return p
    if norm == "vine_boom" and (SFX_DIR / "vine_boom_real.mp3").exists():
        return SFX_DIR / "vine_boom_real.mp3"
    for ext in (".mp3", ".wav", ".ogg"):
        cand = SFX_DIR / f"{norm}{ext}"
        if cand.exists():
            return cand
    return None


def _build_tv_static_clip(out_path: Path, duration: float = 0.45) -> Path:
    _run_ffmpeg_video(
        lambda cpu: [
            FFMPEG_BIN,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"nullsrc=s=1080x1920:r=30:d={duration:.3f}",
            "-vf",
            "geq=random(1)*255:128:128,format=yuv420p",
            *_video_encode_args("segment", force_cpu=cpu),
            "-an",
            str(out_path),
        ]
    )
    return out_path


def _render_card_segment(
    bg_video: Path,
    bg_offset_sec: float,
    card_png: Path,
    duration_sec: float,
    out_path: Path,
    dim_amount: float = 0.05,
    blur_sigma: float = 0.0,
    animation: str = "pop",
    zoom_punch: bool = False,
    plot_twist_flash: bool = False,
    greenscreen_meme: Optional[MemeAsset] = None,
    card_y: int = 230,
    max_card_width: int = 940,
) -> None:
    """Render one 1080x1920 video-only segment with background + card + optional greenscreen meme."""
    inputs = [
        "-stream_loop",
        "-1",
        "-ss",
        f"{bg_offset_sec:.3f}",
        "-i",
        str(bg_video),
        "-loop",
        "1",
        "-i",
        str(card_png),
    ]

    bg_filters = [
        "scale=1080:1920:force_original_aspect_ratio=increase",
        "crop=1080:1920",
        "setsar=1",
        "fps=30",
    ]
    if blur_sigma > 0.1:
        bg_filters.append(f"gblur=sigma={blur_sigma:.1f}")
    if dim_amount > 0.01:
        bg_filters.append(f"eq=brightness={-dim_amount:.2f}")
    if plot_twist_flash or zoom_punch:
        bg_filters.append("eq=contrast=1.08:saturation=1.10")

    fc_parts = [f"[0:v]{','.join(bg_filters)}[bg]"]

    # Card prep (max width customizable, default 940px; twist zoom up to 1030px) + CapCut-style spring / slide / shake motion
    if animation == "none":
        fc_parts.append(f"[1:v]scale='min({max_card_width},iw)':-1,format=rgba[card]")
        overlay_pos = f"(W-w)/2:{card_y}"
    elif animation == "fade":
        fc_parts.append(f"[1:v]scale='min({max_card_width},iw)':-1,format=rgba,fade=t=in:st=0:d=0.28:alpha=1[card]")
        overlay_pos = f"(W-w)/2:{card_y}"
    elif animation == "slide":
        fc_parts.append(f"[1:v]scale='min({max_card_width},iw)':-1,format=rgba,fade=t=in:st=0:d=0.14:alpha=1[card]")
        if zoom_punch or plot_twist_flash:
            overlay_pos = (
                f"'(W-w)/2+if(lt(t,0.34),13*sin(t*68)*exp(-t*6.5),0)'"
                f":'{card_y}+if(lt(t,0.34),8*cos(t*58)*exp(-t*6.5),0)'"
            )
        else:
            overlay_pos = f"'(W-w)/2+max(0,pow(1-min(t/0.24,1),3)*280)':{card_y}"
    else:
        # Default "pop": snappy spring slide-up with subtle overshoot bounce
        fc_parts.append(f"[1:v]scale='min({max_card_width},iw)':-1,format=rgba,fade=t=in:st=0:d=0.10:alpha=1[card]")
        if zoom_punch or plot_twist_flash:
            overlay_pos = (
                f"'(W-w)/2+if(lt(t,0.34),13*sin(t*68)*exp(-t*6.5),0)'"
                f":'{card_y}+if(lt(t,0.34),8*cos(t*58)*exp(-t*6.5),0)'"
            )
        else:
            overlay_pos = (
                f"(W-w)/2:'{card_y}+if(lt(t,0.24),72*pow(1-t/0.24,3)-11*sin(t/0.24*PI)*exp(-t*6),0)'"
            )

    fc_parts.append(f"[bg][card]overlay={overlay_pos}:shortest=1[stage1]")

    last_label = "stage1"
    if greenscreen_meme and greenscreen_meme.type == "greenscreen":
        meme_path = resolve_meme_path(greenscreen_meme)
        if meme_path.exists():
            inputs.extend(["-stream_loop", "-1", "-i", str(meme_path)])
            color = greenscreen_meme.greenscreen_color or "0x00FF00"
            sim = greenscreen_meme.greenscreen_similarity
            blend = greenscreen_meme.greenscreen_blend
            sw = greenscreen_meme.scale_width or 520
            fc_parts.append(
                f"[2:v]fps=30,scale={sw}:-1,format=rgba,chromakey={color}:{sim:.2f}:{blend:.2f},despill=green[meme_ck]"
            )
            # Position cleanly below card and above bottom watermark/captions
            fc_parts.append(f"[{last_label}][meme_ck]overlay=(W-w)/2:H-h-430:shortest=1[stage2]")
            last_label = "stage2"

    if plot_twist_flash:
        fc_parts.append("color=c=0xEF4444@0.36:s=1080x1920:r=30:d=0.45,format=rgba,fade=t=out:st=0.06:d=0.36:alpha=1[rflash]")
        fc_parts.append(f"[{last_label}][rflash]overlay=0:0:eof_action=pass[stage_flash]")
        last_label = "stage_flash"

    fc_parts.append(f"[{last_label}]format=yuv420p[outv]")
    out_map = "[outv]"
    _run_ffmpeg_video(
        lambda cpu: [
            FFMPEG_BIN,
            "-y",
            *inputs,
            "-filter_complex",
            ";".join(fc_parts),
            "-map",
            out_map,
            "-t",
            f"{duration_sec:.3f}",
            *_video_encode_args("segment", force_cpu=cpu),
            "-an",
            str(out_path),
        ]
    )


def _compute_cutaway_meme_timing(
    meme: MemeAsset,
    meme_path: Path,
    play_mode: str = "full",
    custom_max_sec: Optional[float] = None,
    override_sfx: Optional[str] = None,
) -> tuple[float, bool, Optional[Path]]:
    """Compute un-truncated cutaway meme duration + audio source cleanly across all scene types."""
    raw_mdur = _probe_duration(meme_path, fallback=meme.duration_sec or 1.8)
    has_embed_audio = _has_audio_stream(meme_path)
    eff_sfx_name = override_sfx if override_sfx is not None else meme.default_sfx
    msfx = _resolve_sfx(eff_sfx_name) if (not has_embed_audio and eff_sfx_name) else None

    if custom_max_sec is not None and float(custom_max_sec) > 0.3:
        dur = _snap_fps(min(8.0, max(0.5, float(custom_max_sec))))
        return dur, has_embed_audio, msfx

    if play_mode == "snappy":
        if has_embed_audio:
            dur = _snap_fps(min(2.8, raw_mdur))
        elif msfx:
            sfx_d = _probe_duration(msfx, fallback=1.2)
            dur = _snap_fps(min(2.2, max(1.2, min(sfx_d + 0.45, raw_mdur))))
        else:
            dur = _snap_fps(min(1.9, max(1.1, raw_mdur)))
        return dur, has_embed_audio, msfx

    # Default 'full' mode: play FULL natural meme clip without chopping off animation or punchline!
    if has_embed_audio:
        dur = _snap_fps(min(5.0, max(0.8, raw_mdur)))
    elif msfx:
        sfx_d = _probe_duration(msfx, fallback=1.3)
        if raw_mdur <= 4.55:
            # Play full natural animation; if ultra-short (<1.3s GIF), loop gently to let its SFX land
            dur = _snap_fps(min(4.5, max(raw_mdur, min(sfx_d + 0.15, 2.3))))
        else:
            # Long looping GIF (>4.5s): give generous full beat without dragging on forever
            dur = _snap_fps(min(raw_mdur, max(2.8, min(sfx_d + 0.45, 4.0))))
    else:
        dur = _snap_fps(min(4.2, max(1.5, raw_mdur)))
    return dur, has_embed_audio, msfx


def _render_cutaway_meme_segment(
    bg_video: Path,
    bg_offset_sec: float,
    meme: MemeAsset,
    out_path: Path,
    target_dur: Optional[float] = None,
    full_bleed: bool = False,
) -> float:
    meme_path = resolve_meme_path(meme)
    raw_mdur = _probe_duration(meme_path, fallback=meme.duration_sec or 1.8)
    dur = _snap_fps(target_dur if target_dur is not None else raw_mdur)
    need_loop = raw_mdur > 0.1 and raw_mdur < (dur - 0.08)
    meme_loop_args = ["-stream_loop", "-1"] if need_loop else []

    if full_bleed:
        # Zero-crop cinematic full-frame: blurred meme backdrop edge-to-edge + 100% UNCROPPED meme centered!
        fc = (
            "[1:v]fps=30,split=2[m1][m2];"
            "[m1]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,"
            "gblur=sigma=24,eq=brightness=-0.20[mbg];"
            "[m2]scale=1060:1660:force_original_aspect_ratio=decrease,setsar=1,"
            "eq=contrast=1.05:saturation=1.06[mfg];"
            "[mbg][mfg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[outv]"
        )
    else:
        # Zero-crop clean card-style cutaway: soft blurred background + 100% UNCROPPED meme centered!
        fc = (
            "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30,gblur=sigma=10,eq=brightness=-0.22[bg];"
            "[1:v]fps=30,scale=980:1440:force_original_aspect_ratio=decrease,setsar=1[mv];"
            "[bg][mv]overlay=(W-w)/2:(H-h)/2:eof_action=repeat,format=yuv420p[outv]"
        )
    _run_ffmpeg_video(
        lambda cpu: [
            FFMPEG_BIN,
            "-y",
            "-stream_loop",
            "-1",
            "-ss",
            f"{bg_offset_sec:.3f}",
            "-i",
            str(bg_video),
            *meme_loop_args,
            "-i",
            str(meme_path),
            "-filter_complex",
            fc,
            "-map",
            "[outv]",
            "-t",
            f"{dur:.3f}",
            *_video_encode_args("segment", force_cpu=cpu),
            "-an",
            str(out_path),
        ]
    )
    return dur


def _render_photo_slide_segment(
    bg_video: Path,
    bg_offset_sec: float,
    photo_path: Path,
    duration_sec: float,
    out_path: Path,
) -> None:
    fc = (
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30,eq=brightness=-0.05[bg];"
        "[1:v]scale='min(820,iw)':'min(960,ih)':force_original_aspect_ratio=decrease,format=rgba[ph];"
        "[bg][ph]overlay=(W-w)/2:(H-h)/2-40:shortest=1,format=yuv420p[outv]"
    )
    _run_ffmpeg_video(
        lambda cpu: [
            FFMPEG_BIN,
            "-y",
            "-stream_loop",
            "-1",
            "-ss",
            f"{bg_offset_sec:.3f}",
            "-i",
            str(bg_video),
            "-loop",
            "1",
            "-i",
            str(photo_path),
            "-filter_complex",
            fc,
            "-map",
            "[outv]",
            "-t",
            f"{duration_sec:.3f}",
            *_video_encode_args("segment", force_cpu=cpu),
            "-an",
            str(out_path),
        ]
    )


def _download_attached_video(src: str, out_path: Path) -> Optional[Path]:
    """Download an attached post/comment video (direct MP4 CDN URL, local path, or Threads URL via yt-dlp)."""
    if not src:
        return None
    if not src.startswith(("http://", "https://")):
        p = Path(src)
        return p if p.exists() else None

    out_path.parent.mkdir(parents=True, exist_ok=True)
    low_src = src.lower()
    if "bilibili.com" in low_src or "b23.tv" in low_src:
        try:
            from app.scrapers.bilibili_scraper import cache_bilibili_video
            cached = cache_bilibili_video(src)
            if cached and cached.exists():
                return cached
        except Exception:
            pass

    is_webpage_vid = any(k in low_src for k in ("/post/", "bilibili.com", "b23.tv", "youtube.com", "youtu.be"))
    if not is_webpage_vid:
        try:
            import httpx
            with httpx.Client(timeout=20.0, follow_redirects=True) as cl:
                r = cl.get(src, headers={"User-Agent": "Mozilla/5.0"})
                if r.status_code == 200 and len(r.content) > 5000:
                    out_path.write_bytes(r.content)
                    return out_path
        except Exception:
            pass

    try:
        import sys
        yt_exe = Path(sys.executable).parent / "yt-dlp.exe"
        yt_prefix = [str(yt_exe)] if yt_exe.exists() else [sys.executable, "-m", "yt_dlp"]
        tpl = str(out_path.with_suffix(".%(ext)s"))
        res = subprocess.run(
            [*yt_prefix, "--no-playlist", "--no-warnings", "-f", "bv*[height<=1280]+ba/b/best", "--merge-output-format", "mp4", "-o", tpl, src],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        cands = list(out_path.parent.glob(f"{out_path.stem}.*"))
        if res.returncode == 0 and cands:
            return cands[0]
    except Exception:
        pass
    return None


def _extract_trimmed_clip_audio(
    clip_path: Path,
    out_wav: Path,
    duration_sec: float,
    start_sec: float = 0.0,
) -> Optional[Path]:
    """Extract clean trimmed stereo WAV from an attached post/comment video so audio stays locked to segment length."""
    if not _has_audio_stream(clip_path):
        return None
    cmd = [FFMPEG_BIN, "-y"]
    if start_sec > 0.01:
        cmd.extend(["-ss", f"{start_sec:.3f}"])
    cmd.extend([
        "-i", str(clip_path), "-t", f"{duration_sec:.3f}",
        "-vn", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(out_wav),
    ])
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return out_wav if (res.returncode == 0 and out_wav.exists() and out_wav.stat().st_size > 200) else None


def _render_attached_video_segment(
    bg_video: Path,
    bg_offset_sec: float,
    clip_path: Path,
    out_path: Path,
    target_dur: float,
    start_sec: float = 0.0,
) -> None:
    """Render an attached Threads post/comment video cleanly centered over a soft blurred background."""
    fc = (
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30,gblur=sigma=12,eq=brightness=-0.18[bg];"
        "[1:v]fps=30,scale='min(960,iw)':'min(1340,ih)':force_original_aspect_ratio=decrease[cv];"
        "[bg][cv]overlay=(W-w)/2:(H-h)/2:eof_action=repeat,format=yuv420p[outv]"
    )
    clip_seek = ["-ss", f"{start_sec:.3f}"] if start_sec > 0.01 else []
    _run_ffmpeg_video(
        lambda cpu: [
            FFMPEG_BIN,
            "-y",
            "-stream_loop",
            "-1",
            "-ss",
            f"{bg_offset_sec:.3f}",
            "-i",
            str(bg_video),
            *clip_seek,
            "-i",
            str(clip_path),
            "-filter_complex",
            fc,
            "-map",
            "[outv]",
            "-t",
            f"{target_dur:.3f}",
            *_video_encode_args("segment", force_cpu=cpu),
            "-an",
            str(out_path),
        ]
    )


def _create_placeholder_photo(out_path: Path, label: str = "PHOTO") -> Path:
    img = Image.new("RGB", (760, 760), (35, 38, 52))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([20, 20, 740, 740], radius=32, fill=(52, 58, 78), outline=(255, 255, 255), width=4)
    draw.text((280, 360), label, fill=(240, 240, 245))
    img.save(out_path)
    return out_path


def _render_cover_jpg(bg_video: Path, cover_overlay_png: Path, out_jpg: Path) -> Optional[Path]:
    """Composite a 1080x1920 9:16 cover JPG from a clean background frame + cover overlay PNG."""
    if not cover_overlay_png.exists() or not bg_video.exists():
        return None
    bg_dur = _probe_duration(bg_video, fallback=3.0)
    seek_t = min(1.2, max(0.1, bg_dur * 0.2))
    cmd = [
        FFMPEG_BIN,
        "-y",
        "-ss",
        f"{seek_t:.2f}",
        "-i",
        str(bg_video),
        "-i",
        str(cover_overlay_png),
        "-filter_complex",
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,gblur=sigma=3[bg];"
        "[1:v]scale=1080:1920,format=rgba[ov];"
        "[bg][ov]overlay=0:0,format=yuvj420p[outv]",
        "-map",
        "[outv]",
        "-frames:v",
        "1",
        "-q:v",
        "2",
        str(out_jpg),
    ]
    try:
        _run_ffmpeg(cmd)
        return out_jpg if out_jpg.exists() else None
    except Exception:
        return None


def _mix_audio_timeline(
    total_duration: float,
    audio_events: list[AudioEvent],
    bgm_path: Optional[Path],
    bgm_volume: float,
    bgm_duck_volume: float,
    out_audio_path: Path,
) -> None:
    """Mix all speech, cutaway audio, SFX, and ducked BGM into a single stereo WAV."""
    inputs: list[str] = [
        "-f",
        "lavfi",
        "-t",
        f"{total_duration:.3f}",
        "-i",
        "anullsrc=r=44100:cl=stereo",
    ]
    fc_parts: list[str] = []
    speech_labels: list[str] = []
    other_labels: list[str] = ["[0:a]"]
    idx = 1

    for ev in audio_events:
        if not ev.path.exists():
            continue
        inputs.extend(["-i", str(ev.path)])
        delay_ms = max(0, int(round(ev.start_sec * 1000)))
        lbl = f"a{idx}"
        fx_chain = ""
        if ev.audio_fx == "dramatic_echo":
            fx_chain = "apad=pad_dur=0.35,aecho=0.82:0.84:55|115:0.32|0.18,volume=1.18,"
        elif ev.audio_fx == "bass_boost":
            fx_chain = "bass=g=6:f=110,treble=g=2.0:f=3800,volume=1.28,"
        elif ev.audio_fx == "megaphone_roast":
            fx_chain = "highpass=f=280,lowpass=f=3600,acompressor=threshold=-16dB:ratio=3:attack=5:release=60,volume=1.22,"
        vol_filter = f"volume={ev.volume:.2f}," if abs(ev.volume - 1.0) > 0.01 else ""
        trim_filter = ""
        if ev.max_dur_sec is not None and ev.max_dur_sec > 0.08:
            md = max(0.08, float(ev.max_dur_sec))
            fo = min(float(ev.fade_out_sec or 0.08), md * 0.35)
            st_fo = max(0.0, md - fo)
            trim_filter = f"atrim=0:{md:.3f},asetpts=PTS-STARTPTS,afade=t=out:st={st_fo:.3f}:d={fo:.3f},"
        fc_parts.append(
            f"[{idx}:a]aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,{trim_filter}{fx_chain}{vol_filter}adelay={delay_ms}|{delay_ms}[{lbl}]"
        )
        if ev.is_speech:
            speech_labels.append(f"[{lbl}]")
        else:
            other_labels.append(f"[{lbl}]")
        idx += 1

    # Build combined speech bus + Warm Broadcast Voice Mastering Chain (locked back to 44.1kHz after loudnorm!)
    if speech_labels:
        fc_parts.append(
            f"{''.join(speech_labels)}amix=inputs={len(speech_labels)}:duration=longest:normalize=0,"
            f"highpass=f=80,equalizer=f=210:t=q:w=1.2:g=1.4,equalizer=f=3000:t=q:w=1.4:g=1.0,"
            f"acompressor=threshold=-18dB:ratio=2.2:attack=12:release=120,"
            f"loudnorm=I=-14:TP=-1.5:LRA=9,"
            f"aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,"
            f"apad=whole_dur={total_duration:.3f}[speech_bus]"
        )
    else:
        fc_parts.append(f"[0:a]apad=whole_dur={total_duration:.3f}[speech_bus]")

    mix_inputs = ["[speech_bus]"]

    # Add non-speech bus (SFX + meme audio)
    if len(other_labels) > 1:
        fc_parts.append(
            f"{''.join(other_labels)}amix=inputs={len(other_labels)}:duration=longest:normalize=0,aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,apad=whole_dur={total_duration:.3f}[sfx_bus]"
        )
        mix_inputs.append("[sfx_bus]")

    # Add loudness-normalized & gently ducked BGM (stays clearly audible under -14 LUFS voice without drowning speech)
    if bgm_path and bgm_path.exists() and bgm_volume > 0.005:
        inputs.extend(["-stream_loop", "-1", "-i", str(bgm_path)])
        bgm_idx = idx
        fc_parts.append("[speech_bus]asplit=2[sp_main][sp_sc]")
        # Replace [speech_bus] in mix_inputs with [sp_main]
        mix_inputs[0] = "[sp_main]"
        fc_parts.append(
            f"[{bgm_idx}:a]atrim=0:{total_duration:.3f},"
            f"loudnorm=I=-16:TP=-2.0:LRA=11,"
            f"aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,"
            f"volume={bgm_volume:.3f}[bgm_raw]"
        )
        # Gentle musical ducking (-3 to -5 dB during speech instead of crushing BGM to silence)
        ratio = max(1.4, min(2.6, bgm_volume / max(0.08, bgm_duck_volume)))
        fc_parts.append(
            f"[bgm_raw][sp_sc]sidechaincompress=threshold=0.06:ratio={ratio:.2f}:attack=45:release=320:knee=4:makeup=1[bgm_ducked]"
        )
        mix_inputs.append("[bgm_ducked]")

    fc_parts.append(
        f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:normalize=0,alimiter=limit=0.95,aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo[outa]"
    )

    cmd = [
        FFMPEG_BIN,
        "-y",
        *inputs,
        "-filter_complex",
        ";".join(fc_parts),
        "-map",
        "[outa]",
        "-t",
        f"{total_duration:.3f}",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        str(out_audio_path),
    ]
    _run_ffmpeg(cmd)


async def render_project_async(
    script: ProjectScript,
    output_filename: Optional[str] = None,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> tuple[Path, float]:
    def report(pct: int, msg: str) -> None:
        if progress_cb:
            progress_cb(pct, msg)

    job_id = uuid.uuid4().hex[:10]
    job_dir = WORK_DIR / f"job_{job_id}"
    cards_dir = job_dir / "cards"
    tts_dir = job_dir / "tts"
    segs_dir = job_dir / "segs"
    for d in (job_dir, cards_dir, tts_dir, segs_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Promote any `threads_comment` scene that has 1+ enabled `nested_replies` into an ephemeral Threads `comment_chain`
    # for rendering — while keeping 0-enabled-reply scenes as clean single `threads_comment` cards!
    script = script.model_copy(deep=True)
    for sc in script.scenes:
        if sc.kind == "threads_comment" and sc.nested_replies:
            active_reps = [r for r in sc.nested_replies if r.enabled and (r.text.strip() or r.images)]
            if active_reps:
                parent_item = ChainCommentItem(
                    author=sc.author,
                    avatar_url=sc.avatar_url,
                    timestamp=sc.timestamp,
                    text=sc.display_text,
                    spoken_text=sc.spoken_text or sc.display_text,
                    voice_id=sc.voice_id,
                    images=list(sc.images or []),
                    videos=list(sc.videos or []),
                    likes=sc.likes,
                    is_reply=False,
                    is_author=False,
                    is_twist=False,
                    sfx=sc.sfx,
                    audio_fx=sc.audio_fx,
                )
                sc.kind = "comment_chain"
                sc.card_platform = sc.card_platform or "threads"
                sc.chain_items = [parent_item, *active_reps]

    preset = MOOD_PRESETS[script.mood]
    bg_video = _pick_background(script)
    bg_dur = max(2.0, _probe_duration(bg_video, fallback=20.0))
    bgm_path = _pick_bgm(script)

    def _bg_off() -> float:
        return bg_cursor % max(1.0, bg_dur - 0.15)

    report(8, "Preparing card templates...")

    # 1. Build HTML render jobs for all scenes + watermark + optional hook banner + 9:16 cover
    html_jobs: list[tuple[str, Path]] = []
    watermark_png: Optional[Path] = None
    wm_style = getattr(script, "watermark_style", "circle") or "circle"
    if wm_style != "none" and (script.watermark_text.strip() or script.watermark_avatar):
        watermark_png = cards_dir / "watermark.png"
        html_jobs.append(
            (build_watermark_html(script.watermark_text.strip(), script.watermark_avatar, wm_style), watermark_png)
        )

    hook_banner_png: Optional[Path] = None
    if script.hook_banner_text and script.hook_banner_text.strip():
        hook_banner_png = cards_dir / "hook_banner.png"
        html_jobs.append((build_hook_banner_html(script.hook_banner_text.strip(), script.mood), hook_banner_png))

    cover_overlay_png = cards_dir / "cover_overlay.png"
    html_jobs.append(
        (
            build_cover_overlay_html(
                title=script.title,
                hook_text=script.hook_banner_text,
                watermark_text=script.watermark_text,
                mood=script.mood,
                watermark_avatar=script.watermark_avatar,
                watermark_style=wm_style,
            ),
            cover_overlay_png,
        )
    )

    # Collect known handles in this thread for opt-in mention masking (strictly inactive unless user enables it)
    known_handles_set: set[str] = set()
    for sc in script.scenes:
        if sc.author:
            known_handles_set.add(sc.author.strip().lstrip("@"))
        for ci in sc.chain_items:
            if ci.author:
                known_handles_set.add(ci.author.strip().lstrip("@"))
        if sc.x_data and sc.x_data.handle:
            known_handles_set.add(sc.x_data.handle.strip().lstrip("@"))
    known_handles = tuple(sorted(h for h in known_handles_set if len(h) >= 3))
    custom_mask_names = tuple(n.strip() for n in (script.custom_mask_names or []) if n and n.strip())
    mask_style = script.mask_name_style or "blur"

    # Track per-scene visual artifacts
    scene_visuals: dict[str, dict] = {}
    for idx, scene in enumerate(script.scenes):
        eff_hide_post = bool(script.hide_post_author or scene.hide_author)
        eff_hide_cmt = bool(script.hide_comment_authors or scene.hide_author)
        eff_hide_mentions = bool(script.hide_mentioned_names or scene.hide_mentions)

        if scene.kind == "threads_post":
            png = cards_dir / f"scene_{idx:03d}_post.png"
            html_jobs.append(
                (
                    build_threads_post_html(
                        scene,
                        script.theme,
                        hide_author=eff_hide_post,
                        hide_mentions=bool(scene.hide_mentions or (script.hide_mentioned_names and bool(custom_mask_names))),
                        mask_style=mask_style,
                        known_handles=known_handles,
                        custom_names=custom_mask_names,
                    ),
                    png,
                )
            )
            att_vid = _download_attached_video(scene.videos[0], cards_dir / f"att_vid_{idx:03d}.mp4") if scene.videos else None
            scene_visuals[scene.id] = {"png": png, "attached_video": att_vid}
        elif scene.kind == "threads_comment":
            png = cards_dir / f"scene_{idx:03d}_cmt.png"
            html_jobs.append(
                (
                    build_threads_comment_html(
                        scene,
                        script.theme,
                        hide_author=eff_hide_cmt,
                        hide_mentions=eff_hide_mentions,
                        mask_style=mask_style,
                        known_handles=known_handles,
                        custom_names=custom_mask_names,
                    ),
                    png,
                )
            )
            att_vid = _download_attached_video(scene.videos[0], cards_dir / f"att_vid_{idx:03d}.mp4") if scene.videos else None
            scene_visuals[scene.id] = {"png": png, "attached_video": att_vid}
        elif scene.kind == "chat_reveal":
            step_pngs = []
            for mi in range(len(scene.chat_messages)):
                png = cards_dir / f"scene_{idx:03d}_chat_{mi:02d}.png"
                html_jobs.append(
                    (
                        build_chat_reveal_html(
                            scene.author,
                            scene.display_text,
                            scene.chat_messages,
                            reveal_idx=mi,
                            theme=script.theme,
                            hide_author=eff_hide_post,
                            hide_mentions=eff_hide_mentions,
                            mask_style=mask_style,
                            known_handles=known_handles,
                            custom_names=custom_mask_names,
                        ),
                        png,
                    )
                )
                step_pngs.append(png)
            scene_visuals[scene.id] = {"step_pngs": step_pngs}
        elif scene.kind in ("comment_chain", "threads_stack") and scene.chain_items:
            step_pngs = []
            twist_photos: dict[int, Path] = {}
            for ci, citem in enumerate(scene.chain_items):
                png = cards_dir / f"scene_{idx:03d}_chain_{ci:02d}.png"
                html_str = (
                    build_threads_stack_html(
                        scene.chain_items,
                        reveal_idx=ci,
                        theme=script.theme,
                        hide_author=eff_hide_cmt,
                        hide_mentions=eff_hide_mentions,
                        mask_style=mask_style,
                        known_handles=known_handles,
                        custom_names=custom_mask_names,
                    )
                    if scene.kind == "threads_stack"
                    else build_comment_chain_html(
                        scene.chain_items,
                        reveal_idx=ci,
                        platform=scene.card_platform,
                        theme=script.theme,
                        hide_author=eff_hide_cmt,
                        hide_mentions=eff_hide_mentions,
                        mask_style=mask_style,
                        known_handles=known_handles,
                        custom_names=custom_mask_names,
                    )
                )
                html_jobs.append((html_str, png))
                step_pngs.append(png)
                if citem.is_twist and citem.images:
                    src_im = citem.images[0]
                    if src_im.startswith(("http://", "https://")):
                        dl_p = cards_dir / f"chain_zoom_{idx}_{ci}.jpg"
                        try:
                            import httpx
                            with httpx.Client(timeout=12.0, follow_redirects=True) as cl:
                                rr = cl.get(src_im, headers={"User-Agent": "Mozilla/5.0"})
                                if rr.status_code == 200 and len(rr.content) > 200:
                                    dl_p.write_bytes(rr.content)
                                    twist_photos[ci] = dl_p
                        except Exception:
                            pass
                    else:
                        lp = Path(src_im)
                        if lp.exists():
                            twist_photos[ci] = lp
            scene_visuals[scene.id] = {"step_pngs": step_pngs, "twist_photos": twist_photos}
        elif scene.kind == "meme_card":
            png = cards_dir / f"scene_{idx:03d}_meme_card.png"
            html_jobs.append((build_meme_card_html(scene, script.theme), png))
            scene_visuals[scene.id] = {"png": png}
        elif scene.kind == "x_translate" and scene.x_data:
            png_orig = cards_dir / f"scene_{idx:03d}_x_orig.png"
            png_trans = cards_dir / f"scene_{idx:03d}_x_trans.png"
            html_jobs.append(
                (
                    build_x_tweet_html(
                        scene.x_data,
                        "original",
                        script.theme,
                        hide_author=eff_hide_post,
                        hide_mentions=eff_hide_mentions,
                        mask_style=mask_style,
                        known_handles=known_handles,
                        custom_names=custom_mask_names,
                    ),
                    png_orig,
                )
            )
            html_jobs.append(
                (
                    build_x_tweet_html(
                        scene.x_data,
                        "translated",
                        script.theme,
                        hide_author=eff_hide_post,
                        hide_mentions=eff_hide_mentions,
                        mask_style=mask_style,
                        known_handles=known_handles,
                        custom_names=custom_mask_names,
                    ),
                    png_trans,
                )
            )
            scene_visuals[scene.id] = {"png_orig": png_orig, "png_trans": png_trans}
        elif scene.kind == "meme_cutaway":
            scene_visuals[scene.id] = {}
        elif scene.kind == "photo_slide":
            src = scene.images[0] if scene.images else ""
            if src.startswith(("http://", "https://")):
                dl_path = cards_dir / f"photo_{idx}.jpg"
                try:
                    import httpx
                    with httpx.Client(timeout=12.0, follow_redirects=True) as cl:
                        rr = cl.get(src, headers={"User-Agent": "Mozilla/5.0"})
                        if rr.status_code == 200 and len(rr.content) > 200:
                            dl_path.write_bytes(rr.content)
                            img_path = dl_path
                        else:
                            img_path = _create_placeholder_photo(cards_dir / f"photo_{idx}.png")
                except Exception:
                    img_path = _create_placeholder_photo(cards_dir / f"photo_{idx}.png")
            else:
                img_path = Path(src) if src else _create_placeholder_photo(cards_dir / f"photo_{idx}.png")
                if not img_path.exists():
                    img_path = _create_placeholder_photo(cards_dir / f"photo_{idx}.png")
            scene_visuals[scene.id] = {"photo": img_path}

    render_html_batch(html_jobs)
    report(28, "Synthesizing multi-voice TTS...")

    # 2. Synthesize TTS via batched Edge-TTS (1 WS per voice) + circuit breaker & cache
    trim_silence = bool(script.auto_trim_silence and script.mood != "threads_emotional")
    eff_card_anim = preset.card_animation if script.card_animation == "auto" else script.card_animation
    tts_results: dict[str, TTSResult] = {}
    chat_tts_results: dict[tuple[str, int], TTSResult] = {}
    tts_jobs_specs: list[tuple[str, object, Path, str, str]] = []

    for idx, scene in enumerate(script.scenes):
        eff_hide_mentions = bool(script.hide_mentioned_names or scene.hide_mentions)
        eff_hide_post_mentions = bool(scene.hide_mentions or (script.hide_mentioned_names and bool(custom_mask_names)))
        if scene.kind == "chat_reveal":
            for mi, msg in enumerate(scene.chat_messages):
                raw_sp = mask_text_for_tts(
                    (msg.spoken_text or msg.text),
                    hide_mentions=eff_hide_mentions,
                    known_handles=known_handles,
                    custom_names=custom_mask_names,
                )
                spoken = normalize_for_tts(raw_sp, script.language).strip()
                if spoken:
                    voice = msg.voice_id or ("nu_tre" if msg.sender == "right" else "nam_tram")
                    out_wav = tts_dir / f"scene_{idx:03d}_chat_{mi:02d}.wav"
                    tts_jobs_specs.append(("chat", (scene.id, mi), out_wav, spoken, voice))
        elif scene.kind in ("comment_chain", "threads_stack"):
            for ci, citem in enumerate(scene.chain_items):
                raw_sp = mask_text_for_tts(
                    (citem.spoken_text or citem.text),
                    hide_mentions=eff_hide_mentions,
                    known_handles=known_handles,
                    custom_names=custom_mask_names,
                )
                spoken = normalize_for_tts(raw_sp, script.language).strip()
                if spoken:
                    voice = citem.voice_id or ("nam_hai" if ci % 2 == 0 else "nu_tre")
                    out_wav = tts_dir / f"scene_{idx:03d}_chain_{ci:02d}.wav"
                    tts_jobs_specs.append(("chat", (scene.id, ci), out_wav, spoken, voice))
        elif scene.kind in ("photo_slide", "meme_cutaway"):
            continue
        else:
            use_mask_here = eff_hide_post_mentions if scene.kind == "threads_post" else eff_hide_mentions
            raw_sp = mask_text_for_tts(
                (scene.spoken_text or scene.display_text),
                hide_mentions=use_mask_here,
                known_handles=known_handles,
                custom_names=custom_mask_names,
            )
            spoken = normalize_for_tts(raw_sp, script.language).strip()
            if spoken:
                out_wav = tts_dir / f"scene_{idx:03d}.wav"
                tts_jobs_specs.append(("scene", scene.id, out_wav, spoken, scene.voice_id))

    if tts_jobs_specs:
        batch_res, _ = await synthesize_batch_specs(
            tts_jobs_specs,
            trim_silence=trim_silence,
            progress_cb=report,
        )
        for kind, key, _, _, _ in tts_jobs_specs:
            if key in batch_res:
                if kind == "chat":
                    chat_tts_results[key] = batch_res[key]  # type: ignore[index]
                else:
                    tts_results[key] = batch_res[key]  # type: ignore[index]

    report(52, "Planning timeline & parallel FFmpeg segment rendering...")

    # 3. Plan deterministic timeline & queue segment render tasks for parallel execution
    seg_tasks: list[tuple[int, Path, Callable[[], object]]] = []
    audio_events: list[AudioEvent] = []
    subtitle_chunks: list[TimedWordChunk] = []
    timeline_t = 0.0
    bg_cursor = 0.0
    seg_idx = 0

    if hook_banner_png:
        if script.auto_sfx:
            whoosh_sfx = _resolve_sfx("whoosh")
            if whoosh_sfx:
                audio_events.append(AudioEvent(path=whoosh_sfx, start_sec=0.0, volume=0.45))

    play_mode = getattr(script, "meme_play_mode", "full") or "full"

    def _queue_cutaway_meme(
        m_obj: MemeAsset,
        *,
        custom_max_sec: Optional[float] = None,
        override_sfx: Optional[str] = None,
        full_bleed_flag: bool = False,
        tag: str = "meme",
    ) -> bool:
        nonlocal timeline_t, bg_cursor, seg_idx
        m_path = resolve_meme_path(m_obj)
        if not m_path.exists():
            return False
        m_dur, has_embed_audio, msfx = _compute_cutaway_meme_timing(
            m_obj, m_path, play_mode=play_mode, custom_max_sec=custom_max_sec, override_sfx=override_sfx
        )
        seg_m = segs_dir / f"seg_{seg_idx:03d}_{tag}.mp4"
        _bc_m, _mo, _sp_m, _md_m, _fb_m = _bg_off(), m_obj, seg_m, m_dur, full_bleed_flag
        seg_tasks.append((
            seg_idx,
            seg_m,
            lambda bc=_bc_m, m=_mo, sp=_sp_m, td=_md_m, fb=_fb_m: _render_cutaway_meme_segment(
                bg_video, bc, m, sp, target_dur=td, full_bleed=fb
            ),
        ))
        if has_embed_audio:
            audio_events.append(
                AudioEvent(
                    path=m_path,
                    start_sec=timeline_t,
                    volume=0.88,
                    is_speech=True,
                    max_dur_sec=max(0.25, m_dur - 0.04),
                    fade_out_sec=0.07,
                )
            )
        elif msfx:
            audio_events.append(
                AudioEvent(
                    path=msfx,
                    start_sec=timeline_t,
                    volume=0.76,
                    max_dur_sec=max(0.25, m_dur - 0.05),
                    fade_out_sec=0.12,
                )
            )
        timeline_t += m_dur
        bg_cursor += m_dur
        seg_idx += 1
        return True

    for idx, scene in enumerate(script.scenes):
        vis = scene_visuals.get(scene.id, {})
        # Honor explicitly chosen meme_id in any mood (auto-suggestion still obeys preset.allow_memes)
        meme = get_meme_by_id(scene.meme_id) if scene.meme_id else None

        if scene.kind == "meme_cutaway":
            if meme:
                _queue_cutaway_meme(
                    meme,
                    custom_max_sec=scene.meme_max_sec,
                    override_sfx=scene.sfx if scene.sfx else None,
                    full_bleed_flag=(script.mood == "threads_stack_meme"),
                    tag="cutaway",
                )
            continue

        elif scene.kind == "photo_slide":
            dur = _snap_fps(1.4)
            seg_path = segs_dir / f"seg_{seg_idx:03d}.mp4"
            _bc, _ph, _sp = _bg_off(), vis["photo"], seg_path
            seg_tasks.append((seg_idx, seg_path, lambda bc=_bc, ph=_ph, sp=_sp: _render_photo_slide_segment(bg_video, bc, ph, 1.4, sp)))
            sfx_path = _resolve_sfx(scene.sfx)
            if sfx_path:
                audio_events.append(AudioEvent(path=sfx_path, start_sec=timeline_t, volume=0.75, max_dur_sec=1.3))
            timeline_t += dur
            bg_cursor += dur
            seg_idx += 1

        elif scene.kind == "chat_reveal":
            use_fb_chat = script.mood == "threads_stack_meme"
            for mi, msg in enumerate(scene.chat_messages):
                tts = chat_tts_results.get((scene.id, mi))
                msg_meme = get_meme_by_id(msg.meme_id) if getattr(msg, "meme_id", None) else None
                msg_cutaway = msg_meme if (msg_meme and msg_meme.type == "cutaway") else None
                msg_cutaway_has_audio = bool(
                    msg_cutaway and (_has_audio_stream(resolve_meme_path(msg_cutaway)) or msg_cutaway.default_sfx)
                )
                sfx_name = msg.sfx or (scene.sfx if (msg.is_twist and mi == len(scene.chat_messages) - 1) else None)
                sfx_path = _resolve_sfx(sfx_name)
                is_trans = _is_transition_sfx(sfx_name)
                base_dur = tts.duration_sec if tts else 1.2
                punch_dur = 0.0
                if sfx_path and not is_trans and not msg_cutaway_has_audio:
                    punch_dur = min(_probe_duration(sfx_path, fallback=0.95), 1.35)
                pause = 0.25 if msg.is_twist else 0.14
                dur = _snap_fps(max(base_dur + pause, (base_dur + punch_dur + 0.08) if punch_dur > 0 else 0.0))
                seg_path = segs_dir / f"seg_{seg_idx:03d}.mp4"
                gs_meme = msg_meme if (msg_meme and msg_meme.type == "greenscreen") else (
                    meme if (msg.is_twist and meme and meme.type == "greenscreen") else None
                )
                _bc, _png, _dur, _sp = _bg_off(), vis["step_pngs"][mi], dur, seg_path
                _anim = "pop" if mi == 0 else "fade"
                _zp, _gs = msg.is_twist, gs_meme
                seg_tasks.append((
                    seg_idx,
                    seg_path,
                    lambda bc=_bc, png=_png, d=_dur, sp=_sp, an=_anim, zp=_zp, gs=_gs: _render_card_segment(
                        bg_video=bg_video,
                        bg_offset_sec=bc,
                        card_png=png,
                        duration_sec=d,
                        out_path=sp,
                        dim_amount=preset.dim_background,
                        blur_sigma=preset.blur_background,
                        animation=an,
                        zoom_punch=zp,
                        greenscreen_meme=gs,
                        card_y=185 if zp else 210,
                        max_card_width=1030 if zp else 940,
                    ),
                ))

                if sfx_path:
                    if is_trans:
                        audio_events.append(
                            AudioEvent(
                                path=sfx_path,
                                start_sec=timeline_t,
                                volume=0.50,
                                max_dur_sec=min(0.75, max(0.20, dur - 0.06)),
                            )
                        )
                    elif not msg_cutaway_has_audio:
                        sfx_st = timeline_t + (max(0.0, tts.duration_sec - 0.03) if tts else 0.08)
                        avail = max(0.25, (timeline_t + dur) - sfx_st - 0.05)
                        audio_events.append(
                            AudioEvent(
                                path=sfx_path,
                                start_sec=sfx_st,
                                volume=0.72,
                                max_dur_sec=min(1.35, avail),
                                fade_out_sec=0.10,
                            )
                        )

                if tts:
                    audio_events.append(
                        AudioEvent(
                            path=tts.audio_path,
                            start_sec=timeline_t + 0.03,
                            volume=1.0,
                            is_speech=True,
                            audio_fx=getattr(msg, "audio_fx", "none"),
                        )
                    )
                    subtitle_chunks.append(
                        TimedWordChunk(words=tts.words, offset_sec=timeline_t + 0.03, margin_v=220 if gs_meme else 360)
                    )

                timeline_t += dur
                bg_cursor += dur
                seg_idx += 1

                # Inline mid-chat cutaway meme right after this specific chat bubble!
                if msg_cutaway:
                    _queue_cutaway_meme(
                        msg_cutaway,
                        custom_max_sec=getattr(msg, "meme_max_sec", None),
                        full_bleed_flag=use_fb_chat,
                        tag="chatmeme",
                    )

        elif scene.kind in ("comment_chain", "threads_stack") and scene.chain_items:
            twist_photos = vis.get("twist_photos") or {}
            use_full_bleed = script.mood == "threads_stack_meme"
            for ci, citem in enumerate(scene.chain_items):
                tts = chat_tts_results.get((scene.id, ci))
                item_meme = get_meme_by_id(citem.meme_id) if citem.meme_id else None
                item_cutaway_has_audio = bool(
                    item_meme and item_meme.type == "cutaway"
                    and (_has_audio_stream(resolve_meme_path(item_meme)) or item_meme.default_sfx)
                )
                is_last_item = ci == len(scene.chain_items) - 1
                sfx_name = citem.sfx if citem.sfx is not None else (scene.sfx if (is_last_item and scene.sfx) else None)
                sfx_path = _resolve_sfx(sfx_name)
                is_trans = _is_transition_sfx(sfx_name)
                base_dur = tts.duration_sec if tts else (2.2 if citem.images else 1.4)
                punch_dur = 0.0
                if sfx_path and not is_trans and not item_cutaway_has_audio:
                    punch_dur = min(_probe_duration(sfx_path, fallback=0.95), 1.35)
                pause = (0.30 if citem.is_twist else 0.20) + (0.25 if getattr(citem, "audio_fx", "none") == "dramatic_echo" else 0.0)
                dur = _snap_fps(max(base_dur + pause, (base_dur + punch_dur + 0.08) if punch_dur > 0 else 0.0))
                seg_path = segs_dir / f"seg_{seg_idx:03d}.mp4"
                gs_meme = item_meme if (item_meme and item_meme.type == "greenscreen") else (
                    meme if (is_last_item and meme and meme.type == "greenscreen") else None
                )
                do_flash = bool(citem.is_twist and scene.kind == "comment_chain" and (scene.plot_twist_flash or citem.sfx in ("vine_boom", "explosion")))
                _bc, _png, _dur, _sp = _bg_off(), vis["step_pngs"][ci], dur, seg_path
                _anim = eff_card_anim if ci == 0 else "fade"
                _zp, _fl, _gs = bool(citem.is_twist), do_flash, gs_meme
                _pos_map = {"top": 95, "center": 360, "bottom": 760}
                _chain_y = _pos_map.get(script.card_position, 155)
                seg_tasks.append((
                    seg_idx,
                    seg_path,
                    lambda bc=_bc, png=_png, d=_dur, sp=_sp, an=_anim, zp=_zp, fl=_fl, gs=_gs, cy=_chain_y: _render_card_segment(
                        bg_video=bg_video,
                        bg_offset_sec=bc,
                        card_png=png,
                        duration_sec=d,
                        out_path=sp,
                        dim_amount=preset.dim_background,
                        blur_sigma=preset.blur_background,
                        animation=an,
                        zoom_punch=zp,
                        plot_twist_flash=fl,
                        greenscreen_meme=gs,
                        card_y=cy,
                    ),
                ))

                if sfx_path:
                    if is_trans:
                        audio_events.append(
                            AudioEvent(
                                path=sfx_path,
                                start_sec=timeline_t,
                                volume=0.52,
                                max_dur_sec=min(0.85, max(0.20, dur - 0.06)),
                            )
                        )
                    elif not item_cutaway_has_audio:
                        # Place reaction SFX right on the punchline (end of speech) & strictly cap before next item!
                        sfx_st = timeline_t + (max(0.0, tts.duration_sec - 0.04) if tts else 0.0)
                        avail = max(0.25, (timeline_t + dur) - sfx_st - 0.05)
                        audio_events.append(
                            AudioEvent(
                                path=sfx_path,
                                start_sec=sfx_st,
                                volume=0.70,
                                max_dur_sec=min(1.40, avail),
                                fade_out_sec=0.10,
                            )
                        )

                if tts:
                    audio_events.append(AudioEvent(path=tts.audio_path, start_sec=timeline_t + 0.03, volume=1.0, is_speech=True, audio_fx=getattr(citem, "audio_fx", "none")))
                    subtitle_chunks.append(
                        TimedWordChunk(words=tts.words, offset_sec=timeline_t + 0.03, margin_v=220 if gs_meme else 340)
                    )

                timeline_t += dur
                bg_cursor += dur
                seg_idx += 1

                if ci in twist_photos:
                    zoom_dur = _snap_fps(1.65)
                    seg_zoom = segs_dir / f"seg_{seg_idx:03d}_zoom.mp4"
                    _bcz, _phz, _spz = _bg_off(), twist_photos[ci], seg_zoom
                    seg_tasks.append((
                        seg_idx,
                        seg_zoom,
                        lambda bc=_bcz, ph=_phz, sp=_spz, zd=zoom_dur: _render_photo_slide_segment(bg_video, bc, ph, zd, sp),
                    ))
                    if script.auto_sfx:
                        ding_sfx = _resolve_sfx("vine_boom") or _resolve_sfx("ding")
                        if ding_sfx:
                            audio_events.append(AudioEvent(path=ding_sfx, start_sec=timeline_t, volume=0.75, max_dur_sec=1.5))
                    timeline_t += zoom_dur
                    bg_cursor += zoom_dur
                    seg_idx += 1

                if item_meme and item_meme.type == "cutaway":
                    _queue_cutaway_meme(
                        item_meme,
                        custom_max_sec=getattr(citem, "meme_max_sec", None),
                        full_bleed_flag=use_full_bleed,
                        tag="cmeme",
                    )

        elif scene.kind == "x_translate" and scene.x_data:
            # Stage A: Original Chinese tweet + "Translate post" tap highlight
            stage_a_dur = 1.05
            seg_a = segs_dir / f"seg_{seg_idx:03d}.mp4"
            _bc_a, _png_a, _sp_a = bg_cursor, vis["png_orig"], seg_a
            seg_tasks.append((
                seg_idx,
                seg_a,
                lambda bc=_bc_a, png=_png_a, sp=_sp_a: _render_card_segment(
                    bg_video=bg_video,
                    bg_offset_sec=bc,
                    card_png=png,
                    duration_sec=1.05,
                    out_path=sp,
                    dim_amount=preset.dim_background,
                    blur_sigma=preset.blur_background,
                    animation="pop",
                    card_y=250,
                ),
            ))
            if script.auto_sfx or scene.sfx:
                pop_sfx = _resolve_sfx("pop")
                if pop_sfx:
                    audio_events.append(AudioEvent(path=pop_sfx, start_sec=timeline_t, volume=0.65))
                click_sfx = _resolve_sfx("click")
                if click_sfx:
                    audio_events.append(AudioEvent(path=click_sfx, start_sec=timeline_t + 0.78, volume=0.85))
            timeline_t += stage_a_dur
            bg_cursor += stage_a_dur
            seg_idx += 1

            # Stage B: Translated from Chinese by Grok + voiceover + subtitles
            tts = tts_results.get(scene.id)
            stage_b_dur = _snap_fps(max(1.4, (tts.duration_sec if tts else 1.8) + scene.pause_after_sec))
            seg_b = segs_dir / f"seg_{seg_idx:03d}.mp4"
            gs_meme = meme if (meme and meme.type == "greenscreen") else None
            sfx_choice = scene.sfx
            _bc_b, _png_b, _dur_b, _sp_b, _zp_b, _gs_b = (
                bg_cursor,
                vis["png_trans"],
                stage_b_dur,
                seg_b,
                (scene.zoom_punch or sfx_choice in ("vine_boom", "explosion")),
                gs_meme,
            )
            seg_tasks.append((
                seg_idx,
                seg_b,
                lambda bc=_bc_b, png=_png_b, d=_dur_b, sp=_sp_b, zp=_zp_b, gs=_gs_b: _render_card_segment(
                    bg_video=bg_video,
                    bg_offset_sec=bc,
                    card_png=png,
                    duration_sec=d,
                    out_path=sp,
                    dim_amount=preset.dim_background,
                    blur_sigma=preset.blur_background,
                    animation="pop",
                    zoom_punch=zp,
                    greenscreen_meme=gs,
                    card_y=230,
                ),
            ))
            sfx_path = _resolve_sfx(sfx_choice)
            if sfx_path:
                audio_events.append(
                    AudioEvent(
                        path=sfx_path,
                        start_sec=timeline_t,
                        volume=0.65,
                        max_dur_sec=min(1.25, max(0.25, stage_b_dur - 0.08)),
                    )
                )
            if tts:
                audio_events.append(AudioEvent(path=tts.audio_path, start_sec=timeline_t + 0.05, volume=1.0, is_speech=True))
                subtitle_chunks.append(
                    TimedWordChunk(words=tts.words, offset_sec=timeline_t + 0.05, margin_v=220 if gs_meme else 360)
                )
            timeline_t += stage_b_dur
            bg_cursor += stage_b_dur
            seg_idx += 1

        else:
            # threads_post or threads_comment (or meme_card)
            tts = tts_results.get(scene.id)
            att_vid: Optional[Path] = vis.get("attached_video")
            has_card_content = bool(tts or scene.display_text.strip() or scene.images or not att_vid)
            # Check if a cutaway meme WITH audio (embedded stream OR signature default_sfx) immediately follows this card
            cutaway_has_own_audio = False
            if meme and meme.type == "cutaway":
                _mp_check = resolve_meme_path(meme)
                if _mp_check.exists() and (_has_audio_stream(_mp_check) or bool(meme.default_sfx)):
                    cutaway_has_own_audio = True

            if has_card_content:
                base_dur = tts.duration_sec if tts else (2.4 if scene.images else 1.8)
                sfx_path = _resolve_sfx(scene.sfx)
                is_trans_sfx = _is_transition_sfx(scene.sfx)
                punch_sfx_play_dur = 0.0
                if sfx_path and not is_trans_sfx and not cutaway_has_own_audio:
                    # Punchline / reaction SFX hits cleanly RIGHT AFTER speech (never talking over opening words or bleeding into next comment!)
                    raw_sfx_dur = _probe_duration(sfx_path, fallback=0.95)
                    punch_sfx_play_dur = min(raw_sfx_dur, 1.35)

                extra_beat = 0.24 if scene.audio_fx == "dramatic_echo" else (0.10 if (meme and meme.type == "cutaway") or scene.zoom_punch else 0.0)
                min_hold_for_sfx = (base_dur + punch_sfx_play_dur + 0.08) if punch_sfx_play_dur > 0 else 0.0
                dur = _snap_fps(max(base_dur + max(0.18, scene.pause_after_sec) + extra_beat, min_hold_for_sfx))
                seg_path = segs_dir / f"seg_{seg_idx:03d}.mp4"
                gs_meme = meme if (meme and meme.type == "greenscreen") else None
                _default_y = 460 if scene.kind == "meme_card" else (185 if scene.images else 220)
                _pos_map = {"top": 95, "center": 440, "bottom": 880}
                card_y_pos = _pos_map.get(script.card_position, _default_y)
                do_flash = bool(scene.plot_twist_flash)
                _bc, _png, _dur, _sp, _zp, _fl, _gs, _cy = (
                    _bg_off(),
                    vis["png"],
                    dur,
                    seg_path,
                    (scene.zoom_punch or scene.sfx in ("vine_boom", "explosion")),
                    do_flash,
                    gs_meme,
                    card_y_pos,
                )
                seg_tasks.append((
                    seg_idx,
                    seg_path,
                    lambda bc=_bc, png=_png, d=_dur, sp=_sp, zp=_zp, fl=_fl, gs=_gs, cy=_cy: _render_card_segment(
                        bg_video=bg_video,
                        bg_offset_sec=bc,
                        card_png=png,
                        duration_sec=d,
                        out_path=sp,
                        dim_amount=preset.dim_background,
                        blur_sigma=preset.blur_background,
                        animation=eff_card_anim,
                        zoom_punch=zp,
                        plot_twist_flash=fl,
                        greenscreen_meme=gs,
                        card_y=cy,
                    ),
                ))
                if sfx_path:
                    if is_trans_sfx:
                        # Clean subtle card-entrance SFX strictly capped inside this scene
                        trans_vol = 0.44 if Path(sfx_path).stem.lower() == "pop" else 0.56
                        audio_events.append(
                            AudioEvent(
                                path=sfx_path,
                                start_sec=timeline_t,
                                volume=trans_vol,
                                max_dur_sec=min(0.85, max(0.20, dur - 0.06)),
                                fade_out_sec=0.06,
                            )
                        )
                    elif cutaway_has_own_audio:
                        # Cutaway meme immediately follows with its own sound -> avoid double-SFX clash!
                        # Use at most a gentle pop on card entrance if auto_sfx is enabled.
                        if script.auto_sfx:
                            soft_pop = _resolve_sfx("pop")
                            if soft_pop:
                                audio_events.append(AudioEvent(path=soft_pop, start_sec=timeline_t, volume=0.36, max_dur_sec=0.18))
                    else:
                        # Reaction / punchline SFX hits right as the narrator finishes the joke and fades BEFORE next scene!
                        sfx_start = timeline_t + (max(0.0, tts.duration_sec - 0.02) if tts else 0.12)
                        sfx_cap = max(0.25, min(punch_sfx_play_dur, (timeline_t + dur) - sfx_start - 0.05))
                        audio_events.append(
                            AudioEvent(
                                path=sfx_path,
                                start_sec=sfx_start,
                                volume=0.68,
                                max_dur_sec=sfx_cap,
                                fade_out_sec=0.10,
                            )
                        )
                if tts:
                    audio_events.append(AudioEvent(path=tts.audio_path, start_sec=timeline_t + 0.04, volume=1.0, is_speech=True, audio_fx=scene.audio_fx))
                    subtitle_chunks.append(
                        TimedWordChunk(words=tts.words, offset_sec=timeline_t + 0.04, margin_v=220 if gs_meme else 360)
                    )
                timeline_t += dur
                bg_cursor += dur
                seg_idx += 1

            # Play attached topic / comment video clip (FULL clip by default, or trimmed by video_start_sec / video_max_sec!)
            if att_vid and att_vid.exists():
                raw_cdur = _probe_duration(att_vid, fallback=4.0)
                v_start = max(0.0, min(max(0.0, raw_cdur - 0.8), float(scene.video_start_sec or 0.0)))
                avail_dur = max(0.8, raw_cdur - v_start)
                if scene.video_max_sec and float(scene.video_max_sec) > 0:
                    clip_dur = _snap_fps(min(avail_dur, float(scene.video_max_sec)))
                else:
                    clip_dur = _snap_fps(avail_dur)
                seg_vid = segs_dir / f"seg_{seg_idx:03d}_attvid.mp4"
                _bcv, _cv, _spv, _cd, _vs = _bg_off(), att_vid, seg_vid, clip_dur, v_start
                seg_tasks.append((
                    seg_idx,
                    seg_vid,
                    lambda bc=_bcv, cv=_cv, sp=_spv, cd=_cd, vs=_vs: _render_attached_video_segment(bg_video, bc, cv, sp, cd, start_sec=vs),
                ))
                clip_wav = _extract_trimmed_clip_audio(att_vid, tts_dir / f"att_audio_{seg_idx:03d}.wav", clip_dur, start_sec=v_start)
                if clip_wav:
                    audio_events.append(
                        AudioEvent(
                            path=clip_wav,
                            start_sec=timeline_t,
                            volume=0.95,
                            is_speech=True,
                            max_dur_sec=max(0.25, clip_dur - 0.04),
                            fade_out_sec=0.06,
                        )
                    )
                timeline_t += clip_dur
                bg_cursor += clip_dur
                seg_idx += 1

        # Insert cutaway meme segment immediately after the scene if applicable (avoid duplicating if last chat/chain item already played the same meme)
        if meme and meme.type == "cutaway":
            already_played_at_end = (
                (scene.kind == "chat_reveal" and bool(scene.chat_messages) and scene.chat_messages[-1].meme_id == meme.id)
                or (scene.kind in ("comment_chain", "threads_stack") and bool(scene.chain_items) and scene.chain_items[-1].meme_id == meme.id)
            )
            if not already_played_at_end:
                _queue_cutaway_meme(
                    meme,
                    custom_max_sec=scene.meme_max_sec,
                    full_bleed_flag=(script.mood == "threads_stack_meme"),
                    tag="meme",
                )

    # Optional outro
    if script.outro_type == "tv_static":
        outro_dur = _snap_fps(0.45)
        seg_outro = segs_dir / f"seg_{seg_idx:03d}_outro.mp4"
        seg_tasks.append((seg_idx, seg_outro, lambda sp=seg_outro, od=outro_dur: _build_tv_static_clip(sp, duration=od)))
        static_sfx = _resolve_sfx("tv_static")
        if static_sfx:
            audio_events.append(AudioEvent(path=static_sfx, start_sec=timeline_t, volume=0.55))
        timeline_t += outro_dur

    if not seg_tasks:
        raise RuntimeError("No scenes produced any video segments.")

    loop = asyncio.get_running_loop()
    enc_name = _get_video_encoder()
    seg_workers = 3 if enc_name != "libx264" else min(6, max(3, (os.cpu_count() or 4) // 2))
    report(56, f"Đang ghép {len(seg_tasks)} phân cảnh ({'GPU ' + enc_name if enc_name != 'libx264' else 'CPU đa luồng'})...")
    with ThreadPoolExecutor(max_workers=seg_workers) as pool:
        await asyncio.gather(*[loop.run_in_executor(pool, fn) for _, _, fn in seg_tasks])

    seg_paths = [sp for _, sp, _ in sorted(seg_tasks, key=lambda x: x[0])]

    report(74, "Concatenating video & mixing ducked audio...")

    # 4. Concat video-only segments
    concat_txt = job_dir / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in seg_paths), encoding="utf-8")
    raw_video = job_dir / "video_raw.mp4"
    _run_ffmpeg([
        FFMPEG_BIN,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_txt),
        "-c",
        "copy",
        str(raw_video),
    ])

    # 5. Mix multi-track audio
    mixed_audio = job_dir / "audio_mix.wav"
    eff_bgm_vol = (
        max(0.0, min(1.0, float(script.bgm_volume)))
        if script.bgm_volume is not None
        else float(preset.bgm_volume)
    )
    duck_scale = float(preset.bgm_duck_volume) / max(0.05, float(preset.bgm_volume))
    eff_bgm_duck = round(eff_bgm_vol * duck_scale, 3)

    _mix_audio_timeline(
        total_duration=timeline_t,
        audio_events=audio_events,
        bgm_path=bgm_path,
        bgm_volume=eff_bgm_vol,
        bgm_duck_volume=eff_bgm_duck,
        out_audio_path=mixed_audio,
    )

    report(88, "Burning kinetic subtitles & watermark...")

    # 6. Generate ASS subtitles & copy Be Vietnam Pro fonts into job_dir/fonts
    ass_path = generate_ass_subtitles(subtitle_chunks, script.subtitle_style, job_dir / "subtitles.ass")
    job_fonts_dir = job_dir / "fonts"
    job_fonts_dir.mkdir(parents=True, exist_ok=True)
    for ttf in FONTS_DIR.glob("*.ttf"):
        shutil.copy2(ttf, job_fonts_dir / ttf.name)
    ass_filter = "ass=subtitles.ass:fontsdir=fonts" if ass_path else None

    if not output_filename:
        safe_title = "".join(c for c in script.title if c.isalnum() or c in (" ", "-", "_")).strip().replace(" ", "_")
        safe_title = (safe_title or "threadshort")[:40]
        output_filename = f"{safe_title}_{job_id}.mp4"

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    final_out = OUTPUT_DIR / output_filename

    # Final pass: burn watermark + optional 2.4s Hook Banner + ASS subtitles + mux AAC audio
    inputs = ["-i", "video_raw.mp4", "-i", "audio_mix.wav"]
    fc_parts: list[str] = []
    cur_v = "0:v"
    next_idx = 2

    if watermark_png and watermark_png.exists():
        inputs.extend(["-i", str(watermark_png)])
        fc_parts.append(f"[{next_idx}:v]scale=190:-1,format=rgba[wm]")
        fc_parts.append(f"[{cur_v}][wm]overlay=34:46[v_wm]")
        cur_v = "v_wm"
        next_idx += 1

    if hook_banner_png and hook_banner_png.exists():
        inputs.extend(["-loop", "1", "-framerate", "30", "-t", "2.60", "-i", str(hook_banner_png)])
        hb_y = 200 if script.card_position == "bottom" else 1060
        fc_parts.append(
            f"[{next_idx}:v]scale='min(920,iw)':-1,format=rgba,"
            f"fade=t=in:st=0:d=0.14:alpha=1,fade=t=out:st=2.15:d=0.35:alpha=1[hb]"
        )
        fc_parts.append(
            f"[{cur_v}][hb]overlay=(W-w)/2:'{hb_y}+max(0,pow(1-min(t/0.22,1),3)*70)':"
            f"enable='between(t,0,2.55)':eof_action=pass[v_hb]"
        )
        cur_v = "v_hb"
        next_idx += 1

    tail_filters: list[str] = []
    if ass_filter:
        tail_filters.append(ass_filter)
    if script.outro_type == "fade":
        fade_st = max(0.0, timeline_t - 0.5)
        tail_filters.append(f"fade=t=out:st={fade_st:.2f}:d=0.5")
    tail_filters.append("format=yuv420p")
    fc_parts.append(f"[{cur_v}]{','.join(tail_filters)}[outv]")

    _run_ffmpeg_video(
        lambda cpu: [
            FFMPEG_BIN,
            "-y",
            *inputs,
            "-filter_complex",
            ";".join(fc_parts),
            "-map",
            "[outv]",
            "-map",
            "1:a",
            *_video_encode_args("final", force_cpu=cpu),
            "-c:a",
            "aac",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            "-shortest",
            str(final_out),
        ],
        cwd=job_dir,
    )
    # Generate 9:16 Cover JPG alongside the rendered MP4
    cover_out = final_out.with_name(f"{final_out.stem}_cover.jpg")
    _render_cover_jpg(bg_video, cover_overlay_png, cover_out)
    final_dur = _probe_duration(final_out, fallback=timeline_t)
    report(100, "Done")
    return final_out, final_dur
