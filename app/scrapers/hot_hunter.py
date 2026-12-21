from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote

from app.scrapers.browser_profile import run_with_persistent_context

_TIME_TOKEN_RE = re.compile(r"^(\d+\s*[smhdw]|\d+\s*(giờ|phút|ngày|tuần|h|m|d)|\d{1,2}/\d{1,2}/\d{2,4})$", re.I)
# Uppercase K/M only (never lowercase 'm' like '53m' minutes!) or plain integer
_METRIC_RE = re.compile(r"^(\d+|\d+([.,]\d+)?[KM])$")
_NOISE_LINE_RE = re.compile(
    r"^(Thích|Trả lời|Đăng lại|Chia sẻ|Like|Reply|Repost|Share|Translate|Dịch|See translation|Xem bản dịch|"
    r"AI content|Author|Tác giả|Follow|Theo dõi|Verified|Pinned|Spoiler|·|/|"
    r"Top|Recent|Mới nhất|Hàng đầu|View activity|Xem hoạt động|First thread|"
    r"Show replies|Show more replies|View replies|View more replies|Hide replies|"
    r"Hiển thị câu trả lời|Hiển thị thêm câu trả lời|Xem câu trả lời|Xem thêm câu trả lời|Ẩn câu trả lời|"
    r"Reply to .+|Trả lời .+|\d+\s*/\s*\d+|\d+|\d+([.,]\d+)?[KM])$",
    re.I,
)


def _parse_metric_count(val: str) -> int:
    if not val:
        return 0
    s = val.strip().replace(",", ".").replace(" ", "")
    if not _METRIC_RE.match(s):
        return 0
    mult = 1
    if s.endswith("K"):
        mult = 1000
        s = s[:-1]
    elif s.endswith("M"):
        mult = 1_000_000
        s = s[:-1]
    try:
        return int(float(s) * mult)
    except Exception:
        return 0


def _guess_mood(text: str, has_images: bool) -> str:
    low = text.lower()
    if any(k in low for k in ["nhắn tin", "tin nhắn", "dm", "chia tay", "mess", "zalo"]):
        return "threads_drama_chat"
    if any(k in low for k in ["tâm sự", "bố", "mẹ", "khóc", "buồn", "cô đơn", "mất", "chữa lành", "thất tình", "áp lực"]):
        return "threads_emotional"
    if has_images:
        return "threads_photo_roast"
    return "threads_funny"


def _clean_threads_block(raw_author: str, raw_text: str, raw_time: str = "") -> tuple[str, str, str, str, str, bool]:
    """Return (author, timestamp, clean_body, likes_str, replies_str, is_author_badge)."""
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    is_author_badge = any(ln.lower() in ("author", "tác giả") for ln in lines[:6])

    # Extract metrics while ignoring multi-part thread badges like ["1", "/", "2"]
    nums: list[str] = []
    for i, ln in enumerate(lines):
        if not _METRIC_RE.match(ln):
            continue
        if (i + 1 < len(lines) and lines[i + 1] == "/") or (i > 0 and lines[i - 1] == "/"):
            continue
        nums.append(ln)
    likes_str = nums[0] if nums else "0"
    replies_str = nums[1] if len(nums) >= 2 else "0"

    # Detect timestamp
    ts = raw_time.strip()
    time_idx = -1
    for i, ln in enumerate(lines[:6]):
        if _TIME_TOKEN_RE.match(ln):
            ts = ts or ln
            time_idx = i
            break
    if not ts:
        ts = "gần đây"

    author = raw_author.lstrip("@").strip()
    # Remove author, optional 1-line topic chip right before timestamp, and timestamp itself
    cleaned: list[str] = []
    for i, ln in enumerate(lines):
        if i == 0 and (not author or ln.lstrip("@") == author):
            if not author:
                author = ln.lstrip("@")
            continue
        if ln.lstrip("@") == author and i <= 2:
            continue
        if i == time_idx:
            continue
        # Short topic tag line right before date token (e.g. "Part Time Job", "Winmart", "Viral")
        if time_idx > 0 and i == time_idx - 1 and len(ln) <= 32 and not ln.endswith((".", "!", "?")):
            continue
        if _TIME_TOKEN_RE.match(ln) and i <= 5:
            continue
        if _NOISE_LINE_RE.match(ln):
            continue
        cleaned.append(ln)

    body = "\n".join(cleaned).strip()
    return author or "threads_user", ts, body, likes_str, replies_str, is_author_badge


THREADS_EXTRACT_JS = """() => {
  const bodyText = document.body ? document.body.innerText : '';
  const isLoginWall = /log in|đăng nhập/i.test(document.title) || (!document.querySelector('[data-pressable-container="true"], article') && /log in|đăng nhập/i.test(bodyText));
  const nodes = Array.from(document.querySelectorAll('[data-pressable-container="true"], article'));
  const rootPostEl = nodes[0] || null;
  const out = [];
  const seen = new Set();
  const replyStamp = new Map();

  const extractAuthor = (el, postUrl) => {
    for (const a of el.querySelectorAll('a[href*="/@"]')) {
      const t = (a.textContent || '').trim().replace(/^@/, '');
      if (t && !/^(follow|theo dõi)$/i.test(t) && t.length <= 45) return t;
    }
    if (postUrl) {
      const m = postUrl.match(/\\/@([^/]+)\\/post\\//);
      if (m) return m[1];
    }
    return '';
  };

  for (let idx = 0; idx < nodes.length; idx++) {
    const el = nodes[idx];
    const postLinkEl = el.querySelector('a[href*="/post/"]');
    const postUrl = postLinkEl ? postLinkEl.href : '';
    const text = (el.innerText || '').trim();
    // Skip suggested profile / follow bio cards that have no post permalink
    if (idx > 0 && !postUrl && /\\b(Follow|Theo dõi)\\b/i.test(text) && /followers|người theo dõi/i.test(text)) {
      continue;
    }
    const avatarEl = el.querySelector('img[alt*="profile picture"], img[alt*="ảnh đại diện"], img[src*="s150x150"]');
    const avatar = avatarEl ? avatarEl.src : '';
    const imgSet = new Set();
    for (const img of el.querySelectorAll('img')) {
      const src = (img.currentSrc || img.src || '').trim();
      const alt = (img.alt || '').toLowerCase();
      if (!src || src === avatar) continue;
      if (!/^https:\/\//i.test(src)) continue;
      if (alt.includes('profile picture') || alt.includes('ảnh đại diện')) continue;
      if (/emoji|rsrc\.php|static\.cdninstagram|s150x150|p50x50|1x1\.gif|blank\.gif|fbcdn\.net\/images\/emoji/i.test(src)) continue;
      const w = img.naturalWidth || img.width || 0;
      const h = img.naturalHeight || img.height || 0;
      if (img.complete && img.naturalWidth === 0) continue;
      if ((w > 0 && w < 85) || (h > 0 && h < 85)) continue;
      imgSet.add(src);
    }
    for (const vid of el.querySelectorAll('video[poster]')) {
      const p = (vid.poster || '').trim();
      if (p) imgSet.add(p);
    }
    const hasVideoDom = el.querySelectorAll('video').length > 0;
    const imgs = Array.from(imgSet).slice(0, 4);
    if (!text && !imgs.length && !hasVideoDom) continue;
    const key = postUrl || (text.slice(0, 80) + '|' + (imgs[0] || '') + '|' + (hasVideoDom ? 'v' : ''));
    if (seen.has(key)) continue;
    seen.add(key);

    const author = extractAuthor(el, postUrl);
    const timeEl = el.querySelector('time');
    const timeText = timeEl ? timeEl.innerText.trim() : '';

    // Detect nested replies inside the same Threads thread-group wrapper (parentElement.parentElement)
    const stamp = replyStamp.get(el) || null;
    const isReply = Boolean(stamp && idx > 0);
    const parentKey = isReply ? stamp.parentKey : '';
    const parentAuthor = isReply ? stamp.parentAuthor : '';

    if (idx > 0 && !isReply) {
      const grp = el.parentElement && el.parentElement.parentElement;
      if (grp && (!rootPostEl || !grp.contains(rootPostEl))) {
        const kids = Array.from(grp.querySelectorAll('[data-pressable-container="true"], article'));
        if (kids.length >= 2 && kids.length <= 16) {
          for (const k of kids) {
            if (k !== el && !replyStamp.has(k)) {
              replyStamp.set(k, { parentKey: key, parentAuthor: author });
            }
          }
        }
      }
    }

    out.push({
      key,
      author,
      timeText,
      avatar,
      postUrl,
      text,
      imgs,
      hasVideoDom,
      isReply,
      parentKey,
      parentAuthor,
    });
  }
  return { title: document.title, isLoginWall, items: out };
}"""


def expand_threads_nested_replies(page, max_clicks: int = 5) -> int:
    """Safely expand visible inline 'Show replies' / 'Hiển thị câu trả lời' buttons without navigating away."""
    clicked = 0
    orig_url = page.url
    try:
        btns = page.locator(
            'div[role="button"]:has-text("Show replies"), '
            'div[role="button"]:has-text("Hiển thị câu trả lời"), '
            'div[role="button"]:has-text("View replies"), '
            'div[role="button"]:has-text("Xem câu trả lời"), '
            'div[role="button"]:has-text("Xem thêm câu trả lời"), '
            'div[role="button"]:has-text("Show more replies")'
        )
        total = min(max_clicks, btns.count())
        for i in range(total):
            try:
                btn = btns.nth(i)
                if not btn.is_visible(timeout=400):
                    continue
                btn.scroll_into_view_if_needed(timeout=900)
                btn.click(timeout=1800)
                page.wait_for_timeout(650)
                if page.url != orig_url:
                    # Safety guard: if Threads navigated to a sub-thread URL, go right back
                    page.go_back(wait_until="domcontentloaded", timeout=6000)
                    page.wait_for_timeout(700)
                    break
                clicked += 1
            except Exception:
                continue
    except Exception:
        pass
    return clicked


def organize_threads_comments(
    items: list[dict[str, Any]],
    post_author: str,
    post_text: str,
    *,
    max_comments: int = 24,
    max_chars: int = 360,
    max_replies_per_parent: int = 3,
    skip_author_self_post: bool = True,
) -> list[dict[str, Any]]:
    """Clean Threads comment items, keep nested replies glued under their parent (including Author replies!), and rank threads by engagement."""
    threads: list[dict[str, Any]] = []
    by_key: dict[str, dict[str, Any]] = {}
    last_parent: dict[str, Any] | None = None

    for it in items:
        raw_text = it.get("text", "") or ""
        raw_lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
        has_thread_part_badge = any(
            i + 2 < len(raw_lines) and raw_lines[i].isdigit() and raw_lines[i + 1] == "/" and raw_lines[i + 2].isdigit()
            for i in range(min(len(raw_lines), 10))
        )
        c_auth, c_ts, c_txt, c_likes, c_replies, is_author_badge = _clean_threads_block(
            it.get("author", ""), raw_text, it.get("timeText", "")
        )
        c_imgs = (it.get("imgs") or [])[:4]
        c_vids = (it.get("videos") or [])[:2]
        if (not c_txt and not c_imgs and not c_vids) or (c_txt and c_txt == post_text) or (c_txt and re.search(r"https?://", c_txt)):
            continue

        is_author = bool(is_author_badge or (post_author and c_auth.lower() == post_author.lower()))
        is_reply = bool(it.get("isReply"))
        parent_key = str(it.get("parentKey") or "")
        parent_author = str(it.get("parentAuthor") or "").lstrip("@").strip()

        # Skip author's own multi-part continuation (e.g. "2 / 2") or top-level self-reply,
        # BUT ALWAYS KEEP author's nested reply inside another commenter's thread (e.g. @skunk_58 -> @nabinowheree · Tác giả)!
        if not is_reply and skip_author_self_post and (is_author or has_thread_part_badge):
            continue

        item_key = str(it.get("key") or it.get("postUrl") or f"{c_auth}|{c_txt[:60]}")
        entry: dict[str, Any] = {
            "author": c_auth,
            "avatar_url": it.get("avatar") or None,
            "timestamp": c_ts,
            "text": c_txt,
            "images": c_imgs,
            "videos": c_vids,
            "likes": c_likes,
            "replies": c_replies,
            "score": _parse_metric_count(c_likes),
            "is_reply": is_reply,
            "reply_to": parent_author or None,
            "is_author": is_author,
            "parent_key": parent_key or None,
        }

        if is_reply:
            parent_thread = by_key.get(parent_key) if parent_key else last_parent
            if parent_thread is not None:
                if not entry["reply_to"]:
                    entry["reply_to"] = parent_thread["parent"]["author"]
                if not entry["parent_key"]:
                    entry["parent_key"] = parent_thread["key"]
                # Avoid duplicate nested reply text
                if not any(r["author"] == entry["author"] and r["text"] == entry["text"] for r in parent_thread["children"]):
                    parent_thread["children"].append(entry)
                continue
            # Orphan reply whose parent was filtered out -> treat as normal comment unless author self-post
            entry["is_reply"] = False
            entry["reply_to"] = None
            entry["parent_key"] = None

        thread_obj = {"key": item_key, "parent": entry, "children": []}
        threads.append(thread_obj)
        by_key[item_key] = thread_obj
        last_parent = thread_obj

    # Rank each parent thread by the peak engagement of either parent OR its viral nested reply
    def _thread_rank(th: dict[str, Any]) -> tuple[int, int]:
        p_score = int(th["parent"].get("score", 0))
        c_max = max((int(ch.get("score", 0)) for ch in th["children"]), default=0)
        # Boost threads that have a real witty back-and-forth reply slightly when scores are close
        has_reply_bonus = 1 if th["children"] else 0
        return (max(p_score, c_max), has_reply_bonus)

    threads.sort(key=_thread_rank, reverse=True)

    # Filter punchy parents (or parents with punchy replies/media)
    def _is_punchy(c: dict[str, Any]) -> bool:
        return bool(c.get("images") or c.get("videos") or (2 <= len(c.get("text") or "") <= max_chars))

    punchy_threads = [th for th in threads if _is_punchy(th["parent"]) or any(_is_punchy(ch) for ch in th["children"])]
    chosen_threads = punchy_threads if len(punchy_threads) >= min(2, len(threads)) else threads

    # Flatten while strictly preserving Parent -> Nested Replies adjacency
    selected: list[dict[str, Any]] = []
    for th in chosen_threads:
        if len(selected) >= max_comments:
            break
        selected.append(th["parent"])
        # Keep top nested replies (preserve chronological flow among top ones, keeping author replies!)
        kids = th["children"][:max_replies_per_parent]
        for ch in kids:
            if len(selected) >= max_comments:
                break
            selected.append(ch)
    return selected


_POST_CODE_RE = re.compile(r"/post/([A-Za-z0-9_-]+)")


def collect_threads_videos_from_json(obj: Any, code_to_vids: dict[str, list[str]]) -> None:
    """Recursively harvest real MP4 CDN URLs from Threads JSON payloads mapped by post/comment code."""
    if isinstance(obj, dict):
        code = obj.get("code")
        if isinstance(code, str) and code:
            found_urls: list[str] = []
            vvers = obj.get("video_versions")
            if isinstance(vvers, list):
                for v in vvers:
                    if isinstance(v, dict) and v.get("url"):
                        found_urls.append(str(v["url"]))
                        break
            cm = obj.get("carousel_media")
            if isinstance(cm, list):
                for item in cm:
                    if isinstance(item, dict) and isinstance(item.get("video_versions"), list):
                        for v in item["video_versions"]:
                            if isinstance(v, dict) and v.get("url"):
                                found_urls.append(str(v["url"]))
                                break
            if found_urls:
                bucket = code_to_vids.setdefault(code, [])
                for u in found_urls:
                    if u not in bucket and len(bucket) < 2:
                        bucket.append(u)
        for v in obj.values():
            collect_threads_videos_from_json(v, code_to_vids)
    elif isinstance(obj, list):
        for it in obj:
            collect_threads_videos_from_json(it, code_to_vids)


def attach_threads_video_urls(page, items: list[dict], code_to_vids: dict[str, list[str]]) -> None:
    """Scan page <script type='application/json'> tags and attach real MP4 URLs to matching post/comment items."""
    try:
        scripts = page.evaluate(
            """() => Array.from(document.querySelectorAll('script[type="application/json"]'))
                .map(s => s.textContent || '')
                .filter(t => t.includes('video_versions'))"""
        )
        for st in scripts or []:
            try:
                collect_threads_videos_from_json(json.loads(st), code_to_vids)
            except Exception:
                pass
    except Exception:
        pass

    for it in items:
        purl = it.get("postUrl") or ""
        m = _POST_CODE_RE.search(purl)
        vids = list(code_to_vids.get(m.group(1), []))[:2] if m else []
        if not vids and it.get("hasVideoDom") and purl:
            # Fallback: store post/comment permalink so renderer can resolve via yt-dlp if needed
            vids = [purl]
        it["videos"] = vids


def make_threads_graphql_video_listener(code_to_vids: dict[str, list[str]]):
    """Playwright response listener that captures real MP4 URLs from Threads GraphQL scroll responses."""
    def _on_resp(resp) -> None:
        try:
            if "graphql" in resp.url and resp.status == 200:
                txt = resp.text()
                if "video_versions" in txt:
                    collect_threads_videos_from_json(json.loads(txt), code_to_vids)
        except Exception:
            pass
    return _on_resp


def hunt_threads_hot(query: str = "", limit: int = 12) -> dict:
    """Crawl Threads search or Home Feed using persistent Chrome profile and rank by engagement."""
    q = query.strip()
    target_url = (
        f"https://www.threads.com/search?q={quote(q)}&serp_type=default"
        if q
        else "https://www.threads.com/"
    )

    def _run(ctx) -> dict:
        page = ctx.new_page()
        page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
        try:
            page.wait_for_selector('a[href*="/post/"]', timeout=6500)
        except Exception:
            pass
        page.wait_for_timeout(800)

        merged: dict[str, dict] = {}
        is_wall = False

        def _snap():
            nonlocal is_wall
            try:
                d = page.evaluate(THREADS_EXTRACT_JS)
            except Exception:
                return
            if d.get("isLoginWall") and not merged:
                is_wall = True
            for it in d.get("items", []):
                k = it.get("postUrl") or f"{it.get('author','')}|{(it.get('text') or '')[:80]}"
                if k and k not in merged:
                    merged[k] = it

        _snap()
        for _ in range(5):
            page.mouse.wheel(0, 1450)
            page.wait_for_timeout(1050)
            _snap()

        page.close()
        return {"isLoginWall": is_wall and not merged, "items": list(merged.values())}

    raw = run_with_persistent_context(_run)
    items = raw.get("items", [])
    posts: list[dict] = []

    for it in items:
        author, ts, body, likes_str, replies_str, _ = _clean_threads_block(
            it.get("author", ""), it.get("text", ""), it.get("timeText", "")
        )
        if not body or len(body) < 10:
            continue
        likes_num = _parse_metric_count(likes_str)
        replies_num = _parse_metric_count(replies_str)
        score = likes_num + replies_num * 4
        imgs = it.get("imgs", [])[:4]
        posts.append(
            {
                "author": author,
                "avatar_url": it.get("avatar") or None,
                "timestamp": ts,
                "url": it.get("postUrl") or target_url,
                "text": body,
                "images": imgs,
                "likes": likes_str,
                "replies": replies_str,
                "score": score,
                "suggested_mood": _guess_mood(body, bool(imgs)),
            }
        )

    posts.sort(key=lambda x: x["score"], reverse=True)
    return {
        "platform": "threads",
        "query": q or "Home Feed",
        "requires_login_hint": bool(raw.get("isLoginWall")) and not posts,
        "posts": posts[:limit],
        "message": (
            "Threads đang yêu cầu đăng nhập để xem kết quả này. Bấm 'Mở Chrome đăng nhập Threads' ở tab Cài đặt rồi thử lại."
            if (raw.get("isLoginWall") and not posts)
            else f"Tìm thấy {len(posts[:limit])} bài Threads nổi bật."
        ),
    }


def fetch_threads_top_comments(
    url: str,
    max_comments: int = 24,
    max_chars: int = 360,
    skip_author_replies: bool = True,
) -> dict:
    """Open a Threads post, expand inline nested replies, scroll for replies, clean UI artifacts, and rank comment threads."""

    def _run(ctx) -> dict:
        code_to_vids: dict[str, list[str]] = {}
        page = ctx.new_page()
        page.on("response", make_threads_graphql_video_listener(code_to_vids))
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        try:
            page.wait_for_selector('[data-pressable-container="true"], article', timeout=6500)
        except Exception:
            pass
        page.wait_for_timeout(1000)

        merged: dict[str, dict] = {}
        is_wall = False

        def _snap():
            nonlocal is_wall
            try:
                d = page.evaluate(THREADS_EXTRACT_JS)
            except Exception:
                return
            if d.get("isLoginWall") and not merged:
                is_wall = True
            for it in d.get("items", []):
                k = it.get("key") or it.get("postUrl") or f"{it.get('author','')}|{(it.get('text') or '')[:80]}"
                if not k:
                    continue
                if k not in merged:
                    merged[k] = it
                else:
                    old = merged[k]
                    if it.get("isReply") and not old.get("isReply"):
                        old["isReply"] = True
                        old["parentKey"] = it.get("parentKey") or old.get("parentKey")
                        old["parentAuthor"] = it.get("parentAuthor") or old.get("parentAuthor")
                    if len(it.get("imgs") or []) > len(old.get("imgs") or []):
                        old["imgs"] = it["imgs"]
                    if it.get("hasVideoDom"):
                        old["hasVideoDom"] = True

        # Expand top collapsed "Show replies" / "Hiển thị câu trả lời" buttons inline before snapping
        expand_threads_nested_replies(page, max_clicks=4)
        _snap()
        for step in range(4):
            page.mouse.wheel(0, 1350)
            page.wait_for_timeout(950)
            if step == 0:
                expand_threads_nested_replies(page, max_clicks=3)
            _snap()

        items_out = list(merged.values())
        attach_threads_video_urls(page, items_out, code_to_vids)
        page.close()
        return {"isLoginWall": is_wall and not items_out, "items": items_out}

    raw = run_with_persistent_context(_run)
    items = raw.get("items", [])
    if not items:
        return {"platform": "threads", "url": url, "post_text": "", "comments": [], "requires_login_hint": True}

    post_author, post_ts, post_text, post_likes, post_replies, _ = _clean_threads_block(
        items[0].get("author", ""), items[0].get("text", ""), items[0].get("timeText", "")
    )
    post_avatar = items[0].get("avatar") or None
    post_videos = (items[0].get("videos") or [])[:2]

    selected = organize_threads_comments(
        items[1:],
        post_author=post_author,
        post_text=post_text,
        max_comments=max_comments,
        max_chars=max_chars,
        skip_author_self_post=skip_author_replies,
    )

    return {
        "platform": "threads",
        "url": url,
        "post_author": post_author,
        "post_avatar": post_avatar,
        "post_timestamp": post_ts,
        "post_text": post_text,
        "post_likes": post_likes,
        "post_replies": post_replies,
        "images": items[0].get("imgs", [])[:4],
        "videos": post_videos,
        "comments": selected,
    }


def hunt_x_chinese_hot(query: str = "lang:zh min_faves:3000", limit: int = 10) -> dict:
    """Search X for viral Chinese tweets, click 'Translate post' when visible, and rank by likes."""
    q = query.strip() or "lang:zh min_faves:3000"
    url = f"https://x.com/search?q={quote(q)}&src=typed_query&f=top"

    def _run(ctx) -> dict:
        page = ctx.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception as exc:
            page.close()
            return {"isLoginWall": True, "gotoError": str(exc), "items": []}

        page.wait_for_timeout(3500)
        for _ in range(2):
            page.mouse.wheel(0, 1100)
            page.wait_for_timeout(1200)

        try:
            btns = page.locator('button:has-text("Translate post"), span:has-text("Translate post")')
            cnt = min(5, btns.count())
            for i in range(cnt):
                try:
                    btns.nth(i).click(timeout=900)
                    page.wait_for_timeout(500)
                except Exception:
                    pass
        except Exception:
            pass

        data = page.evaluate(
            """() => {
              const isLoginWall = /login|i\\/flow/i.test(window.location.href);
              const tweets = Array.from(document.querySelectorAll('article[data-testid="tweet"]'));
              const out = tweets.map(t => {
                const nameEl = t.querySelector('[data-testid="User-Name"]');
                const txtEl = t.querySelector('[data-testid="tweetText"]');
                const linkEl = t.querySelector('a[href*="/status/"]');
                const rawName = nameEl ? nameEl.innerText.split('\\n') : [];
                const likeBtn = t.querySelector('[data-testid="like"]');
                return {
                  display_name: rawName[0] || 'CN User',
                  handle: rawName.find(x => x.startsWith('@')) || '@cn_user',
                  text: txtEl ? txtEl.innerText.trim() : '',
                  url: linkEl ? linkEl.href : '',
                  likes: likeBtn ? likeBtn.innerText.trim() : '0',
                };
              });
              return { isLoginWall, items: out };
            }"""
        )
        page.close()
        return data

    raw = run_with_persistent_context(_run)
    items = [it for it in raw.get("items", []) if it.get("text")]
    items.sort(key=lambda x: _parse_metric_count(x.get("likes", "0")), reverse=True)
    x_items = [
        {
            "display_name": it["display_name"],
            "handle": it["handle"],
            "original_text": it["text"],
            "translated_text": it["text"],
            "url": it.get("url", ""),
            "likes": it.get("likes") or "10K",
        }
        for it in items[:limit]
    ]
    return {
        "platform": "x",
        "query": q,
        "requires_login_hint": bool(raw.get("isLoginWall")) and not x_items,
        "x_items": x_items,
        "message": (
            "X yêu cầu đăng nhập để tìm kiếm bài hot. Hãy vào tab Cài đặt -> bấm 'Mở Chrome đăng nhập X' 1 lần rồi thử lại."
            if not x_items
            else f"Tìm thấy {len(x_items)} tweet tiếng Trung hot trên X!"
        ),
    }
