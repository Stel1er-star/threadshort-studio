from __future__ import annotations

import re
import uuid
from pathlib import Path

from app.config import WORK_DIR
from app.scrapers.browser_profile import run_with_persistent_context
from app.scrapers.hot_hunter import (
    THREADS_EXTRACT_JS,
    _clean_threads_block,
    expand_threads_nested_replies,
    organize_threads_comments,
)


def scrape_threads_url(url: str) -> dict:
    """Extract post author, text, images, top comments, and nested replies from a Threads URL."""

    def _run(ctx) -> dict:
        page = ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(3200)

        expand_threads_nested_replies(page, max_clicks=4)
        page.mouse.wheel(0, 950)
        page.wait_for_timeout(1300)

        data = page.evaluate(THREADS_EXTRACT_JS)
        page.close()
        return data

    raw = run_with_persistent_context(_run)
    items = raw.get("items", [])
    if not items:
        return {
            "platform": "threads",
            "url": url,
            "requires_login_hint": True,
            "post_author": "threads_user",
            "post_text": "",
            "images": [],
            "comments": [],
            "message": "Không lấy được nội dung (có thể bài yêu cầu đăng nhập hoặc đổi cấu trúc). Hãy bấm 'Mở Chrome đăng nhập' nếu cần.",
        }

    post_author, post_ts, post_text, post_likes, post_replies, _ = _clean_threads_block(
        items[0].get("author", ""), items[0].get("text", ""), items[0].get("timeText", "")
    )
    images: list[str] = (items[0].get("imgs") or [])[:4]
    comments = organize_threads_comments(
        items[1:],
        post_author=post_author,
        post_text=post_text,
        max_comments=20,
    )

    return {
        "platform": "threads",
        "url": url,
        "post_author": post_author,
        "post_avatar": items[0].get("avatar") or None,
        "post_timestamp": post_ts,
        "post_text": post_text,
        "post_likes": post_likes,
        "post_replies": post_replies,
        "images": images,
        "comments": comments,
    }
