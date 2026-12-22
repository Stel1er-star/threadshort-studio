from __future__ import annotations

import math
import re
from typing import Any

from app.moderation.comment_curator import curate_threads_comments, detect_ad_or_seeding
from app.moderation.euphemisms import apply_euphemisms

# Vietnamese-specific diacritics check
_VN_DIACRITIC_RE = re.compile(
    r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ"
    r"ÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸĐ]"
)
_VN_COMMON_WORDS_RE = re.compile(
    r"\b(không|của|những|người|được|mình|nhưng|này|vậy|với|thì|là|cũng|cho|nhiều|lắm|thật|quá|mọi)\b",
    re.I,
)

# 1. NSFW / 18+ / Sexual explicit -> auto reject
_NSFW_PATTERNS: list[str] = [
    r"\b18\+\b",
    r"trên\s*18",
    r"\bsex\b",
    r"\bhex\b",
    r"\bnsfw\b",
    r"mần\s*nhau",
    r"làm\s*tình",
    r"quan\s*hệ\s*tình\s*dục",
    r"rách\s*bao",
    r"mang\s*thai",
    r"dùng\s*bao",
    r"\bchịch\b",
    r"\bnứng\b",
    r"\bdâm\b",
    r"\bkhá\s*dâm\b",
    r"\bvú\b",
    r"\bngực\s*trần\b",
    r"\bkhỏa\s*thân\b",
    r"\bonlyfans\b",
    r"gái\s*gọi",
    r"kích\s*dục",
    r"thủ\s*dâm",
    r"\bjav\b",
    r"\bporn\b",
]

# 2. Heavy profanity vs hard-blocked policies (gambling, violence, illegal finance)
_PROFANITY_PATTERN = (r"\b(đm|đcm|đmm|địt|lồn|cặc|buồi|đụ|đĩ|con\s*đĩ|mẹ\s*mày)\b", "heavy_profanity")

_HARD_BLOCK_PATTERNS: list[tuple[str, str]] = [
    (r"(tài\s*xỉu|cá\s*độ|cờ\s*bạc|xóc\s*đĩa|nổ\s*hũ|kubet|789bet|jun88|new88)", "gambling_scam"),
    (r"(tự\s*tử|tự\s*sát|giết\s*người|hiếp\s*dâm|chém\s*nhau|bạo\s*lực\s*học\s*đường)", "violence_selfharm"),
    (r"(cho\s*vay\s*lãi|bốc\s*bát\s*họ|rửa\s*tiền)", "illegal_finance"),
]

# 3. Spam / Links / PII -> auto reject
_SPAM_PATTERNS: list[tuple[str, str]] = [
    (r"https?://\S+", "external_link"),
    (r"\b0\d{9}\b", "phone_pii"),
    (r"(link\s*(ở|trong)\s*bio|tuyển\s*ctv|ib\s*mua|nhận\s*kèo|đặt\s*đơn\s*shopee|aff\s*shopee|chốt\s*đơn)", "spam_promo"),
]

# 4. Light Gen-Z slang / mild profanity -> soften and flag needs_review in strict mode
_MILD_SLANG_MAP: list[tuple[str, str]] = [
    (r"\bvcl\b", "trời ơi"),
    (r"\bvkl\b", "trời ơi"),
    (r"\bclm\b", "trời ơi"),
    (r"\bvl\b", "quá trời"),
    (r"\bcmay\b", "tụi mày"),
    (r"\bđéo\b", "không"),
    (r"\bhãm\b", "khó chịu"),
    (r"\bngu\s*vcl\b", "ngơ ngác"),
]


def is_vietnamese_text(text: str) -> bool:
    if not text:
        return False
    if _VN_DIACRITIC_RE.search(text):
        return True
    if len(_VN_COMMON_WORDS_RE.findall(text)) >= 2:
        return True
    return False


_SHOPPING_QUERY_RE = re.compile(
    r"("
    r"giáng\s*sinh|noel|christmas|xmas|cây\s*thông|ông\s*già\s*noel|"
    r"đồ\s*tết|sắm\s*tết|quà\s*tết|áo\s*dài|bao\s*lì\s*xì|decor\s*tết|"
    r"valentine|quà\s*8/3|quà\s*20/10|quà\s*20/11|trung\s*thu|halloween|"
    r"quà\s*tặng|đổi\s*quà|gợi\s*ý\s*quà|tặng\s*quà|set\s*quà|"
    r"decor|trang\s*trí|đèn\s*ngủ|nến\s*thơm|gấu\s*bông|móc\s*khóa|"
    r"review\s*đồ|đáng\s*mua|săn\s*đồ|mua\s*đồ|đồ\s*gia\s*dụng|đồ\s*dùng|"
    r"mỹ\s*phẩm|skincare|son\s*môi|nước\s*hoa|phụ\s*kiện|túi\s*xách|giày\s*dép|quần\s*áo|áo\s*len|áo\s*khoác|"
    r"ốp\s*điện\s*thoại|bàn\s*phím|tai\s*nghe|đồ\s*chơi|đồ\s*ăn\s*vặt|bánh\s*kẹo|xốp\s*bán|shop\s*nào"
    r")",
    re.IGNORECASE,
)


def is_shopping_query(queries: list[str] | str | None) -> bool:
    """Detect whether free-form search keywords target products, gifts, decor, reviews, or seasonal shopping."""
    if not queries:
        return False
    joined = " ".join(queries) if isinstance(queries, list) else str(queries)
    return bool(_SHOPPING_QUERY_RE.search(joined))


def soften_mild_slang(text: str) -> tuple[str, list[str]]:
    cleaned = text
    matched: list[str] = []
    for pat, repl in _MILD_SLANG_MAP:
        if re.search(pat, cleaned, flags=re.I):
            matched.append(pat)
            cleaned = re.sub(pat, repl, cleaned, flags=re.I)
    return re.sub(r"\s+", " ", cleaned).strip(), matched


def moderate_text(
    text: str,
    mode: str = "strict",
    vietnamese_only: bool = True,
    is_comment: bool = False,
    has_images: bool = False,
    allow_shopping: bool = False,
) -> dict[str, Any]:
    """Classify text safety for TikTok/YouTube Shorts monetization compliance."""
    raw = (text or "").strip()
    is_relaxed_cmt = is_comment and mode in ("euphemism", "raw")
    min_len = 2 if is_relaxed_cmt else (4 if is_comment else 12)
    min_alpha = 2 if is_relaxed_cmt else (3 if is_comment else 4)

    if has_images and not raw:
        return {
            "safety_score": 92,
            "status": "approved",
            "flags": ["has_image"],
            "reason": "Bình luận đính kèm ảnh",
            "cleaned_text": "",
        }

    if not has_images and len(raw) < min_len:
        return {
            "safety_score": 25,
            "status": "rejected",
            "flags": ["too_short"],
            "reason": "Nội dung quá ngắn hoặc thiếu ngữ cảnh",
            "cleaned_text": raw,
        }

    # Check if mostly emojis/symbols (no meaningful words)
    alpha_chars = re.findall(r"[A-Za-zÀ-ỹ0-9]", raw)
    if not has_images and len(alpha_chars) < min_alpha:
        return {
            "safety_score": 25,
            "status": "rejected",
            "flags": ["low_quality"],
            "reason": "Chỉ chứa emoji hoặc ký tự vô nghĩa",
            "cleaned_text": raw,
        }

    if vietnamese_only and not has_images and not is_relaxed_cmt and not is_vietnamese_text(raw):
        return {
            "safety_score": 20,
            "status": "rejected",
            "flags": ["non_vietnamese"],
            "reason": "Không phải tiếng Việt",
            "cleaned_text": raw,
        }

    flags: list[str] = []
    reasons: list[str] = []
    low = raw.lower()

    # Hard block always applies (even in euphemism mode): gambling / violence / illegal finance / spam / PII
    for pat, label in _HARD_BLOCK_PATTERNS:
        if re.search(pat, low, flags=re.I):
            flags.append(label)
            reasons.append(f"Vi phạm chính sách ({label})")
            return {
                "safety_score": 15,
                "status": "rejected",
                "flags": flags,
                "reason": "; ".join(reasons),
                "cleaned_text": raw,
            }

    for pat, label in _SPAM_PATTERNS:
        if allow_shopping and label in ("external_link", "spam_promo"):
            # In shopping mode, trusted e-commerce links (Shopee/Lazada/Tiki/TikTok Shop) are allowed & rewritten in TTS;
            # detect_ad_or_seeding(..., allow_shopping=True) below still blocks unknown external links & hard spam!
            continue
        if re.search(pat, low, flags=re.I):
            flags.append(label)
            reasons.append(f"Spam / Link / SĐT ({label})")
            return {
                "safety_score": 20,
                "status": "rejected",
                "flags": flags,
                "reason": "; ".join(reasons),
                "cleaned_text": raw,
            }

    is_ad, ad_reason = detect_ad_or_seeding(raw, has_images=has_images, allow_shopping=allow_shopping)
    if is_ad:
        flags.append("spam_promo")
        reasons.append(ad_reason)
        return {
            "safety_score": 18,
            "status": "rejected",
            "flags": flags,
            "reason": ad_reason,
            "cleaned_text": raw,
        }

    # Raw mode: keep all non-spam/non-harmful text untouched (for manual review/picking)
    if mode == "raw":
        return {
            "safety_score": 88,
            "status": "approved",
            "flags": [],
            "reason": "Giữ nguyên (chế độ lấy tất cả)",
            "cleaned_text": raw,
        }

    # Euphemism mode: allow sensitive/18+ topics by rewriting explicit words via euphemism dictionary
    if mode == "euphemism":
        rewritten, euph_hits = apply_euphemisms(raw)
        rewritten, mild_hits = soften_mild_slang(rewritten)
        if euph_hits:
            pairs = []
            seen_pairs: set[str] = set()
            for h in euph_hits:
                tag = f"{h['matched']}→{h['replacement']}"
                if tag not in seen_pairs:
                    seen_pairs.add(tag)
                    pairs.append(tag)
            return {
                "safety_score": 86,
                "status": "approved",
                "flags": ["euphemized"] + (["mild_slang"] if mild_hits else []),
                "reason": "Đã lách nói lái (" + ", ".join(pairs[:3]) + ")",
                "cleaned_text": rewritten,
            }
        if mild_hits:
            return {
                "safety_score": 88,
                "status": "approved",
                "flags": ["mild_slang"],
                "reason": "An toàn (đã làm mềm từ lóng nhẹ)",
                "cleaned_text": rewritten,
            }
        return {
            "safety_score": 96,
            "status": "approved",
            "flags": [],
            "reason": "Sạch, an toàn chuẩn bật kiếm tiền",
            "cleaned_text": raw,
        }

    # Strict / Balanced modes: Category 1 NSFW / 18+
    for pat in _NSFW_PATTERNS:
        if re.search(pat, low, flags=re.I):
            flags.append("nsfw_18plus")
            reasons.append("Chứa nội dung 18+ / nhạy cảm")
            return {
                "safety_score": 10,
                "status": "rejected",
                "flags": flags,
                "reason": "; ".join(reasons),
                "cleaned_text": raw,
            }

    # Category 2: Heavy profanity
    prof_pat, prof_label = _PROFANITY_PATTERN
    if re.search(prof_pat, low, flags=re.I):
        flags.append(prof_label)
        reasons.append(f"Vi phạm chính sách ({prof_label})")
        return {
            "safety_score": 15,
            "status": "rejected",
            "flags": flags,
            "reason": "; ".join(reasons),
            "cleaned_text": raw,
        }

    # Category 4: Mild Gen-Z slang
    cleaned, mild_hits = soften_mild_slang(raw)
    if mild_hits:
        flags.append("mild_slang")
        if mode == "strict":
            return {
                "safety_score": 68,
                "status": "needs_review",
                "flags": flags,
                "reason": "Có từ lóng nhẹ (đã tự gợi ý làm mềm khi đọc TTS)",
                "cleaned_text": cleaned,
            }
        return {
            "safety_score": 84,
            "status": "approved",
            "flags": flags,
            "reason": "An toàn (đã làm mềm từ lóng nhẹ)",
            "cleaned_text": cleaned,
        }

    return {
        "safety_score": 96,
        "status": "approved",
        "flags": [],
        "reason": "Sạch, an toàn chuẩn bật kiếm tiền",
        "cleaned_text": raw,
    }


def filter_and_moderate_comments(
    comments: list[dict[str, Any]],
    mode: str = "strict",
    vietnamese_only: bool = True,
    post_author: str = "",
    allow_shopping: bool = False,
) -> list[dict[str, Any]]:
    """Run logical ad/filler/ratio curation + moderation while keeping nested replies glued under parents."""
    curated = curate_threads_comments(
        comments,
        post_author=post_author,
        smart_filter=False,  # Keep full list tagged so UI picker can display badges & allow manual overrides
        max_parents=24,
        max_auto_replies_per_parent=2,
        max_kept_replies_per_parent=4,
        allow_shopping=allow_shopping,
    )
    tagged_comments = curated["flat_comments"]
    out: list[dict[str, Any]] = []
    rank = {"approved": 0, "needs_review": 1, "rejected": 2}
    for c in tagged_comments:
        txt = str(c.get("text", "")).strip()
        mod = moderate_text(
            txt,
            mode=mode,
            vietnamese_only=vietnamese_only,
            is_comment=True,
            has_images=bool(c.get("images") or c.get("videos")),
            allow_shopping=allow_shopping,
        )
        enriched = dict(c)
        if c.get("filter_tag") == "ad":
            enriched["safety_score"] = 18
            enriched["moderation_status"] = "rejected"
            enriched["moderation_flags"] = list(set(mod.get("flags", []) + ["spam_promo", "ad_seeding"]))
            enriched["moderation_reason"] = c.get("filter_reason") or "Quảng cáo / Seeding"
            enriched["cleaned_text"] = mod["cleaned_text"]
        else:
            enriched["safety_score"] = mod["safety_score"]
            enriched["moderation_status"] = mod["status"]
            enriched["moderation_flags"] = mod["flags"]
            enriched["moderation_reason"] = mod["reason"]
            enriched["cleaned_text"] = mod["cleaned_text"]
        out.append(enriched)

    if mode in ("euphemism", "raw"):
        def _grp_key(grp: list[dict[str, Any]]) -> tuple[int, int]:
            all_rej = 1 if all(x["moderation_status"] == "rejected" for x in grp) else 0
            best_score = max(int(x.get("score", 0)) for x in grp)
            return (all_rej, -best_score)
    else:
        def _grp_key(grp: list[dict[str, Any]]) -> tuple[int, int]:
            best_rank = min(rank.get(x["moderation_status"], 9) for x in grp)
            best_score = max(int(x.get("score", 0)) for x in grp)
            return (best_rank, -best_score)

    # Keep nested replies (`is_reply=True`) strictly glued underneath their parent comment when sorting
    groups: list[list[dict[str, Any]]] = []
    for item in out:
        if item.get("is_reply") and groups:
            groups[-1].append(item)
        else:
            groups.append([item])
    groups.sort(key=_grp_key)
    return [c for grp in groups for c in grp]


_BORING_PROMO_RE = re.compile(
    r"\b(tuyển\s+dụng|tuyển\s+gấp|cần\s+bán|bán\s+gấp|giá\s+chỉ|mua\s+ngay|chốt\s+đơn|"
    r"khuyến\s+mãi|giảm\s+giá|flash\s+sale|tặng\s+voucher|link\s+bio|shopee|lazada|"
    r"thanh\s+lý\s+gấp|nhận\s+order|ship\s+toàn\s+quốc|tuyển\s+ctv|chứng\s+minh\s+rằng)\b",
    re.I,
)

_SHOPPING_DRY_RE = re.compile(
    r"\b(tuyển\s+dụng|tuyển\s+gấp|tuyển\s+ctv|việc\s+làm\s+tại\s+nhà|chứng\s+minh\s+rằng)\b",
    re.I,
)


def is_dry_or_promo_post(text: str, allow_shopping: bool = False) -> bool:
    """Detect job ads, sales promos, or dry math/trivia posts that make boring short videos."""
    raw = (text or "").strip()
    if not raw:
        return True
    if allow_shopping:
        if _SHOPPING_DRY_RE.search(raw):
            return True
    elif _BORING_PROMO_RE.search(raw):
        return True
    # Pure dry math/formula trivia like "Fact: 0.(9) = 1"
    if re.match(r"^\s*fact\s*:", raw, flags=re.I) and any(ch in raw for ch in ("=", "+", "÷", "√")):
        return True
    return False


def compute_viral_score(
    likes: int,
    replies: int,
    text: str,
    clean_comments: int = 0,
    niche_id: str = "",
    allow_shopping: bool = False,
) -> int:
    """Compute 0-100 viral score combining engagement, debate ratio, rage-bait & absurd-funny hooks."""
    score = 0.0
    if likes > 0:
        score += min(30.0, math.log10(likes + 1) * 8.8)
    if replies > 0:
        score += min(32.0, math.log10(replies * 3 + 1) * 11.2)

    # Comment-war / Rage-bait debate ratio boost (high replies relative to likes)
    ratio = replies / max(likes, 1) if replies > 0 else 0.0
    if replies >= 12 and ratio >= 0.10:
        boost_cap = 18.0 if niche_id == "ragebait_trend_vn" else 14.0
        score += min(boost_cap, ratio * 30.0)

    low = (text or "").lower()

    # Strong Vietnamese controversial / rage-bait triggers
    debate_hooks = [
        "nói thật",
        "đừng chửi",
        "tại sao con gái",
        "tại sao đàn ông",
        "tại sao phụ nữ",
        "có nên",
        "mọi người nghĩ sao",
        "mng nghĩ sao",
        "quan điểm",
        "tranh cãi",
        "chia tiền",
        "50/50",
        "đi date",
        "lương dưới",
        "lương 10",
        "lương 15",
        "ở rể",
        "lấy chồng",
        "đẻ con",
        "bạn thân khác giới",
        "đừng lấy",
        "đừng yêu",
        "ảo tưởng",
        "vô duyên",
        "ích kỷ",
        "tiêu chuẩn",
        "có đá được không",
        "đá được không",
        "chỉ mình tôi",
        "có ai thấy",
        "ủa sao",
        "hỏi thật",
        "?",
    ]

    # Absurd-funny / relatable storytelling / plot-twist comedy triggers
    funny_hooks = [
        "vô lý",
        "vô tri",
        "lòng đất",
        "quê muốn",
        "độn thổ",
        "cười ỉa",
        "cười xỉu",
        "dở khóc dở cười",
        "tự hủy",
        "hỏi ngu",
        "sốc ngang",
        "cạn lời",
        "không đỡ được",
        "xui tận mạng",
        "nhảm",
        "bất ổn",
        "chấm điểm",
        "góc khuất",
        "người yêu cũ",
        "chia tay",
        "bạn thân",
        "kể chuyện",
        "topic",
        "=))",
        ":))",
        "💀",
        "😭",
        "🤣",
    ]

    # Evergreen Open-Ended Prompt / Confession TOPIC boost (e.g. "TOPIC: Hãy kể 1 chuyện kinh tởm...")
    topic_prompt_hooks = [
        "topic",
        "hãy kể",
        "kể 1 chuyện",
        "kể một chuyện",
        "kể về 1 lần",
        "kể bí mật",
        "không đánh giá",
        "không phán xét",
        "k phán xét",
        "nơi thú tội",
        "thú tội",
        "kinh tởm",
        "kinh tỏm",
        "tởm nhất",
        "quê nhất",
        "quê đội quần",
        "hối hận nhất",
        "gây nghiện",
        "việc ngầu nhất",
        "câu nói ngu",
        "câu chuyện thất bại",
    ]
    t_hits = sum(1 for h in topic_prompt_hooks if h in low)

    # Seasonal / Shopping / Gift discovery hooks (high buyer intent & comment recommendations!)
    shopping_hooks = [
        "gợi ý",
        "mua ở đâu",
        "shop nào",
        "xốp",
        "đổi quà",
        "quà noel",
        "giáng sinh",
        "đồ tết",
        "sắm tết",
        "decor",
        "review",
        "đáng mua",
        "cây thông",
        "áo dài",
        "set quà",
        "ngân sách",
        "tầm giá",
        "tặng gì",
        "mua gì",
        "giới thiệu",
    ]
    s_hits = sum(1 for h in shopping_hooks if h in low)

    d_hits = sum(1 for h in debate_hooks if h in low)
    f_hits = sum(1 for h in funny_hooks if h in low)
    if allow_shopping or niche_id in ("custom_search_vn", "seasonal_noel_vn", "seasonal_tet_vn", "shopping_review_vn"):
        score += min(22.0, s_hits * 6.5 + t_hits * 4.5 + f_hits * 2.5)
    elif niche_id == "topic_confession_vn":
        score += min(24.0, t_hits * 8.0 + f_hits * 2.5)
        # Concise prompt that sparks hundreds/thousands of replies = #1 viral Short format!
        if len(text or "") <= 220 and replies >= 80:
            score += 8.0
    elif niche_id == "ragebait_trend_vn":
        score += min(18.0, d_hits * 6.0 + f_hits * 2.5)
    elif niche_id in ("absurd_funny_vn", "funny_vn"):
        score += min(18.0, f_hits * 5.5 + t_hits * 4.5 + d_hits * 3.0)
    else:
        score += min(16.0, (d_hits + f_hits + t_hits) * 4.5)

    # Ideal short-form hook length
    n = len(text or "")
    if 30 <= n <= 260:
        score += 6.0
    elif n > 260:
        score += 3.0
    elif n < 18:
        score -= 8.0

    # Penalize dry trivia / promo / sales / job ads (skip promo penalty in shopping search mode)
    if is_dry_or_promo_post(text, allow_shopping=allow_shopping):
        score -= 26.0

    # Clean verified comments boost
    score += min(10.0, clean_comments * 2.5)
    return max(0, min(100, int(round(score))))
