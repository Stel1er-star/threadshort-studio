from __future__ import annotations

import base64
import mimetypes
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

import httpx
from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.sync_api import sync_playwright

from app.config import APP_DIR, BASE_DIR, CHROME_BIN
from app.models import CardPlatform, ChainCommentItem, ChatMessage, SceneItem, ThemeMode, XTranslateData
from app.renderer.privacy_mask import (
    PRIVACY_MASK_CSS,
    MaskStyle,
    mask_author_display,
    mask_text_html,
)

TEMPLATES_DIR = APP_DIR / "renderer" / "templates"
_jinja_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "xml"]),
)
_render_pool = ThreadPoolExecutor(max_workers=1)
_HTTP_CACHE: dict[str, str] = {}


def _to_data_uri(path_or_url: Optional[str]) -> Optional[str]:
    if not path_or_url:
        return None
    if path_or_url.startswith("data:"):
        return path_or_url
    if path_or_url.startswith(("http://", "https://")):
        if path_or_url in _HTTP_CACHE:
            return _HTTP_CACHE[path_or_url]
        try:
            hdrs = {"User-Agent": "Mozilla/5.0"}
            if "hdslb.com" in path_or_url or "bilibili.com" in path_or_url:
                hdrs["Referer"] = "https://www.bilibili.com/"
            with httpx.Client(timeout=10.0, follow_redirects=True) as client:
                r = client.get(path_or_url, headers=hdrs)
                if r.status_code == 200 and len(r.content) > 200:
                    ct = r.headers.get("content-type", "image/jpeg").split(";")[0].strip()
                    uri = f"data:{ct};base64,{base64.b64encode(r.content).decode('ascii')}"
                    _HTTP_CACHE[path_or_url] = uri
                    return uri
        except Exception:
            return None
        return None
    if path_or_url.startswith("/assets/"):
        p = BASE_DIR / path_or_url.lstrip("/")
    elif path_or_url.startswith("assets/"):
        p = BASE_DIR / path_or_url
    else:
        p = Path(path_or_url)
    if not p.exists():
        return None
    mime, _ = mimetypes.guess_type(str(p))
    mime = mime or "image/png"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def render_html_batch_sync(jobs: list[tuple[str, Path]]) -> list[Path]:
    """Render a list of (html_content, out_png_path) in one headless Chrome session."""
    if not jobs:
        return []
    launch_kwargs: dict = {
        "headless": True,
        "args": ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
    }
    if CHROME_BIN:
        launch_kwargs["executable_path"] = CHROME_BIN

    out_paths: list[Path] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kwargs)
        context = browser.new_context(
            viewport={"width": 640, "height": 1100},
            device_scale_factor=2,
        )
        page = context.new_page()
        for html, out_path in jobs:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            page.set_content(html, wait_until="load")
            loc = page.locator("#card-root")
            loc.screenshot(path=str(out_path), omit_background=True)
            out_paths.append(out_path)
        context.close()
        browser.close()
    return out_paths


def render_html_batch(jobs: list[tuple[str, Path]]) -> list[Path]:
    """Thread-safe wrapper so Playwright sync API never clashes with FastAPI asyncio loop."""
    fut = _render_pool.submit(render_html_batch_sync, jobs)
    return fut.result()


def build_threads_post_html(
    scene: SceneItem,
    theme: ThemeMode,
    hide_author: bool = False,
    hide_mentions: bool = False,
    mask_style: MaskStyle = "blur",
    known_handles: tuple[str, ...] = (),
    custom_names: tuple[str, ...] = (),
) -> str:
    tpl = _jinja_env.get_template("threads_post.html")
    imgs = [uri for uri in (_to_data_uri(i) for i in scene.images[:4]) if uri]
    am = mask_author_display(scene.author, hide=hide_author, style=mask_style, is_post=True)
    return tpl.render(
        theme=theme,
        privacy_css=PRIVACY_MASK_CSS,
        author=am["author"],
        author_blur=am["author_blur"],
        avatar_blur=am["avatar_blur"],
        avatar_anon=am["avatar_anon"],
        avatar_src=None if am["avatar_anon"] else _to_data_uri(scene.avatar_url),
        timestamp=scene.timestamp,
        display_text=mask_text_html(
            scene.display_text,
            hide_mentions=hide_mentions,
            style=mask_style,
            known_handles=known_handles,
            custom_names=custom_names,
        ),
        images=imgs,
        likes=scene.likes,
        replies=scene.replies,
        reposts=scene.reposts,
        shares=scene.shares,
    )


def build_threads_comment_html(
    scene: SceneItem,
    theme: ThemeMode,
    hide_author: bool = False,
    hide_mentions: bool = False,
    mask_style: MaskStyle = "blur",
    known_handles: tuple[str, ...] = (),
    custom_names: tuple[str, ...] = (),
) -> str:
    tpl = _jinja_env.get_template("threads_comment.html")
    imgs = [uri for uri in (_to_data_uri(i) for i in scene.images[:4]) if uri]
    am = mask_author_display(scene.author, hide=hide_author, style=mask_style, is_post=False)
    return tpl.render(
        theme=theme,
        privacy_css=PRIVACY_MASK_CSS,
        author=am["author"],
        author_blur=am["author_blur"],
        avatar_blur=am["avatar_blur"],
        avatar_anon=am["avatar_anon"],
        avatar_src=None if am["avatar_anon"] else _to_data_uri(scene.avatar_url),
        timestamp=scene.timestamp,
        display_text=mask_text_html(
            scene.display_text,
            hide_mentions=hide_mentions,
            style=mask_style,
            known_handles=known_handles,
            custom_names=custom_names,
        ),
        images=imgs,
        likes=scene.likes,
        replies=scene.replies,
        reposts=scene.reposts,
        shares=scene.shares,
    )


def build_chat_reveal_html(
    author: str,
    post_caption: str,
    messages: list[ChatMessage],
    reveal_idx: int,
    theme: ThemeMode,
    hide_author: bool = False,
    hide_mentions: bool = False,
    mask_style: MaskStyle = "blur",
    known_handles: tuple[str, ...] = (),
    custom_names: tuple[str, ...] = (),
) -> str:
    tpl = _jinja_env.get_template("chat_reveal.html")
    am = mask_author_display(author, hide=hide_author, style=mask_style, is_post=True)
    rendered_msgs = [
        {
            "sender": m.sender,
            "text": mask_text_html(
                m.text,
                hide_mentions=hide_mentions,
                style=mask_style,
                known_handles=known_handles,
                custom_names=custom_names,
            ),
        }
        for m in messages
    ]
    return tpl.render(
        theme=theme,
        privacy_css=PRIVACY_MASK_CSS,
        author=am["author"],
        author_blur=am["author_blur"],
        avatar_blur=am["avatar_blur"],
        avatar_anon=am["avatar_anon"],
        post_caption=mask_text_html(
            post_caption,
            hide_mentions=hide_mentions,
            style=mask_style,
            known_handles=known_handles,
            custom_names=custom_names,
        ),
        messages=rendered_msgs,
        reveal_idx=reveal_idx,
    )


def build_x_tweet_html(
    x: XTranslateData,
    stage: str,
    theme: ThemeMode,
    hide_author: bool = False,
    hide_mentions: bool = False,
    mask_style: MaskStyle = "blur",
    known_handles: tuple[str, ...] = (),
    custom_names: tuple[str, ...] = (),
) -> str:
    tpl = _jinja_env.get_template("x_tweet.html")
    am = mask_author_display(x.display_name, hide=hide_author, style=mask_style, is_post=True)
    hm = mask_author_display(x.handle, hide=hide_author, style=mask_style, is_post=True)
    x_view = {
        "display_name": am["author"],
        "handle": "@an_danh" if (hide_author and mask_style == "anonymous") else hm["author"],
        "verified": False if (hide_author and mask_style == "anonymous") else x.verified,
        "original_text": mask_text_html(
            x.original_text, hide_mentions=hide_mentions, style=mask_style, known_handles=known_handles, custom_names=custom_names
        ),
        "translated_text": mask_text_html(
            x.translated_text, hide_mentions=hide_mentions, style=mask_style, known_handles=known_handles, custom_names=custom_names
        ),
        "translate_label": x.translate_label,
        "tap_label": x.tap_label,
        "likes": x.likes,
        "reposts": x.reposts,
        "replies": x.replies,
        "timestamp": x.timestamp,
    }
    return tpl.render(
        theme=theme,
        privacy_css=PRIVACY_MASK_CSS,
        x=x_view,
        author_blur=am["author_blur"],
        avatar_blur=am["avatar_blur"],
        avatar_anon=am["avatar_anon"],
        avatar_src=None if am["avatar_anon"] else _to_data_uri(x.avatar_url),
        stage=stage,
    )


def build_comment_chain_html(
    items: list[ChainCommentItem],
    reveal_idx: int,
    platform: CardPlatform = "facebook",
    theme: ThemeMode = "light",
    hide_author: bool = False,
    hide_mentions: bool = False,
    mask_style: MaskStyle = "blur",
    known_handles: tuple[str, ...] = (),
    custom_names: tuple[str, ...] = (),
) -> str:
    tpl = _jinja_env.get_template("comment_chain.html")
    visible = []
    for it in items[: reveal_idx + 1]:
        imgs = [uri for uri in (_to_data_uri(i) for i in it.images[:2]) if uri]
        am = mask_author_display(it.author, hide=hide_author, style=mask_style, is_post=False)
        rep_to_val = it.reply_to
        rep_blur = False
        if rep_to_val and (hide_mentions or hide_author):
            rm = mask_author_display(rep_to_val, hide=True, style=mask_style, is_post=False)
            rep_to_val = str(rm["author"])
            rep_blur = bool(rm["author_blur"])
        visible.append(
            {
                "author": am["author"],
                "author_blur": am["author_blur"],
                "avatar_blur": am["avatar_blur"],
                "avatar_anon": am["avatar_anon"],
                "avatar_src": None if am["avatar_anon"] else _to_data_uri(it.avatar_url),
                "timestamp": it.timestamp,
                "text": mask_text_html(
                    it.text,
                    hide_mentions=hide_mentions,
                    style=mask_style,
                    known_handles=known_handles,
                    custom_names=custom_names,
                ),
                "reply_to": rep_to_val,
                "reply_blur": rep_blur,
                "is_reply": it.is_reply,
                "is_author": bool(getattr(it, "is_author", False)),
                "is_twist": it.is_twist,
                "likes": it.likes,
                "images": imgs,
            }
        )
    return tpl.render(theme=theme, privacy_css=PRIVACY_MASK_CSS, platform=platform, visible_items=visible)


def build_threads_stack_html(
    items: list[ChainCommentItem],
    reveal_idx: int,
    theme: ThemeMode = "light",
    hide_author: bool = False,
    hide_mentions: bool = False,
    mask_style: MaskStyle = "blur",
    known_handles: tuple[str, ...] = (),
    custom_names: tuple[str, ...] = (),
) -> str:
    """Render 1..N crisp stacked Threads comment cards (Secret Diary / Động Threads style)."""
    tpl = _jinja_env.get_template("threads_stack.html")
    visible = []
    for it in items[: reveal_idx + 1]:
        imgs = [uri for uri in (_to_data_uri(i) for i in it.images[:2]) if uri]
        am = mask_author_display(it.author, hide=hide_author, style=mask_style, is_post=False)
        visible.append(
            {
                "author": am["author"],
                "author_blur": am["author_blur"],
                "avatar_blur": am["avatar_blur"],
                "avatar_anon": am["avatar_anon"],
                "avatar_src": None if am["avatar_anon"] else _to_data_uri(it.avatar_url),
                "timestamp": it.timestamp,
                "text": mask_text_html(
                    it.text,
                    hide_mentions=hide_mentions,
                    style=mask_style,
                    known_handles=known_handles,
                    custom_names=custom_names,
                ),
                "is_twist": it.is_twist,
                "likes": it.likes,
                "replies": "6",
                "images": imgs,
            }
        )
    return tpl.render(theme=theme, privacy_css=PRIVACY_MASK_CSS, visible_items=visible)


def build_meme_card_html(scene: SceneItem, theme: ThemeMode = "light") -> str:
    tpl = _jinja_env.get_template("meme_card.html")
    img_src = _to_data_uri(scene.images[0]) if scene.images else None
    return tpl.render(theme=theme, display_text=scene.display_text, image_src=img_src)


def build_watermark_html(text: str, avatar_path: Optional[str], style: str = "circle") -> str:
    tpl = _jinja_env.get_template("watermark.html")
    return tpl.render(
        text=(text or "").strip(),
        avatar_src=_to_data_uri(avatar_path),
        style=style or "circle",
    )


def build_hook_banner_html(text: str, mood: str = "threads_funny") -> str:
    tpl = _jinja_env.get_template("hook_banner.html")
    if mood == "threads_emotional":
        variant = "emotional"
        kicker = "🌙 TÂM SỰ ĐÊM KHUYA"
    elif mood in ("comment_chain_twist", "threads_drama_chat"):
        variant = "twist"
        kicker = "⚡ PLOT TWIST / PHẢN DAME"
    else:
        variant = "hot"
        kicker = "🔥 TOPIC ĐANG GÂY BÃO"
    return tpl.render(text=text.strip(), variant=variant, kicker=kicker)


def build_cover_overlay_html(
    title: str,
    hook_text: Optional[str],
    watermark_text: str,
    mood: str = "threads_funny",
    watermark_avatar: Optional[str] = None,
    watermark_style: str = "circle",
) -> str:
    tpl = _jinja_env.get_template("cover_card.html")
    variant = "emotional" if mood == "threads_emotional" else "hot"
    tag_map = {
        "comment_chain_twist": "PHẢN DAME GẮT",
        "meme_rapid_list": "MEME VIRAL",
        "threads_drama_chat": "DRAMA CĂNG",
        "threads_emotional": "CHỮA LÀNH",
        "threads_photo_roast": "CHẤM ĐIỂM",
        "x_cn_translate": "X TRUNG QUỐC",
    }
    clean_title = (title or "Topic đang gây bão trên Threads").strip()
    if len(clean_title) > 95:
        clean_title = clean_title[:92].rstrip() + "..."
    return tpl.render(
        title=clean_title,
        hook_text=(hook_text or "").strip() or None,
        watermark_text=(watermark_text or "").strip(),
        avatar_src=_to_data_uri(watermark_avatar) if watermark_style != "none" else None,
        hide_brand=(watermark_style == "none") or (not (watermark_text or "").strip() and not watermark_avatar),
        tag_label=tag_map.get(mood, "TOP COMMENT"),
        variant=variant,
    )
