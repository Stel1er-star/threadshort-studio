from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Optional
from urllib.parse import quote

from app.db import (
    get_crawled_post,
    init_db,
    save_crawl_run,
    update_post_comments,
    upsert_crawled_post,
)
from app.moderation.content_guard import (
    compute_viral_score,
    filter_and_moderate_comments,
    is_dry_or_promo_post,
    is_shopping_query,
    is_vietnamese_text,
    moderate_text,
)
from app.scrapers.browser_profile import run_with_persistent_context
from app.scrapers.facebook_scraper import hunt_facebook_posts, scrape_facebook_url
from app.scrapers.hot_hunter import (
    THREADS_EXTRACT_JS,
    _clean_threads_block,
    _guess_mood,
    _parse_metric_count,
    attach_threads_video_urls,
    expand_threads_nested_replies,
    make_threads_graphql_video_listener,
    organize_threads_comments,
)
from app.scrapers.youtube_scraper import hunt_youtube_comment_chains, scrape_youtube_url


CRAWL_NICHES: dict[str, dict[str, Any]] = {
    "custom_search_vn": {
        "id": "custom_search_vn",
        "name": "🔎 Tìm Kiếm Tự Do (Mọi Chủ Đề / Sản Phẩm / Dịp Lễ)",
        "platform": "threads",
        "queries": ["đồ giáng sinh", "quà noel"],
        "min_likes": 10,
        "min_replies": 3,
        "vietnamese_only": True,
        "mood": "threads_funny",
        "default_moderation_mode": "euphemism",
        "allow_shopping": True,
    },
    "seasonal_noel_vn": {
        "id": "seasonal_noel_vn",
        "name": "🎄 Đồ Giáng Sinh / Quà & Decor Noel",
        "platform": "threads",
        "queries": [
            "đồ giáng sinh",
            "quà noel",
            "decor noel",
            "cây thông mini",
            "đổi quà noel",
        ],
        "min_likes": 15,
        "min_replies": 4,
        "vietnamese_only": True,
        "mood": "threads_funny",
        "default_moderation_mode": "euphemism",
        "allow_shopping": True,
    },
    "seasonal_tet_vn": {
        "id": "seasonal_tet_vn",
        "name": "🧧 Đồ Tết / Sắm Tết / Áo Dài / Decor Tết",
        "platform": "threads",
        "queries": [
            "đồ tết",
            "sắm tết",
            "decor tết",
            "áo dài tết",
            "quà tết",
        ],
        "min_likes": 15,
        "min_replies": 4,
        "vietnamese_only": True,
        "mood": "threads_funny",
        "default_moderation_mode": "euphemism",
        "allow_shopping": True,
    },
    "shopping_review_vn": {
        "id": "shopping_review_vn",
        "name": "🛍️ Review Đồ Hay Ho / Quà Tặng / Decor Phòng",
        "platform": "threads",
        "queries": [
            "gợi ý quà",
            "món đồ đáng mua",
            "decor phòng",
            "review đồ",
            "đổi quà",
        ],
        "min_likes": 15,
        "min_replies": 4,
        "vietnamese_only": True,
        "mood": "threads_funny",
        "default_moderation_mode": "euphemism",
        "allow_shopping": True,
    },
    "topic_confession_vn": {
        "id": "topic_confession_vn",
        "name": "🏆 Topic Triệu View / Kể Chuyện Kinh Tởm · Bí Mật · Quê Độ",
        "platform": "threads",
        "queries": [
            "topic:",
            "hãy kể",
            "kinh tởm",
            "quê nhất",
            "hối hận nhất",
            "kể một chuyện",
        ],
        "min_likes": 150,
        "min_replies": 40,
        "vietnamese_only": True,
        "mood": "threads_stack_meme",
        "default_moderation_mode": "euphemism",
    },
    "ragebait_trend_vn": {
        "id": "ragebait_trend_vn",
        "name": "🔥 Tranh Cãi / Rage Bait Thật (Ảo tưởng · Đẻ con · Hãm)",
        "platform": "threads",
        "queries": [
            "ảo tưởng",
            "đẻ con",
            "tranh cãi",
            "vô duyên",
            "hãm",
            "ích kỷ",
            "lấy chồng",
            "đàn ông",
        ],
        "min_likes": 40,
        "min_replies": 15,
        "vietnamese_only": True,
        "mood": "threads_funny",
        "default_moderation_mode": "euphemism",
    },
    "absurd_funny_vn": {
        "id": "absurd_funny_vn",
        "name": "🤣 Hài Nhảm / Vô Tri / Mắc Cười / Hỏi Ngu",
        "platform": "threads",
        "queries": [
            "nhảm",
            "vô tri",
            "mắc cười",
            "bất ổn",
            "hỏi ngu",
            "hết cứu",
        ],
        "min_likes": 40,
        "min_replies": 8,
        "vietnamese_only": True,
        "mood": "threads_funny",
        "default_moderation_mode": "euphemism",
    },
    "threads_foryou_vn": {
        "id": "threads_foryou_vn",
        "name": "⚡ Bảng Tin Threads For You (Hot Đang Lên)",
        "platform": "threads",
        "queries": ["home"],
        "min_likes": 50,
        "min_replies": 10,
        "vietnamese_only": True,
        "mood": "threads_funny",
        "default_moderation_mode": "euphemism",
    },
    "funny_vn": {
        "id": "funny_vn",
        "name": "😂 Hài Hước / Góc Khuất / Top Comment",
        "platform": "threads",
        "queries": [
            "góc khuất",
            "hỏi ngu",
            "nhảm",
            "vô tri",
            "chuyện đi làm",
            "mắc cười",
        ],
        "min_likes": 50,
        "min_replies": 8,
        "vietnamese_only": True,
        "mood": "threads_funny",
        "default_moderation_mode": "euphemism",
    },
    "emotional_vn": {
        "id": "emotional_vn",
        "name": "🌙 Tâm Sự / Chữa Lành",
        "platform": "threads",
        "queries": ["tâm sự gia đình", "lần cuối", "chữa lành", "áp lực cuộc sống"],
        "min_likes": 60,
        "min_replies": 8,
        "vietnamese_only": True,
        "mood": "threads_emotional",
    },
    "drama_vn": {
        "id": "drama_vn",
        "name": "💔 Drama / Người Yêu Cũ / Hôn Nhân",
        "platform": "threads",
        "queries": ["người yêu cũ", "lấy chồng", "ích kỷ", "vô duyên", "đàn ông"],
        "min_likes": 50,
        "min_replies": 10,
        "vietnamese_only": True,
        "mood": "threads_drama_chat",
        "default_moderation_mode": "euphemism",
    },
    "roast_vn": {
        "id": "roast_vn",
        "name": "📸 Chấm Điểm / Có Đá Được Không / Roast",
        "platform": "threads",
        "queries": ["có đá được không", "chấm điểm", "review thật lòng", "mắc cười"],
        "min_likes": 35,
        "min_replies": 6,
        "vietnamese_only": True,
        "mood": "threads_photo_roast",
        "default_moderation_mode": "euphemism",
    },
    "spicy_vn": {
        "id": "spicy_vn",
        "name": "🌶️ Chuyện Nhạy Cảm / Thầm Kín (Tự nói lái)",
        "platform": "threads",
        "queries": ["tâm sự thầm kín", "chuyện giường chiếu", "tế nhị", "người yêu cũ"],
        "min_likes": 50,
        "min_replies": 6,
        "vietnamese_only": True,
        "mood": "threads_funny",
        "default_moderation_mode": "euphemism",
    },
    "yt_chains_vn": {
        "id": "yt_chains_vn",
        "name": "📺 YouTube Chuỗi Comment Phản Dame / Plot Twist",
        "platform": "youtube",
        "queries": [
            "top bình luận hài hước shorts",
            "câu chuyện cười ra nước mắt shorts",
            "phản dame cực gắt shorts",
            "tranh cãi hài hước shorts",
        ],
        "min_likes": 2,
        "min_replies": 1,
        "vietnamese_only": True,
        "mood": "comment_chain_twist",
        "default_moderation_mode": "euphemism",
    },
    "fb_chains_vn": {
        "id": "fb_chains_vn",
        "name": "📘 Facebook Comment Phản Dame / Plot Twist",
        "platform": "facebook",
        "queries": ["bình luận hài hước", "phản dame cực gắt", "plot twist bình luận"],
        "min_likes": 0,
        "min_replies": 0,
        "vietnamese_only": True,
        "mood": "comment_chain_twist",
        "default_moderation_mode": "euphemism",
    },
    "x_cn_viral": {
        "id": "x_cn_viral",
        "name": "X Tiếng Trung Viral",
        "platform": "x",
        "queries": ["lang:zh min_faves:3000"],
        "min_likes": 1000,
        "min_replies": 20,
        "vietnamese_only": False,
        "mood": "x_cn_translate",
    },
}


def list_niches() -> list[dict[str, Any]]:
    return list(CRAWL_NICHES.values())


_QUERY_EXPANSIONS: dict[str, list[str]] = {
    "topic kể chuyện": [
        "topic:",
        "hãy kể",
        "kinh tởm",
        "quê nhất",
        "hối hận nhất",
        "kể một chuyện",
    ],
    "kể chuyện": [
        "topic:",
        "hãy kể",
        "kinh tởm",
        "quê nhất",
        "hối hận nhất",
        "kể một chuyện",
    ],
    "rage bait": [
        "ảo tưởng",
        "đẻ con",
        "tranh cãi",
        "vô duyên",
        "hãm",
        "ích kỷ",
    ],
    "ragebait": [
        "ảo tưởng",
        "đẻ con",
        "tranh cãi",
        "vô duyên",
        "hãm",
        "ích kỷ",
    ],
    "tranh cãi": [
        "tranh cãi",
        "ảo tưởng",
        "đẻ con",
        "lấy chồng",
        "đàn ông",
        "vô duyên",
    ],
    "ý kiến gây tranh cãi": [
        "ảo tưởng",
        "đẻ con",
        "tranh cãi",
        "đàn ông",
        "ích kỷ",
    ],
    "hài nhảm": [
        "nhảm",
        "vô tri",
        "mắc cười",
        "bất ổn",
        "hỏi ngu",
        "hết cứu",
    ],
    "nhảm nhưng hay": [
        "nhảm",
        "vô tri",
        "mắc cười",
        "bất ổn",
        "hỏi ngu",
    ],
    "tình yêu / hôn nhân": [
        "người yêu cũ",
        "lấy chồng",
        "đàn ông",
        "ích kỷ",
        "vô duyên",
    ],
    "đời sống / lương": [
        "lương",
        "chuyện đi làm",
        "ảo tưởng",
        "hãm",
        "góc khuất",
    ],
    "có đá được không em": [
        "có đá được không",
        "chấm điểm",
        "mắc cười",
    ],
    "for you": ["home"],
    "bảng tin": ["home"],
    "trang chủ": ["home"],
    # Seasonal & Shopping expansions (always keep user's primary term first + high-yield VN synonyms)
    "đồ giáng sinh": ["đồ giáng sinh", "quà noel", "decor noel"],
    "giáng sinh": ["đồ giáng sinh", "quà noel", "decor noel"],
    "noel": ["quà noel", "decor noel", "đồ giáng sinh"],
    "quà noel": ["quà noel", "đổi quà noel", "đồ giáng sinh"],
    "đồ tết": ["đồ tết", "sắm tết", "áo dài tết"],
    "sắm tết": ["sắm tết", "đồ tết", "decor tết"],
    "quà tết": ["quà tết", "sắm tết", "đồ tết"],
    "decor phòng": ["decor phòng", "món đồ decor", "đèn ngủ decor"],
    "review đồ": ["review đồ", "món đồ đáng mua", "gợi ý quà"],
    "quà tặng": ["gợi ý quà", "đổi quà", "tặng quà"],
    "valentine": ["quà valentine", "tặng quà valentine"],
    "quà 8/3": ["quà 8/3", "tặng quà 8/3"],
    "quà 20/10": ["quà 20/10", "tặng quà 20/10"],
}


def _expand_queries(raw_queries: list[str], platform: str) -> list[str]:
    """Expand abstract meta-keywords (like 'rage bait', 'hài nhảm') into high-yield VN Threads queries."""
    if platform != "threads":
        return raw_queries
    out: list[str] = []
    seen: set[str] = set()
    for q in raw_queries:
        key = q.strip().lower()
        expanded = _QUERY_EXPANSIONS.get(key)
        for item in (expanded if expanded else [q.strip()]):
            low = item.lower()
            if item and low not in seen:
                seen.add(low)
                out.append(item)
    return out


def _extract_threads_cards(page, target_url: str, scrolls: int = 5, expand_replies: bool = False) -> dict[str, Any]:
    """Incrementally harvest Threads cards + nested replies + real MP4 video URLs across every scroll step."""
    code_to_vids: dict[str, list[str]] = {}
    listener = make_threads_graphql_video_listener(code_to_vids)
    page.on("response", listener)
    try:
        try:
            page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
        except Exception as exc:
            return {"isLoginWall": True, "error": str(exc), "items": []}

        # Wait for React/GraphQL search results to actually hydrate instead of fixed sleep
        try:
            page.wait_for_selector('a[href*="/post/"]', timeout=6500)
        except Exception:
            pass
        page.wait_for_timeout(850)
        merged: dict[str, dict[str, Any]] = {}
        is_login_wall = False

        def _harvest_once() -> None:
            nonlocal is_login_wall
            try:
                snap = page.evaluate(THREADS_EXTRACT_JS)
            except Exception:
                return
            if snap.get("isLoginWall") and not merged:
                is_login_wall = True
            for it in snap.get("items", []):
                key = it.get("key") or it.get("postUrl") or f"{it.get('author','')}|{(it.get('text') or '')[:80]}"
                if not key:
                    continue
                if key not in merged:
                    merged[key] = it
                else:
                    old = merged[key]
                    if it.get("isReply") and not old.get("isReply"):
                        old["isReply"] = True
                        old["parentKey"] = it.get("parentKey") or old.get("parentKey")
                        old["parentAuthor"] = it.get("parentAuthor") or old.get("parentAuthor")
                    if len(it.get("imgs") or []) > len(old.get("imgs") or []):
                        old["imgs"] = it["imgs"]
                    if it.get("hasVideoDom"):
                        old["hasVideoDom"] = True
                    if len(it.get("text") or "") > len(old.get("text") or ""):
                        old["text"] = it["text"]

        if expand_replies:
            expand_threads_nested_replies(page, max_clicks=4)
        _harvest_once()
        for step in range(max(1, scrolls)):
            try:
                page.mouse.wheel(0, 1400)
            except Exception:
                break
            page.wait_for_timeout(1000)
            if expand_replies and step == 0:
                expand_threads_nested_replies(page, max_clicks=3)
            _harvest_once()

        items_out = list(merged.values())
        attach_threads_video_urls(page, items_out, code_to_vids)
        return {"isLoginWall": is_login_wall and not items_out, "items": items_out}
    finally:
        try:
            page.remove_listener("response", listener)
        except Exception:
            pass


def _extract_threads_comments_on_page(page, url: str, max_comments: int = 24) -> dict[str, Any]:
    raw = _extract_threads_cards(page, url, scrolls=4 if max_comments > 8 else 2, expand_replies=True)
    items = raw.get("items", [])
    if not items:
        return {"comments": [], "post_videos": []}

    post_author, _, post_text, _, _, _ = _clean_threads_block(
        items[0].get("author", ""), items[0].get("text", ""), items[0].get("timeText", "")
    )
    post_videos = (items[0].get("videos") or [])[:2]
    comments = organize_threads_comments(
        items[1:],
        post_author=post_author,
        post_text=post_text,
        max_comments=max_comments,
        max_chars=360,
        skip_author_self_post=True,
    )
    return {"comments": comments, "post_videos": post_videos}


def _extract_x_cards(page, query: str) -> dict[str, Any]:
    url = f"https://x.com/search?q={quote(query)}&src=typed_query&f=top"
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
    except Exception as exc:
        return {"isLoginWall": True, "error": str(exc), "items": []}
    page.wait_for_timeout(3200)
    for _ in range(2):
        page.mouse.wheel(0, 1100)
        page.wait_for_timeout(1000)
    return page.evaluate(
        """() => {
          const isLoginWall = /login|i\\/flow/i.test(window.location.href);
          const tweets = Array.from(document.querySelectorAll('article[data-testid="tweet"]'));
          const out = tweets.map(t => {
            const nameEl = t.querySelector('[data-testid="User-Name"]');
            const txtEl = t.querySelector('[data-testid="tweetText"]');
            const linkEl = t.querySelector('a[href*="/status/"]');
            const rawName = nameEl ? nameEl.innerText.split('\\n') : [];
            const likeBtn = t.querySelector('[data-testid="like"]');
            const replyBtn = t.querySelector('[data-testid="reply"]');
            return {
              display_name: rawName[0] || 'CN User',
              handle: rawName.find(x => x.startsWith('@')) || '@cn_user',
              text: txtEl ? txtEl.innerText.trim() : '',
              url: linkEl ? linkEl.href : '',
              likes: likeBtn ? likeBtn.innerText.trim() : '0',
              replies: replyBtn ? replyBtn.innerText.trim() : '0',
            };
          });
          return { isLoginWall, items: out };
        }"""
    )


SHOPPING_NICHES = {
    "custom_search_vn",
    "seasonal_noel_vn",
    "seasonal_tet_vn",
    "shopping_review_vn",
}

SPICY_RAGEBAIT_NICHES = {
    "custom_search_vn",
    "seasonal_noel_vn",
    "seasonal_tet_vn",
    "shopping_review_vn",
    "topic_confession_vn",
    "spicy_vn",
    "ragebait_trend_vn",
    "absurd_funny_vn",
    "threads_foryou_vn",
    "funny_vn",
    "drama_vn",
    "roast_vn",
    "yt_chains_vn",
    "fb_chains_vn",
}


def run_viral_crawl(
    niche_id: str = "topic_confession_vn",
    custom_queries: Optional[list[str]] = None,
    min_likes: Optional[int] = None,
    min_replies: Optional[int] = None,
    moderation_mode: str = "euphemism",
    vietnamese_only: Optional[bool] = None,
    max_per_query: int = 10,
    auto_fetch_comments_top_n: int = 5,
    progress_cb: Optional[Callable[[int, str], None]] = None,
    platform: Optional[str] = None,
    allow_shopping: Optional[bool] = None,
) -> dict[str, Any]:
    """Batch crawl Threads/YouTube/Facebook/X in one session, expand queries, rank by debate/humor/shopping, and save to SQLite."""
    init_db()
    niche = CRAWL_NICHES.get(niche_id) or CRAWL_NICHES["custom_search_vn"]
    eff_platform = platform if platform in ("threads", "facebook", "youtube", "x") else niche["platform"]
    raw_queries = [q.strip() for q in (custom_queries or niche["queries"]) if q.strip()]
    if not raw_queries:
        raw_queries = niche["queries"]
    queries = _expand_queries(raw_queries, platform=eff_platform)

    eff_min_likes = min_likes if min_likes is not None else niche["min_likes"]
    eff_min_replies = min_replies if min_replies is not None else niche["min_replies"]
    eff_vn_only = vietnamese_only if vietnamese_only is not None else (False if eff_platform == "x" else niche["vietnamese_only"])
    eff_allow_shopping = (
        bool(allow_shopping)
        if allow_shopping is not None
        else (bool(niche.get("allow_shopping")) or is_shopping_query(raw_queries))
    )
    eff_cmt_mode = "euphemism" if (niche_id in SPICY_RAGEBAIT_NICHES and moderation_mode == "strict") else moderation_mode
    default_mood = (
        "x_cn_translate"
        if eff_platform == "x"
        else ("comment_chain_twist" if eff_platform in ("youtube", "facebook") else niche["mood"])
    )
    platform = eff_platform

    run_id = f"crawl_{uuid.uuid4().hex[:10]}"
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def report(pct: int, msg: str) -> None:
        if progress_cb:
            progress_cb(pct, msg)

    if platform == "youtube":
        report(8, f"Đang quét chuỗi bình luận YouTube ({len(queries)} từ khóa)...")
        found_count = new_count = approved_count = needs_review_count = rejected_count = 0
        touched_ids: list[int] = []
        for qi, q in enumerate(queries):
            report(15 + int(75 * (qi / max(1, len(queries)))), f"Đang săn YouTube [{qi+1}/{len(queries)}]: {q}...")
            chains = hunt_youtube_comment_chains(q, max_videos=3, max_chains_per_video=3)
            for item in chains:
                if item["likes_count"] < eff_min_likes or item["replies_count"] < eff_min_replies:
                    continue
                found_count += 1
                mod = moderate_text(item["post_text"], mode=eff_cmt_mode, vietnamese_only=eff_vn_only, allow_shopping=eff_allow_shopping)
                mod_cmts = filter_and_moderate_comments(
                    item.get("comments") or [],
                    mode=eff_cmt_mode,
                    vietnamese_only=eff_vn_only,
                    allow_shopping=eff_allow_shopping,
                )
                clean_cnt = sum(1 for c in mod_cmts if c["moderation_status"] in ("approved", "needs_review"))
                v_score = compute_viral_score(
                    item["likes_count"],
                    item["replies_count"],
                    item["post_text"],
                    clean_comments=clean_cnt,
                    niche_id=niche_id,
                    allow_shopping=eff_allow_shopping,
                )
                post_id, is_new = upsert_crawled_post(
                    {
                        "url": item["url"],
                        "platform": "youtube",
                        "niche_id": niche_id,
                        "query_used": q,
                        "author": item["author"],
                        "avatar_url": item.get("avatar_url"),
                        "timestamp": item.get("timestamp") or "YouTube",
                        "post_text": item["post_text"],
                        "cleaned_text": mod["cleaned_text"],
                        "images": [],
                        "likes_raw": item["likes_raw"],
                        "likes_count": item["likes_count"],
                        "replies_raw": item["replies_raw"],
                        "replies_count": item["replies_count"],
                        "suggested_mood": default_mood,
                        "viral_score": v_score,
                        "safety_score": mod["safety_score"],
                        "moderation_status": mod["status"],
                        "moderation_flags": mod["flags"],
                        "moderation_reason": mod["reason"],
                        "review_state": "rejected" if mod["status"] == "rejected" else "new",
                        "comments": mod_cmts,
                        "clean_comment_count": clean_cnt,
                    }
                )
                if post_id not in touched_ids:
                    touched_ids.append(post_id)
                if is_new:
                    new_count += 1
                if mod["status"] == "approved":
                    approved_count += 1
                elif mod["status"] == "needs_review":
                    needs_review_count += 1
                else:
                    rejected_count += 1
        stats = {
            "found_count": found_count,
            "new_count": new_count,
            "approved_count": approved_count,
            "needs_review_count": needs_review_count,
            "rejected_count": rejected_count,
            "touched_post_ids": touched_ids,
            "login_wall_hit": False,
        }
    elif platform == "facebook":
        report(8, f"Đang mở Chrome quét Facebook ({len(queries)} từ khóa)...")
        found_count = new_count = approved_count = needs_review_count = rejected_count = 0
        touched_ids = []
        login_wall_hit = False
        for qi, q in enumerate(queries):
            report(15 + int(75 * (qi / max(1, len(queries)))), f"Đang quét Facebook [{qi+1}/{len(queries)}]: {q}...")
            res = hunt_facebook_posts(q, limit=min(6, max_per_query))
            if res.get("isLoginWall") and not res.get("posts"):
                login_wall_hit = True
                continue
            for item in res.get("posts") or []:
                found_count += 1
                mod = moderate_text(item["post_text"], mode=moderation_mode, vietnamese_only=eff_vn_only, allow_shopping=eff_allow_shopping)
                v_score = compute_viral_score(
                    item["likes_count"],
                    item["replies_count"],
                    item["post_text"],
                    niche_id=niche_id,
                    allow_shopping=eff_allow_shopping,
                )
                post_id, is_new = upsert_crawled_post(
                    {
                        "url": item["url"],
                        "platform": "facebook",
                        "niche_id": niche_id,
                        "query_used": q,
                        "author": item["author"],
                        "avatar_url": item.get("avatar_url"),
                        "timestamp": "Facebook",
                        "post_text": item["post_text"],
                        "cleaned_text": mod["cleaned_text"],
                        "images": item.get("images") or [],
                        "likes_raw": item["likes_raw"],
                        "likes_count": item["likes_count"],
                        "replies_raw": item["replies_raw"],
                        "replies_count": item["replies_count"],
                        "suggested_mood": default_mood,
                        "viral_score": v_score,
                        "safety_score": mod["safety_score"],
                        "moderation_status": mod["status"],
                        "moderation_flags": mod["flags"],
                        "moderation_reason": mod["reason"],
                        "review_state": "rejected" if mod["status"] == "rejected" else "new",
                    }
                )
                if post_id not in touched_ids:
                    touched_ids.append(post_id)
                if is_new:
                    new_count += 1
                if mod["status"] == "approved":
                    approved_count += 1
                elif mod["status"] == "needs_review":
                    needs_review_count += 1
                else:
                    rejected_count += 1
        stats = {
            "found_count": found_count,
            "new_count": new_count,
            "approved_count": approved_count,
            "needs_review_count": needs_review_count,
            "rejected_count": rejected_count,
            "touched_post_ids": touched_ids,
            "login_wall_hit": login_wall_hit,
        }
    def _run_threads_or_x(ctx) -> dict[str, Any]:
        page = ctx.new_page()
        found_count = 0
        new_count = 0
        approved_count = 0
        needs_review_count = 0
        rejected_count = 0
        candidates_for_comments: list[tuple[int, str, int, int, str]] = []
        touched_ids: list[int] = []
        login_wall_hit = False

        for qi, q in enumerate(queries):
            pct = 10 + int(60 * (qi / max(1, len(queries))))
            report(pct, f"Đang quét từ khóa [{qi+1}/{len(queries)}]: {q}...")

            if platform == "x":
                raw = _extract_x_cards(page, q)
                if raw.get("isLoginWall") and not raw.get("items"):
                    login_wall_hit = True
                    continue
                for it in raw.get("items", [])[:max_per_query]:
                    txt = (it.get("text") or "").strip()
                    url = it.get("url") or ""
                    if not txt or not url:
                        continue
                    likes_raw = it.get("likes") or "0"
                    replies_raw = it.get("replies") or "0"
                    likes_num = _parse_metric_count(likes_raw)
                    replies_num = _parse_metric_count(replies_raw)
                    if likes_num < eff_min_likes or replies_num < eff_min_replies:
                        continue
                    found_count += 1
                    mod = moderate_text(txt, mode=moderation_mode, vietnamese_only=False)
                    v_score = compute_viral_score(likes_num, replies_num, txt)
                    post_id, is_new = upsert_crawled_post(
                        {
                            "url": url,
                            "platform": "x",
                            "niche_id": niche_id,
                            "query_used": q,
                            "author": f"{it.get('display_name','CN')} ({it.get('handle','@cn')})",
                            "timestamp": "X Viral",
                            "post_text": txt,
                            "cleaned_text": mod["cleaned_text"],
                            "likes_raw": likes_raw,
                            "likes_count": likes_num,
                            "replies_raw": replies_raw,
                            "replies_count": replies_num,
                            "suggested_mood": "x_cn_translate",
                            "viral_score": v_score,
                            "safety_score": mod["safety_score"],
                            "moderation_status": mod["status"],
                            "moderation_flags": mod["flags"],
                            "moderation_reason": mod["reason"],
                            "review_state": "rejected" if mod["status"] == "rejected" else "new",
                        }
                    )
                    if post_id not in touched_ids:
                        touched_ids.append(post_id)
                    if is_new:
                        new_count += 1
                    if mod["status"] == "approved":
                        approved_count += 1
                    elif mod["status"] == "needs_review":
                        needs_review_count += 1
                    else:
                        rejected_count += 1
            else:
                is_home = q.lower() == "home"
                target_url = (
                    "https://www.threads.com/"
                    if is_home
                    else f"https://www.threads.com/search?q={quote(q)}&serp_type=default"
                )
                raw = _extract_threads_cards(page, target_url, scrolls=9 if is_home else 5)
                if raw.get("isLoginWall") and not raw.get("items"):
                    login_wall_hit = True
                    continue

                # Pre-filter (VN-only, skip boring sales/job ads/math trivia) and rank by Viral/Debate score BEFORE saving!
                scored_candidates: list[tuple[int, int, int, dict[str, Any]]] = []
                for it in raw.get("items", []):
                    post_url = it.get("postUrl") or ""
                    if not post_url:
                        continue
                    author, ts, body, likes_raw, replies_raw, _ = _clean_threads_block(
                        it.get("author", ""), it.get("text", ""), it.get("timeText", "")
                    )
                    post_vids = (it.get("videos") or [])[:2]
                    if not body and not post_vids:
                        continue
                    if not post_vids and len(body.strip()) < 14:
                        continue
                    # Drop non-Vietnamese posts cleanly before saving when vietnamese_only is enabled
                    if eff_vn_only and body and not is_vietnamese_text(body):
                        continue
                    likes_num = _parse_metric_count(likes_raw)
                    replies_num = _parse_metric_count(replies_raw)
                    if likes_num < eff_min_likes or replies_num < eff_min_replies:
                        continue
                    # Drop obvious sales/job-ad/dry-math posts unless they sparked a massive comment war (or shopping mode is on)
                    if is_dry_or_promo_post(body, allow_shopping=eff_allow_shopping) and replies_num < 80:
                        continue

                    v_score = compute_viral_score(
                        likes_num,
                        replies_num,
                        body,
                        niche_id=niche_id,
                        allow_shopping=eff_allow_shopping,
                    )
                    scored_candidates.append(
                        (
                            v_score,
                            replies_num,
                            likes_num,
                            {
                                "post_url": post_url,
                                "author": author,
                                "avatar": it.get("avatar") or None,
                                "ts": ts,
                                "body": body,
                                "likes_raw": likes_raw,
                                "likes_num": likes_num,
                                "replies_raw": replies_raw,
                                "replies_num": replies_num,
                                "imgs": it.get("imgs", [])[:4],
                                "videos": post_vids,
                                "v_score": v_score,
                            },
                        )
                    )

                # Pick the highest-scoring, highest-debate Vietnamese posts from this query
                scored_candidates.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
                keep_limit = max_per_query * 2 if is_home else max_per_query

                for _, _, _, cand in scored_candidates[:keep_limit]:
                    found_count += 1
                    body = cand["body"]
                    imgs = cand["imgs"]
                    mod = moderate_text(
                        body,
                        mode=eff_cmt_mode,
                        vietnamese_only=eff_vn_only,
                        has_images=bool(imgs),
                        allow_shopping=eff_allow_shopping,
                    )
                    mood = default_mood if default_mood != "threads_funny" else _guess_mood(body, bool(imgs))

                    post_id, is_new = upsert_crawled_post(
                        {
                            "url": cand["post_url"],
                            "platform": "threads",
                            "niche_id": niche_id,
                            "query_used": q,
                            "author": cand["author"],
                            "avatar_url": cand["avatar"],
                            "timestamp": cand["ts"],
                            "post_text": body,
                            "cleaned_text": mod["cleaned_text"],
                            "images": imgs,
                            "videos": cand.get("videos") or [],
                            "likes_raw": cand["likes_raw"],
                            "likes_count": cand["likes_num"],
                            "replies_raw": cand["replies_raw"],
                            "replies_count": cand["replies_num"],
                            "suggested_mood": mood,
                            "viral_score": cand["v_score"],
                            "safety_score": mod["safety_score"],
                            "moderation_status": mod["status"],
                            "moderation_flags": mod["flags"],
                            "moderation_reason": mod["reason"],
                            "review_state": "rejected" if mod["status"] == "rejected" else "new",
                        }
                    )
                    if post_id not in touched_ids:
                        touched_ids.append(post_id)
                    if is_new:
                        new_count += 1
                    if mod["status"] == "approved":
                        approved_count += 1
                        if is_new:
                            candidates_for_comments.append(
                                (post_id, cand["post_url"], cand["likes_num"], cand["replies_num"], body)
                            )
                    elif mod["status"] == "needs_review":
                        needs_review_count += 1
                        if is_new:
                            candidates_for_comments.append(
                                (post_id, cand["post_url"], cand["likes_num"], cand["replies_num"], body)
                            )
                    else:
                        rejected_count += 1

        # Auto-fetch and moderate top comments for top N newly found safe posts
        if platform == "threads" and auto_fetch_comments_top_n > 0 and candidates_for_comments:
            # Sort by likes+replies descending
            candidates_for_comments.sort(key=lambda x: x[2] + x[3] * 4, reverse=True)
            top_targets = candidates_for_comments[:auto_fetch_comments_top_n]
            for ti, (pid, purl, lnum, rnum, pbody) in enumerate(top_targets):
                report(75 + int(20 * (ti / max(1, len(top_targets)))), f"Đang kéo & kiểm duyệt Top Comment ({ti+1}/{len(top_targets)})...")
                cmts_res = _extract_threads_comments_on_page(page, purl, max_comments=32)
                moderated_cmts = filter_and_moderate_comments(
                    cmts_res.get("comments", []),
                    mode=eff_cmt_mode,
                    vietnamese_only=eff_vn_only,
                    allow_shopping=eff_allow_shopping,
                )
                clean_cnt = sum(1 for c in moderated_cmts if c["moderation_status"] in ("approved", "needs_review"))
                new_vscore = compute_viral_score(
                    lnum,
                    rnum,
                    pbody,
                    clean_comments=clean_cnt,
                    niche_id=niche_id,
                    allow_shopping=eff_allow_shopping,
                )
                update_post_comments(pid, moderated_cmts, clean_cnt, new_vscore)

        page.close()
        return {
            "found_count": found_count,
            "new_count": new_count,
            "approved_count": approved_count,
            "needs_review_count": needs_review_count,
            "rejected_count": rejected_count,
            "touched_post_ids": touched_ids,
            "login_wall_hit": login_wall_hit,
        }

    if platform not in ("youtube", "facebook"):
        report(5, f"Đang mở Chrome quét {len(queries)} từ khóa ({niche['name']})...")
        stats = run_with_persistent_context(_run_threads_or_x)
    msg = (
        f"Quét xong {len(queries)} từ khóa: tìm thấy {stats['found_count']} bài đạt ngưỡng "
        f"({stats['new_count']} bài mới), ✅ {stats['approved_count']} an toàn, "
        f"⚠️ {stats['needs_review_count']} cần duyệt, ❌ {stats['rejected_count']} tự chặn."
    )
    if stats["login_wall_hit"] and stats["found_count"] == 0:
        msg = "Nền tảng yêu cầu đăng nhập Chrome profile (vào tab Cài đặt để mở Chrome đăng nhập 1 lần)."

    run_record = {
        "run_id": run_id,
        "platform": platform,
        "niche_id": niche_id,
        "queries": queries,
        "found_count": stats["found_count"],
        "new_count": stats["new_count"],
        "approved_count": stats["approved_count"],
        "needs_review_count": stats["needs_review_count"],
        "rejected_count": stats["rejected_count"],
        "touched_post_ids": stats["touched_post_ids"],
        "status": "completed",
        "message": msg,
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    save_crawl_run(run_record)
    report(100, msg)
    return run_record


def fetch_and_store_comments_for_post(post_id: int, moderation_mode: str = "euphemism") -> dict[str, Any]:
    """Scrape & moderate live top comments for a specific SQLite queued post."""
    post = get_crawled_post(post_id)
    if not post:
        raise ValueError(f"Post {post_id} not found")
    if post["platform"] == "facebook":
        scraped = scrape_facebook_url(post["url"], max_comments=16)
        raw_cmts = scraped.get("comments", [])
    elif post["platform"] == "youtube":
        scraped = scrape_youtube_url(post["url"].split("#", 1)[0], max_comments=16)
        raw_cmts = scraped.get("comments", [])
    elif post["platform"] == "threads":
        def _run(ctx) -> list[dict[str, Any]]:
            page = ctx.new_page()
            res = _extract_threads_comments_on_page(page, post["url"], max_comments=32)
            page.close()
            return res.get("comments", [])

        raw_cmts = run_with_persistent_context(_run)
    else:
        return post
    vn_only = post["niche_id"] != "x_cn_viral"
    eff_mode = "euphemism" if (post.get("niche_id") in SPICY_RAGEBAIT_NICHES and moderation_mode == "strict") else moderation_mode
    eff_shopping = (post.get("niche_id") in SHOPPING_NICHES) or is_shopping_query(post.get("query_used") or "")
    moderated = filter_and_moderate_comments(
        raw_cmts,
        mode=eff_mode,
        vietnamese_only=vn_only,
        post_author=post.get("author") or "",
        allow_shopping=eff_shopping,
    )
    clean_cnt = sum(1 for c in moderated if c["moderation_status"] in ("approved", "needs_review"))
    new_vscore = compute_viral_score(
        post["likes_count"],
        post["replies_count"],
        post["post_text"],
        clean_comments=clean_cnt,
        niche_id=post.get("niche_id") or "",
        allow_shopping=eff_shopping,
    )
    update_post_comments(post_id, moderated, clean_cnt, new_vscore)
    updated = get_crawled_post(post_id)
    assert updated is not None
    return updated
