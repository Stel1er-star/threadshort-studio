"""Online Open-Source & Viral Meme Sound Effect Library (MyInstants VN/Global + GitHub Open-Source packs)."""
from __future__ import annotations

import html
import re
import subprocess
import time
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlparse

import httpx

from app.config import FFMPEG_BIN, FFPROBE_BIN, SFX_DIR

ALLOWED_SFX_HOSTS = (
    "www.myinstants.com",
    "myinstants.com",
    "raw.githubusercontent.com",
    "github.com",
    "objects.githubusercontent.com",
)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
}

_GH_CACHE: tuple[float, list[dict[str, Any]]] = (0.0, [])


def slugify_sfx_name(name: str) -> str:
    raw = unicodedata.normalize("NFKD", (name or "").strip().lower())
    raw = raw.replace("đ", "d")
    ascii_only = raw.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_only).strip("_")
    return slug[:36] or "meme_sfx"


def is_allowed_sfx_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
        return any(host == h or host.endswith("." + h) for h in ALLOWED_SFX_HOSTS)
    except Exception:
        return False


def _parse_myinstants_html(page_html: str, source_tag: str) -> list[dict[str, Any]]:
    pairs = re.findall(
        r"play\(['\"](/media/sounds/[^'\"]+\.mp3)['\"].*?class=\"instant-link[^\"]*\"[^>]*>([^<]+)<",
        page_html,
        re.S,
    )
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for mp3_path, raw_title in pairs:
        title = html.unescape(raw_title).strip()
        if not title or mp3_path in seen:
            continue
        seen.add(mp3_path)
        items.append(
            {
                "id": slugify_sfx_name(title),
                "name": title,
                "mp3_url": f"https://www.myinstants.com{mp3_path}",
                "source": source_tag,
            }
        )
    return items


async def _fetch_github_open_sfx(query: str = "") -> list[dict[str, Any]]:
    global _GH_CACHE
    now = time.time()
    if now - _GH_CACHE[0] > 600 or not _GH_CACHE[1]:
        items: list[dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers=_HEADERS) as cl:
            r = await cl.get("https://api.github.com/repos/Lexz-08/YouTube-Memes/contents")
            if r.status_code == 200:
                for entry in r.json():
                    name = str(entry.get("name") or "")
                    dl = str(entry.get("download_url") or "")
                    if dl and name.lower().endswith((".mp3", ".wav", ".ogg")):
                        stem = Path(name).stem.replace("_", " ").strip()
                        items.append(
                            {
                                "id": slugify_sfx_name(stem),
                                "name": stem,
                                "mp3_url": dl,
                                "source": "github_open",
                            }
                        )
        if items:
            _GH_CACHE = (now, items)

    all_items = _GH_CACHE[1]
    q = (query or "").strip().lower()
    if not q:
        return all_items[:40]
    return [it for it in all_items if q in it["name"].lower() or q in it["id"]][:40]


async def search_online_sfx(query: str = "", source: str = "myinstants_vn") -> list[dict[str, Any]]:
    """Search viral meme SFX from MyInstants VN/Global or open-source GitHub packs (no API key needed)."""
    src = (source or "myinstants_vn").strip().lower()
    q = (query or "").strip()

    if src == "github_open":
        return await _fetch_github_open_sfx(q)

    if q:
        url = f"https://www.myinstants.com/en/search/?name={quote_plus(q)}"
        tag = "myinstants_search"
    elif src == "myinstants_us":
        url = "https://www.myinstants.com/en/index/us/"
        tag = "myinstants_us"
    else:
        url = "https://www.myinstants.com/en/index/vn/"
        tag = "myinstants_vn"

    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers=_HEADERS) as cl:
        r = await cl.get(url)
        if r.status_code != 200:
            return []
        return _parse_myinstants_html(r.text, tag)[:36]


def _probe_duration(path: Path) -> float:
    try:
        p = subprocess.run(
            [
                FFPROBE_BIN,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        return max(0.0, float((p.stdout or "0").strip()))
    except Exception:
        return 0.0


async def download_and_save_sfx(mp3_url: str, name: str, max_sec: float = 6.0) -> dict[str, Any]:
    """Download a viral meme SFX, normalize volume & trim cleanly to <= max_sec into assets/sfx/."""
    u = (mp3_url or "").strip()
    if not u or not is_allowed_sfx_url(u):
        raise ValueError("Nguồn âm thanh không thuộc danh sách kho hợp lệ.")

    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, headers=_HEADERS) as cl:
        r = await cl.get(u)
        if r.status_code != 200 or len(r.content) < 512:
            raise RuntimeError(f"Không tải được file âm thanh (HTTP {r.status_code}).")
        raw_bytes = r.content

    SFX_DIR.mkdir(parents=True, exist_ok=True)
    slug = slugify_sfx_name(name)
    tmp_in = SFX_DIR / f".tmp_{slug}.raw"
    out_mp3 = SFX_DIR / f"{slug}.mp3"
    tmp_in.write_bytes(raw_bytes)
    try:
        af = "silenceremove=start_periods=1:start_silence=0.02:start_threshold=-45dB,loudnorm=I=-16:TP=-1.5:LRA=11"
        cmd = [
            FFMPEG_BIN,
            "-y",
            "-i",
            str(tmp_in),
            "-t",
            f"{max(0.5, min(15.0, float(max_sec))):.2f}",
            "-af",
            af,
            "-ar",
            "44100",
            "-ac",
            "2",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "160k",
            str(out_mp3),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0 or not out_mp3.exists() or out_mp3.stat().st_size < 500:
            # Fallback direct re-encode without silenceremove in case clip is super short
            cmd2 = [
                FFMPEG_BIN,
                "-y",
                "-i",
                str(tmp_in),
                "-t",
                f"{max(0.5, min(15.0, float(max_sec))):.2f}",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "160k",
                str(out_mp3),
            ]
            res2 = subprocess.run(cmd2, capture_output=True, text=True, check=False)
            if res2.returncode != 0 or not out_mp3.exists():
                raise RuntimeError("File âm thanh tải về bị lỗi định dạng.")
    finally:
        tmp_in.unlink(missing_ok=True)

    dur = round(_probe_duration(out_mp3), 2)
    return {
        "ok": True,
        "id": slug,
        "name": out_mp3.name,
        "path": f"sfx/{out_mp3.name}",
        "url": f"/assets/sfx/{out_mp3.name}",
        "duration_sec": dur,
    }
