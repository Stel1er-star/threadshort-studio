from __future__ import annotations

import os
import re
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from app.config import (
    ASSETS_DIR,
    BGM_DIR,
    FFMPEG_BIN,
    FFPROBE_BIN,
    MEME_CUTAWAY_DIR,
    MEME_GREENSCREEN_DIR,
    WORK_DIR,
)
from app.director.meme_matcher import load_meme_catalog, save_meme_catalog
from app.models import MemeAsset

ALLOWED_BGM_MOODS = {"funny", "drama", "emotional"}
ClipKind = Literal["meme_cutaway", "meme_greenscreen", "bgm"]


def _slugify(name: str, fallback: str = "clip") -> str:
    clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "").strip().lower()).strip("_")
    return (clean or fallback)[:42]


def _run_ffmpeg(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg error ({res.returncode}): {res.stderr[-700:]}")


def _has_audio(media_path: Path) -> bool:
    res = subprocess.run(
        [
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
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return bool(res.stdout.strip())


def _probe_duration(media_path: Path, fallback: float = 2.0) -> float:
    res = subprocess.run(
        [
            FFPROBE_BIN,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(media_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        return max(0.3, float(res.stdout.strip()))
    except Exception:
        return fallback


def _download_url_for_clip(url: str, start_sec: float, duration_sec: float, audio_only: bool = False) -> tuple[Path, float]:
    """Download clip section via yt-dlp (returns path and local_start_sec)."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL không hợp lệ (chỉ hỗ trợ http/https)")

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    tmp_id = uuid.uuid4().hex[:8]
    out_tpl = str(WORK_DIR / f"dl_clip_{tmp_id}.%(ext)s")

    yt_dlp_exe = Path(sys.executable).parent / "yt-dlp.exe"
    yt_cmd_prefix = [str(yt_dlp_exe)] if yt_dlp_exe.exists() else [sys.executable, "-m", "yt_dlp"]
    ffmpeg_dir = str(Path(FFMPEG_BIN).parent) if os.path.sep in FFMPEG_BIN or "/" in FFMPEG_BIN else ""

    fmt = "ba/best" if audio_only else "bv*[height<=1080]+ba/b[height<=1080]/best"
    common_flags = [
        "--no-playlist",
        "--no-warnings",
        "-f",
        fmt,
        "-o",
        out_tpl,
    ]
    if not audio_only:
        common_flags.extend(["--merge-output-format", "mp4"])
    if ffmpeg_dir and Path(ffmpeg_dir).exists():
        common_flags.extend(["--ffmpeg-location", ffmpeg_dir])

    st = max(0.0, float(start_sec or 0.0))
    end = st + max(1.0, float(duration_sec or 2.0)) + 1.0

    # Try fast sectioned download first
    sec_cmd = [*yt_cmd_prefix, *common_flags, "--download-sections", f"*{st:.1f}-{end:.1f}", url.strip()]
    res = subprocess.run(sec_cmd, capture_output=True, text=True, timeout=150, check=False)
    cands = list(WORK_DIR.glob(f"dl_clip_{tmp_id}.*"))
    if res.returncode == 0 and cands:
        return cands[0], 0.0

    for c in cands:
        c.unlink(missing_ok=True)

    # Fallback: full download then FFmpeg local seek
    full_cmd = [*yt_cmd_prefix, *common_flags, url.strip()]
    res2 = subprocess.run(full_cmd, capture_output=True, text=True, timeout=180, check=False)
    cands2 = list(WORK_DIR.glob(f"dl_clip_{tmp_id}.*"))
    if res2.returncode != 0 or not cands2:
        err_tail = (res2.stderr or res.stderr or "yt-dlp failed")[-350:]
        raise RuntimeError(f"Không tải được clip từ link: {err_tail}")
    return cands2[0], st


def clip_local_to_meme(
    src_path: Path,
    name: str,
    meme_type: Literal["cutaway", "greenscreen"] = "cutaway",
    intent_tags: list[str] | None = None,
    start_sec: float = 0.0,
    duration_sec: float = 2.0,
    keep_audio: bool = True,
    greenscreen_color: str = "#00FF00",
) -> dict[str, Any]:
    """Trim and normalize a video file into assets/memes and register in catalog.json."""
    if not src_path.exists():
        raise FileNotFoundError(f"Source file not found: {src_path}")

    st = max(0.0, float(start_sec or 0.0))
    dur = max(0.5, min(10.0, float(duration_sec or 2.0)))
    slug = _slugify(name, "meme")
    dest_dir = MEME_GREENSCREEN_DIR if meme_type == "greenscreen" else MEME_CUTAWAY_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    out_path = dest_dir / f"{slug}.mp4"
    if out_path.exists():
        out_path = dest_dir / f"{slug}_{uuid.uuid4().hex[:4]}.mp4"

    cmd = [FFMPEG_BIN, "-y"]
    if st > 0.01:
        cmd.extend(["-ss", f"{st:.2f}"])
    cmd.extend([
        "-i",
        str(src_path),
        "-t",
        f"{dur:.2f}",
        "-vf",
        "scale='min(760,iw)':-2,fps=30,format=yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "20",
        "-movflags",
        "+faststart",
    ])
    if keep_audio and _has_audio(src_path):
        cmd.extend(["-c:a", "aac", "-b:a", "160k", "-ar", "44100"])
    else:
        cmd.append("-an")
    cmd.append(str(out_path))
    _run_ffmpeg(cmd)

    real_dur = round(_probe_duration(out_path, fallback=dur), 2)
    rel_file = out_path.relative_to(ASSETS_DIR).as_posix()
    meme_id = out_path.stem.lower()
    tags = [t.strip().lower() for t in (intent_tags or []) if t.strip()] or ["hai_huoc", "ca_khia", meme_id]

    hex_clean = re.sub(r"[^0-9a-fA-F]", "", (greenscreen_color or "00FF00"))
    gs_col = f"0x{hex_clean[:6].upper()}" if len(hex_clean) >= 6 else "0x00FF00"

    item = MemeAsset(
        id=meme_id,
        name=(name or meme_id).strip(),
        file=rel_file,
        type=meme_type,
        placement="during" if meme_type == "greenscreen" else "after",
        intent_tags=tags,
        context_examples=[],
        default_sfx=None if (keep_audio and _has_audio(out_path)) else "vine_boom",
        duration_sec=real_dur,
        greenscreen_color=gs_col,
        greenscreen_similarity=0.26,
        greenscreen_blend=0.12,
        scale_width=560 if meme_type == "greenscreen" else 680,
    )
    catalog = [m for m in load_meme_catalog() if m.id != item.id]
    catalog.append(item)
    save_meme_catalog(catalog)
    return {"ok": True, "kind": "meme", "meme": item.model_dump(), "url": f"/assets/{rel_file}"}


def clip_local_to_bgm(
    src_path: Path,
    name: str,
    mood: str = "funny",
    start_sec: float = 0.0,
    duration_sec: float = 35.0,
) -> dict[str, Any]:
    """Extract and normalize a clean stereo MP3 BGM track into assets/bgm/<mood>/."""
    if not src_path.exists():
        raise FileNotFoundError(f"Source file not found: {src_path}")
    dest_mood = mood if mood in ALLOWED_BGM_MOODS else "funny"
    out_dir = BGM_DIR / dest_mood
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = _slugify(name, "bgm")
    out_path = out_dir / f"{slug}.mp3"
    if out_path.exists():
        out_path = out_dir / f"{slug}_{uuid.uuid4().hex[:4]}.mp3"

    st = max(0.0, float(start_sec or 0.0))
    dur = max(4.0, min(180.0, float(duration_sec or 35.0)))

    cmd = [FFMPEG_BIN, "-y"]
    if st > 0.01:
        cmd.extend(["-ss", f"{st:.2f}"])
    cmd.extend([
        "-i",
        str(src_path),
        "-t",
        f"{dur:.2f}",
        "-vn",
        "-af",
        "aresample=44100,aformat=channel_layouts=stereo,loudnorm=I=-16:TP=-1.5:LRA=11",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "192k",
        str(out_path),
    ])
    _run_ffmpeg(cmd)
    rel = out_path.relative_to(ASSETS_DIR).as_posix()
    return {
        "ok": True,
        "kind": "bgm",
        "path": rel,
        "name": out_path.name,
        "mood": dest_mood,
        "url": f"/assets/{rel}",
    }


def clip_from_url(
    url: str,
    kind: ClipKind,
    name: str,
    start_sec: float = 0.0,
    duration_sec: float = 2.0,
    mood: str = "funny",
    intent_tags: list[str] | None = None,
    keep_audio: bool = True,
    greenscreen_color: str = "#00FF00",
) -> dict[str, Any]:
    """Download from YouTube/TikTok/Reels and clip directly into Meme or BGM library."""
    downloaded: Path | None = None
    try:
        downloaded, local_st = _download_url_for_clip(
            url=url,
            start_sec=start_sec,
            duration_sec=duration_sec,
            audio_only=(kind == "bgm"),
        )
        if kind == "bgm":
            return clip_local_to_bgm(
                src_path=downloaded,
                name=name,
                mood=mood,
                start_sec=local_st,
                duration_sec=duration_sec,
            )
        mtype: Literal["cutaway", "greenscreen"] = "greenscreen" if kind == "meme_greenscreen" else "cutaway"
        return clip_local_to_meme(
            src_path=downloaded,
            name=name,
            meme_type=mtype,
            intent_tags=intent_tags,
            start_sec=local_st,
            duration_sec=duration_sec,
            keep_audio=keep_audio,
            greenscreen_color=greenscreen_color,
        )
    finally:
        if downloaded and downloaded.exists():
            downloaded.unlink(missing_ok=True)
