"""Opt-in Privacy & Name Masking helpers for Threads/Facebook/X cards and TTS.

All masking is strictly opt-in (disabled by default unless the user checks the privacy toggles).
Supports three visual styles:
  - 'blur': CSS blur filter over author name, avatar, and mentioned names in text
  - 'anonymous': replaces author with 'Người đăng ẩn danh'/'Người dùng ẩn danh' and mentions with '[đã che tên]'
  - 'stars': replaces characters with asterisks (e.g. 'khoa.nguyen' -> 'k***n', '@aann.xoxo' -> '@a***o')
"""
from __future__ import annotations

import html
import re
from typing import Iterable, Literal

from markupsafe import Markup

MaskStyle = Literal["blur", "anonymous", "stars"]

# Surnames safe for 2-word match ("Nguyễn Anh", "Trần Minh") vs ambiguous surnames needing 3+ words ("Mai Minh Anh", "Hồ Ngọc Hà")
_VN_SURNAMES_STRICT = (
    "Nguyễn", "Trần", "Phạm", "Hoàng", "Huỳnh", "Phan", "Vũ", "Võ",
    "Đặng", "Bùi", "Ngô", "Dương", "Đinh", "Đoàn", "Trịnh", "Trương",
    "Vương", "Kiều", "Lương", "Lưu", "Nghiêm", "Quách", "Phùng", "Tống", "Triệu",
)
_VN_SURNAMES_ALL = _VN_SURNAMES_STRICT + (
    "Lê", "Đỗ", "Hồ", "Lý", "Đào", "Lâm", "Mai", "Tạ", "Tô", "Cao", "Châu",
    "Chu", "Hà", "Thái", "Tăng", "Ninh", "La", "Quản", "Khổng", "Tôn",
)

# Preceding context words indicating a place/street/institution rather than a person
_NON_PERSON_PREFIX_RE = re.compile(
    r"(?:đường|phố|quận|huyện|tỉnh|phường|xã|trường|đại\s+học|bệnh\s+viện|công\s+viên|cầu|chợ|sân\s+bay|quán|nhà\s+hàng|khách\s+sạn|chung\s+cư|ngõ|hẻm)\s+$",
    flags=re.IGNORECASE,
)

# Common capitalized non-person words (brands, cities, platforms, Vietnamese sentence starters)
_NON_PERSON_WORDS = {
    "việt", "nam", "hà", "nội", "sài", "gòn", "đà", "nẵng", "huế", "hải", "phòng",
    "cần", "thơ", "nha", "trang", "đà", "lạt", "vũng", "tàu", "bắc", "trung", "tây", "đông",
    "threads", "facebook", "tiktok", "youtube", "instagram", "zalo", "messenger", "grok",
    "chatgpt", "google", "apple", "iphone", "samsung", "shopee", "lazada", "grab",
    "prada", "rolex", "dior", "gucci", "adidas", "nike", "dolce", "chanel", "hermes",
    "louis", "vuitton", "uniqlo", "zara", "starbucks", "highlands", "phúc", "long",
    "tết", "noel", "giáng", "sinh", "thứ", "tháng", "năm", "hôm", "nay", "mai", "qua",
    "mình", "bạn", "anh", "chị", "em", "tao", "mày", "tui", "tôi", "họ", "nó",
    "việc", "chuyện", "nhà", "tiền", "công", "ty", "sếp", "trường", "lớp", "học",
    "đồng", "nghiệp", "khách", "hàng", "người", "yêu", "cũ", "mới", "vợ", "chồng",
    "mẹ", "bố", "ba", "má", "ông", "bà", "cô", "chú", "bác", "thầy",
}

_AT_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_.])@[A-Za-z0-9_.]{2,32}\b")

_VN_CAP_WORD = r"[A-ZÀÁÂÃÈÉÊÌÍÒÓÔÕÙÚĂĐĨŨƠƯẠẢẤẦẨẪẬẮẰẲẴẶẸẺẼẾỀỂỄỆỈỊỌỎỐỒỔỖỘỚỜỞỠỢỤỦỨỪỬỮỰỲỴỶỸ][a-zàáâãèéêìíòóôõùúăđĩũơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]{1,14}"
_VN_FULLNAME_RE = re.compile(
    r"(?<![\w@])(?:(?:" + "|".join(_VN_SURNAMES_ALL) + r")(?:\s+" + _VN_CAP_WORD + r"){2,3}|(?:" + "|".join(_VN_SURNAMES_STRICT) + r")\s+" + _VN_CAP_WORD + r")\b"
)

_HONORIFIC_NAME_RE = re.compile(
    r"(?<![\w@])((?i:anh|chị|em|thằng|con|bé|ông|bà|cô|chú|bác|bạn|nhỏ|lão|mụ|sếp|thầy|cô\s+giáo|nyc|ny))\s+("
    + _VN_CAP_WORD
    + r"(?:\s+"
    + _VN_CAP_WORD
    + r")?)\b"
)

# Shared CSS injected into every card template that supports privacy masking
PRIVACY_MASK_CSS = """
  .name-blur {
    display: inline-block;
    filter: blur(6px);
    -webkit-filter: blur(6px);
    background: rgba(148, 163, 184, 0.24);
    border-radius: 5px;
    padding: 0 4px;
    user-select: none;
  }
  .author-blur {
    display: inline-block;
    filter: blur(7px);
    -webkit-filter: blur(7px);
    background: rgba(148, 163, 184, 0.22);
    border-radius: 6px;
    padding: 0 5px;
    user-select: none;
  }
  .avatar-blur {
    filter: blur(7px);
    -webkit-filter: blur(7px);
  }
  .name-anon {
    display: inline-block;
    padding: 0 5px;
    border-radius: 5px;
    font-weight: 700;
    background: rgba(148, 163, 184, 0.22);
  }
  .name-star {
    font-weight: 700;
    letter-spacing: 0.02em;
  }
"""


def star_mask_token(token: str) -> str:
    """Mask an author handle or name with asterisks, keeping 1st and last char when possible."""
    s = (token or "").strip()
    if not s:
        return "***"
    prefix = ""
    if s.startswith("@"):
        prefix = "@"
        s = s[1:]
    if len(s) <= 2:
        return prefix + (s[:1] + "***")
    if len(s) <= 5:
        return prefix + s[0] + "***" + s[-1]
    return prefix + s[:2] + "***" + s[-1]


def mask_author_display(
    author: str,
    hide: bool,
    style: MaskStyle = "blur",
    is_post: bool = False,
) -> dict[str, object]:
    """Return rendering metadata for an author header (display name, avatar blur/hide flags)."""
    raw = (author or "").strip() or "user_threads"
    if not hide:
        return {
            "author": raw,
            "author_blur": False,
            "avatar_blur": False,
            "avatar_anon": False,
        }
    if style == "anonymous":
        return {
            "author": "Người đăng ẩn danh" if is_post else "Người dùng ẩn danh",
            "author_blur": False,
            "avatar_blur": False,
            "avatar_anon": True,
        }
    if style == "stars":
        return {
            "author": star_mask_token(raw),
            "author_blur": False,
            "avatar_blur": True,
            "avatar_anon": False,
        }
    # Default: blur
    return {
        "author": raw,
        "author_blur": True,
        "avatar_blur": True,
        "avatar_anon": False,
    }


def _find_mention_spans(
    text: str,
    known_handles: Iterable[str] = (),
    custom_names: Iterable[str] = (),
) -> list[tuple[int, int, str]]:
    """Find non-overlapping (start, end, kind) spans of people's names/@tags in text.

    kind is 'at' for @handles, 'honorific' for honorific-prefixed names, 'name' for full/custom/known names.
    """
    if not text:
        return []

    raw_spans: list[tuple[int, int, str, int]] = []  # (start, end, kind, priority)

    # 1. Explicit user-specified custom names (highest priority)
    cleaned_custom = sorted({c.strip() for c in custom_names if c and len(c.strip()) >= 2}, key=len, reverse=True)
    for cname in cleaned_custom:
        pat = re.compile(r"(?<!\w)" + re.escape(cname) + r"(?!\w)", flags=re.IGNORECASE)
        for m in pat.finditer(text):
            raw_spans.append((m.start(), m.end(), "name", 100))

    # 2. All @username mentions (e.g. @aann.xoxo)
    for m in _AT_MENTION_RE.finditer(text):
        raw_spans.append((m.start(), m.end(), "at", 90))

    # 3. Known post/comment author handles mentioned without '@'
    for h in known_handles:
        tok = (h or "").strip().lstrip("@")
        if len(tok) < 3 or tok.lower() in _NON_PERSON_WORDS or tok.lower() in ("user_threads", "anonymous", "người dùng"):
            continue
        pat = re.compile(r"(?<!\w)" + re.escape(tok) + r"(?!\w)", flags=re.IGNORECASE)
        for m in pat.finditer(text):
            raw_spans.append((m.start(), m.end(), "name", 80))

    # 4. Full Vietnamese person names (Surname + 1..3 Title-Case words)
    for m in _VN_FULLNAME_RE.finditer(text):
        prefix_ctx = text[max(0, m.start() - 22) : m.start()]
        if _NON_PERSON_PREFIX_RE.search(prefix_ctx):
            continue
        words = m.group(0).split()
        # Require at least one non-place word after surname
        if all(w.lower() in _NON_PERSON_WORDS for w in words[1:]):
            continue
        raw_spans.append((m.start(), m.end(), "name", 70))

    # 5. Honorific + Title-Case given name (masks only the name part, preserving 'anh/chị/thằng/con...')
    for m in _HONORIFIC_NAME_RE.finditer(text):
        name_part = m.group(2)
        words = name_part.split()
        if any(w.lower() in _NON_PERSON_WORDS for w in words):
            continue
        # Only match if the name actually starts with uppercase (re.IGNORECASE applies to group 1 too!)
        if not all(w and w[0].isupper() and not w.isupper() for w in words):
            continue
        raw_spans.append((m.start(2), m.end(2), "honorific", 60))

    # Resolve overlaps: highest priority first, then longest span
    raw_spans.sort(key=lambda x: (-x[3], -(x[1] - x[0]), x[0]))
    accepted: list[tuple[int, int, str]] = []
    for st, en, kind, _ in raw_spans:
        if any(not (en <= a_st or st >= a_en) for a_st, a_en, _ in accepted):
            continue
        accepted.append((st, en, kind))
    accepted.sort(key=lambda x: x[0])
    return accepted


def mask_text_html(
    text: str,
    hide_mentions: bool,
    style: MaskStyle = "blur",
    known_handles: Iterable[str] = (),
    custom_names: Iterable[str] = (),
) -> Markup:
    """Return XSS-safe Markup with mentioned names/@tags visually masked if hide_mentions is True."""
    raw = text or ""
    if not hide_mentions or not raw:
        return Markup(html.escape(raw))

    spans = _find_mention_spans(raw, known_handles=known_handles, custom_names=custom_names)
    if not spans:
        return Markup(html.escape(raw))

    out: list[str] = []
    cursor = 0
    for st, en, kind in spans:
        if st > cursor:
            out.append(html.escape(raw[cursor:st]))
        chunk = raw[st:en]
        if style == "anonymous":
            rep = "@ẩn_danh" if kind == "at" else "[đã che tên]"
            out.append(f'<span class="name-anon">{html.escape(rep)}</span>')
        elif style == "stars":
            out.append(f'<span class="name-star">{html.escape(star_mask_token(chunk))}</span>')
        else:
            out.append(f'<span class="name-blur">{html.escape(chunk)}</span>')
        cursor = en

    if cursor < len(raw):
        out.append(html.escape(raw[cursor:]))
    return Markup("".join(out))


def mask_text_for_tts(
    text: str,
    hide_mentions: bool,
    known_handles: Iterable[str] = (),
    custom_names: Iterable[str] = (),
) -> str:
    """Cleanly replace masked names/@tags in TTS spoken text so voiceover doesn't leak them."""
    raw = text or ""
    if not hide_mentions or not raw:
        return raw

    spans = _find_mention_spans(raw, known_handles=known_handles, custom_names=custom_names)
    if not spans:
        return raw

    out: list[str] = []
    cursor = 0
    for st, en, kind in spans:
        if st > cursor:
            out.append(raw[cursor:st])
        if kind == "at":
            # Strip raw @username cleanly if at start/end, otherwise say "bạn này"
            before_empty = not raw[:st].strip()
            after_empty = not raw[en:].strip()
            out.append("" if (before_empty or after_empty) else "bạn này")
        elif kind == "honorific":
            # Preceding word is already "anh/chị/thằng/con/bạn..." -> "này" reads super naturally!
            out.append("này")
        else:
            out.append("bạn này")
        cursor = en

    if cursor < len(raw):
        out.append(raw[cursor:])
    cleaned = re.sub(r"\s{2,}", " ", "".join(out)).strip()
    return cleaned or raw
