"""Logical multi-layer comment & nested-reply curation engine modeled on top VN Threads channels.

Filters out:
  1. Shop ads, self-reply seeding traps (e.g., story comment + self-reply 'ghé qua thì mua...', product photos, 'máy bay gửi đi đâu'),
     affiliate/bio-link spam, betting/scam/recruiting.
  2. Reaction-only filler & off-topic noise ('má i chang', '=)))', 'cười xỉu', '@tag' only, 'gai con hả pà', 'xin info').
  3. Low-engagement nested sub-replies compared to parent likes (kept as OPTIONAL unchecked toggles so the user stays in full control).

Auto-selects:
  - High-engagement storytelling / funny / punchy top comments.
  - High-ratio nested replies (e.g., author comeback or viral ratio reply >= 8% of parent likes / >= 40 likes).
"""
from __future__ import annotations

import math
import re
from typing import Any

# ---------------- 1. AD / SHOP / AFFILIATE / SEEDING DETECTION ----------------

_HARD_AD_RE = re.compile(
    r"("
    r"https?://\S+|"
    r"\b0\d{8,10}\b|"
    r"\b(?:shopee|lazada|tiki|tiktok\s*shop|sendo)\b|"
    r"link\s*(?:ở|trong|dưới|trên)?\s*(?:bio|tiểu\s*sử|trang\s*cá\s*nhân|comment|cmt|phần\s*mô\s*tả)|"
    r"(?:bấm|nhấn|vào|xem|ghé)\s*(?:vào\s*)?(?:link|bio|giỏ\s*hàng|tiểu\s*sử|tường\s*nhà|trang\s*cá\s*nhân)|"
    r"gắn\s*giỏ|giỏ\s*hàng|"
    r"chốt\s*đơn|lên\s*đơn|đặt\s*đơn|đặt\s*hàng\s*(?:ngay|nha|nhé|tại|ib)|"
    r"free\s*ship|miễn\s*phí\s*(?:ship|vận\s*chuyển)|ship\s*(?:cod|toàn\s*quốc|hỏa\s*tốc)|"
    r"hàng\s*(?:có\s*)?sẵn|sẵn\s*hàng|nhận\s*order|order\s*hàng|"
    r"(?:ghé|qua)\s*(?:shop|tiệm|nhà\s*em|trang\s*em|tường\s*em).*?(?:mua|xem|ủng\s*hộ|đặt|order)?|"
    r"ghé\s*qua\s*(?:thì\s*)?(?:mua|ủng\s*hộ|xem\s*hàng|đặt)|"
    r"(?:mua|đặt)\s+[^\n.!?]{1,28}\s+(?:nha|nhé|đi)\s*(?:quý\s*[dv]ị|mọi\s*người|mng|mn|cả\s*nhà|các\s*bác)|"
    r"ủng\s*hộ\s*(?:shop|em|mình|nhà\s*em|tiệm)|"
    r"(?:ib|inbox|nhắn\s*tin|liên\s*hệ)\s*(?:mua|đặt|shop|em|mình|tư\s*vấn|báo\s*giá|zalo)|"
    r"(?:zalo|tele(?:gram)?)\s*[:\-]?\s*\d|"
    r"tuyển\s*(?:ctv|cộng\s*tác\s*viên|nhân\s*viên|mẫu|người\s*làm|sỉ|đại\s*lý)|"
    r"việc\s*làm\s*(?:tại\s*nhà|online|part\s*time)|kiếm\s*tiền\s*online|hoa\s*hồng\s*cao|"
    r"giá\s*(?:chỉ|ưu\s*đãi|hạt\s*dẻ|sinh\s*viên|sỉ|công\s*khai)|"
    r"(?:mã\s*)?giảm\s*giá|voucher\s*(?:giảm|free)|sale\s*\d+%|flash\s*sale|"
    r"bên\s*(?:em|mình|shop)\s*(?:có\s*bán|chuyên|nhận\s*(?:làm|đặt|order|ship))|"
    r"(?:follow|fl|tym|tim|tương\s*tác)\s*chéo|"
    r"pass\s*lại|thanh\s*lý\s*gấp|"
    r"tài\s*xỉu|cá\s*độ|cờ\s*bạc|xóc\s*đĩa|nổ\s*hũ|kubet|789bet|jun88|new88|cho\s*vay\s*lãi"
    r")",
    re.IGNORECASE,
)

# Known e-commerce / shopping domains allowed when allow_shopping=True (rewritten to "để link ở dưới bài nhé" in TTS!)
_TRUSTED_SHOP_URL_RE = re.compile(
    r"https?://\S*(?:shopee\.vn|shp\.ee|shope\.ee|lazada\.vn|lzd\.co|tiki\.vn|sendo\.vn|vt\.tiktok\.com|tiktok\.com/t)\S*",
    re.IGNORECASE,
)

# Shopping-safe mode: only hard-block non-shop spam links, phone PII, Zalo/Tele, job recruiting, link-in-bio spam & gambling.
# Allows genuine buyer questions, gift discussions, product reviews & trusted e-commerce product links (rewritten in TTS).
_SHOPPING_HARD_SPAM_RE = re.compile(
    r"("
    r"\b0\d{8,10}\b|"
    r"chốt\s*đơn\s*(?:ngay|nhanh|liền)|"
    r"(?:ib|inbox|nhắn\s*tin|liên\s*hệ)\s*(?:zalo|tele(?:gram)?|báo\s*giá)|"
    r"(?:zalo|tele(?:gram)?)\s*[:\-]?\s*\d|"
    r"tuyển\s*(?:ctv|cộng\s*tác\s*viên|nhân\s*viên|mẫu|người\s*làm|sỉ|đại\s*lý)|"
    r"việc\s*làm\s*(?:tại\s*nhà|online|part\s*time)|kiếm\s*tiền\s*online|hoa\s*hồng\s*cao|"
    r"(?:follow|fl|tym|tim|tương\s*tác)\s*chéo|"
    r"tài\s*xỉu|cá\s*độ|cờ\s*bạc|xóc\s*đĩa|nổ\s*hũ|kubet|789bet|jun88|new88|cho\s*vay\s*lãi"
    r")",
    re.IGNORECASE,
)

# Soft promo signals used ONLY when a commenter replies to THEMSELVES (the classic Threads shop seeding trick!)
_SELF_PROMO_REPLY_RE = re.compile(
    r"("
    r"(?:máy\s*(?:bay|pay|bây)|lượt\s*(?:gửi|share|chia\s*sẻ)).{0,35}(?:gửi\s*đi\s*đâu|mua|ghé|shop|ủng\s*hộ|link|bio)|"
    r"\b(?:ghé\s*qua|ghé\s*shop|ghé\s*trang|ghé\s*nhà|mua\s+ngay|mua\s+ủng\s*hộ|ủng\s*hộ\s*(?:em|shop|nhà))\b|"
    r"(?:mua|đặt|order|ship)\s+.{0,24}(?:nha|nhé|quý\s*[dv]ị|mng|mn|cả\s*nhà)|"
    r"\b(?:giỏ\s*hàng|link\s*bio|trang\s*cá\s*nhân|chốt\s*đơn|freeship|nhà\s*em\s*bán|shop\s*em|ib\s*em|nhắn\s*em)\b|"
    r"(?:cảm\s*ơn|tks)\s*(?:mọi\s*người|mng|mn|cả\s*nhà).{0,45}(?:mua|ghé|shop|ủng\s*hộ|link|bio|order)"
    r")",
    re.IGNORECASE,
)

_SHOP_HANDLE_RE = re.compile(
    r"(shop|store|nong\.?san|dac\.?san|boutique|cosmetic|official|mart|kitchen|decor|thrift|order|hang\.|tiem\.|nha\.|bakery|coffee|tea\.|beauty|spa\.|clinic|studio\.vn|review\.|deal\.|sale\.)",
    re.IGNORECASE,
)

# ---------------- 2. FILLER / REACTION-ONLY / OFF-TOPIC NOISE ----------------

_PURE_EMOJI_PUNCT_RE = re.compile(r"^[\s\W_=\)\(:;><^~*.,!?/\\|+\-]+$", re.UNICODE)
_MENTION_ONLY_RE = re.compile(
    r"^(?:(?:ê|ơi|nè|này|kìa|xem\s*nè|đọc\s*nè|giống\s*m|tag)\s*)?(?:@[A-Za-z0-9._]+\s*)+(?:(?:ơi|nè|này|kìa|đọc\s*nè|xem\s*đi|giống\s*m\s*nè|hả|k|ko|=+\)+|:+\)+)\s*)*$",
    re.IGNORECASE,
)

_FILLER_EXACT_RE = re.compile(
    r"^(?:"
    r"(?:má|trời|tr|ôi|úi|ui|đm|đcm|clm|vkl|vcl|vl|vãi|haha+|hihi+|huhu+|hehe+|kaka+|kkk+|lmao+|lol+)\s*)*"
    r"(?:"
    r"y\s*chang|i\s*chang|giống\s*(?:t|tao|tui|mình|em|mik|mk|ghê|quá|vl|vcl|vkl)|"
    r"(?:t|tao|tui|mình|em)\s*cũng\s*(?:vậy|v|z|thế|bị|giống)|"
    r"cười\s*(?:xỉu|ỉa|chết|ẻ|đau\s*bụng|sảng|muốn\s*xỉu|không\s*nhặt\s*được\s*mồm|tụt\s*quần|ngất)|"
    r"xỉu(?:\s*up\s*xỉu\s*down|\s*ngang|\s*luôn)?|chết\s*cười|mắc\s*cười(?:\s*quá|\s*ghê|\s*vl)?|"
    r"hài\s*(?:quá|vl|vcl|vkl|ghê|thật|chết|xỉu)|bcuoi(?:\s*quá|\s*qus)?|"
    r"đúng\s*(?:rồi|r|quá|ghê|thật|vậy|vl)|chuẩn(?:\s*luôn|\s*quá|\s*rồi|\s*r|\s*không\s*cần\s*chỉnh)?|"
    r"thật(?:\s*luôn|\s*sự|\s*à)?|quá\s*(?:đỉnh|đã|chuẩn|đúng|hay|cuốn)|đỉnh(?:\s*nóc|\s*quá|\s*vl)?|"
    r"hóng(?:\s*ạ|\s*với|\s*nha)?|chấm|xin\s*vía|ké|same|real|relatable|true|fact|facts|valid|"
    r"tội\s*(?:chú|cô|bác|ông|bà|anh|chị|nghiệp)?|thương\s*(?:chú|quá|ghê)?|"
    r"lạy(?:\s*luôn|\s*bà|\s*ông|\s*mấy\s*bà)?|chịu(?:\s*luôn|\s*thua|\s*rồi)?|hết\s*cứu|"
    r"ủa|hả|ê|gì\s*(?:vậy|v|z)|sao\s*(?:vậy|v|z)|cứu\s*(?:t|tui|em)|"
    r"đọc\s*(?:cmt|comment|bình\s*luận)\s*(?:mà\s*)?cười.*|"
    r"xin\s*(?:tên\s*phim|link|ảnh|ảnh\s*gốc|info|in4|nhạc|tên\s*bài\s*hát).*"
    r")"
    r"(?:\s*(?:ạ|nha|nhé|luôn|quá|ghê|á|hả|bà|pà|ông|bro|m|ơi|nè|vl|vcl|vkl|=+\)+|:+\)+|[:,;]\)+|[.!?~]+))*$",
    re.IGNORECASE,
)

# Off-topic side-chatter in nested replies (fandom/trend meta-talk that derails the main joke)
_OFFTOPIC_REPLY_RE = re.compile(
    r"(?:"
    r"\b(?:gai\s*con|fandom|đu\s*idol|ccee|trend\s*phim|tên\s*phim|xin\s*tên\s*phim|phim\s*gì\s*vậy|nhạc\s*gì\s*vậy|xin\s*ảnh|xin\s*link|xin\s*in4|xin\s*info)\b|"
    r"^(?:cảm\s*ơn|thank|tks|oke|ok|oki|ừ|uh|um|dạ|vâng)\b.{0,18}$"
    r")",
    re.IGNORECASE,
)


def parse_likes_score(val: Any) -> int:
    if isinstance(val, (int, float)):
        return max(0, int(val))
    s = str(val or "0").strip().upper().replace(",", ".").replace(" ", "")
    if not s:
        return 0
    mult = 1
    if s.endswith("K"):
        mult = 1000
        s = s[:-1]
    elif s.endswith("M"):
        mult = 1_000_000
        s = s[:-1]
    try:
        return max(0, int(float(s) * mult))
    except Exception:
        return 0


def detect_ad_or_seeding(
    text: str,
    *,
    author: str = "",
    is_reply: bool = False,
    parent_author: str = "",
    has_images: bool = False,
    allow_shopping: bool = False,
) -> tuple[bool, str]:
    """Return (is_ad, reason_vi) for shop ads, affiliate spam, and self-reply seeding traps."""
    raw = (text or "").strip()
    if not raw:
        return False, ""

    if allow_shopping:
        m_spam = _SHOPPING_HARD_SPAM_RE.search(raw)
        if m_spam:
            return True, f"Spam / SĐT / Tuyển CTV ({m_spam.group(0)[:24]})"
        # Reject unknown non-ecommerce external links, but allow trusted Shopee/Lazada/Tiki/TikTok Shop product links
        stripped_shop = _TRUSTED_SHOP_URL_RE.sub(" ", raw)
        if re.search(r"https?://\S+", stripped_shop, re.I):
            return True, "Link ngoài không phải sàn TMĐT"
        return False, ""

    m_hard = _HARD_AD_RE.search(raw)
    if m_hard:
        return True, f"Quảng cáo / Seeding ({m_hard.group(0)[:24]})"

    same_author_reply = bool(
        is_reply and author and parent_author and author.strip().lower() == parent_author.strip().lower()
    )
    if same_author_reply:
        m_self = _SELF_PROMO_REPLY_RE.search(raw)
        if m_self:
            return True, f"Tự rep bán hàng / Seeding ({m_self.group(0)[:24]})"
        # Shop account replying to its own story comment with a product photo & short callout
        if _SHOP_HANDLE_RE.search(author) and has_images and len(raw) <= 140:
            if re.search(r"\b(mua|bán|ghé|ship|hàng|shop|ủng\s*hộ|order|giá|kg|cân|hộp|túi|gói|set|combo)\b", raw, re.I):
                return True, "Shop tự rep kèm ảnh quảng cáo sản phẩm"

    return False, ""


def detect_filler_or_low_value(
    text: str,
    *,
    is_reply: bool = False,
    has_media: bool = False,
) -> tuple[bool, str]:
    """Detect reaction-only, tag-only, or off-topic filler comments that hurt video retention."""
    raw = (text or "").strip()
    if not raw:
        return (False, "") if has_media else (True, "Trống nội dung")

    # Strip emojis to inspect actual words
    clean = re.sub(
        r"[\U0001F300-\U0001FAFF\U00002700-\U000027BF\U0001F1E0-\U0001F1FF\u2600-\u26FF]+",
        " ",
        raw,
    )
    clean = re.sub(r"\s+", " ", clean).strip()

    if not clean or _PURE_EMOJI_PUNCT_RE.match(clean):
        return (False, "") if has_media else (True, "Chỉ có emoji / ký tự cười")

    if _MENTION_ONLY_RE.match(clean) and not has_media:
        return True, "Chỉ tag bạn bè"

    if not has_media and _FILLER_EXACT_RE.match(clean):
        return True, "Bình luận phản ứng ngắn / nhạt"

    if is_reply and not has_media and len(clean) <= 55 and _OFFTOPIC_REPLY_RE.search(clean):
        return True, "Phản hồi lạc đề / xã giao"

    return False, ""


def score_parent_comment(comment: dict[str, Any]) -> float:
    """Viral storytelling & comedy quality score modeled on top VN Threads Shorts channels."""
    text = str(comment.get("text") or "").strip()
    likes = parse_likes_score(comment.get("score") or comment.get("likes"))
    replies = parse_likes_score(comment.get("replies"))
    has_media = bool(comment.get("images") or comment.get("videos"))

    score = math.log10(likes + 1) * 30.0 + math.log10(replies + 1) * 6.0
    length = len(text)
    # Sweet spot for punchy spoken storytelling on TikTok/Shorts (35-260 chars)
    if 35 <= length <= 260:
        score += 14.0
    elif 18 <= length < 35:
        score += 6.0
    elif length > 420:
        score -= 8.0

    # Dialogue quotes or storytelling markers boost retention dramatically
    if re.search(r'["“”]', text):
        score += 8.0
    if re.search(r"\b(đợt\s+t|hồi\s+trước|hôm\s+qua|xong|một\s+lúc\s+sau|ai\s+ngờ|tới\s+lúc|nhớ\s+đợt|kể\s+cho)\b", text, re.I):
        score += 7.0
    if has_media:
        score += 6.0
    return round(score, 2)


def curate_threads_comments(
    comments: list[dict[str, Any]],
    *,
    post_author: str = "",
    smart_filter: bool = True,
    max_parents: int = 12,
    max_auto_replies_per_parent: int = 2,
    max_kept_replies_per_parent: int = 4,
    allow_shopping: bool = False,
) -> dict[str, Any]:
    """Organize flat scraped comments into curated parent threads with selectable nested replies.

    Returns:
      {
        "threads": [
          {
            "parent": {... parent comment with filter_tag, quality_score, ...},
            "replies": [
              {... reply with enabled=True/False, filter_tag, filter_reason, ...}
            ],
            "blocked_ads": [... filtered ad replies for transparency ...]
          },
        ],
        "flat_comments": [... flat list preserving parent->replies order with filter_tag & auto_selected ...],
        "stats": {
          "total_raw": int,
          "kept_parents": int,
          "blocked_ads_count": int,
          "filtered_low_replies_count": int,
          "auto_selected_replies_count": int,
        }
      }
    """
    # 1. Group consecutive is_reply=True children directly under their parent
    raw_groups: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for c in comments:
        item = dict(c)
        item["score"] = parse_likes_score(item.get("score") or item.get("likes"))
        if item.get("is_reply") and raw_groups:
            raw_groups[-1][1].append(item)
        else:
            item["is_reply"] = False
            raw_groups.append((item, []))

    blocked_ads_count = 0
    filtered_low_replies_count = 0
    auto_selected_replies_count = 0

    curated_threads: list[dict[str, Any]] = []
    blocked_parent_ads: list[dict[str, Any]] = []

    for parent, raw_replies in raw_groups:
        p_text = str(parent.get("text") or "").strip()
        p_author = str(parent.get("author") or "user").strip()
        p_likes = int(parent.get("score") or 0)
        p_has_media = bool(parent.get("images") or parent.get("videos"))

        is_ad_p, ad_reason_p = detect_ad_or_seeding(
            p_text,
            author=p_author,
            is_reply=False,
            has_images=bool(parent.get("images")),
            allow_shopping=allow_shopping,
        )
        if is_ad_p:
            parent["filter_tag"] = "ad"
            parent["filter_reason"] = ad_reason_p
            parent["auto_selected"] = False
            parent["quality_score"] = -100.0
            blocked_ads_count += 1
            blocked_parent_ads.append(parent)
            if smart_filter:
                continue

        is_filler_p, filler_reason_p = detect_filler_or_low_value(
            p_text,
            is_reply=False,
            has_media=p_has_media,
        )
        if is_filler_p and not is_ad_p:
            parent["filter_tag"] = "filler"
            parent["filter_reason"] = filler_reason_p
            parent["auto_selected"] = False
            parent["quality_score"] = score_parent_comment(parent) - 55.0
        elif not is_ad_p:
            parent["filter_tag"] = "featured"
            parent["filter_reason"] = "Top comment chất lượng"
            parent["auto_selected"] = True
            parent["quality_score"] = score_parent_comment(parent)

        kept_replies: list[dict[str, Any]] = []
        blocked_ad_replies: list[dict[str, Any]] = []

        # Evaluate each nested reply with ratio + author comeback + ad/filler gates
        auto_picked_for_parent = 0
        for r in raw_replies:
            r_text = str(r.get("text") or "").strip()
            r_author = str(r.get("author") or "user").strip()
            r_likes = int(r.get("score") or 0)
            r_has_media = bool(r.get("images") or r.get("videos"))
            r_is_author = bool(
                r.get("is_author") or (post_author and r_author.lower() == post_author.strip().lower())
            )
            r["is_author"] = r_is_author
            r["is_reply"] = True
            r["reply_to"] = r.get("reply_to") or p_author

            is_ad_r, ad_reason_r = detect_ad_or_seeding(
                r_text,
                author=r_author,
                is_reply=True,
                parent_author=p_author,
                has_images=bool(r.get("images")),
                allow_shopping=allow_shopping,
            )
            if is_ad_r:
                r["filter_tag"] = "ad"
                r["filter_reason"] = ad_reason_r
                r["enabled"] = False
                r["auto_selected"] = False
                blocked_ads_count += 1
                blocked_ad_replies.append(r)
                continue

            is_filler_r, filler_reason_r = detect_filler_or_low_value(
                r_text,
                is_reply=True,
                has_media=r_has_media,
            )
            if is_filler_r:
                r["filter_tag"] = "filler"
                r["filter_reason"] = filler_reason_r
                r["enabled"] = False
                r["auto_selected"] = False
                filtered_low_replies_count += 1
                if len(kept_replies) < max_kept_replies_per_parent:
                    kept_replies.append(r)
                continue

            # Viral Ratio & Author Comeback Gate (how top Threads channels decide if a sub-reply earns screen time!)
            ratio = r_likes / max(1, p_likes)
            is_viral_ratio = (r_likes >= 120) or (r_likes >= 35 and ratio >= 0.08) or (p_likes < 80 and r_likes >= 5 and ratio >= 0.25 and len(r_text) >= 14)
            is_witty_author = r_is_author and len(r_text) >= 10 and (
                r_likes >= max(10, int(p_likes * 0.02)) or p_likes < 150 or r_likes == 0 and len(r_text) >= 16
            )
            # Note: on Threads, brand-new author replies sometimes show 0/hidden likes in DOM even when hilarious (like Image 5 @justalittlecat004 -> @nabinowheree!)

            if (is_viral_ratio or is_witty_author) and auto_picked_for_parent < max_auto_replies_per_parent:
                r["filter_tag"] = "author_reply" if r_is_author else "featured"
                if r_is_author:
                    r["filter_reason"] = f"Tác giả rep cực cuốn ({r.get('likes', '0')} tim)"
                else:
                    r["filter_reason"] = f"Rep tương tác cao ({r.get('likes', '0')} tim · {int(ratio * 100)}% cmt gốc)"
                r["enabled"] = True
                r["auto_selected"] = True
                auto_picked_for_parent += 1
                auto_selected_replies_count += 1
            else:
                r["filter_tag"] = "low_engagement"
                r["filter_reason"] = f"Ít tim hơn cmt gốc ({r.get('likes', '0')} vs {parent.get('likes', '0')}) — tắt sẵn, bro có thể tự bật"
                r["enabled"] = False
                r["auto_selected"] = False
                filtered_low_replies_count += 1

            if len(kept_replies) < max_kept_replies_per_parent:
                kept_replies.append(r)

        # Put auto-enabled high-quality replies first inside each parent's reply list
        kept_replies.sort(key=lambda x: (0 if x.get("enabled") else 1, -int(x.get("score") or 0)))

        # Boost parent thread rank if it has a viral auto-selected reply (like @skunk_58 2K + @nabinowheree 2.2K!)
        peak_likes = max([p_likes] + [int(x.get("score") or 0) for x in kept_replies if x.get("enabled")])
        has_featured_reply = any(x.get("enabled") for x in kept_replies)
        thread_rank = (
            1 if parent.get("filter_tag") == "featured" else 0,
            peak_likes,
            1 if has_featured_reply else 0,
            parent.get("quality_score", 0.0),
        )
        curated_threads.append(
            {
                "parent": parent,
                "replies": kept_replies,
                "blocked_ads": blocked_ad_replies,
                "_rank": thread_rank,
            }
        )

    curated_threads.sort(key=lambda th: th["_rank"], reverse=True)

    # In smart_filter mode, prefer featured parents (keep filler parents only if fewer than 2 featured parents exist)
    featured_threads = [th for th in curated_threads if th["parent"].get("filter_tag") == "featured"]
    if smart_filter and len(featured_threads) >= 2:
        chosen = featured_threads[:max_parents]
    else:
        chosen = curated_threads[:max_parents]

    # Build clean flat list for Feed comment picker & backward compatibility
    flat_comments: list[dict[str, Any]] = []
    for th in chosen:
        th.pop("_rank", None)
        flat_comments.append(th["parent"])
        for r in th["replies"]:
            flat_comments.append(r)
        # Keep blocked ad replies at the end of non-smart mode if user explicitly wants raw view
        if not smart_filter:
            for ar in th["blocked_ads"]:
                flat_comments.append(ar)

    return {
        "threads": chosen,
        "flat_comments": flat_comments,
        "stats": {
            "total_raw": len(comments),
            "kept_parents": len(chosen),
            "blocked_ads_count": blocked_ads_count,
            "filtered_low_replies_count": filtered_low_replies_count,
            "auto_selected_replies_count": auto_selected_replies_count,
        },
    }
