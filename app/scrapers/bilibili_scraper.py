"""Bilibili video & hot-comment scraper with automatic CN/EN -> Vietnamese translation & MP4 caching."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx

from app.config import FFMPEG_BIN, WORK_DIR
from app.scrapers.browser_profile import run_with_persistent_context

_BILI_EMOJI_MAP = {
    "[doge]": "🐶",
    "[笑哭]": "😂",
    "[星星眼]": "🤩",
    "[打call]": "🔥",
    "[捂脸]": "🤦",
    "[吃瓜]": "🍉",
    "[滑稽]": "😏",
    "[思考]": "🤔",
    "[妙啊]": "👏",
    "[大哭]": "😭",
    "[辣眼睛]": "😵",
    "[OK]": "👌",
    "[赞]": "👍",
    "[偷笑]": "🤭",
    "[呆]": "😶",
    "[酸了]": "🍋",
    "[疼]": "😣",
}


def _yt_dlp_prefix() -> list[str]:
    exe = Path(sys.executable).parent / "yt-dlp.exe"
    return [str(exe)] if exe.exists() else [sys.executable, "-m", "yt_dlp"]


def _fmt_count(n: int) -> str:
    n = max(0, int(n or 0))
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


def _to_https(u: str | None) -> str | None:
    s = (u or "").strip()
    if not s:
        return None
    if s.startswith("//"):
        return "https:" + s
    if s.startswith("http://"):
        return "https://" + s[len("http://") :]
    return s


def _clean_bili_text(raw: str) -> str:
    s = (raw or "").strip()
    for k, emo in _BILI_EMOJI_MAP.items():
        s = s.replace(k, f" {emo} ")
    # Remove any other [xxx_xxx] Bilibili sticker codes
    s = re.sub(r"\[[^\]\n]{1,16}\]", "", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def _has_cjk_or_non_vi(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]", text or ""))


def _translate_to_vi(text: str, client: httpx.Client) -> str:
    """Translate Chinese/English Bilibili title or comment into natural Vietnamese."""
    s = _clean_bili_text(text)
    if not s:
        return ""
    # Skip if already mostly Vietnamese with diacritics and no CJK
    if not _has_cjk_or_non_vi(s) and re.search(r"[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]", s, re.I):
        return s
    try:
        r = client.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": "vi", "dt": "t", "q": s[:900]},
            timeout=10.0,
        )
        if r.status_code == 200:
            arr = r.json()
            if isinstance(arr, list) and arr and isinstance(arr[0], list):
                vi = "".join(str(seg[0]) for seg in arr[0] if isinstance(seg, list) and seg and seg[0]).strip()
                if vi:
                    return vi
    except Exception:
        pass
    return s


def _normalize_bili_url(url: str) -> str:
    u = (url or "").strip()
    m = re.search(r"(BV[0-9A-Za-z]{8,14})", u)
    if m:
        return f"https://www.bilibili.com/video/{m.group(1)}/"
    return u


def _bili_cache_path(clean_url: str) -> Path:
    cache_dir = WORK_DIR / "video_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.md5(clean_url.encode("utf-8")).hexdigest()[:14]
    return cache_dir / f"bili_{key}.mp4"


def _download_durl_mp4(durl_urls: list[str], referer: str, out_mp4: Path) -> Path | None:
    if out_mp4.exists() and out_mp4.stat().st_size > 20_000:
        return out_mp4
    hdrs = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Referer": referer or "https://www.bilibili.com/",
    }
    with httpx.Client(timeout=45.0, follow_redirects=True, headers=hdrs) as cl:
        for u in durl_urls:
            if not u:
                continue
            try:
                r = cl.get(u)
                if r.status_code in (200, 206) and len(r.content) > 50_000:
                    out_mp4.write_bytes(r.content)
                    return out_mp4
            except Exception:
                continue
    return None


def _download_bounded_range(url: str, referer: str, dst: Path, chunk_mb: int = 2) -> bool:
    """Download a Bilibili Akamai/UPOS DASH stream via bounded Range chunks (fixes 403 on unbounded GET)."""
    hdrs = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Referer": referer or "https://www.bilibili.com/",
    }
    try:
        with httpx.Client(timeout=25.0, follow_redirects=True) as cl:
            r0 = cl.get(url, headers={**hdrs, "Range": "bytes=0-1023"})
            if r0.status_code not in (200, 206):
                return False
            cr = r0.headers.get("content-range", "")
            m = re.search(r"/(\d+)$", cr)
            total = int(m.group(1)) if m else 0
            if not total:
                if r0.status_code == 200 and len(r0.content) > 10_000:
                    dst.write_bytes(r0.content)
                    return True
                return False
            chunk_sz = max(512 * 1024, chunk_mb * 1024 * 1024)
            with dst.open("wb") as f:
                pos = 0
                while pos < total:
                    end = min(total - 1, pos + chunk_sz - 1)
                    rc = cl.get(url, headers={**hdrs, "Range": f"bytes={pos}-{end}"})
                    if rc.status_code not in (200, 206) or not rc.content:
                        return False
                    f.write(rc.content)
                    pos = end + 1
            return dst.exists() and dst.stat().st_size == total
    except Exception:
        return False


def download_bilibili_1080p(url: str, out_mp4: Path, max_height: int = 1080) -> Path | None:
    """Download true 1080p (or highest available <= max_height) H.264 + AAC Bilibili MP4 via bounded Range DASH."""
    clean_url = _normalize_bili_url(url)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    if out_mp4.exists() and out_mp4.stat().st_size > 100_000:
        return out_mp4
    try:
        pj = subprocess.run(
            [*_yt_dlp_prefix(), "--dump-single-json", "--no-warnings", clean_url],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if pj.returncode != 0 or not pj.stdout.strip():
            return None
        info = json.loads(pj.stdout)
        fmts = info.get("formats") or []
        v_cands = [
            f for f in fmts
            if f.get("url") and f.get("vcodec") not in (None, "none") and int(f.get("height") or 0) <= max_height
        ]
        # Prefer highest resolution H.264 (avc) first for universal player & FFmpeg compatibility
        v_cands.sort(
            key=lambda f: (
                int(f.get("height") or 0),
                1 if "avc" in str(f.get("vcodec") or "").lower() else 0,
                float(f.get("tbr") or 0),
            ),
            reverse=True,
        )
        a_cands = [
            f for f in fmts
            if f.get("url") and f.get("vcodec") in (None, "none") and f.get("acodec") not in (None, "none")
        ]
        a_cands.sort(key=lambda f: float(f.get("abr") or f.get("tbr") or 0), reverse=True)
        if not v_cands:
            return None

        import tempfile
        with tempfile.TemporaryDirectory() as td:
            vp = Path(td) / "v.m4s"
            ap = Path(td) / "a.m4s"
            v_ok = False
            for vf in v_cands[:4]:
                if _download_bounded_range(vf["url"], clean_url, vp):
                    v_ok = True
                    break
            if not v_ok:
                return None

            a_ok = False
            for af in a_cands[:3]:
                if _download_bounded_range(af["url"], clean_url, ap):
                    a_ok = True
                    break

            cmd = [FFMPEG_BIN, "-y", "-i", str(vp)]
            if a_ok:
                cmd.extend(["-i", str(ap)])
            cmd.extend(["-c", "copy", "-movflags", "+faststart", str(out_mp4)])
            rc = subprocess.run(cmd, capture_output=True, text=True, timeout=45, check=False)
            if rc.returncode == 0 and out_mp4.exists() and out_mp4.stat().st_size > 100_000:
                return out_mp4
    except Exception:
        pass
    return None


def cache_bilibili_video(url: str) -> Path | None:
    """Download & cache a Bilibili video as a playable 1080p MP4 (DASH bounded-Range first, HTML5 durl fallback)."""
    clean_url = _normalize_bili_url(url)
    out_mp4 = _bili_cache_path(clean_url)
    if out_mp4.exists() and out_mp4.stat().st_size > 20_000:
        return out_mp4

    # 1. Try true 1080p DASH H.264 + AAC first!
    hi = download_bilibili_1080p(clean_url, out_mp4, max_height=1080)
    if hi:
        return hi

    # 2. Fallback: HTML5 progressive durl MP4
    def _fetch_durls(ctx) -> list[str]:
        page = ctx.new_page()
        try:
            page.goto(clean_url, wait_until="load", timeout=35000)
            page.wait_for_timeout(1500)
            urls = page.evaluate(
                """async () => {
                  const vd = (window.__INITIAL_STATE__ || {}).videoData || {};
                  if (!vd.bvid || !vd.cid) return [];
                  const r = await fetch(
                    `https://api.bilibili.com/x/player/playurl?bvid=${vd.bvid}&cid=${vd.cid}&qn=64&fnval=1&platform=html5&high_quality=1`,
                    { credentials: 'include' }
                  );
                  const j = await r.json();
                  const d0 = (j && j.data && j.data.durl && j.data.durl[0]) || {};
                  return [d0.url, ...(d0.backup_url || [])].filter(Boolean);
                }"""
            )
            return list(urls or [])
        except Exception:
            return []
        finally:
            page.close()

    durls = run_with_persistent_context(_fetch_durls)
    if durls:
        saved = _download_durl_mp4(durls, clean_url, out_mp4)
        if saved:
            return saved
    return None


def _extract_reply_objects(raw_replies: list[dict[str, Any]], max_comments: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(rep: dict[str, Any], is_reply: bool = False, reply_to: str | None = None) -> None:
        if len(out) >= max_comments:
            return
        mem = rep.get("member") or {}
        con = rep.get("content") or {}
        author = str(mem.get("uname") or "Bilibili User").strip()
        msg = _clean_bili_text(str(con.get("message") or ""))
        pics = [
            p_https
            for p in (con.get("pictures") or [])
            if (p_https := _to_https(p.get("img_src")))
        ][:3]
        if not msg and not pics:
            return
        rpid = str(rep.get("rpid") or f"{author}:{msg[:40]}")
        if rpid in seen:
            return
        seen.add(rpid)
        out.append(
            {
                "author": author,
                "avatar_url": _to_https(mem.get("avatar")),
                "timestamp": "Bilibili",
                "text": msg,
                "images": pics,
                "videos": [],
                "likes": _fmt_count(int(rep.get("like") or 0)),
                "likes_count": int(rep.get("like") or 0),
                "replies": str(int(rep.get("rcount") or 0)),
                "is_reply": is_reply,
                "reply_to": reply_to,
            }
        )

    for rep in raw_replies:
        root_author = str((rep.get("member") or {}).get("uname") or "Bilibili User").strip()
        _add(rep, is_reply=False, reply_to=None)
        for sub in (rep.get("replies") or [])[:2]:
            _add(sub, is_reply=True, reply_to=root_author)
        if len(out) >= max_comments:
            break
    return out


def scrape_bilibili_url(url: str, max_comments: int = 12) -> dict[str, Any]:
    """Scrape a Bilibili video (title, thumbnail, MP4 video link, hot comments + sub-replies) & translate to Vietnamese."""
    clean_url = _normalize_bili_url(url)

    def _run(ctx) -> dict[str, Any]:
        page = ctx.new_page()
        captured_replies: list[dict[str, Any]] = []

        def on_resp(resp) -> None:
            if "/x/v2/reply" in resp.url and resp.status == 200:
                try:
                    j = resp.json()
                    reps = (j.get("data") or {}).get("replies") or []
                    top_reps = (j.get("data") or {}).get("top_replies") or []
                    captured_replies.extend(top_reps)
                    captured_replies.extend(reps)
                except Exception:
                    pass

        page.on("response", on_resp)
        try:
            page.goto(clean_url, wait_until="domcontentloaded", timeout=35000)
        except Exception as exc:
            page.close()
            return {"error": str(exc), "info": {}, "replies": []}

        page.wait_for_timeout(2800)
        for _ in range(2):
            page.mouse.wheel(0, 850)
            page.wait_for_timeout(1000)

        js_out = page.evaluate(
            """async () => {
              const st = window.__INITIAL_STATE__ || {};
              const vd = st.videoData || {};
              const aid = vd.aid || null;
              const extraReplies = [];
              let durlUrls = [];
              if (vd.bvid && vd.cid) {
                try {
                  const pr = await fetch(
                    `https://api.bilibili.com/x/player/playurl?bvid=${vd.bvid}&cid=${vd.cid}&qn=64&fnval=1&platform=html5&high_quality=1`,
                    { credentials: 'include' }
                  );
                  const pj = await pr.json();
                  const d0 = (pj && pj.data && pj.data.durl && pj.data.durl[0]) || {};
                  durlUrls = [d0.url, ...(d0.backup_url || [])].filter(Boolean);
                } catch {}
              }
              if (aid) {
                for (const sort of [2, 0]) {
                  try {
                    const r = await fetch(
                      `https://api.bilibili.com/x/v2/reply?type=1&oid=${aid}&sort=${sort}&ps=20&pn=1`,
                      { credentials: 'include' }
                    );
                    const j = await r.json();
                    if (j && j.data) {
                      if (Array.isArray(j.data.top_replies)) extraReplies.push(...j.data.top_replies);
                      if (Array.isArray(j.data.replies)) extraReplies.push(...j.data.replies);
                    }
                  } catch {}
                }
              }
              return {
                finalUrl: location.href,
                title: vd.title || document.title || '',
                desc: vd.desc || '',
                aid,
                bvid: vd.bvid || '',
                pic: vd.pic || '',
                duration: vd.duration || 0,
                owner: vd.owner || {},
                stat: vd.stat || {},
                durlUrls,
                extraReplies,
              };
            }"""
        )
        page.close()
        merged = captured_replies + (js_out.get("extraReplies") or [])
        return {"info": js_out, "replies": merged}

    raw = run_with_persistent_context(_run)
    info = raw.get("info") or {}
    raw_replies = raw.get("replies") or []

    # Resolve canonical BV url if input was b23.tv
    if info.get("bvid"):
        clean_url = f"https://www.bilibili.com/video/{info['bvid']}/"
    elif info.get("finalUrl") and "bilibili.com/video/" in str(info.get("finalUrl")):
        clean_url = _normalize_bili_url(str(info["finalUrl"]))

    # Fallback metadata via yt-dlp if Chrome couldn't read __INITIAL_STATE__
    if not info.get("title"):
        try:
            p = subprocess.run(
                [*_yt_dlp_prefix(), "--dump-single-json", "--no-warnings", clean_url],
                capture_output=True, text=True, timeout=25, check=False,
            )
            if p.returncode == 0 and p.stdout.strip():
                yj = json.loads(p.stdout)
                info = {
                    "title": yj.get("title") or "",
                    "desc": yj.get("description") or "",
                    "pic": yj.get("thumbnail") or "",
                    "duration": yj.get("duration") or 0,
                    "owner": {"name": yj.get("uploader") or "Bilibili", "face": ""},
                    "stat": {"like": yj.get("like_count") or 0, "reply": yj.get("comment_count") or 0},
                }
        except Exception:
            pass

    title_raw = re.sub(r"_哔哩哔哩_bilibili$", "", str(info.get("title") or "")).strip()
    if not title_raw:
        return {
            "platform": "bilibili",
            "url": clean_url,
            "post_author": "Bilibili",
            "post_text": "",
            "images": [],
            "videos": [],
            "comments": [],
            "message": "Không lấy được video Bilibili này (link hỏng hoặc bị giới hạn khu vực).",
        }

    owner = info.get("owner") or {}
    stat = info.get("stat") or {}
    post_author = str(owner.get("name") or "Bilibili").strip()
    post_avatar = _to_https(owner.get("face"))
    thumb = _to_https(info.get("pic"))

    # Pre-cache progressive MP4 right away if playurl was resolved so Studio preview & trimmer are instant!
    durls = info.get("durlUrls") or []
    if durls:
        try:
            _download_durl_mp4(durls, clean_url, _bili_cache_path(clean_url))
        except Exception:
            pass

    comments = _extract_reply_objects(raw_replies, max_comments=max_comments)

    # Translate title & comments cleanly into Vietnamese so TTS reads smoothly!
    with httpx.Client(timeout=12.0, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as cl:
        title_vi = _translate_to_vi(title_raw, cl)
        for c in comments:
            if c.get("text"):
                c["text"] = _translate_to_vi(c["text"], cl)

    return {
        "platform": "bilibili",
        "url": clean_url,
        "post_author": post_author,
        "post_avatar": post_avatar,
        "post_timestamp": "Bilibili",
        "post_text": title_vi or title_raw,
        "post_likes": _fmt_count(int(stat.get("like") or 0)),
        "post_replies": _fmt_count(int(stat.get("reply") or len(comments))),
        "images": [thumb] if thumb else [],
        "videos": [clean_url],
        "comments": comments,
    }
