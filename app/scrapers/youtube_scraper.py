"""Live YouTube comment & reply-chain scraper and viral hunter via yt-dlp (no API key or login needed)."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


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


def _clean_yt_author(raw: str) -> str:
    return re.sub(r"^@+", "", (raw or "YouTube User").strip()) or "YouTube User"


def _is_promo_or_noise(text: str) -> bool:
    t = (text or "").strip().lower()
    if len(t) < 6:
        return True
    if re.search(r"https?://|linktr\.ee|shopee|tiki\.vn|lazada|link\s*(ở|trong)\s*(bio|mô tả|ghim)", t):
        return True
    if any(k in t for k in ("ủng hộ kênh", "click link", "nhấn đăng ký", "đăng ký kênh giúp", "cảm ơn các bạn đã xem video")):
        return True
    return False


def _group_comment_chains(raw_comments: list[dict[str, Any]], uploader_id: str = "") -> list[dict[str, Any]]:
    """Group yt-dlp flat comments into ranked parent -> replies chains."""
    roots: dict[str, dict[str, Any]] = {}
    replies_by_root: dict[str, list[dict[str, Any]]] = {}

    for c in raw_comments or []:
        cid = str(c.get("id") or "")
        parent = str(c.get("parent") or "root")
        txt = re.sub(r"\s+", " ", str(c.get("text") or "")).strip()
        if not txt or _is_promo_or_noise(txt):
            continue
        author = _clean_yt_author(str(c.get("author") or ""))
        if c.get("is_pinned") and uploader_id and uploader_id.lstrip("@").lower() == author.lower():
            continue

        item = {
            "id": cid,
            "author": author,
            "avatar_url": c.get("author_thumbnail") or None,
            "timestamp": str(c.get("_time_text") or "1 ngày trước"),
            "text": txt,
            "likes": _fmt_count(int(c.get("like_count") or 0)),
            "likes_count": int(c.get("like_count") or 0),
            "is_reply": parent != "root",
            "reply_to": None,
            "images": [],
        }

        if parent == "root":
            roots[cid] = item
        else:
            root_id = parent.split(".", 1)[0]
            replies_by_root.setdefault(root_id, []).append(item)

    chains: list[dict[str, Any]] = []
    for rid, root_item in roots.items():
        reps = replies_by_root.get(rid, [])
        reps.sort(key=lambda x: x["likes_count"], reverse=True)
        for rep in reps:
            rep["reply_to"] = root_item["author"]
            # Strip leading duplicate @mention from reply text for cleaner reading
            rep["text"] = re.sub(rf"^@{re.escape(root_item['author'])}\s*", "", rep["text"], flags=re.I).strip() or rep["text"]
        top_reps = reps[:4]
        chain_score = root_item["likes_count"] + len(top_reps) * 25 + sum(r["likes_count"] for r in top_reps) * 2
        chains.append(
            {
                "root": root_item,
                "replies": top_reps,
                "replies_count": len(reps),
                "score": chain_score,
            }
        )

    # Prefer chains that actually have replies (back-and-forth banter / plot twists)
    chains.sort(key=lambda ch: (1 if ch["replies"] else 0, ch["score"]), reverse=True)
    return chains


def scrape_youtube_url(url: str, max_comments: int = 15) -> dict[str, Any]:
    """Fetch a YouTube video/Shorts metadata and top comment+reply chains via yt-dlp."""
    cmd = [
        *_yt_dlp_prefix(),
        "--skip-download",
        "--no-warnings",
        "--dump-single-json",
        "--write-comments",
        "--extractor-args",
        "youtube:max_comments=45,20,12,6;comment_sort=top",
        url.strip(),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if res.returncode != 0 or not res.stdout.strip():
        return {
            "platform": "youtube",
            "url": url,
            "post_author": "YouTube",
            "post_text": "",
            "images": [],
            "comments": [],
            "message": f"Không lấy được bình luận YouTube: {(res.stderr or '')[:220]}",
        }

    data = json.loads(res.stdout)
    uploader = _clean_yt_author(str(data.get("uploader") or data.get("channel") or "YouTube"))
    title = str(data.get("title") or "").strip()
    chains = _group_comment_chains(data.get("comments") or [], uploader_id=str(data.get("uploader_id") or ""))

    flat_comments: list[dict[str, Any]] = []
    if chains:
        # Use best chain first (root + its replies), then top other comments
        for ch in chains[:5]:
            flat_comments.append(ch["root"])
            flat_comments.extend(ch["replies"][:3])
            if len(flat_comments) >= max_comments:
                break

    best_chain = chains[0] if chains else None
    post_text = best_chain["root"]["text"] if (best_chain and best_chain["replies"]) else title
    post_author = best_chain["root"]["author"] if (best_chain and best_chain["replies"]) else uploader
    post_avatar = best_chain["root"]["avatar_url"] if (best_chain and best_chain["replies"]) else None
    comments_out = best_chain["replies"] if (best_chain and best_chain["replies"]) else flat_comments[:max_comments]

    return {
        "platform": "youtube",
        "url": data.get("webpage_url") or url,
        "video_title": title,
        "post_author": post_author,
        "post_avatar": post_avatar,
        "post_timestamp": best_chain["root"]["timestamp"] if best_chain else "YouTube",
        "post_text": post_text,
        "post_likes": _fmt_count(int(data.get("like_count") or (best_chain["root"]["likes_count"] if best_chain else 0))),
        "post_replies": _fmt_count(int(data.get("comment_count") or len(flat_comments))),
        "images": [],
        "comments": comments_out[:max_comments],
        "comment_chains": chains[:5],
    }


def hunt_youtube_comment_chains(
    query: str,
    max_videos: int = 3,
    max_chains_per_video: int = 2,
) -> list[dict[str, Any]]:
    """Search trending Vietnamese YouTube videos & pull top comment+reply chains."""
    q = (query or "top bình luận hài hước shorts").strip()
    cmd = [
        *_yt_dlp_prefix(),
        "--skip-download",
        "--no-warnings",
        "--dump-single-json",
        "--write-comments",
        "--extractor-args",
        "youtube:max_comments=25,12,8,4;comment_sort=top",
        f"ytsearch{max(1, min(6, max_videos))}:{q}",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=90, check=False)
    if res.returncode != 0 or not res.stdout.strip():
        return []

    data = json.loads(res.stdout)
    entries = [e for e in (data.get("entries") or [data]) if isinstance(e, dict)]
    results: list[dict[str, Any]] = []

    for vid in entries:
        vid_url = str(vid.get("webpage_url") or vid.get("url") or "")
        vid_title = str(vid.get("title") or "").strip()
        if not vid_url:
            continue
        chains = _group_comment_chains(vid.get("comments") or [], uploader_id=str(vid.get("uploader_id") or ""))
        picked = 0
        for idx, ch in enumerate(chains):
            root = ch["root"]
            reps = ch["replies"]
            if len(root["text"]) < 10:
                continue
            # Unique URL per comment chain so SQLite deduplicates per chain cleanly
            chain_url = f"{vid_url}#cmt={root['id'] or idx}"
            results.append(
                {
                    "url": chain_url,
                    "platform": "youtube",
                    "video_title": vid_title,
                    "author": root["author"],
                    "avatar_url": root["avatar_url"],
                    "timestamp": root["timestamp"],
                    "post_text": root["text"],
                    "likes_raw": root["likes"],
                    "likes_count": root["likes_count"],
                    "replies_raw": _fmt_count(max(len(reps), ch["replies_count"])),
                    "replies_count": max(len(reps), ch["replies_count"]),
                    "comments": reps,
                }
            )
            picked += 1
            if picked >= max_chains_per_video:
                break

    results.sort(key=lambda x: (1 if x["comments"] else 0, x["likes_count"] + x["replies_count"] * 20), reverse=True)
    return results
