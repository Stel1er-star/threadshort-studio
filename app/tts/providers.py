from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import edge_tts
import httpx

from app.config import ASSETS_DIR, DATA_DIR, FFMPEG_BIN, FFPROBE_BIN, load_settings
from app.models import VoicePersona
from app.presets import VOICE_PERSONAS

TTS_CACHE_DIR = DATA_DIR / "tts_cache"
_SPEAKABLE_RE = re.compile(r"[0-9A-Za-zÀ-ỹ\u4e00-\u9fff]")


@dataclass
class WordTiming:
    text: str
    start_sec: float
    end_sec: float


@dataclass
class TTSResult:
    audio_path: Path
    duration_sec: float
    words: list[WordTiming] = field(default_factory=list)


def probe_audio_duration(audio_path: Path) -> float:
    cmd = [
        FFPROBE_BIN,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(audio_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    try:
        return max(0.25, float(res.stdout.strip()))
    except Exception:
        return 1.5


def _estimate_word_weight(word: str) -> float:
    """Estimate spoken duration weight for Vietnamese/English words including numbers & punctuation pauses."""
    clean = re.sub(r"[^\wÀ-ỹ]", "", word)
    if not clean:
        return 0.6
    # Numbers are spoken as full Vietnamese syllables (e.g. '45' -> 'bốn mươi lăm', '1' -> 'một')
    if clean.isdigit():
        w = max(2.8, len(clean) * 2.4)
    else:
        w = max(1.8, min(6.5, len(clean) * 0.85 + 1.0))
    if word.endswith((".", "!", "?", "…")):
        w += 2.6
    elif word.endswith((",", ";", ":")):
        w += 1.4
    return w


def _proportional_word_timings(text: str, duration_sec: float) -> list[WordTiming]:
    words = [w for w in text.strip().split() if w]
    if not words:
        return []
    weights = [_estimate_word_weight(w) for w in words]
    total_w = sum(weights)
    t = 0.0
    timings: list[WordTiming] = []
    usable_dur = max(0.2, duration_sec - 0.04)
    for w, wt in zip(words, weights):
        seg = usable_dur * (wt / total_w)
        # Keep highlight active on the word itself, reserving tail pause after punctuation
        pause_tail = 0.0
        if w.endswith((".", "!", "?", "…")):
            pause_tail = min(0.24, seg * 0.35)
        elif w.endswith((",", ";", ":")):
            pause_tail = min(0.14, seg * 0.25)
        timings.append(WordTiming(text=w, start_sec=t, end_sec=min(duration_sec, max(t + 0.05, t + seg - pause_tail))))
        t += seg
    return timings


def _encode_audio_slice(
    src_path: Path,
    out_path: Path,
    start_sec: float = 0.0,
    end_sec: float | None = None,
    extra_af: str = "",
) -> bool:
    """Sample-accurately trim decoded PCM audio (zero MP3 frame-seek/priming drift) into WAV or MP3."""
    af_parts: list[str] = []
    if start_sec > 0.005 or end_sec is not None:
        if end_sec is not None:
            af_parts.append(f"atrim=start={max(0.0, start_sec):.4f}:end={max(start_sec + 0.08, end_sec):.4f}")
        else:
            af_parts.append(f"atrim=start={max(0.0, start_sec):.4f}")
        af_parts.append("asetpts=PTS-STARTPTS")
    if extra_af:
        af_parts.append(extra_af)

    cmd = [FFMPEG_BIN, "-y", "-i", str(src_path)]
    if af_parts:
        cmd.extend(["-af", ",".join(af_parts)])
    if out_path.suffix.lower() == ".wav":
        cmd.extend(["-ar", "44100", "-ac", "1", "-c:a", "pcm_s16le", str(out_path)])
    else:
        cmd.extend(["-ar", "44100", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "192k", str(out_path)])
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return res.returncode == 0 and out_path.exists() and out_path.stat().st_size > 200


def _trim_silence_keep_sync(audio_path: Path, words: list[WordTiming], exact_boundaries: bool = False) -> tuple[float, list[WordTiming]]:
    """Sample-accurately trim leading/trailing dead air while keeping WordTiming locked to <5ms."""
    raw_dur = probe_audio_duration(audio_path)
    lead_trim = 0.0
    if words and words[0].start_sec > 0.04:
        lead_trim = max(0.0, words[0].start_sec - 0.02)

    tmp_path = audio_path.with_name(f"{audio_path.stem}.trim{audio_path.suffix}")

    if exact_boundaries and words:
        # We already know exact millisecond start/end from Edge-TTS WordBoundary!
        tail_end = min(raw_dur, max(lead_trim + 0.15, words[-1].end_sec + 0.12))
        ok = _encode_audio_slice(audio_path, tmp_path, start_sec=lead_trim, end_sec=tail_end)
    else:
        ok = _encode_audio_slice(
            audio_path,
            tmp_path,
            start_sec=lead_trim,
            extra_af="areverse,silenceremove=start_periods=1:start_silence=0.04:start_threshold=-42dB,areverse",
        )

    if ok:
        tmp_path.replace(audio_path)
        new_dur = probe_audio_duration(audio_path)
        shifted = [
            WordTiming(
                text=w.text,
                start_sec=max(0.0, w.start_sec - lead_trim),
                end_sec=min(new_dur, max(0.05, w.end_sec - lead_trim)),
            )
            for w in words
        ]
        return new_dur, shifted
    tmp_path.unlink(missing_ok=True)
    return raw_dur, words


def _has_speakable_chars(text: str) -> bool:
    return bool(_SPEAKABLE_RE.search(text or ""))


def _make_silence_mp3(out_path: Path, duration_sec: float = 0.5) -> TTSResult:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    codec_args = ["-c:a", "pcm_s16le"] if out_path.suffix.lower() == ".wav" else ["-c:a", "libmp3lame", "-b:a", "192k"]
    res = subprocess.run(
        [
            FFMPEG_BIN,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=mono",
            "-t",
            f"{duration_sec:.2f}",
            *codec_args,
            str(out_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg silence generation failed: {res.stderr[-300:]}")
    return TTSResult(audio_path=out_path, duration_sec=duration_sec, words=[])


def _cache_key(text: str, persona: VoicePersona, trim_silence: bool, fmt: str = "wav") -> str:
    sig = f"v3|{fmt}|{persona.id}|{persona.edge_voice}|{persona.rate}|{persona.pitch}|{trim_silence}|{text}"
    return hashlib.sha256(sig.encode("utf-8")).hexdigest()[:24]


def _load_tts_cache(key: str, out_path: Path) -> TTSResult | None:
    ext = out_path.suffix.lower() or ".mp3"
    aud = TTS_CACHE_DIR / f"{key}{ext}"
    meta = TTS_CACHE_DIR / f"{key}.json"
    if not (aud.exists() and meta.exists() and aud.stat().st_size > 200):
        return None
    try:
        data = json.loads(meta.read_text(encoding="utf-8"))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(aud, out_path)
        words = [
            WordTiming(text=w["text"], start_sec=float(w["start_sec"]), end_sec=float(w["end_sec"]))
            for w in data.get("words", [])
        ]
        return TTSResult(audio_path=out_path, duration_sec=float(data["duration_sec"]), words=words)
    except Exception:
        return None


def _save_tts_cache(key: str, result: TTSResult) -> None:
    try:
        TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        ext = result.audio_path.suffix.lower() or ".mp3"
        shutil.copy2(result.audio_path, TTS_CACHE_DIR / f"{key}{ext}")
        payload = {
            "duration_sec": result.duration_sec,
            "words": [
                {"text": w.text, "start_sec": w.start_sec, "end_sec": w.end_sec}
                for w in result.words
            ],
        }
        (TTS_CACHE_DIR / f"{key}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _split_tts_chunks(text: str, max_len: int = 165) -> list[str]:
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= max_len:
        return [clean] if clean else []
    chunks: list[str] = []
    cur = ""
    for part in re.split(r"(?<=[,.!?;:\n])\s+|\s+", clean):
        if not part:
            continue
        if len(part) > max_len:
            if cur:
                chunks.append(cur)
                cur = ""
            for i in range(0, len(part), max_len):
                chunks.append(part[i : i + max_len])
        elif not cur:
            cur = part
        elif len(cur) + 1 + len(part) <= max_len:
            cur = f"{cur} {part}"
        else:
            chunks.append(cur)
            cur = part
    if cur:
        chunks.append(cur)
    return chunks


def _concat_wav_chunks(chunk_wavs: list[Path], out_path: Path, gap_sec: float = 0.10) -> list[float]:
    """Concatenate trimmed PCM WAV chunks with a clean breath gap and return exact start offset of each chunk."""
    starts: list[float] = []
    cur_t = 0.0
    inputs: list[str] = []
    fc_parts: list[str] = []

    for i, wpath in enumerate(chunk_wavs):
        starts.append(cur_t)
        dur = probe_audio_duration(wpath)
        inputs.extend(["-i", str(wpath)])
        if i < len(chunk_wavs) - 1 and gap_sec > 0.01:
            fc_parts.append(f"[{i}:a]aresample=44100,aformat=channel_layouts=mono,apad=pad_dur={gap_sec:.3f}[c{i}]")
            cur_t += dur + gap_sec
        else:
            fc_parts.append(f"[{i}:a]aresample=44100,aformat=channel_layouts=mono[c{i}]")
            cur_t += dur

    concat_in = "".join(f"[c{i}]" for i in range(len(chunk_wavs)))
    fc_parts.append(f"{concat_in}concat=n={len(chunk_wavs)}:v=0:a=1[outa]")

    cmd = [FFMPEG_BIN, "-y", *inputs, "-filter_complex", ";".join(fc_parts), "-map", "[outa]"]
    if out_path.suffix.lower() == ".wav":
        cmd.extend(["-ar", "44100", "-ac", "1", "-c:a", "pcm_s16le", str(out_path)])
    else:
        cmd.extend(["-ar", "44100", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "192k", str(out_path)])
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg TTS chunk concat failed: {res.stderr[-300:]}")
    return starts


async def _synthesize_google_tts_fallback(
    text: str, persona: VoicePersona, out_path: Path, trim_silence: bool = True
) -> TTSResult:
    """Emergency fallback via Google Translate TTS (natural pitch, sentence-synced per chunk)."""
    tl = "en" if persona.edge_voice.startswith("en-") else "vi"
    chunks = _split_tts_chunks(text, max_len=150)
    if not chunks:
        return _make_silence_mp3(out_path)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    speed = "1.02" if persona.id in ("nu_tram", "nam_tram") else "1.05"
    tmp_wavs: list[Path] = []
    chunk_words_list: list[list[WordTiming]] = []

    try:
        async with httpx.AsyncClient(timeout=15.0, headers={"User-Agent": "Mozilla/5.0"}) as client:
            for ci, ch in enumerate(chunks):
                part_bytes = b""
                for retry in range(2):
                    try:
                        resp = await client.get(
                            "https://translate.google.com/translate_tts",
                            params={"ie": "UTF-8", "client": "tw-ob", "tl": tl, "q": ch},
                        )
                        resp.raise_for_status()
                        if len(resp.content) > 200:
                            part_bytes = resp.content
                            break
                    except Exception:
                        if retry == 0:
                            await asyncio.sleep(0.4)
                if not part_bytes:
                    raise RuntimeError("Google TTS fallback failed to return audio")

                raw_p = out_path.with_name(f"{out_path.stem}.g{ci}.mp3")
                wav_p = out_path.with_name(f"{out_path.stem}.g{ci}.wav")
                raw_p.write_bytes(part_bytes)
                try:
                    trim_chain = (
                        ",silenceremove=start_periods=1:start_silence=0.02:start_threshold=-42dB,"
                        "areverse,silenceremove=start_periods=1:start_silence=0.04:start_threshold=-42dB,areverse"
                        if trim_silence
                        else ""
                    )
                    if not _encode_audio_slice(raw_p, wav_p, extra_af=f"atempo={speed}{trim_chain}"):
                        _encode_audio_slice(raw_p, wav_p, extra_af=f"atempo={speed}")
                finally:
                    raw_p.unlink(missing_ok=True)

                cdur = probe_audio_duration(wav_p)
                tmp_wavs.append(wav_p)
                chunk_words_list.append(_proportional_word_timings(ch, cdur))

        if len(tmp_wavs) == 1:
            _encode_audio_slice(tmp_wavs[0], out_path)
            all_words = chunk_words_list[0]
        else:
            starts = _concat_wav_chunks(tmp_wavs, out_path, gap_sec=0.14)
            all_words = []
            for st_off, cw in zip(starts, chunk_words_list):
                for w in cw:
                    all_words.append(WordTiming(text=w.text, start_sec=w.start_sec + st_off, end_sec=w.end_sec + st_off))

        dur = probe_audio_duration(out_path)
        return TTSResult(audio_path=out_path, duration_sec=dur, words=all_words)
    finally:
        for wp in tmp_wavs:
            wp.unlink(missing_ok=True)


class TTSProvider(Protocol):
    async def synthesize(self, text: str, persona: VoicePersona, out_path: Path, trim_silence: bool = True) -> TTSResult:
        ...


async def _edge_stream_single_chunk(
    chunk_text: str,
    persona: VoicePersona,
    raw_mp3: Path,
    max_attempts: int = 3,
) -> tuple[bool, list[WordTiming], Exception | None]:
    """Stream one chunk from Edge-TTS using WordBoundary first, then SentenceBoundary fallback."""
    attempt_configs = [
        (persona.rate, persona.pitch, "WordBoundary"),
        (persona.rate, "+0Hz", "SentenceBoundary"),
        ("+0%", "+0Hz", "SentenceBoundary"),
    ][: max(1, max_attempts)]
    chunk_timeout = min(28.0, max(16.0, 12.0 + len(chunk_text) / 60.0))
    last_exc: Exception | None = None
    for attempt, (rate, pitch, b_mode) in enumerate(attempt_configs):
        words: list[WordTiming] = []
        audio_chunks = bytearray()
        try:
            async def _stream_once() -> None:
                communicate = edge_tts.Communicate(
                    chunk_text,
                    voice=persona.edge_voice,
                    rate=rate,
                    pitch=pitch,
                    boundary=b_mode,
                )
                async for chunk in communicate.stream():
                    ctype = chunk.get("type")
                    if ctype == "audio":
                        audio_chunks.extend(chunk["data"])
                    elif ctype == "WordBoundary":
                        offset_sec = float(chunk.get("offset", 0)) / 10_000_000.0
                        dur_sec = float(chunk.get("duration", 0)) / 10_000_000.0
                        word_txt = str(chunk.get("text", "")).strip()
                        if word_txt:
                            words.append(
                                WordTiming(
                                    text=word_txt,
                                    start_sec=offset_sec,
                                    end_sec=offset_sec + max(0.06, dur_sec),
                                )
                            )
                    elif ctype == "SentenceBoundary":
                        offset_sec = float(chunk.get("offset", 0)) / 10_000_000.0
                        dur_sec = max(0.12, float(chunk.get("duration", 0)) / 10_000_000.0)
                        sent_txt = str(chunk.get("text", "")).strip()
                        if sent_txt:
                            for sw in _proportional_word_timings(sent_txt, dur_sec):
                                words.append(
                                    WordTiming(
                                        text=sw.text,
                                        start_sec=offset_sec + sw.start_sec,
                                        end_sec=offset_sec + sw.end_sec,
                                    )
                                )

            await asyncio.wait_for(_stream_once(), timeout=chunk_timeout)
            if len(audio_chunks) > 200:
                raw_mp3.write_bytes(bytes(audio_chunks))
                return True, words, None
        except Exception as exc:
            last_exc = exc
        if attempt < len(attempt_configs) - 1:
            await asyncio.sleep(1.5 + attempt * 1.2)
    return False, [], last_exc


class EdgeTTSProvider:
    """Free Microsoft Edge Neural TTS with sentence-chunked WordBoundary timestamps, WAV accuracy, and cache."""

    def __init__(self, allow_fallback: bool = True) -> None:
        self.allow_fallback = allow_fallback

    async def synthesize(self, text: str, persona: VoicePersona, out_path: Path, trim_silence: bool = True) -> TTSResult:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if not _has_speakable_chars(text):
            return _make_silence_mp3(out_path)

        clean_text = text.strip()
        fmt = out_path.suffix.lower().lstrip(".") or "mp3"
        cache_k = _cache_key(clean_text, persona, trim_silence, fmt=fmt)
        cached = _load_tts_cache(cache_k, out_path)
        if cached is not None:
            return cached

        # Split long paragraphs into natural sentence chunks (<=220 chars) so Edge-TTS stays fast & 100% synced
        chunks = _split_tts_chunks(clean_text, max_len=220) if len(clean_text) > 240 else [clean_text]
        chunk_wavs: list[Path] = []
        chunk_words_list: list[list[WordTiming]] = []
        all_edge_ok = True
        last_exc: Exception | None = None

        try:
            for ci, ch_txt in enumerate(chunks):
                raw_mp3 = out_path.with_name(f"{out_path.stem}.edge_{ci}.mp3")
                ch_wav = out_path.with_name(f"{out_path.stem}.edge_{ci}.wav")
                ok, words, exc = await _edge_stream_single_chunk(ch_txt, persona, raw_mp3)
                if not ok:
                    last_exc = exc
                    all_edge_ok = False
                    raw_mp3.unlink(missing_ok=True)
                    break

                # Decode to sample-exact WAV & align WordBoundary start/end with <5ms precision
                try:
                    raw_dur = probe_audio_duration(raw_mp3)
                    has_exact = bool(words)
                    if not words:
                        words = _proportional_word_timings(ch_txt, raw_dur)
                    if trim_silence:
                        lead_trim = max(0.0, words[0].start_sec - 0.02) if words and words[0].start_sec > 0.03 else 0.0
                        tail_end = min(raw_dur, max(lead_trim + 0.15, words[-1].end_sec + 0.10)) if has_exact and words else None
                        if not _encode_audio_slice(raw_mp3, ch_wav, start_sec=lead_trim, end_sec=tail_end):
                            _encode_audio_slice(raw_mp3, ch_wav)
                            lead_trim = 0.0
                        cdur = probe_audio_duration(ch_wav)
                        words = [
                            WordTiming(
                                text=w.text,
                                start_sec=max(0.0, w.start_sec - lead_trim),
                                end_sec=min(cdur, max(0.05, w.end_sec - lead_trim)),
                            )
                            for w in words
                        ]
                    else:
                        _encode_audio_slice(raw_mp3, ch_wav)
                finally:
                    raw_mp3.unlink(missing_ok=True)

                chunk_wavs.append(ch_wav)
                chunk_words_list.append(words)
                if ci < len(chunks) - 1:
                    await asyncio.sleep(0.25)

            if not all_edge_ok or not chunk_wavs:
                if self.allow_fallback and _is_vieneu_available() and persona.language == "vi":
                    try:
                        return await VieNeuTTSProvider(allow_fallback=False).synthesize(
                            clean_text, persona, out_path, trim_silence=trim_silence
                        )
                    except Exception:
                        pass
                try:
                    return await _synthesize_google_tts_fallback(
                        clean_text, persona, out_path, trim_silence=trim_silence
                    )
                except Exception:
                    if last_exc:
                        raise last_exc
                    raise

            if len(chunk_wavs) == 1:
                if out_path.suffix.lower() == ".wav":
                    chunk_wavs[0].replace(out_path)
                else:
                    _encode_audio_slice(chunk_wavs[0], out_path)
                final_words = chunk_words_list[0]
            else:
                starts = _concat_wav_chunks(chunk_wavs, out_path, gap_sec=0.10)
                final_words = []
                for st_off, cw in zip(starts, chunk_words_list):
                    for w in cw:
                        final_words.append(
                            WordTiming(
                                text=w.text,
                                start_sec=w.start_sec + st_off,
                                end_sec=w.end_sec + st_off,
                            )
                        )

            duration = probe_audio_duration(out_path)
            result = TTSResult(audio_path=out_path, duration_sec=duration, words=final_words)
            _save_tts_cache(cache_k, result)
            return result
        finally:
            for wp in chunk_wavs:
                if wp.exists() and wp != out_path:
                    wp.unlink(missing_ok=True)


class ElevenLabsTTSProvider:
    """Optional ElevenLabs adapter; falls back to EdgeTTS if unconfigured."""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self._fallback = EdgeTTSProvider()

    async def synthesize(self, text: str, persona: VoicePersona, out_path: Path, trim_silence: bool = True) -> TTSResult:
        if not self.api_key:
            return await self._fallback.synthesize(text, persona, out_path, trim_silence=trim_silence)
        voice_id = "21m00Tcm4TlvDq8ikWAM" if persona.gender == "female" else "pNInz6obpgDQGcFmaJgB"
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
        headers = {"xi-api-key": self.api_key, "Content-Type": "application/json"}
        payload = {
            "text": text,
            "model_id": "eleven_multilingual_v2",
            "voice_settings": {"stability": 0.45, "similarity_boost": 0.78},
        }
        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(resp.content)
            dur = probe_audio_duration(out_path)
            return TTSResult(audio_path=out_path, duration_sec=dur, words=_proportional_word_timings(text, dur))
        except Exception:
            return await self._fallback.synthesize(text, persona, out_path, trim_silence=trim_silence)


class GeminiTTSProvider:
    """Google Gemini 2.5 Flash Preview TTS provider with graceful fallback to EdgeTTS."""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self._fallback = EdgeTTSProvider()

    async def synthesize(self, text: str, persona: VoicePersona, out_path: Path, trim_silence: bool = True) -> TTSResult:
        if not self.api_key:
            return await self._fallback.synthesize(text, persona, out_path, trim_silence=trim_silence)

        voice_name = "Kore" if persona.gender == "female" else "Puck"
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"gemini-2.5-flash-preview-tts:generateContent?key={self.api_key}"
        )
        style_prefix = (
            "Đọc bằng giọng Việt tự nhiên, nhấn nhá có cảm xúc kiểu kể chuyện TikTok Việt Nam: "
            if persona.language == "vi"
            else "Read naturally in an expressive viral short-form storytelling tone: "
        )
        payload = {
            "contents": [{"parts": [{"text": f"{style_prefix}{text}"}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": voice_name}
                    }
                },
            },
        }
        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
            b64_pcm = data["candidates"][0]["content"]["parts"][0]["inlineData"]["data"]
            pcm_bytes = base64.b64decode(b64_pcm)
            wav_path = out_path.with_name(f"{out_path.stem}.gem_raw.wav")
            wav_path.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(24000)
                wf.writeframes(pcm_bytes)

            try:
                _encode_audio_slice(wav_path, out_path)
            finally:
                wav_path.unlink(missing_ok=True)
            dur = probe_audio_duration(out_path)
            words = _proportional_word_timings(text, dur)
            if trim_silence:
                dur, words = _trim_silence_keep_sync(out_path, words)
            return TTSResult(audio_path=out_path, duration_sec=dur, words=words)
        except Exception:
            return await self._fallback.synthesize(text, persona, out_path, trim_silence=trim_silence)


_VIENEU_LOCK = threading.Lock()
_VIENEU_INSTANCE: Any = None
_VIENEU_AVAILABLE: bool | None = None


def _is_vieneu_available() -> bool:
    global _VIENEU_AVAILABLE
    if _VIENEU_AVAILABLE is None:
        try:
            import vieneu  # noqa: F401
            _VIENEU_AVAILABLE = True
        except Exception:
            _VIENEU_AVAILABLE = False
    return _VIENEU_AVAILABLE


def _get_vieneu_engine() -> Any:
    global _VIENEU_INSTANCE
    if _VIENEU_INSTANCE is None:
        with _VIENEU_LOCK:
            if _VIENEU_INSTANCE is None:
                os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
                # Boot instantly offline once the ONNX model & speaker encoder are already in HF cache
                hf_dir = Path.home() / ".cache" / "huggingface" / "hub" / "models--pnnbao-ump--VieNeu-TTS-v3-Turbo"
                has_local_onnx = hf_dir.exists() and any(hf_dir.rglob("vieneu_backbone_shared.data"))
                prev_off = os.environ.get("HF_HUB_OFFLINE")
                if has_local_onnx:
                    os.environ["HF_HUB_OFFLINE"] = "1"
                try:
                    from vieneu import Vieneu
                    try:
                        eng = Vieneu(backend="onnx")
                    except Exception:
                        if has_local_onnx:
                            if prev_off is None:
                                os.environ.pop("HF_HUB_OFFLINE", None)
                            else:
                                os.environ["HF_HUB_OFFLINE"] = prev_off
                        eng = Vieneu(backend="onnx")
                finally:
                    if prev_off is None:
                        os.environ.pop("HF_HUB_OFFLINE", None)
                    else:
                        os.environ["HF_HUB_OFFLINE"] = prev_off

                # Compatibility shim for HuggingFace tokenizers>=1.0.0 where Tokenizer.from_file()
                # returns an editable Tokenizer without .encode() until .compile() is called!
                for _holder in (
                    eng,
                    getattr(eng, "engine", None),
                    getattr(eng, "_engine", None),
                    getattr(eng, "_backend", None),
                ):
                    if _holder is None:
                        continue
                    _tok = getattr(_holder, "tokenizer", None)
                    if _tok is not None and not hasattr(_tok, "encode") and hasattr(_tok, "compile"):
                        try:
                            _holder.tokenizer = _tok.compile()
                        except Exception:
                            pass

                # Enroll curated ViralCrawl pro narrator voices once in memory (~0.5s) for smooth, natural narration
                voices_dir = ASSETS_DIR / "voices"
                for v_name, fname, gender in (
                    ("Viral Nam Pro", "viral_nam.wav", "male"),
                    ("Viral Nữ Pro", "viral_nu.wav", "female"),
                ):
                    ref_p = voices_dir / fname
                    if ref_p.exists():
                        try:
                            eng.add_voice(v_name, str(ref_p), denoise=False, use_ref_codes=True, gender=gender, save=False)
                        except Exception:
                            pass
                _VIENEU_INSTANCE = eng
    return _VIENEU_INSTANCE


def _vieneu_cache_key(text: str, persona: VoicePersona, trim_silence: bool, fmt: str = "wav") -> str:
    sig = f"v5|vieneu|{fmt}|{persona.id}|{persona.vieneu_voice}|{trim_silence}|{text}"
    return hashlib.sha256(sig.encode("utf-8")).hexdigest()[:24]


def _split_vieneu_sentences(text: str, max_len: int = 180) -> list[str]:
    """Keep single/short sentences intact for smooth prosody; split long stories cleanly by sentence."""
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= max_len:
        return [clean] if clean else []
    raw_sents = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", clean) if s.strip()]
    out: list[str] = []
    cur = ""
    for s in raw_sents:
        if len(s) > max_len:
            if cur:
                out.append(cur)
                cur = ""
            out.extend(_split_tts_chunks(s, max_len=max_len))
        elif not cur:
            cur = s
        elif len(cur) + 1 + len(s) <= max_len:
            cur = f"{cur} {s}"
        else:
            out.append(cur)
            cur = s
    if cur:
        out.append(cur)
    return out


class VieNeuTTSProvider:
    """Offline 48kHz VieNeu-TTS v3 Turbo (ONNX) — natural expressive Vietnamese male/female voices, zero 1006 blocks."""

    def __init__(self, allow_fallback: bool = True) -> None:
        self.allow_fallback = allow_fallback

    def _synthesize_sync(self, text: str, persona: VoicePersona, out_path: Path, trim_silence: bool = True) -> TTSResult:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if not _has_speakable_chars(text):
            return _make_silence_mp3(out_path)

        clean_text = text.strip()
        fmt = out_path.suffix.lower().lstrip(".") or "wav"
        ck = _vieneu_cache_key(clean_text, persona, trim_silence, fmt=fmt)
        cached = _load_tts_cache(ck, out_path)
        if cached is not None:
            return cached

        engine = _get_vieneu_engine()
        desired = persona.vieneu_voice or ("Viral Nam Pro" if persona.gender == "male" else "Viral Nữ Pro")
        presets_map = getattr(engine, "_preset_voices", {}) or {}
        if desired in presets_map:
            voice_name = desired
        else:
            voice_name = "Hải Đăng" if persona.gender == "male" else "Ngọc Huyền"
        chunks = _split_vieneu_sentences(clean_text, max_len=180)
        if not chunks:
            return _make_silence_mp3(out_path)

        tmp_wavs: list[Path] = []
        chunk_words_list: list[list[WordTiming]] = []
        try:
            for ci, ch_txt in enumerate(chunks):
                raw_48k = out_path.with_name(f"{out_path.stem}.vn_{ci}_raw.wav")
                clean_wav = out_path.with_name(f"{out_path.stem}.vn_{ci}.wav")
                with _VIENEU_LOCK:
                    audio = engine.infer(ch_txt, voice=voice_name, temperature=0.75)
                    engine.save(audio, str(raw_48k))
                try:
                    trim_af = (
                        "silenceremove=start_periods=1:start_silence=0.015:start_threshold=-48dB,"
                        "areverse,silenceremove=start_periods=1:start_silence=0.06:start_threshold=-48dB,areverse"
                        if trim_silence
                        else ""
                    )
                    if not _encode_audio_slice(raw_48k, clean_wav, extra_af=trim_af):
                        _encode_audio_slice(raw_48k, clean_wav)
                finally:
                    raw_48k.unlink(missing_ok=True)

                cdur = probe_audio_duration(clean_wav)
                tmp_wavs.append(clean_wav)
                chunk_words_list.append(_proportional_word_timings(ch_txt, cdur))

            if len(tmp_wavs) == 1:
                if out_path.suffix.lower() == ".wav":
                    tmp_wavs[0].replace(out_path)
                else:
                    _encode_audio_slice(tmp_wavs[0], out_path)
                all_words = chunk_words_list[0]
            else:
                starts = _concat_wav_chunks(tmp_wavs, out_path, gap_sec=0.12)
                all_words = []
                for st_off, cw in zip(starts, chunk_words_list):
                    for w in cw:
                        all_words.append(WordTiming(text=w.text, start_sec=w.start_sec + st_off, end_sec=w.end_sec + st_off))

            dur = probe_audio_duration(out_path)
            res = TTSResult(audio_path=out_path, duration_sec=dur, words=all_words)
            _save_tts_cache(ck, res)
            return res
        finally:
            for wp in tmp_wavs:
                if wp.exists() and wp != out_path:
                    wp.unlink(missing_ok=True)

    async def synthesize(self, text: str, persona: VoicePersona, out_path: Path, trim_silence: bool = True) -> TTSResult:
        # For pure English scenes, prefer Edge British/US Neural voices first; fall back to VieNeu bilingual
        if persona.language == "en":
            try:
                raw_mp3 = out_path.with_name(f"{out_path.stem}.en_edge.mp3")
                ok, words, _ = await _edge_stream_single_chunk(text.strip(), persona, raw_mp3, max_attempts=2)
                if ok:
                    _encode_audio_slice(raw_mp3, out_path)
                    raw_mp3.unlink(missing_ok=True)
                    dur = probe_audio_duration(out_path)
                    return TTSResult(audio_path=out_path, duration_sec=dur, words=words or _proportional_word_timings(text, dur))
                raw_mp3.unlink(missing_ok=True)
            except Exception:
                pass
        try:
            return await asyncio.to_thread(self._synthesize_sync, text, persona, out_path, trim_silence)
        except Exception:
            if not self.allow_fallback:
                raise
            if _is_capcut_available() and persona.language == "vi":
                try:
                    return await CapCutTTSProvider(allow_fallback=False).synthesize(
                        text, persona, out_path, trim_silence=trim_silence
                    )
                except Exception:
                    pass
            return await EdgeTTSProvider(allow_fallback=False).synthesize(
                text, persona, out_path, trim_silence=trim_silence
            )


_CAPCUT_AVAILABLE: bool | None = None


def _is_capcut_available() -> bool:
    global _CAPCUT_AVAILABLE
    if _CAPCUT_AVAILABLE is None:
        try:
            import capcut_tts_api  # noqa: F401
            _CAPCUT_AVAILABLE = True
        except Exception:
            _CAPCUT_AVAILABLE = False
    return _CAPCUT_AVAILABLE


def _capcut_cache_key(text: str, persona: VoicePersona, trim_silence: bool, fmt: str = "wav") -> str:
    sig = f"v7|capcut|{fmt}|{persona.id}|{persona.capcut_voice}|{trim_silence}|{text}"
    return hashlib.sha256(sig.encode("utf-8")).hexdigest()[:24]


def _prep_capcut_speech_text(text: str) -> str:
    """Guard against CapCut's internal Vietnamese normalizer rewriting standalone 'A' -> 'anh'."""
    out = re.sub(r"(?<![0-9A-Za-zÀ-ỹ])A(?![0-9A-Za-zÀ-ỹ])", "Ah", text)
    out = re.sub(r"(?<![0-9A-Za-zÀ-ỹ])B(?![0-9A-Za-zÀ-ỹ])", "Bê", out)
    out = re.sub(r"(?<![0-9A-Za-zÀ-ỹ])C(?![0-9A-Za-zÀ-ỹ])", "Xê", out)
    return out


class CapCutTTSProvider:
    """Native Vietnamese CapCut Neural TTS (Cô Gái Hoạt Ngôn, Thanh Niên Tự Tin, Nhỏ Ngọt Ngào, Alex Đại Đế...).
    Falls back seamlessly to offline VieNeu 48kHz (ViralCrawl/CIT) — NEVER to robotic Google TTS."""

    def __init__(self, allow_fallback: bool = True) -> None:
        self.allow_fallback = allow_fallback

    def _synth_chunk_sync(self, text: str, voice_type: str, out_mp3: Path) -> bool:
        from capcut_tts_api import CapCutClient
        client = CapCutClient(timeout=25)
        res = client.generate_speech(texts=text, voice=voice_type, poll_interval=1.5, timeout=28.0)
        client.download_tts_audio(res, out_mp3)
        return out_mp3.exists() and out_mp3.stat().st_size > 200

    async def synthesize(self, text: str, persona: VoicePersona, out_path: Path, trim_silence: bool = True) -> TTSResult:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        # Strip VieNeu-only emotion tags like [cười] before sending to CapCut
        clean_text = re.sub(r"\[(?:cười|thở dài|hắng giọng)\]", "", text or "", flags=re.IGNORECASE).strip()
        if not _has_speakable_chars(clean_text):
            return _make_silence_mp3(out_path)

        # Pure English scenes use Edge/VieNeu
        if persona.language == "en":
            if _is_vieneu_available():
                return await VieNeuTTSProvider().synthesize(clean_text, persona, out_path, trim_silence=trim_silence)
            return await EdgeTTSProvider().synthesize(clean_text, persona, out_path, trim_silence=trim_silence)

        fmt = out_path.suffix.lower().lstrip(".") or "wav"
        ck = _capcut_cache_key(clean_text, persona, trim_silence, fmt=fmt)
        cached = _load_tts_cache(ck, out_path)
        if cached is not None:
            return cached

        voice_type = persona.capcut_voice or ("BV075_streaming" if persona.gender == "male" else "BV074_streaming")
        chunks = _split_vieneu_sentences(clean_text, max_len=240)
        if not chunks:
            return _make_silence_mp3(out_path)

        tmp_wavs: list[Path] = []
        chunk_words_list: list[list[WordTiming]] = []
        try:
            for ci, ch_txt in enumerate(chunks):
                raw_mp3 = out_path.with_name(f"{out_path.stem}.cc_{ci}.mp3")
                clean_wav = out_path.with_name(f"{out_path.stem}.cc_{ci}.wav")
                try:
                    ok = await asyncio.to_thread(
                        self._synth_chunk_sync, _prep_capcut_speech_text(ch_txt), voice_type, raw_mp3
                    )
                except Exception:
                    ok = False
                if not ok:
                    raw_mp3.unlink(missing_ok=True)
                    raise RuntimeError("CapCut TTS chunk failed")
                try:
                    trim_af = (
                        "silenceremove=start_periods=1:start_silence=0.015:start_threshold=-48dB,"
                        "areverse,silenceremove=start_periods=1:start_silence=0.06:start_threshold=-48dB,areverse"
                        if trim_silence
                        else ""
                    )
                    if not _encode_audio_slice(raw_mp3, clean_wav, extra_af=trim_af):
                        _encode_audio_slice(raw_mp3, clean_wav)
                finally:
                    raw_mp3.unlink(missing_ok=True)

                cdur = probe_audio_duration(clean_wav)
                tmp_wavs.append(clean_wav)
                chunk_words_list.append(_proportional_word_timings(ch_txt, cdur))

            if len(tmp_wavs) == 1:
                if out_path.suffix.lower() == ".wav":
                    tmp_wavs[0].replace(out_path)
                else:
                    _encode_audio_slice(tmp_wavs[0], out_path)
                all_words = chunk_words_list[0]
            else:
                starts = _concat_wav_chunks(tmp_wavs, out_path, gap_sec=0.14)
                all_words = []
                for st_off, cw in zip(starts, chunk_words_list):
                    for w in cw:
                        all_words.append(WordTiming(text=w.text, start_sec=w.start_sec + st_off, end_sec=w.end_sec + st_off))

            dur = probe_audio_duration(out_path)
            res = TTSResult(audio_path=out_path, duration_sec=dur, words=all_words)
            _save_tts_cache(ck, res)
            return res
        except Exception:
            if not self.allow_fallback:
                raise
            if _is_vieneu_available():
                try:
                    return await VieNeuTTSProvider(allow_fallback=False).synthesize(
                        clean_text, persona, out_path, trim_silence=trim_silence
                    )
                except Exception:
                    pass
            return await EdgeTTSProvider(allow_fallback=False).synthesize(
                clean_text, persona, out_path, trim_silence=trim_silence
            )
        finally:
            for wp in tmp_wavs:
                if wp.exists() and wp != out_path:
                    wp.unlink(missing_ok=True)


class VBeeTTSProvider:
    """Adapter placeholder for VBee Vietnamese TTS; falls back cleanly to CapCut / VieNeu / EdgeTTS."""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self._fallback = CapCutTTSProvider() if _is_capcut_available() else (VieNeuTTSProvider() if _is_vieneu_available() else EdgeTTSProvider())

    async def synthesize(self, text: str, persona: VoicePersona, out_path: Path, trim_silence: bool = True) -> TTSResult:
        return await self._fallback.synthesize(text, persona, out_path, trim_silence=trim_silence)


def get_tts_provider() -> TTSProvider:
    settings = load_settings()
    engine = settings.get("tts_provider", "capcut")
    if engine == "gemini" and settings.get("gemini_api_key"):
        return GeminiTTSProvider(settings["gemini_api_key"])
    if engine == "elevenlabs" and settings.get("elevenlabs_api_key"):
        return ElevenLabsTTSProvider(settings["elevenlabs_api_key"])
    if engine == "vbee" and settings.get("vbee_api_key"):
        return VBeeTTSProvider(settings["vbee_api_key"])
    if engine == "edge":
        return EdgeTTSProvider()
    if engine == "vieneu" and _is_vieneu_available():
        return VieNeuTTSProvider()
    if _is_capcut_available():
        return CapCutTTSProvider()
    if _is_vieneu_available():
        return VieNeuTTSProvider()
    return EdgeTTSProvider()


async def synthesize_text(text: str, voice_id: str, out_path: Path, trim_silence: bool = True) -> TTSResult:
    persona = VOICE_PERSONAS.get(voice_id) or VOICE_PERSONAS["nu_tre"]
    provider = get_tts_provider()
    return await provider.synthesize(text, persona, out_path, trim_silence=trim_silence)


async def synthesize_batch_specs(
    specs: list[tuple[str, object, Path, str, str]],
    trim_silence: bool = True,
    progress_cb=None,
) -> tuple[dict[object, TTSResult], bool]:
    """Synthesize many scenes fast: cache-first, 1 batched Edge WS per voice, circuit-breaker on 1006."""
    results: dict[object, TTSResult] = {}
    used_fallback = False
    provider = get_tts_provider()
    total = max(1, len(specs))
    done = 0

    def _tick(extra: str = "") -> None:
        if progress_cb:
            pct = 28 + int(22 * done / total)
            progress_cb(pct, f"Đang tạo giọng đọc ({done}/{total}){extra}...")

    # CapCut Neural TTS: 2-way polite concurrency (avoids ret=3100 rate limit) with instant offline VieNeu/Edge fallback
    if isinstance(provider, CapCutTTSProvider):
        sem = asyncio.Semaphore(2)

        async def _run_cc(spec):
            nonlocal done
            _, key, out_p, txt, vid = spec
            persona = VOICE_PERSONAS.get(vid) or VOICE_PERSONAS["nu_tre"]
            async with sem:
                res = await provider.synthesize(txt, persona, out_p, trim_silence=trim_silence)
                results[key] = res
                done += 1
                _tick(" (CapCut Neural)")

        await asyncio.gather(*(_run_cc(s) for s in specs))
        return results, False

    # VieNeu-TTS v3 Turbo (Offline 48kHz ONNX): cache-first, then clean sequential CPU ONNX (uses all cores per call)
    if isinstance(provider, VieNeuTTSProvider):
        _tick(" (VieNeu 48kHz)")
        for spec in specs:
            _, key, out_p, txt, vid = spec
            persona = VOICE_PERSONAS.get(vid) or VOICE_PERSONAS["nu_tre"]
            res = await provider.synthesize(txt, persona, out_p, trim_silence=trim_silence)
            results[key] = res
            done += 1
            _tick(" (VieNeu 48kHz)")
        return results, False

    # Other non-Edge cloud providers (Gemini / ElevenLabs) run concurrently right away
    if not isinstance(provider, EdgeTTSProvider):
        sem = asyncio.Semaphore(3)

        async def _run_other(spec):
            nonlocal done
            _, key, out_p, txt, vid = spec
            async with sem:
                res = await synthesize_text(txt, vid, out_p, trim_silence=trim_silence)
                results[key] = res
                done += 1
                _tick()

        await asyncio.gather(*(_run_other(s) for s in specs))
        return results, False

    # 1. Satisfy cache hits & non-speakable scenes instantaneously
    uncached_by_voice: dict[str, list[tuple[str, object, Path, str, str]]] = {}
    for spec in specs:
        _, key, out_p, txt, vid = spec
        persona = VOICE_PERSONAS.get(vid) or VOICE_PERSONAS["nu_tre"]
        if not _has_speakable_chars(txt):
            results[key] = _make_silence_mp3(out_p)
            done += 1
            continue
        fmt = out_p.suffix.lower().lstrip(".") or "wav"
        ck = _cache_key(txt.strip(), persona, trim_silence, fmt=fmt)
        hit = _load_tts_cache(ck, out_p)
        if hit is not None:
            results[key] = hit
            done += 1
            continue
        uncached_by_voice.setdefault(vid, []).append(spec)

    _tick()
    if not uncached_by_voice:
        return results, False

    # 2. Try 1 batched Edge-TTS WebSocket per voice (avoids 15 sequential handshakes & 1006 tarpit!)
    edge_blocked = False
    remaining: list[tuple[str, object, Path, str, str]] = []
    edge_calls_made = 0

    for vid, group in uncached_by_voice.items():
        persona = VOICE_PERSONAS.get(vid) or VOICE_PERSONAS["nu_tre"]
        if edge_blocked:
            remaining.extend(group)
            continue

        # Chunk voice group into <=1150-char sub-batches so even 20-scene videos use only 2-3 Edge WS calls
        sub_batches: list[list[tuple[str, object, Path, str, str]]] = []
        if persona.language == "vi" and len(group) >= 2:
            cur_b: list[tuple[str, object, Path, str, str]] = []
            cur_len = 0
            for spec in group:
                slen = len(spec[3])
                if cur_b and cur_len + slen > 1150:
                    sub_batches.append(cur_b)
                    cur_b = [spec]
                    cur_len = slen
                else:
                    cur_b.append(spec)
                    cur_len += slen
            if cur_b:
                sub_batches.append(cur_b)
        else:
            sub_batches = [group]

        for b_idx, sub in enumerate(sub_batches):
            if edge_blocked:
                remaining.extend(sub)
                continue

            if edge_calls_made > 0:
                # Polite spacing keeps us safely under Microsoft Edge's 3-calls/burst throttle
                await asyncio.sleep(1.1)

            batch_ok = False
            if len(sub) >= 2 and persona.language == "vi":
                clean_parts = [re.sub(r"[.…]+$", "", s[3].strip()) for s in sub]
                joined = ". Tách cảnh. ".join(clean_parts)
                batch_mp3 = sub[0][2].with_name(f"batch_{vid}_{b_idx}.raw.mp3")
                edge_calls_made += 1
                ok, words, _ = await _edge_stream_single_chunk(joined, persona, batch_mp3, max_attempts=2)
                if ok and words:
                    # Split WordBoundary tokens on exact ("Tách", "cảnh") sentinels
                    segs: list[list[WordTiming]] = []
                    cur: list[WordTiming] = []
                    i = 0
                    while i < len(words):
                        if (
                            i + 1 < len(words)
                            and words[i].text.lower().strip(".,!?") == "tách"
                            and words[i + 1].text.lower().strip(".,!?") == "cảnh"
                        ):
                            segs.append(cur)
                            cur = []
                            i += 2
                            continue
                        cur.append(words[i])
                        i += 1
                    if cur:
                        segs.append(cur)

                    if len(segs) == len(sub) and all(len(sg) > 0 for sg in segs):
                        raw_dur = probe_audio_duration(batch_mp3)
                        all_sliced = True
                        for spec, sg in zip(sub, segs):
                            _, key, out_p, txt, _ = spec
                            st_s = max(0.0, sg[0].start_sec - 0.03)
                            en_s = min(raw_dur, sg[-1].end_sec + 0.12)
                            if not _encode_audio_slice(batch_mp3, out_p, start_sec=st_s, end_sec=en_s):
                                all_sliced = False
                                break
                            sdur = probe_audio_duration(out_p)
                            shifted = [
                                WordTiming(
                                    text=w.text,
                                    start_sec=max(0.0, w.start_sec - st_s),
                                    end_sec=min(sdur, max(0.05, w.end_sec - st_s)),
                                )
                                for w in sg
                            ]
                            res_obj = TTSResult(audio_path=out_p, duration_sec=sdur, words=shifted)
                            fmt = out_p.suffix.lower().lstrip(".") or "wav"
                            _save_tts_cache(_cache_key(txt.strip(), persona, trim_silence, fmt=fmt), res_obj)
                            results[key] = res_obj
                            done += 1
                        if all_sliced:
                            batch_ok = True
                            _tick(" (Edge Neural)")
                batch_mp3.unlink(missing_ok=True)
                if not batch_ok and not ok:
                    # Circuit breaker: Microsoft Edge is currently blocking this IP -> don't stall!
                    edge_blocked = True

            if not batch_ok:
                if edge_blocked:
                    remaining.extend(sub)
                else:
                    # Single-scene or mismatched sentinel count -> synthesize individually with circuit breaker
                    consec_fail = 0
                    for spec in sub:
                        _, key, out_p, txt, _ = spec
                        if edge_blocked:
                            remaining.append(spec)
                            continue
                        raw_mp3 = out_p.with_name(f"{out_p.stem}.e1.mp3")
                        if edge_calls_made > 0:
                            await asyncio.sleep(0.9)
                        edge_calls_made += 1
                        ok1, w1, _ = await _edge_stream_single_chunk(txt.strip(), persona, raw_mp3, max_attempts=2)
                        if ok1:
                            consec_fail = 0
                            raw_dur = probe_audio_duration(raw_mp3)
                            if not w1:
                                w1 = _proportional_word_timings(txt.strip(), raw_dur)
                            st_s = max(0.0, w1[0].start_sec - 0.02) if (trim_silence and w1 and w1[0].start_sec > 0.03) else 0.0
                            en_s = min(raw_dur, w1[-1].end_sec + 0.10) if (trim_silence and w1) else None
                            _encode_audio_slice(raw_mp3, out_p, start_sec=st_s, end_sec=en_s)
                            raw_mp3.unlink(missing_ok=True)
                            sdur = probe_audio_duration(out_p)
                            shifted = [
                                WordTiming(text=w.text, start_sec=max(0.0, w.start_sec - st_s), end_sec=min(sdur, max(0.05, w.end_sec - st_s)))
                                for w in w1
                            ]
                            res_obj = TTSResult(audio_path=out_p, duration_sec=sdur, words=shifted)
                            fmt = out_p.suffix.lower().lstrip(".") or "wav"
                            _save_tts_cache(_cache_key(txt.strip(), persona, trim_silence, fmt=fmt), res_obj)
                            results[key] = res_obj
                            done += 1
                            _tick(" (Edge Neural)")
                        else:
                            raw_mp3.unlink(missing_ok=True)
                            consec_fail += 1
                            remaining.append(spec)
                            if consec_fail >= 2:
                                edge_blocked = True

    # 3. Fallback for any scenes Edge blocked: prefer VieNeu 48kHz neural voice, then CapCut / Google if VieNeu fails
    if remaining:
        used_fallback = True
        if _is_vieneu_available():
            vn_provider = VieNeuTTSProvider(allow_fallback=False)
            for spec in remaining:
                _, key, out_p, txt, vid = spec
                persona = VOICE_PERSONAS.get(vid) or VOICE_PERSONAS["nu_tre"]
                try:
                    res_obj = await vn_provider.synthesize(txt.strip(), persona, out_p, trim_silence=trim_silence)
                except Exception:
                    res_obj = await _synthesize_google_tts_fallback(txt.strip(), persona, out_p, trim_silence=trim_silence)
                results[key] = res_obj
                done += 1
                _tick(" (VieNeu 48kHz)")
        else:
            fb_sem = asyncio.Semaphore(4)

            async def _run_fb(spec):
                nonlocal done
                _, key, out_p, txt, vid = spec
                persona = VOICE_PERSONAS.get(vid) or VOICE_PERSONAS["nu_tre"]
                async with fb_sem:
                    res_obj = await _synthesize_google_tts_fallback(txt.strip(), persona, out_p, trim_silence=trim_silence)
                    results[key] = res_obj
                    done += 1
                    _tick(" (Dự phòng)")

            await asyncio.gather(*(_run_fb(s) for s in remaining))

    return results, used_fallback


def synthesize_text_sync(text: str, voice_id: str, out_path: Path, trim_silence: bool = True) -> TTSResult:
    return asyncio.run(synthesize_text(text, voice_id, out_path, trim_silence=trim_silence))
