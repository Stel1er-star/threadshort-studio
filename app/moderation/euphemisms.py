"""Customizable Vietnamese euphemism ('nói lái / nói tránh') dictionary for sensitive topics."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from app.config import DATA_DIR

EUPHEMISMS_PATH: Path = DATA_DIR / "euphemisms.json"

DEFAULT_EUPHEMISMS: list[dict[str, Any]] = [
    {"source": "cái lồn", "replacement": "cốn lài | cô bé", "enabled": True},
    {"source": "con cặc", "replacement": "đing đing đong đong | cậu bé", "enabled": True},
    {"source": "tinh trùng", "replacement": "trùng tình", "enabled": True},
    {"source": "lồn", "replacement": "cốn lài | cô bé", "enabled": True},
    {"source": "cặc", "replacement": "đing đing đong đong | cậu bé", "enabled": True},
    {"source": "buồi", "replacement": "cậu bé | củ cải", "enabled": True},
    {"source": "dương vật", "replacement": "cậu bé", "enabled": True},
    {"source": "âm đạo", "replacement": "cô bé", "enabled": True},
    {"source": "bộ phận sinh dục", "replacement": "vùng nhạy cảm", "enabled": True},
    {"source": "quan hệ tình dục", "replacement": "chuyện ấy", "enabled": True},
    {"source": "làm tình", "replacement": "tâm sự đêm khuya", "enabled": True},
    {"source": "mần nhau", "replacement": "tâm sự mỏng", "enabled": True},
    {"source": "địt nhau", "replacement": "xếp hình", "enabled": True},
    {"source": "đụ nhau", "replacement": "xếp hình", "enabled": True},
    {"source": "chịch", "replacement": "xếp hình", "enabled": True},
    {"source": "địt", "replacement": "đét", "enabled": True},
    {"source": "đụ", "replacement": "đậu", "enabled": True},
    {"source": "thủ dâm", "replacement": "tự xử", "enabled": True},
    {"source": "kích dục", "replacement": "nhạy cảm", "enabled": True},
    {"source": "bao cao su", "replacement": "áo mưa", "enabled": True},
    {"source": "rách bao", "replacement": "thủng áo mưa", "enabled": True},
    {"source": "dùng bao", "replacement": "mặc áo mưa", "enabled": True},
    {"source": "nứng", "replacement": "rạo rực", "enabled": True},
    {"source": "khá dâm", "replacement": "khá hư", "enabled": True},
    {"source": "dâm", "replacement": "hư hỏng", "enabled": True},
    {"source": "vú", "replacement": "vòng một", "enabled": True},
    {"source": "ngực trần", "replacement": "không áo", "enabled": True},
    {"source": "khỏa thân", "replacement": "không mảnh vải", "enabled": True},
    {"source": "gái gọi", "replacement": "chị đẹp dịch vụ", "enabled": True},
    {"source": "con đĩ", "replacement": "trà xanh", "enabled": True},
    {"source": "đĩ", "replacement": "trà xanh", "enabled": True},
    {"source": "đcm", "replacement": "định mệnh", "enabled": True},
    {"source": "đmm", "replacement": "định mệnh", "enabled": True},
    {"source": "đm", "replacement": "định mệnh", "enabled": True},
    {"source": "mẹ mày", "replacement": "mấy ông", "enabled": True},
]


def _normalize_rules(raw_rules: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(raw_rules, list):
        return [dict(r) for r in DEFAULT_EUPHEMISMS]
    seen: set[str] = set()
    for item in raw_rules:
        if not isinstance(item, dict):
            continue
        src = re.sub(r"\s+", " ", str(item.get("source", "")).strip())
        rep = re.sub(r"\s+", " ", str(item.get("replacement", "")).strip())
        if not src or not rep:
            continue
        key = src.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({"source": src, "replacement": rep, "enabled": bool(item.get("enabled", True))})
    return out


def load_euphemisms() -> list[dict[str, Any]]:
    if not EUPHEMISMS_PATH.exists():
        save_euphemisms(DEFAULT_EUPHEMISMS)
        return [dict(r) for r in DEFAULT_EUPHEMISMS]
    try:
        data = json.loads(EUPHEMISMS_PATH.read_text(encoding="utf-8"))
        rules = _normalize_rules(data)
        return rules if rules else [dict(r) for r in DEFAULT_EUPHEMISMS]
    except Exception:
        return [dict(r) for r in DEFAULT_EUPHEMISMS]


def save_euphemisms(rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized = _normalize_rules(rules)
    EUPHEMISMS_PATH.parent.mkdir(parents=True, exist_ok=True)
    EUPHEMISMS_PATH.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    return normalized


def reset_euphemisms() -> list[dict[str, Any]]:
    return save_euphemisms(DEFAULT_EUPHEMISMS)


def apply_euphemisms(
    text: str,
    rules: list[dict[str, Any]] | None = None,
) -> tuple[str, list[dict[str, str]]]:
    """Replace explicit/sensitive terms using longest-first Vietnamese-safe boundaries."""
    if not text:
        return "", []

    active = [r for r in (rules if rules is not None else load_euphemisms()) if r.get("enabled", True)]
    active.sort(key=lambda r: len(str(r.get("source", ""))), reverse=True)

    rewritten = text
    hits: list[dict[str, str]] = []
    seed_base = int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16)

    for rule in active:
        src = str(rule.get("source", "")).strip()
        rep_raw = str(rule.get("replacement", "")).strip()
        if not src or not rep_raw:
            continue

        variants = [v.strip() for v in rep_raw.split("|") if v.strip()]
        if not variants:
            continue

        parts = [re.escape(p) for p in src.split()]
        inner = r"\s+".join(parts)
        pattern = re.compile(rf"(?<![0-9A-Za-zÀ-ỹ]){inner}(?![0-9A-Za-zÀ-ỹ])", flags=re.IGNORECASE)

        occ = 0

        def _repl(match: re.Match[str], _vars=variants, _src=src) -> str:
            nonlocal occ
            chosen = _vars[(seed_base + occ) % len(_vars)]
            occ += 1
            matched_txt = match.group(0)
            if matched_txt and matched_txt[0].isupper():
                chosen = chosen[0].upper() + chosen[1:]
            hits.append({"source": _src, "matched": matched_txt, "replacement": chosen})
            return chosen

        rewritten = pattern.sub(_repl, rewritten)

    rewritten = re.sub(r"[ \t]{2,}", " ", rewritten).strip()
    return rewritten, hits
