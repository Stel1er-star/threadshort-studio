from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

APP_DIR = BASE_DIR / "app"
WEB_DIR = BASE_DIR / "web"
ASSETS_DIR = BASE_DIR / "assets"
BACKGROUNDS_DIR = ASSETS_DIR / "backgrounds"
MEMES_DIR = ASSETS_DIR / "memes"
MEME_CUTAWAY_DIR = MEMES_DIR / "cutaway"
MEME_GREENSCREEN_DIR = MEMES_DIR / "greenscreen"
MEME_STICKERS_DIR = MEMES_DIR / "stickers"
MEME_CATALOG_PATH = MEMES_DIR / "catalog.json"
SFX_DIR = ASSETS_DIR / "sfx"
BGM_DIR = ASSETS_DIR / "bgm"
FONTS_DIR = ASSETS_DIR / "fonts"
LOGOS_DIR = ASSETS_DIR / "logos"
DATA_DIR = BASE_DIR / "data"
CHROME_PROFILE_DIR = DATA_DIR / "chrome_profile"
SETTINGS_PATH = DATA_DIR / "settings.json"
WORK_DIR = DATA_DIR / "work"
OUTPUT_DIR = BASE_DIR / "output"

DEFAULT_CHROME_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]


def ensure_directories() -> None:
    for d in [
        ASSETS_DIR,
        BACKGROUNDS_DIR / "funny",
        BACKGROUNDS_DIR / "emotional",
        BACKGROUNDS_DIR / "drama",
        MEMES_DIR,
        MEME_CUTAWAY_DIR,
        MEME_GREENSCREEN_DIR,
        MEME_STICKERS_DIR,
        SFX_DIR,
        BGM_DIR / "funny",
        BGM_DIR / "emotional",
        BGM_DIR / "drama",
        FONTS_DIR,
        LOGOS_DIR,
        DATA_DIR,
        CHROME_PROFILE_DIR,
        WORK_DIR,
        OUTPUT_DIR,
    ]:
        d.mkdir(parents=True, exist_ok=True)


def find_binary(name: str) -> str:
    env_override = os.getenv(f"{name.upper()}_PATH")
    if env_override and Path(env_override).exists():
        return env_override

    local_bin = BASE_DIR / "bin" / f"{name}.exe"
    if local_bin.exists():
        return str(local_bin)

    on_path = shutil.which(name)
    if on_path:
        return on_path

    winget_links = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / f"{name}.exe"
    if winget_links.exists():
        return str(winget_links)

    winget_pkgs = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if winget_pkgs.exists():
        for match in winget_pkgs.rglob(f"{name}.exe"):
            return str(match)

    return name


def find_chrome() -> str | None:
    env_chrome = os.getenv("CHROME_PATH")
    if env_chrome and Path(env_chrome).exists():
        return env_chrome
    for candidate in DEFAULT_CHROME_PATHS:
        if Path(candidate).exists():
            return candidate
    return None


def default_settings() -> dict[str, Any]:
    return {
        "ai_provider": "gemini",
        "gemini_api_key": os.getenv("GEMINI_API_KEY", ""),
        "gemini_model": "gemini-2.5-flash",
        "openai_api_key": os.getenv("OPENAI_API_KEY", ""),
        "openai_base_url": os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        "openai_model": "gpt-4o-mini",
        "tts_provider": "capcut",
        "elevenlabs_api_key": os.getenv("ELEVENLABS_API_KEY", ""),
        "vbee_api_key": os.getenv("VBEE_API_KEY", ""),
        "default_watermark_text": "NẮNG THREADS",
        "default_watermark_avatar": "",
        "default_watermark_style": "circle",
        "default_theme": "dark",
        "default_subtitle_style": "tiktok_pop",
        "auto_ocr_images": False,
        "auto_meme": True,
        "auto_sfx": True,
        "default_bgm_volume": 0.38,
        "saved_search_topics": [],
    }


def load_settings() -> dict[str, Any]:
    ensure_directories()
    base = default_settings()
    if SETTINGS_PATH.exists():
        try:
            saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                base.update({k: v for k, v in saved.items() if v is not None})
        except Exception:
            pass
    return base


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    current = load_settings()
    for k, v in updates.items():
        if v is not None:
            current[k] = v
    SETTINGS_PATH.write_text(json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8")
    return current


FFMPEG_BIN = find_binary("ffmpeg")
FFPROBE_BIN = find_binary("ffprobe")
CHROME_BIN = find_chrome()
