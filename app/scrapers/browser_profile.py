from __future__ import annotations

import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, TypeVar

from playwright.sync_api import BrowserContext, sync_playwright

from app.config import CHROME_BIN, CHROME_PROFILE_DIR

T = TypeVar("T")
_scrape_pool = ThreadPoolExecutor(max_workers=1)


def launch_login_browser(url: str = "https://www.threads.com") -> dict:
    """Open visible Chrome with persistent profile so user can log into Threads/X once."""
    CHROME_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    exe = CHROME_BIN or "chrome"
    cmd = [
        exe,
        f"--user-data-dir={CHROME_PROFILE_DIR}",
        "--no-first-run",
        "--no-default-browser-check",
        url,
    ]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"launched": True, "profile_dir": str(CHROME_PROFILE_DIR), "url": url}


def run_with_persistent_context(fn: Callable[[BrowserContext], T]) -> T:
    def _worker() -> T:
        CHROME_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        kwargs: dict = {
            "headless": True,
            "args": ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
            "viewport": {"width": 1280, "height": 900},
        }
        if CHROME_BIN:
            kwargs["executable_path"] = CHROME_BIN
        with sync_playwright() as p:
            try:
                ctx = p.chromium.launch_persistent_context(str(CHROME_PROFILE_DIR), **kwargs)
            except Exception:
                # Fallback to an isolated headless browser if chrome_profile is temporarily locked
                launch_kw = {"headless": True, "args": kwargs["args"]}
                if CHROME_BIN:
                    launch_kw["executable_path"] = CHROME_BIN
                browser = p.chromium.launch(**launch_kw)
                ctx = browser.new_context(viewport=kwargs["viewport"])
                try:
                    return fn(ctx)
                finally:
                    ctx.close()
                    browser.close()
            try:
                return fn(ctx)
            finally:
                ctx.close()

    return _scrape_pool.submit(_worker).result()
