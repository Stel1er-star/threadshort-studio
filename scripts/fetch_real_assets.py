"""Fetch REAL viral assets (Be Vietnam Pro font, MyInstants SFX, Minecraft parkour
9:16 backgrounds, real BGM, and real cutaway + green-screen meme clips).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import httpx

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import (  # noqa: E402
    ASSETS_DIR,
    BACKGROUNDS_DIR,
    BGM_DIR,
    FFMPEG_BIN,
    FFPROBE_BIN,
    FONTS_DIR,
    MEME_CATALOG_PATH,
    MEME_CUTAWAY_DIR,
    MEME_GREENSCREEN_DIR,
    SFX_DIR,
    ensure_directories,
)

YTDLP_BIN = str(ROOT_DIR / ".venv" / "Scripts" / "yt-dlp.exe")
FFMPEG_DIR = str(Path(FFMPEG_BIN).parent) if Path(FFMPEG_BIN).exists() else ""

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
}


def _ffprobe_ok(path: Path, expect_video: bool = False) -> bool:
    if not path.exists() or path.stat().st_size < 1000:
        return False
    cmd = [
        FFPROBE_BIN,
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,width,height:format=duration",
        "-of",
        "default=noprint_wrappers=1",
        str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        return False
    out = res.stdout
    if expect_video and "codec_type=video" not in out:
        return False
    return "duration=" in out


def download_fonts() -> None:
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    fonts = {
        "BeVietnamPro-Bold.ttf": "https://github.com/google/fonts/raw/main/ofl/bevietnampro/BeVietnamPro-Bold.ttf",
        "BeVietnamPro-ExtraBold.ttf": "https://github.com/google/fonts/raw/main/ofl/bevietnampro/BeVietnamPro-ExtraBold.ttf",
    }
    with httpx.Client(timeout=30.0, follow_redirects=True, headers=HEADERS) as client:
        for fname, url in fonts.items():
            dest = FONTS_DIR / fname
            if dest.exists() and dest.stat().st_size > 20_000:
                print(f"[FONT] Exists: {fname}")
                continue
            r = client.get(url)
            r.raise_for_status()
            dest.write_bytes(r.content)
            print(f"[FONT] Downloaded {fname} ({len(r.content)} bytes)")


def _download_myinstants_mp3(urls: list[str], out_mp3: Path) -> bool:
    if _ffprobe_ok(out_mp3):
        print(f"[SFX] Exists: {out_mp3.name}")
        return True
    with httpx.Client(timeout=25.0, follow_redirects=True, headers=HEADERS) as client:
        for page_url in urls:
            try:
                r = client.get(page_url)
                if r.status_code != 200:
                    continue
                matches = re.findall(r"/media/sounds/[^\"'\s)]+\.mp3", r.text)
                for rel in matches:
                    mp3_url = f"https://www.myinstants.com{rel}"
                    mr = client.get(mp3_url)
                    if mr.status_code == 200 and len(mr.content) > 1500:
                        tmp = out_mp3.with_suffix(".raw.mp3")
                        tmp.write_bytes(mr.content)
                        # Normalize loudness & trim trailing silence cleanly
                        subprocess.run(
                            [
                                FFMPEG_BIN,
                                "-y",
                                "-i",
                                str(tmp),
                                "-af",
                                "loudnorm=I=-14:TP=-1.5:LRA=11",
                                "-t",
                                "2.5",
                                "-c:a",
                                "libmp3lame",
                                "-b:a",
                                "192k",
                                str(out_mp3),
                            ],
                            capture_output=True,
                            check=False,
                        )
                        tmp.unlink(missing_ok=True)
                        if _ffprobe_ok(out_mp3):
                            print(f"[SFX] Downloaded {out_mp3.name} from {mp3_url}")
                            return True
            except Exception as exc:
                print(f"[SFX] Failed {page_url}: {exc}")
    return False


def download_sfx() -> None:
    targets = [
        ("vine_boom.mp3", ["https://www.myinstants.com/en/search/?name=vine+boom"], "vine_boom.wav"),
        ("huh.mp3", ["https://www.myinstants.com/instant/huh-cat-meme-84807/", "https://www.myinstants.com/en/search/?name=huh+cat"], "huh.wav"),
        ("explosion.mp3", ["https://www.myinstants.com/en/search/?name=explosion+meme"], "explosion.wav"),
        ("laugh.mp3", ["https://www.myinstants.com/instant/cat-laugh-meme-1-58000/", "https://www.myinstants.com/en/search/?name=cat+laugh"], "laugh.wav"),
        ("ding.mp3", ["https://www.myinstants.com/en/search/?name=ding+sound+effect"], "ding.wav"),
        ("pop.mp3", ["https://www.myinstants.com/en/search/?name=bubble+pop"], "pop.wav"),
        ("bruh.mp3", ["https://www.myinstants.com/en/search/?name=bruh"], None),
    ]
    for fname, urls, old_wav in targets:
        dest = SFX_DIR / fname
        ok = _download_myinstants_mp3(urls, dest)
        if ok and old_wav:
            (SFX_DIR / old_wav).unlink(missing_ok=True)


def _ytdlp_download_video(query: str, out_raw: Path, max_dur: int = 360) -> bool:
    cmd = [
        YTDLP_BIN,
        "--no-playlist",
        "--quiet",
        "--no-warnings",
        "--match-filter",
        f"duration <= {max_dur}",
        "-f",
        "bestvideo[height<=1920][ext=mp4]+bestaudio[ext=m4a]/best[height<=1920][ext=mp4]/best",
        "--merge-output-format",
        "mp4",
        "-o",
        str(out_raw),
        query,
    ]
    if FFMPEG_DIR:
        cmd.extend(["--ffmpeg-location", FFMPEG_DIR])
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0 or not out_raw.exists():
        print(f"[YTDLP] Failed {query}: {res.stderr[-300:]}")
        return False
    return True


def _ytdlp_download_audio(query: str, out_raw: Path, max_dur: int = 420) -> bool:
    cmd = [
        YTDLP_BIN,
        "--no-playlist",
        "--quiet",
        "--no-warnings",
        "--match-filter",
        f"duration <= {max_dur}",
        "-f",
        "bestaudio/best",
        "-x",
        "--audio-format",
        "mp3",
        "-o",
        str(out_raw.with_suffix(".%(ext)s")),
        query,
    ]
    if FFMPEG_DIR:
        cmd.extend(["--ffmpeg-location", FFMPEG_DIR])
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0 or not out_raw.exists():
        print(f"[YTDLP-A] Failed {query}: {res.stderr[-300:]}")
        return False
    return True


def download_backgrounds() -> None:
    specs = [
        (
            BACKGROUNDS_DIR / "funny" / "minecraft_parkour_real.mp4",
            "ytsearch5:minecraft parkour gameplay no copyright shorts",
            BACKGROUNDS_DIR / "funny" / "minecraft_vibe_loop.mp4",
            2.0,
            45.0,
        ),
        (
            BACKGROUNDS_DIR / "drama" / "minecraft_lava_real.mp4",
            "ytsearch5:minecraft parkour shaders gameplay free to use",
            BACKGROUNDS_DIR / "drama" / "neon_tunnel_loop.mp4",
            10.0,
            45.0,
        ),
        (
            BACKGROUNDS_DIR / "emotional" / "night_rain_real.mp4",
            "ytsearch3:aesthetic night rain window city lights vertical 9:16 loop",
            BACKGROUNDS_DIR / "emotional" / "night_rain_loop.mp4",
            2.0,
            40.0,
        ),
    ]
    with tempfile.TemporaryDirectory() as tmpdir:
        for idx, (dest, query, old_placeholder, start_s, dur_s) in enumerate(specs):
            if _ffprobe_ok(dest, expect_video=True):
                print(f"[BG] Exists: {dest.name}")
                old_placeholder.unlink(missing_ok=True)
                continue
            raw = Path(tmpdir) / f"bg_{idx}.mp4"
            if not _ytdlp_download_video(query, raw, max_dur=1800):
                continue
            # Normalize to 1080x1920 30fps silent loop
            res = subprocess.run(
                [
                    FFMPEG_BIN,
                    "-y",
                    "-ss",
                    f"{start_s:.1f}",
                    "-i",
                    str(raw),
                    "-t",
                    f"{dur_s:.1f}",
                    "-vf",
                    "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30,format=yuv420p",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "21",
                    "-an",
                    str(dest),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode == 0 and _ffprobe_ok(dest, expect_video=True):
                print(f"[BG] Ready: {dest.name}")
                old_placeholder.unlink(missing_ok=True)
            else:
                print(f"[BG] FFmpeg failed {dest.name}: {res.stderr[-300:]}")


def download_bgm() -> None:
    specs = [
        (
            BGM_DIR / "funny" / "funny_tiktok_real.mp3",
            "ytsearch3:monkeys spinning monkeys kevin macleod no copyright",
            BGM_DIR / "funny" / "upbeat_plucky.wav",
        ),
        (
            BGM_DIR / "drama" / "drama_chill_real.mp3",
            "ytsearch3:sneaky snitch kevin macleod no copyright",
            BGM_DIR / "drama" / "tension_pulse.wav",
        ),
        (
            BGM_DIR / "emotional" / "sad_piano_real.mp3",
            "ytsearch3:sad emotional piano background music no copyright",
            BGM_DIR / "emotional" / "soft_piano_pad.wav",
        ),
    ]
    with tempfile.TemporaryDirectory() as tmpdir:
        for idx, (dest, query, old_placeholder) in enumerate(specs):
            if _ffprobe_ok(dest):
                print(f"[BGM] Exists: {dest.name}")
                old_placeholder.unlink(missing_ok=True)
                continue
            raw = Path(tmpdir) / f"bgm_{idx}.mp3"
            if not _ytdlp_download_audio(query, raw, max_dur=420):
                continue
            res = subprocess.run(
                [
                    FFMPEG_BIN,
                    "-y",
                    "-i",
                    str(raw),
                    "-t",
                    "60",
                    "-af",
                    "loudnorm=I=-18:TP=-2:LRA=11,afade=t=in:d=0.8,afade=t=out:st=58:d=2",
                    "-c:a",
                    "libmp3lame",
                    "-b:a",
                    "160k",
                    str(dest),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode == 0 and _ffprobe_ok(dest):
                print(f"[BGM] Ready: {dest.name}")
                old_placeholder.unlink(missing_ok=True)
            else:
                print(f"[BGM] FFmpeg failed {dest.name}: {res.stderr[-300:]}")


def download_memes() -> None:
    meme_specs = [
        {
            "id": "huh_cat_real",
            "name": "Mèo Huh?! (Clip thật)",
            "dest": MEME_CUTAWAY_DIR / "huh_cat_real.mp4",
            "query": "ytsearch3:huh cat meme original",
            "type": "cutaway",
            "placement": "after",
            "start": 0.0,
            "dur": 1.6,
            "scale_width": 660,
            "default_sfx": "huh",
            "intent_tags": ["shock", "confused", "absurd", "what", "ngac_nhien", "vo_tri", "kho_hieu", "bat_on"],
            "context_examples": ["Ủa gì vậy", "tóc bết hay bị sét đánh", "bị ngáo à", "translated from chinese absurd"],
        },
        {
            "id": "cat_eating_stare_real",
            "name": "Mèo Cam Ăn Hạt Nhìn Chằm Chằm",
            "dest": MEME_CUTAWAY_DIR / "cat_eating_stare_real.mp4",
            "query": "ytsearch3:crunchy cat luna eating meme",
            "type": "cutaway",
            "placement": "after",
            "start": 0.0,
            "dur": 1.8,
            "scale_width": 660,
            "default_sfx": "vine_boom",
            "intent_tags": ["sus", "dirty", "flirt", "dam", "nghi_ngo", "ca_khia", "pick_me"],
            "context_examples": ["mặt 10đ vú 1000đ", "dư thừa năng lượng", "khá dâm"],
        },
        {
            "id": "ok_guy_real",
            "name": "Anh Da Đen Cười Okay",
            "dest": MEME_CUTAWAY_DIR / "ok_guy_real.mp4",
            "query": "ytsearch3:okay black guy meme smiling",
            "type": "cutaway",
            "placement": "after",
            "start": 0.0,
            "dur": 1.6,
            "scale_width": 660,
            "default_sfx": "ding",
            "intent_tags": ["smooth", "agree", "10d", "chuan", "chinh_xac", "duyet"],
            "context_examples": ["chấm điểm", "10 điểm nhan sắc", "thật ra học hết rồi"],
        },
        {
            "id": "shocked_cat_real",
            "name": "Mèo Sốc Chấn Động (Vine Boom)",
            "dest": MEME_CUTAWAY_DIR / "shocked_cat_real.mp4",
            "query": "ytsearch3:shocked cat meme vine boom",
            "type": "cutaway",
            "placement": "after",
            "start": 0.0,
            "dur": 1.6,
            "scale_width": 660,
            "default_sfx": "vine_boom",
            "intent_tags": ["unhinged", "crazy", "chan_dong", "grok", "insane", "mind_blown"],
            "context_examples": ["Translated from Chinese by Grok", "văn thơ bất ổn", "đoạn cuối chấn động"],
        },
        {
            "id": "explosion_gs_real",
            "name": "Nổ Tung Màn Hình (Phông xanh thật)",
            "dest": MEME_GREENSCREEN_DIR / "explosion_gs_real.mp4",
            "query": "ytsearch3:explosion meme green screen no copyright",
            "type": "greenscreen",
            "placement": "during",
            "start": 0.2,
            "dur": 2.2,
            "scale_width": 640,
            "default_sfx": "explosion",
            "intent_tags": ["twist", "breakup", "savage", "chia_tay", "toang", "khet", "drama"],
            "context_examples": ["mình chia tay nha em", "kết quả của phép chia", "plot twist"],
        },
        {
            "id": "shrug_cat_gs_real",
            "name": "Mèo Nhún Vai Bất Lực (Phông xanh thật)",
            "dest": MEME_GREENSCREEN_DIR / "shrug_cat_gs_real.mp4",
            "query": "ytsearch3:cat shrugging green screen meme",
            "type": "greenscreen",
            "placement": "during",
            "start": 0.0,
            "dur": 2.2,
            "scale_width": 520,
            "default_sfx": "pop",
            "intent_tags": ["relatable", "shrug", "bat_luc", "diff", "khac_biet", "chiu"],
            "context_examples": ["nói chung khá khác biệt", "không biết nữa", "hết nói nổi"],
        },
        {
            "id": "laugh_cat_gs_real",
            "name": "Mèo Cười Cà Khịa (Phông xanh thật)",
            "dest": MEME_GREENSCREEN_DIR / "laugh_cat_gs_real.mp4",
            "query": "ytsearch3:laughing cat green screen meme",
            "type": "greenscreen",
            "placement": "during",
            "start": 0.0,
            "dur": 2.2,
            "scale_width": 520,
            "default_sfx": "laugh",
            "intent_tags": ["laugh", "funny", "roast", "buon_cuoi", "hai_huoc", "sunsilk", "haha"],
            "context_examples": ["mượt hơn sunsilk", "buồn cười thật", "câu này cũ rồi"],
        },
    ]

    catalog_items = []
    with tempfile.TemporaryDirectory() as tmpdir:
        for idx, spec in enumerate(meme_specs):
            dest: Path = spec["dest"]
            if not _ffprobe_ok(dest, expect_video=True):
                raw = Path(tmpdir) / f"meme_{idx}.mp4"
                if _ytdlp_download_video(spec["query"], raw, max_dur=90):
                    # Keep video + normalized audio
                    res = subprocess.run(
                        [
                            FFMPEG_BIN,
                            "-y",
                            "-ss",
                            f"{spec['start']:.2f}",
                            "-i",
                            str(raw),
                            "-t",
                            f"{spec['dur']:.2f}",
                            "-vf",
                            "fps=30,scale='min(720,iw)':-2,format=yuv420p",
                            "-c:v",
                            "libx264",
                            "-preset",
                            "veryfast",
                            "-crf",
                            "20",
                            "-c:a",
                            "aac",
                            "-b:a",
                            "160k",
                            str(dest),
                        ],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if res.returncode != 0 or not _ffprobe_ok(dest, expect_video=True):
                        print(f"[MEME] FFmpeg encode failed {dest.name}: {res.stderr[-250:]}")
            if _ffprobe_ok(dest, expect_video=True):
                print(f"[MEME] Ready: {dest.name}")
                item = {
                    "id": spec["id"],
                    "name": spec["name"],
                    "file": dest.relative_to(ASSETS_DIR).as_posix(),
                    "type": spec["type"],
                    "placement": spec["placement"],
                    "intent_tags": spec["intent_tags"],
                    "context_examples": spec["context_examples"],
                    "default_sfx": spec["default_sfx"],
                    "duration_sec": spec["dur"],
                    "scale_width": spec["scale_width"],
                }
                if spec["type"] == "greenscreen":
                    item.update(
                        {
                            "greenscreen_color": "0x00FF00",
                            "greenscreen_similarity": 0.24,
                            "greenscreen_blend": 0.10,
                        }
                    )
                catalog_items.append(item)

    if catalog_items:
        # Remove old procedural meme placeholders once real memes are ready
        for old_name in [
            MEME_CUTAWAY_DIR / "huh_cat.mp4",
            MEME_CUTAWAY_DIR / "explosion_twist.mp4",
            MEME_CUTAWAY_DIR / "ok_smooth.mp4",
            MEME_CUTAWAY_DIR / "mind_blown.mp4",
            MEME_GREENSCREEN_DIR / "side_eye_cat.mp4",
            MEME_GREENSCREEN_DIR / "shrug_relatable.mp4",
            MEME_GREENSCREEN_DIR / "laugh_roast.mp4",
        ]:
            old_name.unlink(missing_ok=True)
        MEME_CATALOG_PATH.write_text(json.dumps(catalog_items, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[MEME] Updated catalog.json with {len(catalog_items)} real memes!")


def fetch_all() -> None:
    ensure_directories()
    download_fonts()
    download_sfx()
    download_backgrounds()
    download_bgm()
    download_memes()


if __name__ == "__main__":
    fetch_all()
    print("REAL ASSET FETCH COMPLETE!")
