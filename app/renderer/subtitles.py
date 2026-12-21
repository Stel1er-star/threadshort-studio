from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.models import SubtitleStyle
from app.tts.providers import WordTiming


@dataclass
class TimedWordChunk:
    words: list[WordTiming]
    offset_sec: float
    margin_v: int = 360


def _fmt_ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    cs_total = int(round(seconds * 100))
    cs = cs_total % 100
    s_total = cs_total // 100
    s = s_total % 60
    m_total = s_total // 60
    m = m_total % 60
    h = m_total // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape_ass(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _chunk_words(words: list[WordTiming], max_words: int = 4) -> list[list[WordTiming]]:
    """Group words into natural subtitle phrases breaking on punctuation AND real speech pauses."""
    chunks: list[list[WordTiming]] = []
    cur: list[WordTiming] = []
    n = len(words)
    for i, w in enumerate(words):
        cur.append(w)
        ends_sentence = w.text.endswith((".", "!", "?", ",", ";", ":", "…"))
        next_gap = (words[i + 1].start_sec - w.end_sec) if i + 1 < n else 0.0
        has_breath_pause = next_gap >= 0.18

        if ends_sentence or has_breath_pause:
            chunks.append(cur)
            cur = []
            continue

        if len(cur) >= max_words:
            # Pull in 1 trailing word if it immediately closes the clause (avoids orphan 'ra' / 'đi' on next line)
            next_closes = (
                i + 1 < n
                and len(cur) == max_words
                and (
                    words[i + 1].text.endswith((".", "!", "?", ",", ";", ":", "…"))
                    or (i + 2 < n and (words[i + 2].start_sec - words[i + 1].end_sec) >= 0.18)
                    or i + 1 == n - 1
                )
            )
            if not next_closes:
                chunks.append(cur)
                cur = []
    if cur:
        chunks.append(cur)
    return chunks


def generate_ass_subtitles(
    segments: list[TimedWordChunk],
    style: SubtitleStyle,
    out_path: Path,
) -> Optional[Path]:
    """Build an ASS subtitle file using Be Vietnam Pro with crisp, zero-overlap highlights."""
    if style == "off":
        return None

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: TikTokPop,Be Vietnam Pro,60,&H00FFFFFF,&H0000E6FF,&H00000000,&H99000000,-1,0,0,0,100,100,0.5,0,1,5,2,2,64,64,360,1
Style: EmotionalSoft,Be Vietnam Pro,50,&H00F4F4F5,&H00F4F4F5,&H00121218,&H66000000,-1,0,0,0,100,100,0.5,0,1,3,1,2,72,72,320,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []

    for seg in segments:
        if not seg.words:
            continue
        base_t = seg.offset_sec
        mv = seg.margin_v
        if style == "tiktok_pop":
            chunks = _chunk_words(seg.words, max_words=4)
            for c_idx, chunk in enumerate(chunks):
                next_chunk_start = (
                    base_t + chunks[c_idx + 1][0].start_sec
                    if c_idx + 1 < len(chunks)
                    else None
                )
                for active_idx, active_w in enumerate(chunk):
                    t_start = base_t + active_w.start_sec
                    if active_idx + 1 < len(chunk):
                        t_end = base_t + chunk[active_idx + 1].start_sec
                    else:
                        t_end = base_t + active_w.end_sec + 0.04
                        if next_chunk_start is not None:
                            t_end = min(t_end, next_chunk_start - 0.01)
                    t_end = max(t_start + 0.04, t_end)

                    parts: list[str] = []
                    for wi, w in enumerate(chunk):
                        esc = _escape_ass(w.text)
                        if wi == active_idx:
                            # Crisp bright yellow highlight without horizontal scaling overlap
                            parts.append(r"{\c&H0000E6FF&}" + esc + r"{\c&H00FFFFFF&}")
                        else:
                            parts.append(esc)
                    line_txt = " ".join(parts)
                    events.append(
                        f"Dialogue: 0,{_fmt_ass_time(t_start)},{_fmt_ass_time(t_end)},TikTokPop,,0,0,{mv},,{line_txt}"
                    )
        else:
            chunks = _chunk_words(seg.words, max_words=6)
            for chunk in chunks:
                t_start = base_t + chunk[0].start_sec
                t_end = max(t_start + 0.35, base_t + chunk[-1].end_sec + 0.14)
                phrase = _escape_ass(" ".join(w.text for w in chunk))
                events.append(
                    f"Dialogue: 0,{_fmt_ass_time(t_start)},{_fmt_ass_time(t_end)},EmotionalSoft,,0,0,{mv},,{{\\fad(160,160)}}{phrase}"
                )

    if not events:
        return None

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8-sig")
    return out_path
