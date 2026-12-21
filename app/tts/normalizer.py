"""Vietnamese teencode, birth-year & social media text normalizer for natural TTS."""
from __future__ import annotations

import re

from app.tts.abbreviations import apply_abbreviations, load_abbreviations
from app.tts.brands import mask_brand_pronunciations

# Remove emoticon spam / markdown symbols that make TTS stutter
NOISE_PATTERN = re.compile(r"[:;][,']?\)+|\)+|\(+|[#@*_~`^]+|<3+|=\)\)+")
EMOJI_PATTERN = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002700-\U000027BF"
    "\U0001F1E0-\U0001F1FF"
    "\u2600-\u26FF"
    "]+",
    flags=re.UNICODE,
)

_VN_DIGITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]


def _read_vn_two_digits(num_str: str) -> str:
    """Read a 2-digit Vietnamese birth year naturally (e.g. '94'->'chín tư', '89'->'tám chín', '95'->'chín lăm', '03'->'hai ka ba')."""
    n = int(num_str)
    if n == 0:
        return "hai nghìn"
    if 1 <= n <= 9:
        return f"hai ka {_VN_DIGITS[n]}"
    if 10 <= n <= 19:
        ones = n % 10
        if ones == 0:
            return "hai ka mười"
        if ones == 5:
            return "hai ka mười lăm"
        return f"hai ka mười {_VN_DIGITS[ones]}"
    tens, ones = divmod(n, 10)
    t_word = _VN_DIGITS[tens]
    if ones == 0:
        return f"{t_word} mươi"
    if ones == 1:
        return f"{t_word} mốt"
    if ones == 4:
        return f"{t_word} tư"
    if ones == 5:
        return f"{t_word} lăm"
    return f"{t_word} {_VN_DIGITS[ones]}"


def _read_vn_four_digit_year(year_str: str) -> str:
    """Read 1950-2029 naturally in Vietnamese conversational style (e.g. 1994 -> 'một chín chín tư', 2003 -> 'hai nghìn không trăm linh ba')."""
    y = int(year_str)
    if 1950 <= y <= 1999:
        return f"một chín {_read_vn_two_digits(year_str[2:])}"
    if y == 2000:
        return "hai nghìn"
    if 2001 <= y <= 2009:
        return f"hai nghìn không trăm linh {_VN_DIGITS[y - 2000]}"
    if 2010 <= y <= 2029:
        tail = y - 2000
        if tail == 10:
            return "hai nghìn không trăm mười"
        if tail < 20:
            ones = tail - 10
            return f"hai nghìn không trăm mười {'lăm' if ones == 5 else _VN_DIGITS[ones]}"
        ones = tail % 10
        if ones == 0:
            return "hai nghìn không trăm hai mươi"
        if ones == 1:
            return "hai nghìn không trăm hai mốt"
        if ones == 4:
            return "hai nghìn không trăm hai tư"
        if ones == 5:
            return "hai nghìn không trăm hai lăm"
        return f"hai nghìn không trăm hai {_VN_DIGITS[ones]}"
    return year_str


def _expand_birth_years(text: str) -> str:
    """Convert Vietnamese birth-year shorthands (nữ-1994, sn 94, 2k3, 94er, 9x, 1989) into natural spoken Vietnamese."""
    # 1) Gender + birth year: "(nữ-1994)", "nữ - 94", "nam-2k2", "nữ 1989"
    text = re.sub(
        r"\b(nữ|nam)\s*[-–/,]\s*(19[5-9]\d|20[0-2]\d)\b",
        lambda m: f"{m.group(1)} sinh năm {_read_vn_four_digit_year(m.group(2))}",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"\b(nữ|nam)\s*[-–/,]\s*2k(\d{1,2})?\b",
        lambda m: f"{m.group(1)} sinh năm {_read_vn_two_digits(m.group(2) or '0') if (m.group(2) and int(m.group(2)) >= 1) else 'hai ka'}",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"\b(nữ|nam)\s*[-–/,]\s*([5-9]\d|0\d|1\d)\b",
        lambda m: f"{m.group(1)} sinh năm {_read_vn_two_digits(m.group(2))}",
        text,
        flags=re.IGNORECASE,
    )

    # 2) Explicit "sn" / "sinh năm" + 4-digit, 2-digit, or 2kX
    text = re.sub(
        r"\b(?:sn|sinh\s+năm)\s*(19[5-9]\d|20[0-2]\d)\b",
        lambda m: f"sinh năm {_read_vn_four_digit_year(m.group(1))}",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"\b(?:sn|sinh\s+năm)\s*2k(\d{1,2})?\b",
        lambda m: f"sinh năm {_read_vn_two_digits(m.group(1)) if (m.group(1) and int(m.group(1)) >= 1) else 'hai ka'}",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"\b(?:sn|sinh\s+năm)\s*([5-9]\d|0\d|1\d)\b",
        lambda m: f"sinh năm {_read_vn_two_digits(m.group(1))}",
        text,
        flags=re.IGNORECASE,
    )

    # 3) Kinship / relationship + 2-digit birth year ("ck 89", "vợ 94", "chị 89", "anh 92", "bé 99", "ny 98")
    text = re.sub(
        r"\b(chồng|ck|vợ|vk|anh|chị|em|bạn|bé|người\s+yêu|ny|nyc|sếp|bác|chú|cô|dì)\s+([5-9]\d)\b",
        lambda m: f"{m.group(1)} {_read_vn_two_digits(m.group(2))}",
        text,
        flags=re.IGNORECASE,
    )

    # 4) "94er", "99er", "89er", "00er", "2k3er"
    text = re.sub(
        r"\b([5-9]\d|0\d)er\b",
        lambda m: _read_vn_two_digits(m.group(1)),
        text,
        flags=re.IGNORECASE,
    )

    # 4) "2k", "2k0" .. "2k19" (handle bare "2k" too, not just 2k3!)
    def _repl_2k(m: re.Match[str]) -> str:
        suf = m.group(1)
        if not suf or suf == "0":
            return "hai ka"
        n = int(suf)
        if 1 <= n <= 9:
            return f"hai ka {_VN_DIGITS[n]}"
        if 10 <= n <= 19:
            ones = n - 10
            if ones == 0:
                return "hai ka mười"
            return f"hai ka mười {'lăm' if ones == 5 else _VN_DIGITS[ones]}"
        return f"hai ka {suf}"

    text = re.sub(r"\b2k(\d{1,2})?\b", _repl_2k, text, flags=re.IGNORECASE)

    # 5) Decade shorthand: 198x, 199x, 200x, 6x, 7x, 8x, 9x, 2x, 3x
    text = re.sub(r"\b19([5-9])x\b", lambda m: f"{_VN_DIGITS[int(m.group(1))]} ích", text, flags=re.IGNORECASE)
    text = re.sub(r"\b200x\b", "hai nghìn linh ích", text, flags=re.IGNORECASE)
    text = re.sub(r"\b([2-9])x\b", lambda m: f"{_VN_DIGITS[int(m.group(1))]} ích", text, flags=re.IGNORECASE)

    # 6) Standalone 4-digit years 1950-1999 (so TTS never drones "một nghìn chín trăm chín mươi tư")
    text = re.sub(
        r"\b(19[5-9]\d)\b",
        lambda m: _read_vn_four_digit_year(m.group(1)),
        text,
    )
    return text


_ELONGATED_ACCENT_PAIRS: list[tuple[str, str]] = [
    ("àáảãạăằắẳẵặâầấẩẫậ", "aăâ"),
    ("èéẻẽẹêềếểễệ", "eê"),
    ("ìíỉĩị", "i"),
    ("òóỏõọôồốổỗộơờớởỡợ", "oôơ"),
    ("ùúủũụưừứửữự", "uư"),
    ("ỳýỷỹỵ", "y"),
]


def _collapse_elongated_vn(text: str) -> str:
    """Normalize stretched Vietnamese social-media words ('XÊÊÊÊ HAIIIIIIII chúúúú ơiiii', 'thuaaa', 'quáaaa', 'đỉnnnnnh') for smooth TTS."""
    # 1) Any single letter repeated 3+ times -> 1 letter (except standalone 'kkk' laugh handled later)
    text = re.sub(
        r"([a-zàáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđ])\1{2,}",
        lambda m: m.group(0) if m.group(1).lower() == "k" else m.group(1),
        text,
        flags=re.IGNORECASE,
    )
    # 2) Accented Vietnamese vowel followed by 1+ copies of its base vowel ("quáaaa"->"quá", "chúuuu"->"chú", "ghêee"->"ghê")
    for accented, bases in _ELONGATED_ACCENT_PAIRS:
        text = re.sub(
            rf"([{accented}])[{bases}]+",
            r"\1",
            text,
            flags=re.IGNORECASE,
        )
        # Or base vowel repeated before its accented form ("aaá"->"á")
        text = re.sub(
            rf"[{bases}]{{2,}}([{accented}])",
            r"\1",
            text,
            flags=re.IGNORECASE,
        )
    # 3) Word-final double vowels that never occur in Vietnamese ("thuaa"->"thua", "nhaa"->"nha", "ơii"->"ơi", "đii"->"đi", "vậyy"->"vậy")
    # Deliberately excludes plain 'ee' and 'oo' to preserve English loanwords like 'free', 'coffee', 'too', 'zoo'
    text = re.sub(
        r"([aàáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệiìíỉĩịòóỏõọôồốổỗộơờớởỡợuùúủũụưừứửữựyỳýỷỹỵ])\1(?![0-9A-Za-zÀ-ỹ])",
        r"\1",
        text,
        flags=re.IGNORECASE,
    )
    return text


def _protect_story_initials(text: str) -> tuple[str, dict[str, str]]:
    """Protect uppercase single-letter story character names ('Chuyện về A ... là B') from turning into 'anh'/'bạn'/'chị'."""
    tokens: dict[str, str] = {}
    found_upper = set(re.findall(r"(?<![0-9A-Za-zÀ-ỹ])([ABC])(?![0-9A-Za-zÀ-ỹ])", text))
    # Also detect already-normalized story companions ("Bê"/"Xê") so calling normalize_for_tts twice stays 100% idempotent
    has_story_companion = bool(re.search(r"(?<![0-9A-Za-zÀ-ỹ])(?:Bê|Xê)(?![0-9A-Za-zÀ-ỹ])", text))
    # If >= 2 distinct uppercase initials (A & B) appear, or contextual name markers surround A/B/C, protect them
    multi_chars = len(found_upper) >= 2 or (bool(found_upper) and has_story_companion)
    # Spelled phonetically so Vietnamese CapCut/VieNeu TTS reads 'A', 'B', 'C' clearly as person labels
    phonetic_map = {"A": "A", "B": "Bê", "C": "Xê"}

    def _mask(ch: str) -> str:
        key = f"__STORYCHAR{ch}__"
        tokens[key] = phonetic_map[ch]
        return key

    if multi_chars:
        out = re.sub(r"(?<![0-9A-Za-zÀ-ỹ])([ABC])(?![0-9A-Za-zÀ-ỹ])", lambda m: _mask(m.group(1)), text)
    else:
        pre_re = re.compile(
            r"(\b(?:về|là|của|cho|với|gặp|hỏi|thấy|nghe|nói|nhìn|tên|cạnh|bên|xong|nên|rồi|thì|nếu|khi|lúc|tại|nhà|bạn|anh|chị|em|thằng|con|đứa)\s+)([ABC])(?![0-9A-Za-zÀ-ỹ])",
            flags=re.IGNORECASE,
        )
        post_re = re.compile(
            r"(?<![0-9A-Za-zÀ-ỹ])([ABC])(?=\s*(?:[,.;:!?]|\(?\s*(?:nữ|nam|sinh|sn|19\d\d|20\d\d)|\b(?:đi|vô|vào|ra|nói|thấy|mới|cọc|bảo|cúp|ktra|kiểm|đã|chưa|bị|lại|cũng|ko|không|đang|hỏi|nhắn|gọi|biết|bit|làm|mua|bán|ăn|ngủ|khóc|cười|chửi|bỏ|chạy|về|ở|có|là)\b))"
        )
        out = pre_re.sub(lambda m: f"{m.group(1)}{_mask(m.group(2))}", text)
        out = post_re.sub(lambda m: _mask(m.group(1)), out)
    return out, tokens


def normalize_for_tts(text: str, language: str = "vi") -> str:
    """Convert raw social media text into smooth, naturally punctuated spoken text for TTS."""
    if not text:
        return ""

    # Preserve natural breathing pauses across multi-line Threads posts BEFORE collapsing whitespace
    raw_lines = [ln.strip() for ln in str(text).splitlines() if ln.strip()]
    joined_lines: list[str] = []
    for i, ln in enumerate(raw_lines):
        if i < len(raw_lines) - 1 and not re.search(r"[.!?,;:…]$", ln):
            # Short lead-in lines get a gentle comma pause; longer sentences get a full stop
            ln = ln + (", " if len(ln) <= 28 else ". ")
        joined_lines.append(ln)
    cleaned = " ".join(joined_lines)

    cleaned = EMOJI_PATTERN.sub(" ", cleaned)
    # Strip raw @username mentions so TTS never reads gibberish handles like '@bicardooo' aloud
    cleaned = re.sub(r"@[A-Za-z0-9._]{2,}", " ", cleaned)
    cleaned = NOISE_PATTERN.sub(" ", cleaned)
    cleaned = re.sub(r"https?://\S+", " ", cleaned)

    if language == "vi":
        # Protect uppercase story characters (A, B, C) BEFORE abbreviations expand a->anh, b->bạn, c->chị
        cleaned, char_tokens = _protect_story_initials(cleaned)

        # Social math/arrow shorthands: "tim tin nhắn = cảm ơn", "A -> B", "lương + thưởng"
        cleaned = re.sub(r"\s*=>\s*|\s*->\s*|\s*→\s*", " thành ", cleaned)
        cleaned = re.sub(r"(?<=\s)=(?=\s)", "bằng", cleaned)
        cleaned = re.sub(r"(?<=\s)\+(?=\s)", "cộng", cleaned)

        # Expand birth-year shorthands FIRST (nữ-1994, sn 94, 2k3, 94er, 9x, 1989) before generic number/k rules
        cleaned = _expand_birth_years(cleaned)

        # Natural Vietnamese dates (29/11/26 -> 29 tháng 11 năm 26, 29/10 -> 29 tháng 10)
        cleaned = re.sub(
            r"\b([0-3]?\d)/([01]?\d)/(\d{2,4})\b",
            lambda m: f"{int(m.group(1))} tháng {int(m.group(2))} năm {m.group(3)}"
            if 1 <= int(m.group(1)) <= 31 and 1 <= int(m.group(2)) <= 12
            else m.group(0),
            cleaned,
        )
        cleaned = re.sub(
            r"\b([0-3]?\d)/([01]?\d)\b",
            lambda m: f"{int(m.group(1))} tháng {int(m.group(2))}"
            if 1 <= int(m.group(1)) <= 31 and 1 <= int(m.group(2)) <= 12
            else m.group(0),
            cleaned,
        )
        # Slash pronoun & popular ratio shorthands ("a/c" -> "anh chị", "24/7", "10/10")
        cleaned = re.sub(r"(?<!\w)a\s*/\s*c(?!\w)", "anh chị", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b24\s*/\s*7\b", "hai tư trên bảy", cleaned)
        cleaned = re.sub(r"\b24\s*/\s*24\b", "hai tư trên hai tư", cleaned)
        cleaned = re.sub(r"\b10\s*/\s*10\b", "mười trên mười", cleaned)
        cleaned = re.sub(r"\b100\s*/\s*10\b", "một trăm trên mười", cleaned)
        cleaned = re.sub(r"\b1000\s*/\s*10\b", "một nghìn trên mười", cleaned)
        cleaned = re.sub(r"(?<!\w)t\.\s*anh(?!\w)", "tiếng Anh", cleaned, flags=re.IGNORECASE)
        # Collapse stretched vowels & consonants ("XÊÊÊÊ HAIIIIIIII chúúúú ơiiii", "thuaaa", "quáaaa", "đỉnnnnnh")
        cleaned = _collapse_elongated_vn(cleaned)

        # Natural Vietnamese unit, time & number expansions (ordered carefully!)
        cleaned = re.sub(r"\b(\d+)\s*m2\b", r"\1 mét vuông", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(\d+)\s*m²\b", r"\1 mét vuông", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(\d+)\s*cm\b", r"\1 xăng ti mét", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(\d+)\s*km\b", r"\1 cây số", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(\d+)\s*kg\b", r"\1 cân", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(\d+)\s*g\b", r"\1 gam", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(\d)\s*m\s*(\d{2})\b", r"\1 mét \2", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(\d+)\s*m\b", r"\1 mét", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(\d+)\s*%", r"\1 phần trăm", cleaned)
        cleaned = re.sub(r"\b50\s*/\s*50\b", "năm mươi năm mươi", cleaned)
        cleaned = re.sub(r"\b(\d+)\s*k\b", r"\1 nghìn", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(\d+)\s*tr\b", r"\1 triệu", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(
            r"\b(\d+(?:[.,]\d+)?)\s*₫",
            lambda m: f"{m.group(1)} điểm" if float(m.group(1).replace(",", ".")) <= 10.0 else f"{m.group(1)} đồng",
            cleaned,
        )
        cleaned = re.sub(r"\b(\d+)\s*đ\b", r"\1 điểm", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(\d+)\s*thg\b", r"\1 tháng", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(\d+)\s*p\b", r"\1 phút", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(\d+)\s*'(?!\w)", r"\1 phút", cleaned)
        cleaned = re.sub(r"\b(\d+)\s*s\b", r"\1 giây", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\bq(\d{1,2})\b", r"quận \1", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(
            r"\b(\d{1,2})h(\d{1,2})?\b",
            lambda m: f"{m.group(1)} giờ {m.group(2)}" if m.group(2) else f"{m.group(1)} giờ",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"\b(\d{1,2})g(\d{2})\b", r"\1 giờ \2", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"(?<!\w)k{3,}(?!\w)", "ha ha", cleaned, flags=re.IGNORECASE)

        # Common Vietnamese missing-accent / fast-typing context typos
        cleaned = re.sub(
            r"\b(không|ko|k|kh|hok|hong|hông|chả|chẳng|đừng|phải|đang|đg|mới|cứ|biết|bit|muốn|dám|từng|vừa|đã|chưa|hay|nghe|nên)\s+noi\b",
            r"\1 nói",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"\b(đông|đong)\s+nghiệp\b", "đồng nghiệp", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(bây|mấy|đến|từ|tới|hồi)\s+giò\b", r"\1 giờ", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(
            r"\bdung\s+(có|nói|làm|đi|hỏi|tin|lo|nghĩ|buồn|sợ|khóc|cười|nhắn|gọi)\b",
            r"đừng \1",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(
            r"\bcung\s+(được|đc|dc|có|là|phải|không|ko|vậy|thế|thấy|biết|nên|muốn|vẫn|đang|bị|chỉ|như)\b",
            r"cũng \1",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(
            r"\bnhung\s+(mà|ko|không|vẫn|lại|tôi|tao|mình|em|anh|chị|bạn|nó|họ)\b",
            r"nhưng \1",
            cleaned,
            flags=re.IGNORECASE,
        )

        # Context-aware Vietnamese slang disambiguation BEFORE general dictionary:
        # 1) "trg" -> "trong" before locations/body/time words (e.g. "trg đầu nhảy số"), else "trường"
        cleaned = re.sub(
            r"(?<!\w)trg(?=\s+(?:đầu|lòng|bụng|nhà|phòng|lớp|tim|mắt|tay|người|lúc|khi|đời|phim|chuyện|nhóm|máy|ví|túi|này|đó|ấy|kia|đây|căn|cái|tâm|mơ|tủ|xe|quán|bệnh|một|hai|ba|vài|những|các|cuộc|buổi|giờ|ngày|tuần|tháng|năm|đám|mâm|bàn|rừng|biển|nước|đất|quần|áo|suy|tâm)\b)",
            "trong",
            cleaned,
            flags=re.IGNORECASE,
        )
        # 2) "nc" -> "nước" near drink/liquid nouns, else "nói chuyện"
        cleaned = re.sub(
            r"\b(uống|rót|đổ|cốc|ly|chai|bình|bát|tô|xô|thùng|nấu|đun|nhà|tiền|mưa|vũng|biển|sông|suối|hồ|mắt|mũi|miếng|ngụm|hớp|hết|thêm|xin|mua|bán|đất)\s+nc\b",
            r"\1 nước",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(
            r"(?<!\w)nc(?=\s+(?:ngọt|lọc|suối|sôi|ấm|lạnh|đá|mía|cam|chanh|dừa|mắm|tương|dùng|lèo|ngoài|mắt|bọt|biển|mưa|hoa|rửa|tắm|giặt|uống)\b)",
            "nước",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"(?<!\w)nc(?!\w)", "nói chuyện", cleaned, flags=re.IGNORECASE)
        # 3) "vc" -> "vợ chồng" after pair quantifiers, else "vãi chưởng"
        cleaned = re.sub(
            r"\b(hai|2|cặp|nhà|đôi|anh|chị|bố|mẹ|vợ|chồng)\s+vc\b",
            r"\1 vợ chồng",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"(?<!\w)vc(?!\w)", "vãi chưởng", cleaned, flags=re.IGNORECASE)
        # 4) Context-aware "bt" -> "biết" after verb-taking particles/subjects OR before objects ("mới bt mình kêu lộn", "t bt mà"), else "bình thường"
        cleaned = re.sub(
            r"\b(t|m|tao|mày|mình|mik|mk|tôi|em|anh|chị|bạn|nó|họ|ổng|bả|đứa|người|chỉ|không|ko|k|kh|hok|hk|hong|hông|chẳng|chả|đéo|ai|đâu|sao|mới|đã|chưa|chx|đang|đg|tự|sẽ|phải|cần|muốn|nên|có|được|đc|dc|hỏi|cho|nói|làm\s+sao)\s+bt\b",
            r"\1 biết",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(
            r"(?<!\w)bt(?=\s+(?:mình|tao|tôi|em|anh|chị|bạn|nó|họ|đâu|gì|j|sao|rồi|r|chưa|chx|hết|ngay|liền|đường|chuyện|nhau|lỗi|điều|ơn|trước|mà|thế|vậy|không|ko|k|là|rằng|được|đc|dc|tin|mặt|tên)\b)",
            "biết",
            cleaned,
            flags=re.IGNORECASE,
        )
        # 4b) Context-aware "C2" (drink "trà xanh C2" -> "xê hai") vs "c2" (school "học c2" -> "cấp hai")
        cleaned = re.sub(
            r"\b(uống|chai|mua|bán|trà|trà\s+xanh|nước|thèm|ly|cốc|lon|thùng|lốc|quán|tạp\s+hóa|lạnh|đá|chanh|đào)\s+c2\b",
            r"\1 __DRINKXEHAI__",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(
            r"(?<!\w)c2(?=\s+(?:uống|lạnh|đá|chanh|đào|mát|ngọt|hồng\s+trà|trà\s+xanh)\b)",
            "__DRINKXEHAI__",
            cleaned,
            flags=re.IGNORECASE,
        )
        # Uppercase 'C2' outside explicit school context ('học/hồi/lớp/trường/năm/từ/thời/cấp/thi/bạn/lên C2') -> drink 'xê hai'
        cleaned = re.sub(
            r"\b(học|hồi|lớp|trường|năm|từ|thời|cấp|thi|bạn|lên)\s+C2(?![0-9A-Za-zÀ-ỹ])",
            r"\1 cấp hai",
            cleaned,
        )
        cleaned = re.sub(
            r"(?<![0-9A-Za-zÀ-ỹ])C2(?![0-9A-Za-zÀ-ỹ])",
            "__DRINKXEHAI__",
            cleaned,
        )
        # 4c) Common fast-chat shorthands: "bao g"->"bao giờ", "những gi"->"những gì", "đ hiểu"->"chẳng hiểu"
        cleaned = re.sub(r"\b(bao|bây|mấy|tới|đến|từ)\s+g(?![0-9A-Za-zÀ-ỹ])", r"\1 giờ", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(những|cái|làm|có|chuyện|vụ|tội|điều|chẳng|không|ko|k)\s+gi(?![0-9A-Za-zÀ-ỹ])", r"\1 gì", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(
            r"(?<![0-9A-Za-zÀ-ỹ])đ(?=\s+(?:hiểu|biết|bt|tin|thể|chịu|quan\s+tâm|cần|thèm|muốn|có|làm|nói|được|đc|dc|sợ|care|gì|j)\b)",
            "chẳng",
            cleaned,
            flags=re.IGNORECASE,
        )
        # 5) Standalone 'h' in Vietnamese slang ("h mới phát hiện", "từ trc đến h", "h sao") -> "giờ"
        cleaned = re.sub(
            r"(?<!\w)h(?=\s+(?:mới|đã|đang|vẫn|lại|thì|là|còn|rồi|tao|tôi|em|anh|mình|sao|không|ko|k|muốn|phải|chỉ|đi|về|ăn|ngủ|chơi|có|ai|nhìn|thấy|nghe|nói|cứ|toàn|ra|vô|vào|lên|xuống|biết|bt|ngồi|đứng|nằm|làm|lm)\b)",
            "giờ",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(
            r"\b(đến|tới|từ|bây|hồi|nãy|tận|suốt|mấy)\s+h\b",
            r"\1 giờ",
            cleaned,
            flags=re.IGNORECASE,
        )
        # 6) Standalone 's' before Vietnamese predicates ("s lại ngon thế", "s không nói") -> "sao"
        cleaned = re.sub(
            r"(?<!\w)s(?=\s+(?:lại|không|ko|k|mà|vậy|thế|thế này|được|đc|dc|biết|bt|dám|nỡ|bị|phải|vẫn|còn|toàn|cứ|ra|nhỉ|ta|đây)\b)",
            "sao",
            cleaned,
            flags=re.IGNORECASE,
        )
        # Case-sensitive uppercase tech & workplace acronyms (CapCut-safe Vietnamese phonetics, avoiding Roman numerals like xi/vi/i)
        cleaned = re.sub(r"(?<!\w)CV(?!\w)", "xê vê", cleaned)
        cleaned = re.sub(r"(?<!\w)HSD(?!\w)", "hạn sử dụng", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"(?<!\w)NSX(?!\w)", "ngày sản xuất", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"(?<!\w)sốp(?!\w)", "shop", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"(?<!\w)hiu\s*hiu(?!\w)", "__HIUHIU__", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"(?<!\w)thig(?!\w)", "thì", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"(?<!\w)IT(?!\w)", "ai ti", cleaned)
        cleaned = re.sub(r"(?<!\w)AI(?!\w)", "ây ai", cleaned)
        cleaned = re.sub(r"(?<!\w)CEO(?!\w)", "sê ê âu", cleaned)
        cleaned = re.sub(r"(?<!\w)HR(?!\w)", "hát rờ", cleaned)
        cleaned = re.sub(r"(?<!\w)KPI(?!\w)", "kây pi ai", cleaned)
        # Protect global brand names & proper nouns BEFORE abbreviations (so H&M, Circle K, K-pop, D&G aren't mangled)
        # Any brand explicitly customized in user's abbreviations.json still takes priority!
        custom_abbr_keys = {
            str(r.get("source", "")).strip().lower()
            for r in load_abbreviations()
            if r.get("enabled", True)
        }
        cleaned, brand_tokens = mask_brand_pronunciations(cleaned, skip_lower=custom_abbr_keys)

        cleaned, _ = apply_abbreviations(cleaned)

        # Restore protected uppercase story character names (A, Bê, Xê), brands, drink C2, and onomatopoeia
        cleaned = cleaned.replace("__HIUHIU__", "hiu hiu")
        cleaned = cleaned.replace("__DRINKXEHAI__", "xê hai")
        for tok, val in brand_tokens.items():
            cleaned = cleaned.replace(tok, val)
        for tok, val in char_tokens.items():
            cleaned = cleaned.replace(tok, val)

    # Collapse repeated punctuation / whitespace cleanly
    cleaned = re.sub(r"\?{2,}", "?", cleaned)
    cleaned = re.sub(r"!{2,}", "!", cleaned)
    cleaned = re.sub(r"\.{3,}", "...", cleaned)
    cleaned = re.sub(r",\s*,+", ", ", cleaned)
    cleaned = re.sub(r"\s+([,.!?;:])", r"\1", cleaned)
    cleaned = re.sub(r"^[,;:\-]+\s*", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned
