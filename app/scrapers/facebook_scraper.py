"""Facebook post, photo/video, and comment scraper using the persistent Chrome profile."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from app.scrapers.browser_profile import run_with_persistent_context

_FB_POST_EXTRACT_JS = """() => {
  const isLoginWall = /log in|đăng nhập/i.test(document.title) && !document.querySelector('[role="article"]');
  const metaTitle = (document.querySelector('meta[property="og:title"]')?.content || '').trim();
  const metaDesc = (document.querySelector('meta[property="og:description"]')?.content || '').trim();
  const metaImg = (document.querySelector('meta[property="og:image"]')?.content || '').trim();

  // Prefer an open Facebook post dialog ("Bài viết của ...") if user is logged in and FB opened a modal
  let scopeRoot = document;
  for (const dlg of Array.from(document.querySelectorAll('[role="dialog"]'))) {
    if (dlg.querySelector('[role="article"] [data-ad-rendering-role="story_message"], [role="article"] [data-ad-preview="message"], [role="article"] img[data-visualcompletion="media-vc-image"]')) {
      scopeRoot = dlg;
      break;
    }
  }
  const allArticles = Array.from(scopeRoot.querySelectorAll('[role="article"]'));
  // Find the first top-level post article (not nested inside another article, not a comment)
  const postEl = allArticles.find((el) => {
    if (el.parentElement && el.parentElement.closest('[role="article"]')) return false;
    const aria = (el.getAttribute('aria-label') || '').toLowerCase();
    if (aria.includes('comment') || aria.includes('bình luận') || aria.includes('reply') || aria.includes('phản hồi')) return false;
    return true;
  }) || allArticles[0] || null;

  if (!postEl) {
    return { title: document.title, isLoginWall, post: null, comments: [] };
  }

  const isBadUiText = (s) => {
    const t = (s || '').trim();
    if (!t) return true;
    if (/^(online status indicator|active|follow|theo dõi|like|thích|comment|bình luận|share|chia sẻ|reply|phản hồi|send|gửi|top fan|fan cứng|author|tác giả|verified account|tài khoản đã xác minh|shared with public|most relevant|all comments|newest|liên quan nhất|tất cả bình luận|mới nhất|write a comment|viết bình luận|see more|xem thêm|facebook|log in|đăng nhập)$/i.test(t)) return true;
    if (/online status indicator/i.test(t)) return true;
    if (/^accounts with/i.test(t)) return true;
    if (/^(view|xem)\s+(all\s+|more\s+)?\d*\s*(repl|phản hồi|comment|bình luận)/i.test(t)) return true;
    if (/^\d+\s*(comments?|shares?|bình luận|lượt chia sẻ|lượt thích|likes?)$/i.test(t)) return true;
    if (/^\d+\s*(s|m|h|d|w|y|giây|phút|giờ|ngày|tuần|tháng|năm)$/i.test(t)) return true;
    return false;
  };

  const getAvatar = (container, strictOwner) => {
    // 1. Facebook renders avatars as <svg><g><image xlink:href="https://scontent..."/>
    for (const im of container.querySelectorAll('svg image')) {
      if (strictOwner && im.closest('[role="article"]') !== container) continue;
      const href = (im.getAttribute('xlink:href') || im.getAttribute('href') || '').trim();
      if (href.startsWith('http') && !/emoji|rsrc\\.php|static\\.xx\\.fbcdn/i.test(href)) {
        return href;
      }
    }
    // 2. Fallback small <img> avatar
    for (const im of container.querySelectorAll('img')) {
      if (strictOwner && im.closest('[role="article"]') !== container) continue;
      const src = (im.currentSrc || im.src || '').trim();
      if (!src.startsWith('http') || /emoji|rsrc\\.php|static\\.xx\\.fbcdn/i.test(src)) continue;
      const rect = im.getBoundingClientRect();
      if (rect.width > 16 && rect.width <= 72 && rect.height > 16 && rect.height <= 72) {
        return src;
      }
    }
    return '';
  };

  const getRealMediaImages = (container, strictOwner) => {
    const out = [];
    const seen = new Set();
    for (const im of container.querySelectorAll('img')) {
      if (strictOwner && im.closest('[role="article"]') !== container) continue;
      const src = (im.currentSrc || im.src || '').trim();
      if (!src.startsWith('http')) continue;
      if (/emoji|rsrc\\.php|static\\.xx\\.fbcdn|\/images\/emoji/i.test(src)) continue;
      const w = im.naturalWidth || im.width || 0;
      const h = im.naturalHeight || im.height || 0;
      const rect = im.getBoundingClientRect();
      // Skip tiny icons / avatars
      if (rect.width > 0 && rect.width <= 76 && rect.height > 0 && rect.height <= 76) continue;
      if (w < 110 && h < 110) continue;
      if (seen.has(src)) continue;
      seen.add(src);
      out.push(src);
      if (out.length >= 4) break;
    }
    return out;
  };

  const getVideos = (container, strictOwner) => {
    const out = [];
    const seen = new Set();
    for (const v of container.querySelectorAll('video')) {
      if (strictOwner && v.closest('[role="article"]') !== container) continue;
      const src = (v.currentSrc || v.src || '').trim();
      if (src.startsWith('http') && !seen.has(src)) {
        seen.add(src);
        out.push(src);
      }
    }
    return out;
  };

  // --- EXTRACT MAIN POST ---
  let postAuthor = '';
  for (const sel of ['h2 a', 'h3 a', 'h4 a', 'strong a', 'a[role="link"]']) {
    for (const a of postEl.querySelectorAll(sel)) {
      if (a.closest('[role="article"]') !== postEl) continue;
      const txt = (a.innerText || '').trim().split('\\n')[0].trim();
      const aria = (a.getAttribute('aria-label') || '').trim();
      if (txt && !isBadUiText(txt) && txt.length >= 2 && txt.length <= 65 && !txt.startsWith('#')) {
        postAuthor = txt;
        break;
      }
      if (aria && !isBadUiText(aria) && aria.length >= 2 && aria.length <= 65 && !aria.startsWith('#')) {
        postAuthor = aria;
        break;
      }
    }
    if (postAuthor) break;
  }
  if (!postAuthor && metaTitle) {
    postAuthor = metaTitle.split(' - ')[0].trim();
  }

  let postTimestamp = 'Facebook';
  for (const a of postEl.querySelectorAll('a[role="link"]')) {
    if (a.closest('[role="article"]') !== postEl) continue;
    const t = (a.innerText || '').trim();
    if (/^\d+\s*(s|m|h|d|w|y|giây|phút|giờ|ngày|tuần|tháng|năm)$/i.test(t) || /^(just now|vừa xong|yesterday|hôm qua)$/i.test(t)) {
      postTimestamp = t;
      break;
    }
  }

  let postText = '';
  const msgEl = postEl.querySelector('[data-ad-rendering-role="story_message"], [data-ad-preview="message"], [data-ad-comet-preview="message"]');
  if (msgEl && msgEl.closest('[role="article"]') === postEl) {
    postText = (msgEl.innerText || '').trim();
  }
  if (!postText && metaDesc) {
    postText = metaDesc;
  }
  if (!postText) {
    const parts = [];
    const seenP = new Set();
    for (const n of postEl.querySelectorAll('div[dir="auto"]')) {
      if (n.closest('[role="article"]') !== postEl) continue;
      const t = (n.innerText || '').trim();
      if (!t || t === postAuthor || isBadUiText(t) || seenP.has(t)) continue;
      seenP.add(t);
      parts.push(t);
      if (parts.length >= 5) break;
    }
    postText = parts.join('\\n').trim();
  }

  const postAvatar = getAvatar(postEl, true);
  let postImgs = getRealMediaImages(postEl, true);
  if (!postImgs.length && metaImg && metaImg.startsWith('http') && !/rsrc\\.php|static\\.xx/i.test(metaImg)) {
    postImgs = [metaImg];
  }
  const postVids = getVideos(postEl, true);

  let postLikes = '0';
  let postReplies = '0';
  for (const sp of postEl.querySelectorAll('span')) {
    if (sp.closest('[role="article"]') !== postEl) continue;
    const t = (sp.innerText || '').trim();
    const cm = t.match(/^([\d.,]+[KkMm]?)\s*(comments?|bình luận)$/i);
    if (cm && postReplies === '0') postReplies = cm[1];
    const aria = (sp.getAttribute('aria-label') || '').trim();
    if (aria && /like|reaction|cảm xúc|thích/i.test(aria)) {
      const lm = (t || aria).match(/([\d.,]+\s*[KkMm]?)/);
      if (lm && postLikes === '0') postLikes = lm[1].replace(/\s+/g, '');
    }
  }

  // --- EXTRACT COMMENTS STRICTLY INSIDE postEl ---
  const commentEls = Array.from(postEl.querySelectorAll('[role="article"]'));
  const comments = [];
  const seenCmt = new Set();

  for (const cel of commentEls) {
    const aria = (cel.getAttribute('aria-label') || '').trim();
    const ariaLow = aria.toLowerCase();
    const isComment = ariaLow.includes('comment') || ariaLow.includes('bình luận') || ariaLow.includes('reply') || ariaLow.includes('phản hồi');
    if (!isComment) continue;
    const isReply = ariaLow.includes('reply') || ariaLow.includes('phản hồi');

    // Parse author cleanly from aria-label first, then links/spans
    let author = '';
    const mAriaEn = aria.match(/^(?:Comment|Reply)\s+by\s+(.+?)\s+(?:about\s+|over\s+)?(?:\d+\s+\w+|a\s+\w+|an\s+\w+|just now|yesterday)\b/i);
    const mAriaVi = aria.match(/^(?:Bình luận|Phản hồi)\s+của\s+(.+?)\s+(?:khoảng\s+)?(?:\d+\s+\w+|một\s+\w+|vừa xong|hôm qua)\b/i);
    if (mAriaEn) author = mAriaEn[1].trim();
    else if (mAriaVi) author = mAriaVi[1].trim();

    if (!author) {
      for (const a of cel.querySelectorAll('a[role="link"]')) {
        if (a.closest('[role="article"]') !== cel) continue;
        const t = (a.innerText || '').trim();
        if (t && !isBadUiText(t) && t.length <= 60) {
          author = t;
          break;
        }
      }
    }
    if (!author) {
      for (const sp of cel.querySelectorAll('span[dir="auto"]')) {
        if (sp.closest('[role="article"]') !== cel) continue;
        const t = (sp.innerText || '').trim();
        if (t && !isBadUiText(t) && t.length <= 60) {
          author = t;
          break;
        }
      }
    }

    // Comment timestamp
    let ts = 'Facebook';
    for (const a of cel.querySelectorAll('a[role="link"]')) {
      if (a.closest('[role="article"]') !== cel) continue;
      const t = (a.innerText || '').trim();
      if (/^\d+\s*(s|m|h|d|w|y|giây|phút|giờ|ngày|tuần|tháng|năm)$/i.test(t) || /^(just now|vừa xong)$/i.test(t)) {
        ts = t;
        break;
      }
    }

    // Comment body strictly from direct div[dir="auto"] nodes belonging to this comment
    const bodyParts = [];
    const seenBody = new Set();
    for (const d of cel.querySelectorAll('div[dir="auto"]')) {
      if (d.closest('[role="article"]') !== cel) continue;
      // Skip wrapper divs that contain nested div[dir="auto"] to avoid duplicate lines
      if (d.querySelector('div[dir="auto"]')) continue;
      const t = (d.innerText || '').trim();
      if (!t || t === author || isBadUiText(t)) continue;
      if (seenBody.has(t)) continue;
      seenBody.add(t);
      bodyParts.push(t);
    }
    const text = bodyParts.join('\\n').trim();

    // Comment likes (reaction badge)
    let likes = '0';
    for (const el2 of cel.querySelectorAll('[aria-label]')) {
      if (el2.closest('[role="article"]') !== cel) continue;
      const al = (el2.getAttribute('aria-label') || '').trim();
      const rm = al.match(/^([\d.,]+[KkMm]?)\s*(?:reactions?|likes?|cảm xúc|lượt thích)/i);
      if (rm) {
        likes = rm[1];
        break;
      }
    }

    const avatar = getAvatar(cel, true);
    const imgs = getRealMediaImages(cel, true);
    const vids = getVideos(cel, true);

    if (!text && !imgs.length && !vids.length) continue;
    const dedupKey = `${author}::${text.slice(0, 80)}::${imgs[0] || ''}`;
    if (seenCmt.has(dedupKey)) continue;
    seenCmt.add(dedupKey);

    comments.push({
      author: author || 'Facebook User',
      avatar,
      timestamp: ts,
      text,
      likes,
      isReply,
      imgs,
      vids,
    });
  }

  return {
    title: document.title,
    isLoginWall,
    post: {
      author: postAuthor || 'Facebook',
      avatar: postAvatar,
      timestamp: postTimestamp,
      text: postText,
      likes: postLikes,
      replies: postReplies,
      imgs: postImgs,
      vids: postVids,
    },
    comments,
  };
}"""

_FB_SEARCH_JS = """() => {
  const isLoginWall = /log in|đăng nhập/i.test(document.title) && !document.querySelector('[role="article"]');
  const articles = Array.from(document.querySelectorAll('[role="article"]')).filter((el) => {
    if (el.parentElement && el.parentElement.closest('[role="article"]')) return false;
    const aria = (el.getAttribute('aria-label') || '').toLowerCase();
    return !aria.includes('comment') && !aria.includes('bình luận') && !aria.includes('reply') && !aria.includes('phản hồi');
  });
  const posts = [];
  const seen = new Set();
  for (const el of articles) {
    const msgEl = el.querySelector('[data-ad-rendering-role="story_message"], [data-ad-preview="message"], [data-ad-comet-preview="message"]');
    const text = msgEl ? (msgEl.innerText || '').trim() : '';
    if (!text || text.length < 15) continue;
    const postLink = el.querySelector('a[href*="/posts/"], a[href*="/permalink/"], a[href*="/reel/"], a[href*="story_fbid"]');
    const url = postLink ? postLink.href : '';
    if (!url || seen.has(url)) continue;
    seen.add(url);
    let author = '';
    for (const a of el.querySelectorAll('h2 a, h3 a, h4 a, strong a')) {
      const t = (a.innerText || '').trim().split('\\n')[0].trim();
      if (t && !/online status indicator/i.test(t) && t.length <= 65) {
        author = t;
        break;
      }
    }
    const imgs = [];
    for (const im of el.querySelectorAll('img')) {
      if (im.closest('[role="article"]') !== el) continue;
      const src = (im.currentSrc || im.src || '').trim();
      if (!src.startsWith('http') || /emoji|rsrc\\.php|static\\.xx\\.fbcdn/i.test(src)) continue;
      if ((im.naturalWidth || 0) >= 110 || (im.naturalHeight || 0) >= 110) imgs.push(src);
      if (imgs.length >= 4) break;
    }
    posts.push({ author: author || 'Facebook', url, text, imgs });
  }
  return { isLoginWall, posts };
}"""


def _clean_fb_text(author: str, raw: str) -> str:
    lines = [ln.strip() for ln in (raw or "").splitlines() if ln.strip()]
    noise = re.compile(
        r"^(Online status indicator|Active|Accounts with.*|Thích|Bình luận|Chia sẻ|Phản hồi|Gửi|"
        r"Like|Comment|Share|Reply|Theo dõi|Follow|Tác giả|Author|Top fan|Fan cứng|"
        r"Xem thêm.*|See more.*|Xem \d+ phản hồi.*|View .*repl.*|Viết bình luận.*|Write a comment.*|"
        r"Bình luận liên quan nhất|Tất cả bình luận|Most relevant|All comments|"
        r"\d+\s*(phút|giờ|ngày|tuần|tháng|năm|s|m|h|d|w|y))$",
        re.I,
    )
    out = []
    for ln in lines:
        if author and ln == author and not out:
            continue
        if noise.match(ln):
            continue
        out.append(ln)
    return "\n".join(out).strip()


def scrape_facebook_url(url: str, max_comments: int = 12) -> dict[str, Any]:
    """Open a Facebook post/reel/photo URL in persistent Chrome and extract post + clean comments + media."""

    def _run(ctx) -> dict[str, Any]:
        page = ctx.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=35000)
        except Exception as exc:
            page.close()
            return {"isLoginWall": True, "error": str(exc), "post": None, "comments": []}

        page.wait_for_timeout(3500)

        # Close guest login popup modal ONLY if it is actually a login wall (never close an open post dialog!)
        try:
            closed_login = page.evaluate(
                """() => {
                  for (const dlg of Array.from(document.querySelectorAll('div[role="dialog"]'))) {
                    if (dlg.querySelector('[role="article"]')) continue;
                    const hasLogin = Boolean(dlg.querySelector('input[type="password"], input[name="email"]')) || /log in|đăng nhập/i.test(dlg.innerText || '');
                    if (!hasLogin) continue;
                    const closeBtn = dlg.querySelector('[aria-label="Close"], [aria-label="Đóng"]');
                    if (closeBtn) { closeBtn.click(); return true; }
                  }
                  return false;
                }"""
            )
            if closed_login:
                page.wait_for_timeout(500)
        except Exception:
            pass

        # Expand "See more" / "Xem thêm" inside the main post so long captions aren't truncated
        try:
            see_more = page.locator(
                '[role="article"] >> nth=0 >> [role="button"]:has-text("See more"), '
                '[role="article"] >> nth=0 >> [role="button"]:has-text("Xem thêm")'
            ).first
            if see_more.is_visible(timeout=500):
                see_more.click()
                page.wait_for_timeout(400)
        except Exception:
            pass

        # Scroll gently to hydrate the post's top comments (not too far down into unrelated feed posts)
        for _ in range(3):
            page.mouse.wheel(0, 750)
            page.wait_for_timeout(900)

        data = page.evaluate(_FB_POST_EXTRACT_JS)
        page.close()
        return data

    raw = run_with_persistent_context(_run)
    post = raw.get("post")
    raw_comments = raw.get("comments") or []

    if not post and not raw_comments:
        return {
            "platform": "facebook",
            "url": url,
            "requires_login_hint": True,
            "post_author": "Facebook",
            "post_text": "",
            "images": [],
            "videos": [],
            "comments": [],
            "message": "Facebook yêu cầu đăng nhập 1 lần qua nút '📘 Đăng nhập Facebook' ở tab Cài đặt (hoặc bài ở chế độ riêng tư).",
        }

    post_author = (post or {}).get("author") or "Facebook"
    post_text = _clean_fb_text(post_author, (post or {}).get("text", ""))
    post_imgs = ((post or {}).get("imgs") or [])[:4]
    post_vids = ((post or {}).get("vids") or [])[:2]

    comments: list[dict[str, Any]] = []
    last_root_author = post_author
    for it in raw_comments:
        c_auth = (it.get("author") or "Facebook User").strip()
        c_txt = _clean_fb_text(c_auth, it.get("text", ""))
        c_imgs = (it.get("imgs") or [])[:4]
        c_vids = (it.get("vids") or [])[:2]
        if not c_txt and not c_imgs and not c_vids:
            continue
        is_rep = bool(it.get("isReply"))
        if not is_rep:
            last_root_author = c_auth
        comments.append(
            {
                "author": c_auth,
                "avatar_url": it.get("avatar") or None,
                "timestamp": it.get("timestamp") or "Facebook",
                "text": c_txt,
                "images": c_imgs,
                "videos": c_vids,
                "likes": str(it.get("likes") or "0"),
                "replies": "0",
                "is_reply": is_rep,
                "reply_to": last_root_author if is_rep else None,
            }
        )
        if len(comments) >= max_comments:
            break

    return {
        "platform": "facebook",
        "url": url,
        "post_author": post_author,
        "post_avatar": (post or {}).get("avatar") or None,
        "post_timestamp": (post or {}).get("timestamp") or "Facebook",
        "post_text": post_text or (comments[0]["text"] if comments else ""),
        "post_likes": str((post or {}).get("likes") or "0"),
        "post_replies": str((post or {}).get("replies") or len(comments)),
        "images": post_imgs,
        "videos": post_vids,
        "comments": comments,
    }


def hunt_facebook_posts(query: str, limit: int = 6) -> dict[str, Any]:
    """Search public Facebook posts via persistent Chrome profile."""
    q = (query or "bình luận hài hước").strip()
    target = f"https://www.facebook.com/search/posts?q={quote(q)}"

    def _run(ctx) -> dict[str, Any]:
        page = ctx.new_page()
        try:
            page.goto(target, wait_until="domcontentloaded", timeout=35000)
        except Exception as exc:
            page.close()
            return {"isLoginWall": True, "error": str(exc), "posts": []}
        page.wait_for_timeout(3500)
        for _ in range(2):
            page.mouse.wheel(0, 1100)
            page.wait_for_timeout(1200)
        data = page.evaluate(_FB_SEARCH_JS)
        page.close()
        return data

    raw = run_with_persistent_context(_run)
    posts: list[dict[str, Any]] = []
    for it in raw.get("posts") or []:
        auth = it.get("author") or "Facebook"
        body = _clean_fb_text(auth, it.get("text", ""))
        purl = it.get("url") or ""
        if not body or len(body) < 15 or not purl:
            continue
        posts.append(
            {
                "url": purl,
                "platform": "facebook",
                "author": auth,
                "avatar_url": None,
                "timestamp": "Facebook",
                "post_text": body,
                "images": (it.get("imgs") or [])[:4],
                "likes_raw": "0",
                "likes_count": 0,
                "replies_raw": "0",
                "replies_count": 0,
            }
        )
        if len(posts) >= limit:
            break

    return {
        "platform": "facebook",
        "isLoginWall": bool(raw.get("isLoginWall")) and not posts,
        "posts": posts,
    }
