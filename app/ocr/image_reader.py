"""Hybrid Vietnamese Image & Chat-Screenshot Reader.

Tier 1 (optional, if API key configured): Gemini Vision / OpenAI Vision — reads chat screenshots
        AND narrates non-text funny situation photos in natural Vietnamese.
Tier 2 (default, 100% free & offline, MIT + Apache-2.0): RapidOCR PP-OCRv5 DBNet Detector +
        AsterNet v1.0 MIT Vietnamese ONNX Recognizer + smart chat-bubble layout parser.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx
import numpy as np

from app.config import BASE_DIR, DATA_DIR, load_settings

OCR_CACHE_DIR = DATA_DIR / "ocr_cache"
OCR_CACHE_VERSION = "v1"

_ASTERNET_REPO = "asterxlabs/asternet-vietnamese-ocr"
_MODEL_LOCK = threading.Lock()
_DET_ENGINE: Any = None
_REC_SESSION: Any = None
_REC_INPUT_NAME: str = ""
_REC_VOCAB: list[str] = []


@dataclass
class ImageOCRResult:
    text: str = ""
    raw_lines: list[str] = field(default_factory=list)
    turns: list[dict[str, str]] = field(default_factory=list)
    is_chat: bool = False
    engine: str = "none"
    cached: bool = False


# ---- UI / Chat Chrome noise filters ----
_TIME_ONLY_RE = re.compile(
    r"^(?:\d{1,2}\s*[:.]\s*\d{2}:?(?:\s*(?:SA|CH|AM|PM|am|pm))?|\d{1,3}%?)$",
    re.IGNORECASE,
)
_DATE_STAMP_RE = re.compile(
    r"^(?:ngày\s+\d{1,2}\s+thg\s+\d{1,2}(?:,?\s*\d{4})?(?:\s+\d{1,2}:\d{2}(?:\s*(?:SA|CH|AM|PM))?)?|"
    r"(?:hôm\s+nay|hôm\s+qua|today|yesterday)(?:\s*,?\s*(?:lúc\s+)?\d{1,2}:\d{2}(?:\s*(?:SA|CH|AM|PM))?)?|"
    r"(?:t[2-7]|cn|thứ\s+[2-7]|chủ\s+nhật)\s+(?:lúc\s+)?\d{1,2}:\d{2}(?:\s*(?:SA|CH|AM|PM))?|"
    r"\d{1,2}/\d{1,2}(?:/\d{2,4})?\s+\d{1,2}:\d{2}(?:\s*(?:SA|CH|AM|PM))?)$",
    re.IGNORECASE,
)
_SYSTEM_CHROME_RE = re.compile(
    r"(?:"
    r"unread\s+messages?|"
    r"tin\s+nhắn\s+chưa\s+đọc|"
    r"type\s+a\s+message|"
    r"nhập\s+tin\s+nhắn|"
    r"nhắn\s+tin\.\.\.|"
    r"off-?work\s+auto-?reply|"
    r"vui\s+lòng\s+chờ!?\s*chúng\s+tôi\s+đang\s+kết\s+nối|"
    r"returning\s+buyers?|"
    r"preferred\+|"
    r"^\s*(?:online|offline|đã\s+đọc|đã\s+xem|đã\s+gửi|đang\s+hoạt\s+động|seen|sent|delivered|active\s+now|message\.\.\.|aa)\s*$"
    r")",
    re.IGNORECASE,
)
_TRAILING_TIME_RE = re.compile(r"\s+\d{1,2}:\d{2}(?:\s*(?:SA|CH|AM|PM|✓|✔))?\s*$", re.IGNORECASE)
_INLINE_SCROLL_ARROW_RE = re.compile(r"\s+[kK][jJ↓]\s+")


def _resolve_local_or_url(image_ref: str) -> tuple[str, Path | None]:
    """Unwrap /api/proxy-image?url=... or /assets/... into a clean URL or local file Path."""
    ref = (image_ref or "").strip()
    if not ref:
        return "", None
    if ref.startswith("/api/proxy-image"):
        parsed = urlparse(ref)
        qs = parse_qs(parsed.query)
        raw_u = (qs.get("url") or [""])[0]
        if raw_u:
            return unquote(raw_u), None
    if ref.startswith(("http://", "https://")):
        return ref, None
    if ref.startswith("/assets/"):
        p = BASE_DIR / ref.lstrip("/")
        return "", p if p.exists() else None
    p = Path(ref)
    if p.exists():
        return "", p
    p2 = BASE_DIR / ref.lstrip("/\\")
    if p2.exists():
        return "", p2
    return ref, None


async def _fetch_image_bytes(image_ref: str) -> tuple[bytes | None, str]:
    url, local_p = _resolve_local_or_url(image_ref)
    if local_p is not None and local_p.exists():
        ext = local_p.suffix.lower()
        mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
        return local_p.read_bytes(), mime
    if url.startswith(("http://", "https://")):
        try:
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as cl:
                r = await cl.get(
                    url,
                    headers={
                        "User-Agent": (
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
                        ),
                        "Referer": "https://www.threads.com/",
                    },
                )
                if r.status_code == 200 and len(r.content) > 250:
                    mime = r.headers.get("content-type", "image/jpeg").split(";")[0].strip()
                    if not mime.startswith("image/"):
                        mime = "image/jpeg"
                    return r.content, mime
        except Exception:
            return None, ""
    return None, ""


def _cache_key(img_bytes: bytes, engine_mode: str) -> str:
    h = hashlib.sha256()
    h.update(f"{OCR_CACHE_VERSION}|{engine_mode}|".encode("utf-8"))
    h.update(img_bytes)
    return h.hexdigest()[:24]


def _load_ocr_cache(key: str) -> ImageOCRResult | None:
    p = OCR_CACHE_DIR / f"{key}.json"
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return ImageOCRResult(
            text=str(d.get("text", "")),
            raw_lines=list(d.get("raw_lines") or []),
            turns=list(d.get("turns") or []),
            is_chat=bool(d.get("is_chat", False)),
            engine=str(d.get("engine", "cache")),
            cached=True,
        )
    except Exception:
        return None


def _save_ocr_cache(key: str, res: ImageOCRResult) -> None:
    try:
        OCR_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        payload = asdict(res)
        payload["cached"] = False
        (OCR_CACHE_DIR / f"{key}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


# ---- Offline RapidOCR PP-OCRv5 Det + AsterNet MIT Vietnamese ONNX ----
def _ensure_offline_models() -> tuple[Any, Any, str, list[str]]:
    global _DET_ENGINE, _REC_SESSION, _REC_INPUT_NAME, _REC_VOCAB
    if _DET_ENGINE is not None and _REC_SESSION is not None:
        return _DET_ENGINE, _REC_SESSION, _REC_INPUT_NAME, _REC_VOCAB

    with _MODEL_LOCK:
        if _DET_ENGINE is not None and _REC_SESSION is not None:
            return _DET_ENGINE, _REC_SESSION, _REC_INPUT_NAME, _REC_VOCAB

        import onnxruntime as ort
        from rapidocr import EngineType, LangDet, ModelType, OCRVersion, RapidOCR

        _DET_ENGINE = RapidOCR(
            params={
                "Det.engine_type": EngineType.ONNXRUNTIME,
                "Det.lang_type": LangDet.CH,
                "Det.ocr_version": OCRVersion.PPOCRV5,
                "Det.model_type": ModelType.MOBILE,
                "Global.use_cls": False,
                "Global.use_rec": False,
            }
        )

        model_dir = DATA_DIR / "ocr_models"
        model_dir.mkdir(parents=True, exist_ok=True)
        local_onnx = model_dir / "asternet.onnx"
        local_vocab = model_dir / "vocab.json"

        if not (local_onnx.exists() and local_onnx.stat().st_size > 1_000_000 and local_vocab.exists()):
            # Check existing HuggingFace snapshot cache read-only first, else download once directly
            hf_snap_root = Path.home() / ".cache" / "huggingface" / "hub" / "models--asterxlabs--asternet-vietnamese-ocr" / "snapshots"
            copied = False
            if hf_snap_root.exists():
                for snap in sorted(hf_snap_root.iterdir(), reverse=True):
                    if (snap / "asternet.onnx").exists() and (snap / "vocab.json").exists():
                        import shutil
                        shutil.copy2(snap / "asternet.onnx", local_onnx)
                        shutil.copy2(snap / "vocab.json", local_vocab)
                        copied = True
                        break
            if not copied:
                base_hf = f"https://huggingface.co/{_ASTERNET_REPO}/resolve/main"
                with httpx.Client(timeout=120.0, follow_redirects=True) as cl:
                    if not local_vocab.exists():
                        rv = cl.get(f"{base_hf}/vocab.json")
                        rv.raise_for_status()
                        local_vocab.write_bytes(rv.content)
                    if not (local_onnx.exists() and local_onnx.stat().st_size > 1_000_000):
                        tmp_onnx = model_dir / "asternet.onnx.part"
                        with cl.stream("GET", f"{base_hf}/asternet.onnx") as ro:
                            ro.raise_for_status()
                            with tmp_onnx.open("wb") as fh:
                                for chunk in ro.iter_bytes(65536):
                                    fh.write(chunk)
                        tmp_onnx.replace(local_onnx)

        _REC_VOCAB = json.loads(local_vocab.read_text(encoding="utf-8"))["chars"]
        _REC_SESSION = ort.InferenceSession(str(local_onnx), providers=["CPUExecutionProvider"])
        _REC_INPUT_NAME = _REC_SESSION.get_inputs()[0].name
        return _DET_ENGINE, _REC_SESSION, _REC_INPUT_NAME, _REC_VOCAB


def _auto_polarity(rgb: np.ndarray) -> np.ndarray:
    """Invert white-on-dark / white-on-blue / white-on-purple chat bubbles so AsterNet reads them cleanly."""
    import cv2

    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    border = np.concatenate([gray[0, :], gray[-1, :], gray[:, 0], gray[:, -1]])
    center = gray[max(0, h // 6) : max(1, h - h // 6), max(0, w // 12) : max(1, w - w // 12)]
    if center.size == 0:
        center = gray
    b_med = float(np.median(border))
    d_bright = float(np.percentile(center, 90)) - b_med
    d_dark = b_med - float(np.percentile(center, 10))
    if d_bright > d_dark and d_bright > 20.0:
        return (255 - rgb).astype(np.uint8)
    return rgb


def _prep_asternet(rgb: np.ndarray) -> np.ndarray:
    import cv2

    rgb = _auto_polarity(rgb)
    h, w = rgb.shape[:2]
    tw = max(32, min(1400, int(round(32.0 * w / max(1, h)))))
    interp = cv2.INTER_AREA if h > 32 else cv2.INTER_CUBIC
    resized = cv2.resize(rgb, (tw, 32), interpolation=interp)
    x = resized.astype(np.float32) / 255.0
    return x.transpose(2, 0, 1)[None]


def _decode_asternet(logits: np.ndarray, vocab: list[str]) -> tuple[str, float]:
    if logits.ndim == 3:
        logits = logits[:, 0, :] if logits.shape[1] == 1 else logits[0]
    e = np.exp(logits - logits.max(-1, keepdims=True))
    probs = e / e.sum(-1, keepdims=True)
    ids = probs.argmax(-1)
    conf = probs.max(-1)
    out: list[str] = []
    confs: list[float] = []
    prev = -1
    for idx, c in zip(ids.tolist(), conf.tolist()):
        if idx != prev and idx != 0 and idx < len(vocab):
            out.append(vocab[idx])
            confs.append(c)
        prev = idx
    return "".join(out).strip(), (float(np.mean(confs)) if confs else 0.0)


def _merge_same_line_boxes(raw_boxes: list[tuple[int, int, int, int]]) -> list[tuple[int, int, int, int]]:
    if not raw_boxes:
        return []
    boxes = sorted(raw_boxes, key=lambda b: ((b[1] + b[3]) / 2.0, b[0]))
    merged: list[list[int]] = []
    for x1, y1, x2, y2 in boxes:
        yc = (y1 + y2) / 2.0
        bh = max(1, y2 - y1)
        placed = False
        for m in merged:
            myc = (m[1] + m[3]) / 2.0
            mh = max(1, m[3] - m[1])
            avg_h = (bh + mh) / 2.0
            if abs(yc - myc) <= 0.45 * avg_h and x1 <= m[2] + 1.6 * avg_h and x2 >= m[0] - 1.6 * avg_h:
                m[0] = min(m[0], x1)
                m[1] = min(m[1], y1)
                m[2] = max(m[2], x2)
                m[3] = max(m[3], y2)
                placed = True
                break
        if not placed:
            merged.append([x1, y1, x2, y2])
    return [(m[0], m[1], m[2], m[3]) for m in sorted(merged, key=lambda r: (r[1], r[0]))]


def _polish_ocr_line(txt: str) -> str:
    """Fix minor spacing/timestamp/OCR glitches on Vietnamese chat lines."""
    s = _TRAILING_TIME_RE.sub("", txt).strip()
    s = _INLINE_SCROLL_ARROW_RE.sub(" ", s)
    # Fix missing space right after standalone slang letters fused to next word ("SLẠI", "Tđang", "Tkể", "tchịum")
    s = re.sub(r"\bSLẠI\b", "S LẠI", s)
    s = re.sub(r"\b([Tt])(đang|kể|chịu|rep|hỏi|nói|mua|bảo|làm|đi|thấy)\b", r"\1 \2", s)
    s = re.sub(r"\b([Ee])mơi\b", r"\1m ơi", s)
    s = re.sub(r"\b(Ê)mơi\b", r"\1 mày ơi", s)
    s = re.sub(r"\blỗi([a-zA-ZÀ-ỹ]{3,})\b", r"lỗi \1", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def _classify_side(x1: int, x2: int, w_img: int) -> str:
    lx = x1 / max(1, w_img)
    rx = x2 / max(1, w_img)
    cx = (lx + rx) / 2.0
    if lx >= 0.16 and rx >= 0.80:
        return "right"
    if lx <= 0.22 and rx <= 0.85:
        return "left"
    if cx >= 0.57:
        return "right"
    if cx <= 0.43:
        return "left"
    return "center"


def _parse_chat_layout(
    detections: list[tuple[int, int, int, int, float, str]],
    w_img: int,
    h_img: int,
) -> ImageOCRResult:
    """Filter UI chrome/timestamps/auto-reply noise and assemble clean chat bubbles & speaker turns."""
    if not detections:
        return ImageOCRResult(engine="asternet_offline")

    # Detect whether screenshot is a full-screen phone capture with top-left status bar clock (e.g. 11:18 on iPhone)
    is_tall_phone = (h_img / max(1, w_img)) >= 1.65
    has_status_bar = is_tall_phone and any(
        (y1 / max(1, h_img)) < 0.065
        and (x1 / max(1, w_img)) < 0.25
        and (x2 / max(1, w_img)) < 0.42
        and _TIME_ONLY_RE.match(txt.strip())
        for x1, y1, x2, y2, cf, txt in detections
    )

    # Detect "Off-work Auto-Reply" banner y-position so we drop the auto-reply bubble right above it
    auto_reply_ys = [
        y1
        for x1, y1, x2, y2, cf, txt in detections
        if re.search(r"off-?work\s+auto-?reply", txt, re.IGNORECASE)
    ]

    kept: list[dict[str, Any]] = []
    for x1, y1, x2, y2, cf, raw_txt in detections:
        txt = _polish_ocr_line(raw_txt)
        if not txt:
            continue
        # Drop low-confidence photo/product-label noise
        if cf < 0.72:
            continue
        # Drop tiny 1-char artifacts unless meaningful Vietnamese word/interjection
        alnum = re.sub(r"[^0-9A-Za-zÀ-ỹ]", "", txt)
        if len(alnum) == 0:
            continue
        if len(alnum) == 1 and alnum.lower() not in ("ê", "ơ", "à", "ừ", "ờ", "ạ", "a", "b", "c"):
            continue
        # Drop phone status bar & top app header bar (contact/shop name + Online + badges)
        y_frac = y1 / max(1, h_img)
        if y_frac < 0.06 and _TIME_ONLY_RE.match(txt):
            continue
        if has_status_bar and y_frac < 0.135:
            continue
        # Drop bottom input bar ("Type a message...", "Nhắn tin...")
        if y_frac > 0.88 and _SYSTEM_CHROME_RE.search(txt):
            continue
        # Drop standalone timestamps / date dividers / system chrome banners
        if _TIME_ONLY_RE.match(txt) or _DATE_STAMP_RE.match(txt) or _SYSTEM_CHROME_RE.search(txt):
            continue
        # Drop lines belonging to an Off-work Auto-Reply bubble immediately above that label
        if any(0 < (ay - y2) < max(180, int(h_img * 0.12)) and x1 < w_img * 0.25 for ay in auto_reply_ys):
            continue

        kept.append(
            {
                "x1": x1,
                "y1": y1,
                "x2": x2,
                "y2": y2,
                "h": max(12, y2 - y1),
                "side": _classify_side(x1, x2, w_img),
                "text": txt,
            }
        )

    if not kept:
        return ImageOCRResult(engine="asternet_offline")

    # Group consecutive wrapped lines into bubbles / turns
    bubbles: list[dict[str, Any]] = []
    for item in kept:
        if not bubbles:
            bubbles.append(
                {
                    "side": item["side"],
                    "x1": item["x1"],
                    "x2": item["x2"],
                    "y1": item["y1"],
                    "y2": item["y2"],
                    "avg_h": float(item["h"]),
                    "lines": [item["text"]],
                }
            )
            continue

        prev = bubbles[-1]
        gap_y = item["y1"] - prev["y2"]
        ref_h = max(prev["avg_h"], float(item["h"]))
        same_left_indent = abs(item["x1"] - prev["x1"]) <= max(28, int(0.045 * w_img))
        same_side = same_left_indent or item["side"] == prev["side"] or (prev["side"] == "center" and gap_y <= 0.75 * ref_h)
        # Wrapped line inside the same bubble: small vertical gap & same left margin or same side
        if same_side and gap_y <= 0.52 * ref_h:
            prev["lines"].append(item["text"])
            prev["y2"] = max(prev["y2"], item["y2"])
            prev["x1"] = min(prev["x1"], item["x1"])
            prev["x2"] = max(prev["x2"], item["x2"])
            prev["avg_h"] = (prev["avg_h"] + float(item["h"])) / 2.0
        else:
            bubbles.append(
                {
                    "side": item["side"],
                    "x1": item["x1"],
                    "x2": item["x2"],
                    "y1": item["y1"],
                    "y2": item["y2"],
                    "avg_h": float(item["h"]),
                    "lines": [item["text"]],
                }
            )

    # Merge consecutive short bubbles from the SAME speaker side into one speaking turn
    turns: list[dict[str, str]] = []
    for b in bubbles:
        b_text = " ".join(b["lines"]).strip()
        b_text = re.sub(r"\s{2,}", " ", b_text)
        if not b_text:
            continue
        if turns and turns[-1]["side"] == b["side"] and (b["y1"] - turns[-1]["_y2"]) <= max(260, int(h_img * 0.16)):
            prev_t = turns[-1]["text"]
            sep = " " if re.search(r"[.!?,;:…]$", prev_t) else ". "
            turns[-1]["text"] = f"{prev_t}{sep}{b_text}"
            turns[-1]["_y2"] = b["y2"]
        else:
            turns.append({"side": b["side"], "text": b_text, "_y2": b["y2"]})

    sides_present = {t["side"] for t in turns if t["side"] in ("left", "right")}
    is_chat = len(sides_present) >= 2 or (len(turns) >= 2 and any(
        re.search(r"\b(?:shop|sốp|dạ|vâng|ạ|a/c|anh chị)\b", t["text"], re.IGNORECASE) for t in turns
    ))

    clean_turns = [{"side": t["side"], "text": t["text"]} for t in turns]
    # Join turns with newlines so TTS pauses cleanly between each speaker/bubble
    formatted_lines: list[str] = []
    for t in clean_turns:
        line = t["text"].strip()
        if line:
            formatted_lines.append(line)

    final_text = "\n".join(formatted_lines).strip()
    return ImageOCRResult(
        text=final_text,
        raw_lines=[k["text"] for k in kept],
        turns=clean_turns,
        is_chat=is_chat,
        engine="asternet_offline",
    )


def _run_offline_ocr_sync(img_bytes: bytes) -> ImageOCRResult:
    import cv2

    arr = np.frombuffer(img_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None or bgr.size == 0:
        return ImageOCRResult(engine="asternet_offline")

    h_img, w_img = bgr.shape[:2]
    det_engine, rec_sess, inp_name, vocab = _ensure_offline_models()
    det = det_engine(bgr)
    if not det or det.boxes is None or len(det.boxes) == 0:
        return ImageOCRResult(engine="asternet_offline")

    raw_boxes: list[tuple[int, int, int, int]] = []
    for box in det.boxes:
        xs = [int(p[0]) for p in box]
        ys = [int(p[1]) for p in box]
        raw_boxes.append((max(0, min(xs)), max(0, min(ys)), min(w_img, max(xs)), min(h_img, max(ys))))

    merged_boxes = _merge_same_line_boxes(raw_boxes)
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

    detections: list[tuple[int, int, int, int, float, str]] = []
    for x1, y1, x2, y2 in merged_boxes:
        pad_x = max(3, int((y2 - y1) * 0.12))
        pad_y = max(2, int((y2 - y1) * 0.10))
        cx1, cy1 = max(0, x1 - pad_x), max(0, y1 - pad_y)
        cx2, cy2 = min(w_img, x2 + pad_x), min(h_img, y2 + pad_y)
        if cx2 - cx1 < 6 or cy2 - cy1 < 6:
            continue
        crop = rgb[cy1:cy2, cx1:cx2]
        logits = rec_sess.run(None, {inp_name: _prep_asternet(crop)})[0]
        txt, cf = _decode_asternet(logits, vocab)
        if txt:
            detections.append((x1, y1, x2, y2, cf, txt))

    return _parse_chat_layout(detections, w_img, h_img)


# ---- Cloud Vision Tier (optional when user configured Gemini / OpenAI API key) ----
_VISION_PROMPT = (
    "Bạn là biên tập viên dựng video ngắn Threads tiếng Việt. Hãy đọc ảnh đính kèm này để tạo lời đọc thuyết minh tự nhiên:\n"
    "1. Nếu ảnh là ảnh chụp đoạn chat tin nhắn (Shopee, Messenger, Zalo, Instagram, SMS) hoặc ảnh chứa chữ / bài đăng:\n"
    "   - Chép LẠI CHÍNH XÁC toàn bộ nội dung tin nhắn / chữ chính theo đúng thứ tự từ trên xuống dưới.\n"
    "   - BỎ QUA chữ giao diện thừa: giờ điện thoại (11:18), pin, tên shop ở thanh tiêu đề, Online, Unread Messages, Off-work Auto-Reply, Đã xem, Type a message, giờ gửi nhỏ (17:08).\n"
    "   - Mỗi lượt người nói / bóng chat đổi bên thì xuống dòng riêng để giọng đọc ngắt nhịp rõ ràng.\n"
    "2. Nếu ảnh KHÔNG có chữ (hoặc chỉ là ảnh chụp tình huống hài hước / meme):\n"
    "   - Mô tả thật ngắn gọn, hài hước tình huống trong ảnh bằng 1–2 câu tiếng Việt tự nhiên.\n"
    "Chỉ trả về phần lời đọc sạch, KHÔNG giải thích thêm, KHÔNG markdown."
)


async def _run_gemini_vision(img_bytes: bytes, mime: str, api_key: str, model: str) -> ImageOCRResult | None:
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": _VISION_PROMPT},
                        {"inlineData": {"mimeType": mime or "image/jpeg", "data": base64.b64encode(img_bytes).decode("ascii")}},
                    ]
                }
            ]
        }
        async with httpx.AsyncClient(timeout=22.0) as cl:
            resp = await cl.post(url, json=payload)
            if resp.status_code == 200:
                txt = str(resp.json()["candidates"][0]["content"]["parts"][0].get("text", "")).strip()
                txt = re.sub(r"^```[^\n]*\n|\n```$", "", txt).strip()
                if txt:
                    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
                    return ImageOCRResult(
                        text="\n".join(lines),
                        raw_lines=lines,
                        turns=[{"side": "unknown", "text": ln} for ln in lines],
                        is_chat=len(lines) >= 2,
                        engine="gemini_vision",
                    )
    except Exception:
        pass
    return None


async def _run_openai_vision(
    img_bytes: bytes, mime: str, api_key: str, base_url: str, model: str
) -> ImageOCRResult | None:
    try:
        b64 = base64.b64encode(img_bytes).decode("ascii")
        data_uri = f"data:{mime or 'image/jpeg'};base64,{b64}"
        url = base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": model or "gpt-4o-mini",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": _VISION_PROMPT},
                        {"type": "image_url", "image_url": {"url": data_uri}},
                    ],
                }
            ],
            "max_tokens": 500,
        }
        async with httpx.AsyncClient(timeout=22.0) as cl:
            resp = await cl.post(url, json=payload, headers={"Authorization": f"Bearer {api_key}"})
            if resp.status_code == 200:
                txt = str(resp.json()["choices"][0]["message"]["content"] or "").strip()
                if txt:
                    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
                    return ImageOCRResult(
                        text="\n".join(lines),
                        raw_lines=lines,
                        turns=[{"side": "unknown", "text": ln} for ln in lines],
                        is_chat=len(lines) >= 2,
                        engine="openai_vision",
                    )
    except Exception:
        pass
    return None


async def read_image_text(image_ref: str, prefer_vision: bool = True) -> ImageOCRResult:
    """Extract clean Vietnamese spoken text from a chat screenshot or image post.

    Uses Gemini/OpenAI Vision if an API key is configured; otherwise runs 100% free offline
    RapidOCR PP-OCRv5 + AsterNet MIT Vietnamese ONNX (~1s/image, disk-cached).
    """
    img_bytes, mime = await _fetch_image_bytes(image_ref)
    if not img_bytes:
        return ImageOCRResult(engine="none")

    settings = load_settings()
    ai_provider = str(settings.get("ai_provider", "gemini")).strip().lower()
    gemini_key = str(settings.get("gemini_api_key", "")).strip()
    openai_key = str(settings.get("openai_api_key", "")).strip()

    use_gemini = prefer_vision and bool(gemini_key) and ai_provider == "gemini"
    use_openai = prefer_vision and bool(openai_key) and (ai_provider == "openai" or not use_gemini)
    engine_mode = "gemini_vision" if use_gemini else ("openai_vision" if use_openai else "asternet_offline")

    ck = _cache_key(img_bytes, engine_mode)
    cached = _load_ocr_cache(ck)
    if cached is not None:
        return cached

    res: ImageOCRResult | None = None
    if use_gemini:
        res = await _run_gemini_vision(img_bytes, mime, gemini_key, settings.get("gemini_model", "gemini-2.5-flash"))
    elif use_openai:
        res = await _run_openai_vision(
            img_bytes,
            mime,
            openai_key,
            settings.get("openai_base_url", "https://api.openai.com/v1"),
            settings.get("openai_model", "gpt-4o-mini"),
        )

    if res is None or not res.text.strip():
        # Always fall back to 100% offline AsterNet MIT Vietnamese OCR
        off_ck = _cache_key(img_bytes, "asternet_offline")
        off_cached = _load_ocr_cache(off_ck)
        if off_cached is not None:
            return off_cached
        res = await asyncio.to_thread(_run_offline_ocr_sync, img_bytes)
        if res.text.strip():
            _save_ocr_cache(off_ck, res)
        return res

    _save_ocr_cache(ck, res)
    return res


async def read_images_text(image_refs: list[str], max_images: int = 3, prefer_vision: bool = True) -> ImageOCRResult:
    """Read up to max_images attached to a single post/comment and combine cleanly."""
    refs = [u for u in (image_refs or []) if str(u).strip()][:max_images]
    if not refs:
        return ImageOCRResult(engine="none")

    parts: list[str] = []
    all_raw: list[str] = []
    all_turns: list[dict[str, str]] = []
    is_chat = False
    engine_used = "none"

    for ref in refs:
        r = await read_image_text(ref, prefer_vision=prefer_vision)
        if r.text.strip():
            parts.append(r.text.strip())
            all_raw.extend(r.raw_lines)
            all_turns.extend(r.turns)
            is_chat = is_chat or r.is_chat
            engine_used = r.engine

    return ImageOCRResult(
        text="\n".join(parts).strip(),
        raw_lines=all_raw,
        turns=all_turns,
        is_chat=is_chat,
        engine=engine_used,
    )


def should_auto_ocr(caption_text: str, images: list[str]) -> bool:
    """True when a post/comment has images and relies on them to tell the story or chat."""
    if not images:
        return False
    clean = re.sub(r"@[A-Za-z0-9._]{2,}", "", caption_text or "")
    clean = re.sub(r"[:;)\(\s.…,!?~]+", " ", clean).strip()
    # Empty, short caption (<= 145 chars), or explicit lead-in ("T trước:", "Xem ảnh:", "Đọc tin nhắn:")
    if len(clean) <= 145:
        return True
    if re.search(r"(?:trước|ảnh|tin nhắn|chat|đây|nè|nha)\s*[:：]\s*$", (caption_text or "").strip(), re.IGNORECASE):
        return True
    return False


def combine_caption_and_ocr(caption_text: str, ocr_text: str) -> str:
    """Combine a post/comment's caption with OCR text cleanly without duplication or junk punctuation."""
    ocr = (ocr_text or "").strip()
    cap = (caption_text or "").strip()
    if not ocr:
        return cap

    # Strip @mentions and bare punctuation when deciding if caption actually has spoken content
    cap_speakable = re.sub(r"@[A-Za-z0-9._]{2,}", "", cap)
    cap_speakable = re.sub(r"[^0-9A-Za-zÀ-ỹ]+", " ", cap_speakable).strip()
    if not cap_speakable:
        return ocr

    # Avoid double-appending if OCR content is already present inside caption/spoken_text
    ocr_words = [w.lower() for w in re.findall(r"[0-9A-Za-zÀ-ỹ]{2,}", ocr)]
    cap_low = cap.lower()
    if ocr_words:
        overlap = sum(1 for w in ocr_words if w in cap_low) / len(ocr_words)
        if overlap >= 0.72:
            return cap

    if re.search(r"[.!?:…]$", cap):
        return f"{cap}\n{ocr}"
    return f"{cap}.\n{ocr}"
