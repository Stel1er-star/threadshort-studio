"""Online Free & Open-Source BGM (Incompetech 1,443 tracks + Openverse CC Audio) & Viral Meme Video Library (GIPHY)."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from app.config import ASSETS_DIR, BGM_DIR, DATA_DIR, FFMPEG_BIN, FFPROBE_BIN, MEME_CUTAWAY_DIR
from app.director.meme_matcher import load_meme_catalog, save_meme_catalog
from app.models import MemeAsset

ALLOWED_BGM_HOSTS = (
    "incompetech.com",
    "www.incompetech.com",
    "cdn.freesound.org",
    "freesound.org",
    "jamendo.com",
    "storage.jamendo.com",
    "archive.org",
    "commons.wikimedia.org",
)

ALLOWED_MEME_HOSTS = (
    "giphy.com",
    "media.giphy.com",
    "media0.giphy.com",
    "media1.giphy.com",
    "media2.giphy.com",
    "media3.giphy.com",
    "media4.giphy.com",
    "i.giphy.com",
)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
}

_INCOMPETECH_MEM: tuple[float, list[dict[str, Any]]] = (0.0, [])
_INCOMPETECH_CACHE_FILE = DATA_DIR / "incompetech_catalog_cache.json"

# Iconic viral YouTube/TikTok BGM titles boosted to the top when browsing without a query
_ICONIC_BGM_BOOST = {
    "sneaky snitch",
    "monkeys spinning monkeys",
    "scheming weasel (faster version)",
    "fluffing a duck",
    "local forecast - elevator",
    "investigations",
    "hidden agenda",
    "heartbreaking",
    "sad trio",
    "darkest child",
    "hitman",
    "quirky dog",
    "run amok",
    "marty gots a plan",
    "carefree",
    "wallpaper",
    "pixel peeker polka - faster",
    "volatile reaction",
    "gymnopedie no 1",
    "lobby time",
    "who likes to party",
    "george street shuffle",
    "danse macabre",
    "fuzzball parade",
    "cipher",
    "cipher2",
}

_MOOD_KEYWORDS: dict[str, tuple[str, ...]] = {
    "funny": ("bouncy", "humorous", "quirky", "whimsical", "bright", "playful", "comedy", "fun", "uplifting", "sneaky", "silly", "jaunty"),
    "drama": ("dark", "eerie", "suspense", "tense", "intense", "mystery", "action", "dramatic", "epic", "ominous", "driving", "unsettled"),
    "emotional": ("calm", "relaxed", "sad", "somber", "sentimental", "melancholic", "piano", "reflective", "gentle", "peaceful", "romantic"),
}


def slugify_name(name: str, fallback: str = "media") -> str:
    raw = unicodedata.normalize("NFKD", (name or "").strip().lower()).replace("đ", "d")
    ascii_only = raw.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_only).strip("_")
    return slug[:40] or fallback


def is_allowed_bgm_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
        return any(host == h or host.endswith("." + h) for h in ALLOWED_BGM_HOSTS)
    except Exception:
        return False


def is_allowed_meme_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
        return any(host == h or host.endswith("." + h) for h in ALLOWED_MEME_HOSTS)
    except Exception:
        return False


def _guess_mood(feel: str, desc: str) -> str:
    blob = f"{feel} {desc}".lower()
    for m in ("funny", "drama", "emotional"):
        if any(k in blob for k in _MOOD_KEYWORDS[m]):
            return m
    return "funny"


async def _load_incompetech_catalog() -> list[dict[str, Any]]:
    global _INCOMPETECH_MEM
    now = time.time()
    if _INCOMPETECH_MEM[1] and (now - _INCOMPETECH_MEM[0]) < 3600:
        return _INCOMPETECH_MEM[1]

    # Disk cache valid for 24h
    if _INCOMPETECH_CACHE_FILE.exists() and (now - _INCOMPETECH_CACHE_FILE.stat().st_mtime) < 86400:
        try:
            data = json.loads(_INCOMPETECH_CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list) and len(data) > 100:
                _INCOMPETECH_MEM = (now, data)
                return data
        except Exception:
            pass

    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, headers=_HEADERS) as cl:
        r = await cl.get("https://incompetech.com/music/royalty-free/pieces.json")
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, list) and data:
                _INCOMPETECH_MEM = (now, data)
                try:
                    DATA_DIR.mkdir(parents=True, exist_ok=True)
                    _INCOMPETECH_CACHE_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                except Exception:
                    pass
                return data
    return _INCOMPETECH_MEM[1]


async def search_online_bgm(query: str = "", source: str = "incompetech", mood: str = "all") -> list[dict[str, Any]]:
    """Search free/CC BGM from Kevin MacLeod Incompetech (1,443 tracks) or Openverse CC Audio."""
    src = (source or "incompetech").strip().lower()
    q = (query or "").strip().lower()
    m_filter = (mood or "all").strip().lower()

    if src == "openverse":
        default_q = {
            "funny": "comedy upbeat",
            "drama": "cinematic suspense",
            "emotional": "lofi chill",
        }.get(m_filter, "lofi chill")
        eff_q = q or default_q
        async with httpx.AsyncClient(timeout=18.0, follow_redirects=True, headers=_HEADERS) as cl:
            r = await cl.get("https://api.openverse.org/v1/audio/", params={"q": eff_q, "page_size": 20})
            if r.status_code != 200:
                return []
            results = r.json().get("results") or []
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in results:
            u = str(row.get("url") or "").strip()
            if not u or not is_allowed_bgm_url(u) or u in seen:
                continue
            dur_ms = int(row.get("duration") or 0)
            if dur_ms and dur_ms < 12_000:
                continue
            seen.add(u)
            title = str(row.get("title") or "Untitled Track").strip()[:80]
            creator = str(row.get("creator") or "CC Artist").strip()
            lic = str(row.get("license") or "CC").upper()
            dur_s = round(dur_ms / 1000.0) if dur_ms else 0
            length_str = f"{dur_s // 60}:{dur_s % 60:02d}" if dur_s else ""
            items.append(
                {
                    "id": slugify_name(title, "bgm"),
                    "name": title,
                    "feel": f"{creator} · {lic}",
                    "length": length_str,
                    "mp3_url": u,
                    "suggested_mood": m_filter if m_filter in ("funny", "drama", "emotional") else "emotional",
                    "source": "openverse",
                }
            )
            if len(items) >= 24:
                break
        return items

    # Default: Kevin MacLeod Incompetech (1,443 royalty-free tracks)
    pieces = await _load_incompetech_catalog()
    scored: list[tuple[int, dict[str, Any]]] = []
    for p in pieces:
        title = str(p.get("title") or "").strip()
        fn = str(p.get("filename") or "").strip()
        if not title or not fn.lower().endswith(".mp3"):
            continue
        feel = str(p.get("feel") or "").strip()
        desc = str(p.get("description") or "").strip()
        instr = str(p.get("instruments") or "").strip()
        hay = f"{title} {feel} {desc} {instr}".lower()

        if q and q not in hay:
            continue
        if m_filter in _MOOD_KEYWORDS:
            kws = _MOOD_KEYWORDS[m_filter]
            if not any(k in hay for k in kws):
                continue

        score = 100 if title.lower() in _ICONIC_BGM_BOOST else 0
        if q and q in title.lower():
            score += 50
        scored.append(
            (
                score,
                {
                    "id": slugify_name(title, "bgm"),
                    "name": title,
                    "feel": feel or instr[:48] or "Kevin MacLeod · Royalty-Free",
                    "length": str(p.get("length") or "").lstrip("0:"),
                    "mp3_url": f"https://incompetech.com/music/royalty-free/mp3-royaltyfree/{quote(fn)}",
                    "suggested_mood": m_filter if m_filter in ("funny", "drama", "emotional") else _guess_mood(feel, desc),
                    "source": "incompetech",
                },
            )
        )

    scored.sort(key=lambda x: (-x[0], x[1]["name"].lower()))
    return [x[1] for x in scored[:36]]


async def download_and_save_bgm(mp3_url: str, name: str, mood: str = "funny", max_sec: float = 75.0) -> dict[str, Any]:
    u = (mp3_url or "").strip()
    if not u or not is_allowed_bgm_url(u):
        raise ValueError("Nguồn nhạc nền không thuộc danh sách kho miễn phí hợp lệ.")

    eff_mood = mood if mood in ("funny", "drama", "emotional") else "funny"
    slug = slugify_name(name, "bgm")
    dst_dir = BGM_DIR / eff_mood
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / f"{slug}.mp3"

    async with httpx.AsyncClient(timeout=35.0, follow_redirects=True, headers=_HEADERS) as cl:
        r = await cl.get(u)
        if r.status_code != 200 or len(r.content) < 10_000:
            raise RuntimeError(f"Không tải được nhạc nền (HTTP {r.status_code}).")
        raw_bytes = r.content

    cap = max(15.0, min(120.0, float(max_sec or 75.0)))
    fade_out_st = max(5.0, cap - 2.0)

    with tempfile.TemporaryDirectory() as td:
        raw_path = Path(td) / "raw.mp3"
        raw_path.write_bytes(raw_bytes)
        cmd = [
            FFMPEG_BIN, "-y",
            "-i", str(raw_path),
            "-t", f"{cap:.1f}",
            "-vn", "-ar", "44100", "-ac", "2",
            "-af", f"loudnorm=I=-16:TP=-1.5:LRA=11,afade=t=in:st=0:d=0.6,afade=t=out:st={fade_out_st:.1f}:d=2.0",
            "-c:a", "libmp3lame", "-b:a", "128k",
            str(dst),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0 or not dst.exists() or dst.stat().st_size < 10_000:
            raise RuntimeError(f"FFmpeg chuẩn hóa nhạc nền thất bại: {res.stderr[-200:]}")

    rel = dst.relative_to(ASSETS_DIR).as_posix()
    return {"ok": True, "id": slug, "name": dst.name, "mood": eff_mood, "path": rel, "url": f"/assets/{rel}"}


# ======================== ONLINE VIRAL MEME VIDEO LIBRARY (GIPHY) ========================
async def search_online_memes(query: str = "", limit: int = 24) -> list[dict[str, Any]]:
    """Search viral reaction MP4 memes directly from GIPHY without requiring an API key."""
    q = (query or "").strip()
    if q:
        slug_q = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", q.lower()).replace("đ", "d").encode("ascii", "ignore").decode("ascii")).strip("-")
        url = f"https://giphy.com/search/{slug_q or 'meme-reaction'}"
    else:
        url = "https://giphy.com/search/viral-meme-reaction"

    async with httpx.AsyncClient(timeout=18.0, follow_redirects=True, headers=_HEADERS) as cl:
        r = await cl.get(url)
        if r.status_code != 200:
            return []
        html_txt = r.text

    hrefs = list(dict.fromkeys(re.findall(r'/gifs/([a-z0-9-]+-[A-Za-z0-9]{10,22})"', html_txt)))
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for h in hrefs:
        parts = h.rsplit("-", 1)
        if len(parts) != 2:
            continue
        raw_title, gid = parts
        if gid in seen_ids or len(gid) < 8:
            continue
        seen_ids.add(gid)
        pretty = " ".join(w.capitalize() for w in raw_title.split("-") if w)[:64] or f"Meme {gid[:6]}"
        items.append(
            {
                "id": slugify_name(f"{raw_title[:28]}_{gid[:6]}", "meme"),
                "giphy_id": gid,
                "name": pretty,
                "mp4_url": f"https://media.giphy.com/media/{gid}/giphy.mp4",
                "preview_url": f"https://media.giphy.com/media/{gid}/200w.mp4",
                "source": "giphy",
            }
        )
        if len(items) >= limit:
            break

    # Fallback: raw media IDs if href pattern ever shifts
    if not items:
        ids = list(dict.fromkeys(re.findall(r"media\d?\.giphy\.com/media/(?:v1\.[^/]+/)?([A-Za-z0-9]+)/", html_txt)))
        for idx, gid in enumerate(ids[:limit]):
            items.append(
                {
                    "id": f"meme_{gid[:8].lower()}",
                    "giphy_id": gid,
                    "name": f"{q.title() if q else 'Viral Meme'} #{idx + 1}",
                    "mp4_url": f"https://media.giphy.com/media/{gid}/giphy.mp4",
                    "preview_url": f"https://media.giphy.com/media/{gid}/200w.mp4",
                    "source": "giphy",
                }
            )
    return items


async def download_and_save_meme(
    mp4_url: str,
    name: str,
    intent_tags: str = "",
    default_sfx: str = "vine_boom",
    max_sec: float = 2.4,
) -> dict[str, Any]:
    u = (mp4_url or "").strip()
    if not u or not is_allowed_meme_url(u):
        raise ValueError("Nguồn video meme không thuộc kho hợp lệ.")

    slug = slugify_name(name, "meme_online")
    MEME_CUTAWAY_DIR.mkdir(parents=True, exist_ok=True)
    dst = MEME_CUTAWAY_DIR / f"{slug}.mp4"

    async with httpx.AsyncClient(timeout=25.0, follow_redirects=True, headers=_HEADERS) as cl:
        r = await cl.get(u)
        if r.status_code != 200 or len(r.content) < 5_000:
            raise RuntimeError(f"Không tải được video meme (HTTP {r.status_code}).")
        raw_bytes = r.content

    cap = max(1.2, min(4.0, float(max_sec or 2.4)))
    with tempfile.TemporaryDirectory() as td:
        raw_path = Path(td) / "raw.mp4"
        raw_path.write_bytes(raw_bytes)
        cmd = [
            FFMPEG_BIN, "-y",
            "-i", str(raw_path),
            "-t", f"{cap:.2f}",
            "-vf", "scale='min(720,iw)':-2:flags=lanczos,fps=30,format=yuv420p",
            "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-pix_fmt", "yuv420p", "-bf", "0", "-g", "30",
            "-an", "-movflags", "+faststart",
            str(dst),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0 or not dst.exists() or dst.stat().st_size < 5_000:
            raise RuntimeError(f"FFmpeg xử lý meme thất bại: {res.stderr[-200:]}")

    # Probe exact output duration
    pr = subprocess.run(
        [FFPROBE_BIN, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(dst)],
        capture_output=True, text=True, check=False,
    )
    try:
        dur = round(max(1.2, min(4.0, float((pr.stdout or str(cap)).strip()))), 2)
    except Exception:
        dur = round(cap, 2)

    tags = [t.strip() for t in (intent_tags or "").split(",") if t.strip()] or [slug, "funny", "reaction", "hai_huoc"]
    new_item = MemeAsset(
        id=slug,
        name=(name or slug).strip()[:64],
        file=dst.relative_to(ASSETS_DIR).as_posix(),
        type="cutaway",
        placement="after",
        intent_tags=tags,
        context_examples=[],
        default_sfx=(default_sfx or "pop").strip() or None,
        duration_sec=dur,
        scale_width=720,
    )
    catalog = [m for m in load_meme_catalog() if m.id != slug]
    catalog.append(new_item)
    save_meme_catalog(catalog)
    return {"ok": True, "meme": new_item.model_dump()}
