from __future__ import annotations

import asyncio
import json
import subprocess
import uuid
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from app.config import (
    ASSETS_DIR,
    BACKGROUNDS_DIR,
    BGM_DIR,
    FFMPEG_BIN,
    FFPROBE_BIN,
    LOGOS_DIR,
    MEME_CUTAWAY_DIR,
    MEME_GREENSCREEN_DIR,
    MEME_STICKERS_DIR,
    OUTPUT_DIR,
    SFX_DIR,
    WEB_DIR,
    WORK_DIR,
    ensure_directories,
    load_settings,
    save_settings,
)
from app.sfx_library import download_and_save_sfx, is_allowed_sfx_url, search_online_sfx
from app.media_library import (
    download_and_save_bgm,
    download_and_save_meme,
    is_allowed_bgm_url,
    is_allowed_meme_url,
    search_online_bgm,
    search_online_memes,
)
from app.demos import get_demo_script
from app.director.ai_director import _enrich_script_with_image_ocr, generate_director_plan
from app.director.meme_matcher import assign_contextual_memes, load_meme_catalog, save_meme_catalog
from app.ocr.image_reader import combine_caption_and_ocr, read_images_text
from app.vision.product_matcher import (
    analyze_product_image,
    rank_posts_for_product,
    score_post_product_match,
)
from app.models import (
    DirectorPlanRequest,
    MemeAsset,
    MoodId,
    ProjectScript,
    RenderJobStatus,
    ScrapeRequest,
)
from pydantic import BaseModel
from app.crawler.viral_crawler import (
    fetch_and_store_comments_for_post,
    list_niches,
    run_viral_crawl,
)
from app.db import (
    delete_channel,
    delete_crawled_post,
    delete_rendered_video,
    get_crawled_post,
    get_queue_stats,
    init_db,
    list_channels,
    list_crawl_runs,
    list_crawled_posts,
    list_rendered_videos,
    record_rendered_video,
    update_post_review_state,
    update_video_approval,
    upsert_channel,
)
from app.moderation.content_guard import filter_and_moderate_comments, moderate_text
from app.moderation.euphemisms import (
    apply_euphemisms,
    load_euphemisms,
    reset_euphemisms,
    save_euphemisms,
)
from app.presets import list_presets, list_voices
from app.renderer.bg_creator import (
    create_gradient_background,
    create_image_background,
    create_url_background,
    create_video_background,
    create_webpage_background,
)
from app.renderer.compositor import render_project_async
from app.renderer.meme_clipper import (
    clip_from_url,
    clip_local_to_bgm,
    clip_local_to_meme,
)
from app.scrapers.bilibili_scraper import cache_bilibili_video, scrape_bilibili_url
from app.scrapers.browser_profile import launch_login_browser
from app.scrapers.facebook_scraper import scrape_facebook_url
from app.scrapers.hot_hunter import (
    fetch_threads_top_comments,
    hunt_threads_hot,
    hunt_x_chinese_hot,
)
from app.scrapers.threads_scraper import scrape_threads_url
from app.scrapers.x_scraper import scrape_x_url
from app.scrapers.youtube_scraper import scrape_youtube_url
from app.tts.abbreviations import (
    apply_abbreviations,
    load_abbreviations,
    reset_abbreviations,
    save_abbreviations,
)
from app.tts.normalizer import normalize_for_tts
from app.tts.providers import synthesize_text

ensure_directories()
init_db()

app = FastAPI(title="ThreadShort Studio", version="2.0.0")

# Mount static folders
WEB_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")
app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")
app.mount("/output", StaticFiles(directory=str(OUTPUT_DIR)), name="output")

_RENDER_JOBS: dict[str, RenderJobStatus] = {}
_CRAWL_JOBS: dict[str, dict[str, Any]] = {}
_IMG_PROXY_CACHE: dict[str, tuple[bytes, str]] = {}
_ALLOWED_IMG_HOSTS = (
    "cdninstagram.com",
    "fbcdn.net",
    "threads.net",
    "threads.com",
    "twimg.com",
    "ggpht.com",
    "ytimg.com",
    "hdslb.com",
    "bilibili.com",
    "b23.tv",
    "bilivideo.com",
    "giphy.com",
    "tenor.com",
)


@app.get("/api/proxy-image")
async def api_proxy_image(url: str) -> Response:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not any(host == d or host.endswith("." + d) for d in _ALLOWED_IMG_HOSTS):
        raise HTTPException(status_code=400, detail="Unsupported image host")
    if url in _IMG_PROXY_CACHE:
        content, ctype = _IMG_PROXY_CACHE[url]
        return Response(content=content, media_type=ctype, headers={"Cache-Control": "public, max-age=3600"})
    try:
        hdrs = {"User-Agent": "Mozilla/5.0"}
        if host.endswith("hdslb.com") or host.endswith("bilibili.com"):
            hdrs["Referer"] = "https://www.bilibili.com/"
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            r = await client.get(url, headers=hdrs)
            r.raise_for_status()
            ctype = r.headers.get("content-type", "image/jpeg").split(";")[0].strip()
            if not ctype.startswith("image/"):
                raise HTTPException(status_code=400, detail="Not an image")
            if len(_IMG_PROXY_CACHE) > 250:
                _IMG_PROXY_CACHE.clear()
            _IMG_PROXY_CACHE[url] = (r.content, ctype)
            return Response(content=r.content, media_type=ctype, headers={"Cache-Control": "public, max-age=3600"})
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/proxy-video")
async def api_proxy_video(url: str) -> Response:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not any(host == d or host.endswith("." + d) for d in _ALLOWED_IMG_HOSTS):
        raise HTTPException(status_code=400, detail="Unsupported video host")
    if host.endswith("bilibili.com") or host.endswith("b23.tv"):
        loop = asyncio.get_running_loop()
        cached = await loop.run_in_executor(None, cache_bilibili_video, url)
        if not cached or not cached.exists():
            raise HTTPException(status_code=502, detail="Không tải được video Bilibili để xem trước")
        return FileResponse(str(cached), media_type="video/mp4")
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            r = await client.get(url, headers={"User-Agent": "Mozilla/5.0"})
            r.raise_for_status()
            ctype = r.headers.get("content-type", "video/mp4").split(";")[0].strip()
            if not (ctype.startswith("video/") or ctype == "application/octet-stream"):
                raise HTTPException(status_code=400, detail="Not a video")
            return Response(
                content=r.content,
                media_type="video/mp4",
                headers={"Cache-Control": "public, max-age=1800"},
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/")
async def index() -> Response:
    html_text = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    css_p = WEB_DIR / "styles.css"
    js_p = WEB_DIR / "app.js"
    css_v = int(css_p.stat().st_mtime) if css_p.exists() else 1
    js_v = int(js_p.stat().st_mtime) if js_p.exists() else 1
    html_text = html_text.replace("/static/styles.css", f"/static/styles.css?v={css_v}")
    html_text = html_text.replace("/static/app.js", f"/static/app.js?v={js_v}")
    return Response(
        content=html_text,
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.get("/api/presets")
async def api_presets() -> list[dict]:
    return [p.model_dump() for p in list_presets()]


@app.get("/api/voices")
async def api_voices() -> list[dict]:
    return [v.model_dump() for v in list_voices()]


@app.get("/api/demo/{mood}")
async def api_demo(mood: MoodId) -> dict:
    return get_demo_script(mood).model_dump()


@app.get("/api/settings")
async def api_get_settings() -> dict[str, Any]:
    s = load_settings()
    # Mask sensitive keys partially when returning to UI, keep boolean flags
    masked = dict(s)
    for k in ("gemini_api_key", "openai_api_key", "elevenlabs_api_key", "vbee_api_key"):
        val = str(s.get(k, ""))
        masked[f"{k}_set"] = bool(val)
        masked[k] = val
    return masked


@app.post("/api/settings")
async def api_save_settings(payload: dict[str, Any]) -> dict[str, Any]:
    updated = save_settings(payload)
    return {"ok": True, "settings": updated}


@app.post("/api/chrome-login")
async def api_chrome_login(url: str = "https://www.threads.net") -> dict:
    return launch_login_browser(url=url)


class HuntRequest(BaseModel):
    query: str = ""
    limit: int = 12


class AutoThreadsRequest(BaseModel):
    query: str = "góc khuất"
    mood: Optional[MoodId] = None
    watermark_text: str = "NẮNG THREADS"
    max_comments: int = 5


class CrawlStartRequest(BaseModel):
    niche_id: str = "custom_search_vn"
    custom_queries: list[str] = []
    platform: Optional[str] = None
    allow_shopping: Optional[bool] = None
    product_profile: Optional[dict[str, Any]] = None
    min_likes: Optional[int] = None
    min_replies: Optional[int] = None
    moderation_mode: str = "euphemism"
    vietnamese_only: Optional[bool] = None
    max_per_query: int = 10
    auto_fetch_comments_top_n: int = 5


class ProductMatchRequest(BaseModel):
    product_profile: dict[str, Any]
    limit: int = 40
    min_score: int = 24


class ReviewRequest(BaseModel):
    review_state: str


class ToScriptRequest(BaseModel):
    watermark_text: str = "NẮNG THREADS"
    watermark_avatar: Optional[str] = None
    watermark_style: str = "circle"
    mood: Optional[MoodId] = None
    moderation_mode: str = "euphemism"
    selected_comment_indices: Optional[list[int]] = None
    apply_euphemism: bool = True
    auto_ocr_images: Optional[bool] = None
    auto_meme: Optional[bool] = None
    auto_sfx: Optional[bool] = None


class EuphemismApplyRequest(BaseModel):
    text: Optional[str] = None
    scenes: Optional[list[dict[str, Any]]] = None
    language: str = "vi"


@app.get("/api/abbreviations")
async def api_get_abbreviations() -> dict[str, Any]:
    return {"rules": load_abbreviations()}


@app.post("/api/abbreviations")
async def api_save_abbreviations(payload: dict[str, Any]) -> dict[str, Any]:
    saved = save_abbreviations(payload.get("rules", []))
    return {"ok": True, "rules": saved}


@app.post("/api/abbreviations/reset")
async def api_reset_abbreviations() -> dict[str, Any]:
    return {"ok": True, "rules": reset_abbreviations()}


@app.post("/api/abbreviations/apply")
async def api_apply_abbreviations(req: EuphemismApplyRequest) -> dict[str, Any]:
    rules = load_abbreviations()
    all_hits: list[dict[str, str]] = []
    out_text = None
    if req.text is not None:
        out_text = normalize_for_tts(req.text, language=req.language)
        _, hits = apply_abbreviations(req.text, rules=rules)
        all_hits.extend(hits)

    out_scenes = None
    if req.scenes is not None:
        out_scenes = []
        for sc in req.scenes:
            sc_copy = dict(sc)
            disp = sc_copy.get("display_text") or ""
            if disp:
                _, hits = apply_abbreviations(disp, rules=rules)
                all_hits.extend(hits)
                sc_copy["spoken_text"] = normalize_for_tts(disp, language=req.language)
            if sc_copy.get("chat_messages"):
                new_msgs = []
                for msg in sc_copy["chat_messages"]:
                    m_copy = dict(msg)
                    m_txt = str(m_copy.get("text", ""))
                    _, m_hits = apply_abbreviations(m_txt, rules=rules)
                    all_hits.extend(m_hits)
                    m_copy["spoken_text"] = normalize_for_tts(m_txt, language=req.language)
                    new_msgs.append(m_copy)
                sc_copy["chat_messages"] = new_msgs
            if sc_copy.get("chain_items"):
                new_chain = []
                for cit in sc_copy["chain_items"]:
                    c_copy = dict(cit)
                    c_txt = str(c_copy.get("text", ""))
                    _, c_hits = apply_abbreviations(c_txt, rules=rules)
                    all_hits.extend(c_hits)
                    c_copy["spoken_text"] = normalize_for_tts(c_txt, language=req.language) if c_txt else ""
                    new_chain.append(c_copy)
                sc_copy["chain_items"] = new_chain
            if sc_copy.get("nested_replies"):
                new_nested = []
                for cit in sc_copy["nested_replies"]:
                    c_copy = dict(cit)
                    c_txt = str(c_copy.get("text", ""))
                    _, c_hits = apply_abbreviations(c_txt, rules=rules)
                    all_hits.extend(c_hits)
                    c_copy["spoken_text"] = normalize_for_tts(c_txt, language=req.language) if c_txt else ""
                    new_nested.append(c_copy)
                sc_copy["nested_replies"] = new_nested
            out_scenes.append(sc_copy)

    return {
        "text": out_text,
        "scenes": out_scenes,
        "hits": all_hits,
        "hits_count": len(all_hits),
    }


@app.get("/api/euphemisms")
async def api_get_euphemisms() -> dict[str, Any]:
    return {"rules": load_euphemisms()}


@app.post("/api/euphemisms")
async def api_save_euphemisms(payload: dict[str, Any]) -> dict[str, Any]:
    rules = payload.get("rules", [])
    saved = save_euphemisms(rules)
    return {"ok": True, "rules": saved}


@app.post("/api/euphemisms/reset")
async def api_reset_euphemisms() -> dict[str, Any]:
    return {"ok": True, "rules": reset_euphemisms()}


@app.post("/api/euphemisms/apply")
async def api_apply_euphemisms(req: EuphemismApplyRequest) -> dict[str, Any]:
    rules = load_euphemisms()
    all_hits: list[dict[str, str]] = []
    out_text = None
    if req.text is not None:
        out_text, hits = apply_euphemisms(req.text, rules=rules)
        all_hits.extend(hits)

    out_scenes = None
    if req.scenes is not None:
        out_scenes = []
        for sc in req.scenes:
            sc_copy = dict(sc)
            disp = sc_copy.get("display_text") or ""
            spoken_existing = sc_copy.get("spoken_text") or ""
            if disp or spoken_existing:
                new_disp = disp
                hits: list[dict[str, str]] = []
                if disp:
                    new_disp, hits = apply_euphemisms(disp, rules=rules)
                    sc_copy["display_text"] = new_disp
                    all_hits.extend(hits)
                spoken_src = spoken_existing or new_disp
                new_spoken, s_hits = apply_euphemisms(spoken_src, rules=rules)
                if hits and new_spoken == spoken_src and not spoken_existing:
                    new_spoken = new_disp
                sc_copy["spoken_text"] = normalize_for_tts(new_spoken, language=req.language)
                all_hits.extend(s_hits)
            if sc_copy.get("x_data") and isinstance(sc_copy["x_data"], dict):
                xd = dict(sc_copy["x_data"])
                if xd.get("translated_text"):
                    new_tr, x_hits = apply_euphemisms(xd["translated_text"], rules=rules)
                    xd["translated_text"] = new_tr
                    sc_copy["display_text"] = new_tr
                    sc_copy["spoken_text"] = normalize_for_tts(new_tr, language=req.language)
                    all_hits.extend(x_hits)
                sc_copy["x_data"] = xd
            if sc_copy.get("chat_messages"):
                new_msgs = []
                for msg in sc_copy["chat_messages"]:
                    m_copy = dict(msg)
                    m_txt, m_hits = apply_euphemisms(str(m_copy.get("text", "")), rules=rules)
                    m_copy["text"] = m_txt
                    m_copy["spoken_text"] = normalize_for_tts(m_txt, language=req.language)
                    all_hits.extend(m_hits)
                    new_msgs.append(m_copy)
                sc_copy["chat_messages"] = new_msgs
            if sc_copy.get("chain_items"):
                new_chain = []
                for cit in sc_copy["chain_items"]:
                    c_copy = dict(cit)
                    c_txt, c_hits = apply_euphemisms(str(c_copy.get("text", "")), rules=rules)
                    c_copy["text"] = c_txt
                    c_copy["spoken_text"] = normalize_for_tts(c_txt, language=req.language) if c_txt else ""
                    all_hits.extend(c_hits)
                    new_chain.append(c_copy)
                sc_copy["chain_items"] = new_chain
            if sc_copy.get("nested_replies"):
                new_nested = []
                for cit in sc_copy["nested_replies"]:
                    c_copy = dict(cit)
                    c_txt, c_hits = apply_euphemisms(str(c_copy.get("text", "")), rules=rules)
                    c_copy["text"] = c_txt
                    c_copy["spoken_text"] = normalize_for_tts(c_txt, language=req.language) if c_txt else ""
                    all_hits.extend(c_hits)
                    new_nested.append(c_copy)
                sc_copy["nested_replies"] = new_nested
            out_scenes.append(sc_copy)

    return {
        "text": out_text,
        "scenes": out_scenes,
        "hits": all_hits,
        "hits_count": len(all_hits),
    }


@app.post("/api/vision/analyze-product")
async def api_vision_analyze_product(
    image: UploadFile = File(...),
    hint: str = Form(""),
) -> dict[str, Any]:
    """Identify a seller's product photo (upload or camera capture) and generate matching VN social queries."""
    raw = await image.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Chưa nhận được ảnh sản phẩm.")
    if len(raw) > 15 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Ảnh quá lớn (tối đa 15MB).")
    try:
        result = await analyze_product_image(raw, mime=image.content_type or "image/jpeg", user_hint=hint)
        # Also report how many already-crawled posts in the local queue match right away
        existing_posts = list_crawled_posts(review_state="fresh", limit=200)
        matched_existing = rank_posts_for_product(existing_posts, result, min_score=28)
        result["existing_matches_count"] = len(matched_existing)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Lỗi nhận diện ảnh sản phẩm: {str(exc)[:220]}") from exc


@app.post("/api/crawler/match-product")
async def api_crawler_match_product(req: ProductMatchRequest) -> dict[str, Any]:
    """Instantly find & rank already-crawled posts in SQLite that match the uploaded product."""
    posts = list_crawled_posts(review_state="all", limit=250)
    eligible = [p for p in posts if p.get("moderation_status") != "rejected"]
    matched = rank_posts_for_product(eligible, req.product_profile, min_score=req.min_score)[: req.limit]
    return {
        "count": len(matched),
        "posts": matched,
    }


@app.get("/api/crawler/niches")
async def api_crawler_niches() -> list[dict[str, Any]]:
    return list_niches()


@app.get("/api/crawler/stats")
async def api_crawler_stats() -> dict[str, Any]:
    return {
        "queue": get_queue_stats(),
        "recent_runs": list_crawl_runs(limit=8),
    }


async def _run_crawl_job(job_id: str, req: CrawlStartRequest) -> None:
    job = _CRAWL_JOBS[job_id]
    job["status"] = "running"

    def on_progress(pct: int, msg: str) -> None:
        job["progress"] = pct
        job["message"] = msg

    loop = asyncio.get_running_loop()
    try:
        summary = await loop.run_in_executor(
            None,
            lambda: run_viral_crawl(
                niche_id=req.niche_id,
                custom_queries=req.custom_queries or None,
                min_likes=req.min_likes,
                min_replies=req.min_replies,
                moderation_mode=req.moderation_mode,
                vietnamese_only=req.vietnamese_only,
                max_per_query=req.max_per_query,
                auto_fetch_comments_top_n=req.auto_fetch_comments_top_n,
                progress_cb=on_progress,
                platform=req.platform,
                allow_shopping=req.allow_shopping,
            ),
        )
        if req.product_profile and summary.get("touched_post_ids"):
            touched_posts = list_crawled_posts(ids=summary["touched_post_ids"], limit=100)
            p_scores: dict[str, dict[str, Any]] = {}
            for tp in touched_posts:
                p_scores[str(tp["id"])] = score_post_product_match(tp, req.product_profile)
            summary["product_scores"] = p_scores
        job["status"] = "completed"
        job["progress"] = 100
        job["message"] = summary["message"]
        job["summary"] = summary
    except Exception as exc:
        job["status"] = "failed"
        job["message"] = str(exc)


@app.post("/api/crawler/start")
async def api_crawler_start(req: CrawlStartRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
    job_id = f"cjob_{uuid.uuid4().hex[:10]}"
    _CRAWL_JOBS[job_id] = {
        "job_id": job_id,
        "status": "queued",
        "progress": 0,
        "message": "Đang khởi tạo...",
        "summary": None,
    }
    background_tasks.add_task(_run_crawl_job, job_id, req)
    return _CRAWL_JOBS[job_id]


@app.get("/api/crawler/jobs/{job_id}")
async def api_crawler_job_status(job_id: str) -> dict[str, Any]:
    job = _CRAWL_JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Crawl job not found")
    return job


@app.get("/api/crawler/posts")
async def api_crawler_posts(
    moderation_status: str = "all",
    review_state: str = "all",
    niche_id: str = "all",
    sort_by: str = "newest",
    limit: int = 60,
    ids: str = "",
    q: str = "",
) -> list[dict[str, Any]]:
    id_list = [int(x) for x in ids.split(",") if x.strip().isdigit()] if ids else None
    return list_crawled_posts(
        moderation_status=moderation_status,
        review_state=review_state,
        niche_id=niche_id,
        sort_by=sort_by,
        limit=limit,
        ids=id_list,
        search=q or None,
    )


@app.post("/api/crawler/posts/{post_id}/fetch-comments")
async def api_crawler_fetch_comments(post_id: int, moderation_mode: str = "euphemism") -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    try:
        return await loop.run_in_executor(None, fetch_and_store_comments_for_post, post_id, moderation_mode)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/crawler/posts/{post_id}/review")
async def api_crawler_review(post_id: int, req: ReviewRequest) -> dict[str, Any]:
    if req.review_state not in ("approved", "rejected", "new", "used"):
        raise HTTPException(status_code=400, detail="Invalid review_state")
    updated = update_post_review_state(post_id, req.review_state)
    if not updated:
        raise HTTPException(status_code=404, detail="Post not found")
    return updated


async def _build_script_for_post(
    post: dict[str, Any],
    watermark_text: str,
    mood_override: Optional[MoodId] = None,
    moderation_mode: str = "euphemism",
    selected_comment_indices: Optional[list[int]] = None,
    apply_euphemism: bool = True,
    auto_ocr_images: Optional[bool] = None,
    watermark_avatar: Optional[str] = None,
    watermark_style: str = "circle",
    auto_meme: Optional[bool] = None,
    auto_sfx: Optional[bool] = None,
) -> ProjectScript:
    loop = asyncio.get_running_loop()
    is_shopping_post = post.get("niche_id") in (
        "custom_search_vn",
        "seasonal_noel_vn",
        "seasonal_tet_vn",
        "shopping_review_vn",
    )
    is_spicy_niche = is_shopping_post or post.get("niche_id") in (
        "topic_confession_vn",
        "spicy_vn",
        "ragebait_trend_vn",
        "absurd_funny_vn",
        "yt_chains_vn",
        "fb_chains_vn",
    )
    eff_mod_mode = (
        "raw"
        if moderation_mode == "raw"
        else ("euphemism" if (is_spicy_niche or moderation_mode == "euphemism") else moderation_mode)
    )
    if post["platform"] in ("threads", "facebook") and not post.get("comments"):
        post = await loop.run_in_executor(None, fetch_and_store_comments_for_post, post["id"], eff_mod_mode)

    if post["platform"] == "x":
        tr_text = post["post_text"]
        if apply_euphemism and eff_mod_mode == "euphemism":
            tr_text, _ = apply_euphemisms(tr_text)
        return await generate_director_plan(
            DirectorPlanRequest(
                mood=mood_override or "x_cn_translate",
                language="vi",
                watermark_text=watermark_text,
                x_items=[
                    {
                        "display_name": post["author"],
                        "handle": "@x_cn",
                        "original_text": post["post_text"],
                        "translated_text": tr_text,
                        "likes": post["likes_raw"],
                    }
                ],
            )
        )

    raw_post_text = post["post_text"]
    if apply_euphemism:
        if eff_mod_mode == "euphemism":
            raw_post_text, _ = apply_euphemisms(raw_post_text)
        elif post.get("cleaned_text"):
            raw_post_text = post["cleaned_text"]

    all_cmts = post.get("comments") or []
    clean_comments = []

    if selected_comment_indices is not None:
        # User explicitly reviewed & picked exact comments to bring into Studio!
        for idx in selected_comment_indices[:16]:
            if 0 <= idx < len(all_cmts):
                c = all_cmts[idx]
                c_imgs = c.get("images") or []
                c_vids = c.get("videos") or []
                raw_c = str(c.get("text", "")).strip()
                if apply_euphemism:
                    c_text, _ = apply_euphemisms(raw_c)
                else:
                    c_text = raw_c
                clean_comments.append(
                    {
                        "author": c["author"],
                        "avatar_url": c.get("avatar_url"),
                        "timestamp": c.get("timestamp", "1 giờ"),
                        "text": c_text,
                        "images": c_imgs,
                        "videos": c_vids,
                        "likes": c.get("likes", "0"),
                        "replies": c.get("replies", "0"),
                        "score": c.get("score", 0),
                        "is_reply": bool(c.get("is_reply", False)),
                        "is_author": bool(c.get("is_author", False)),
                        "reply_to": c.get("reply_to"),
                        "enabled": True,
                        "auto_selected": True,
                    }
                )
    else:
        max_auto = 16 if is_spicy_niche else 12
        for c in all_cmts:
            c_imgs = c.get("images") or []
            c_vids = c.get("videos") or []
            raw_c = str(c.get("text", "")).strip()
            if c.get("filter_tag") == "ad":
                continue
            if eff_mod_mode in ("euphemism", "raw"):
                # For ragebait/spicy/euphemism/raw posts, keep ALL non-ad comments except real spam/scam/violence
                mod_c = moderate_text(
                    raw_c,
                    mode=eff_mod_mode,
                    is_comment=True,
                    has_images=bool(c_imgs or c_vids),
                    allow_shopping=is_shopping_post,
                )
                hard_blocked = any(
                    f in mod_c.get("flags", [])
                    for f in ("gambling_scam", "violence_selfharm", "illegal_finance", "spam_promo", "external_link", "phone_pii")
                )
                if hard_blocked:
                    continue
                c_text = mod_c["cleaned_text"] if apply_euphemism else raw_c
            else:
                if c.get("moderation_status", "approved") == "rejected":
                    continue
                c_text = (c.get("cleaned_text") or raw_c) if apply_euphemism else raw_c
            if not c_text and not c_imgs and not c_vids:
                continue
            clean_comments.append(
                {
                    "author": c["author"],
                    "avatar_url": c.get("avatar_url"),
                    "timestamp": c.get("timestamp", "1 giờ"),
                    "text": c_text,
                    "images": c_imgs,
                    "videos": c_vids,
                    "likes": c.get("likes", "0"),
                    "replies": c.get("replies", "0"),
                    "score": c.get("score", 0),
                    "is_reply": bool(c.get("is_reply", False)),
                    "is_author": bool(c.get("is_author", False)),
                    "reply_to": c.get("reply_to"),
                    "filter_tag": c.get("filter_tag"),
                    "filter_reason": c.get("filter_reason"),
                    "enabled": c.get("enabled"),
                    "auto_selected": c.get("auto_selected"),
                }
            )
            if len(clean_comments) >= max_auto:
                break

    eff_mood = mood_override or post.get("suggested_mood") or ("comment_chain_twist" if post["platform"] in ("youtube", "facebook") else "threads_funny")

    return await generate_director_plan(
        DirectorPlanRequest(
            raw_text=raw_post_text,
            mood=eff_mood,
            source_platform=post["platform"],
            post_author=post["author"],
            post_avatar=post.get("avatar_url"),
            post_timestamp=post.get("timestamp") or "1 giờ",
            post_likes=post.get("likes_raw") or "0",
            post_replies=post.get("replies_raw") or "0",
            post_images=post.get("images") or [],
            post_videos=post.get("videos") or [],
            comments=clean_comments,
            watermark_text=watermark_text,
            watermark_avatar=watermark_avatar,
            watermark_style=watermark_style if watermark_style in ("circle", "original", "none") else "circle",  # type: ignore[arg-type]
            apply_euphemism=apply_euphemism,
            auto_ocr_images=auto_ocr_images,
            auto_meme=auto_meme,
            auto_sfx=auto_sfx,
            smart_comment_filter=(selected_comment_indices is None),
        )
    )


@app.post("/api/crawler/posts/{post_id}/to-script")
async def api_crawler_to_script(post_id: int, req: ToScriptRequest) -> dict[str, Any]:
    post = get_crawled_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    plan = await _build_script_for_post(
        post,
        watermark_text=req.watermark_text,
        mood_override=req.mood,
        moderation_mode=req.moderation_mode,
        selected_comment_indices=req.selected_comment_indices,
        apply_euphemism=req.apply_euphemism,
        auto_ocr_images=req.auto_ocr_images,
        watermark_avatar=req.watermark_avatar,
        watermark_style=req.watermark_style,
        auto_meme=req.auto_meme,
        auto_sfx=req.auto_sfx,
    )
    update_post_review_state(post_id, "used")
    return {"post_id": post_id, "source_url": post["url"], "script": plan.model_dump()}


class BatchRenderRequest(BaseModel):
    post_ids: list[int]
    watermark_text: str = "NẮNG THREADS"
    channel_name: str = "NẮNG THREADS"
    mood: Optional[MoodId] = None
    moderation_mode: str = "euphemism"


async def _run_batch_render_job(job_id: str, req: BatchRenderRequest) -> None:
    job = _RENDER_JOBS[job_id]
    job.status = "running"
    total = max(1, len(req.post_ids))
    last_out: Optional[Path] = None
    last_dur = 0.0

    try:
        for i, pid in enumerate(req.post_ids):
            post = get_crawled_post(pid)
            if not post:
                continue
            base_pct = int(100 * (i / total))
            job.progress = max(5, base_pct)
            job.stage = f"[{i+1}/{total}] Đang chuẩn bị kịch bản @{post['author']}..."

            script = await _build_script_for_post(
                post,
                watermark_text=req.watermark_text,
                mood_override=req.mood,
                moderation_mode=req.moderation_mode,
            )

            def _prog(sub_pct: int, msg: str, idx=i) -> None:
                overall = int(((idx + (sub_pct / 100.0)) / total) * 100)
                job.progress = max(5, min(99, overall))
                job.stage = f"[{idx+1}/{total}] {msg}"

            out_path, dur = await render_project_async(script, progress_cb=_prog)
            last_out = out_path
            last_dur = dur
            update_post_review_state(pid, "used")
            record_rendered_video(
                {
                    "job_id": job_id,
                    "post_id": pid,
                    "channel_name": req.channel_name or req.watermark_text,
                    "title": script.title,
                    "mood": script.mood,
                    "filename": out_path.name,
                    "duration_sec": round(dur, 2),
                    "safety_score": post.get("safety_score", 95),
                    "viral_score": post.get("viral_score", 80),
                    "caption": script.suggested_caption,
                    "hashtags": script.suggested_hashtags,
                    "approval_status": "pending_approval",
                    "source_url": post["url"],
                }
            )

        job.status = "completed"
        job.progress = 100
        job.stage = f"Hoàn tất {len(req.post_ids)} video!"
        if last_out:
            job.output_filename = last_out.name
            job.output_url = f"/output/{last_out.name}"
            job.duration_sec = round(last_dur, 2)
    except Exception as exc:
        job.status = "failed"
        job.stage = "Failed"
        job.error = str(exc)


@app.post("/api/crawler/batch-render")
async def api_crawler_batch_render(req: BatchRenderRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
    if not req.post_ids:
        raise HTTPException(status_code=400, detail="No post_ids selected")
    job_id = f"batch_{uuid.uuid4().hex[:8]}"
    status = RenderJobStatus(job_id=job_id, status="queued", progress=0, stage="Queued batch render")
    _RENDER_JOBS[job_id] = status
    background_tasks.add_task(_run_batch_render_job, job_id, req)
    return status.model_dump()


@app.delete("/api/crawler/posts/{post_id}")
async def api_crawler_delete(post_id: int) -> dict[str, bool]:
    delete_crawled_post(post_id)
    return {"ok": True}


@app.post("/api/auto-from-threads")
async def api_auto_from_threads(req: AutoThreadsRequest) -> dict:
    """1-click live pipeline: hunt hot Threads -> pick top post with replies -> scrape top comments -> plan storyboard."""
    loop = asyncio.get_running_loop()
    hunted = await loop.run_in_executor(None, hunt_threads_hot, req.query, 10)
    posts = hunted.get("posts", [])
    if not posts:
        raise HTTPException(status_code=404, detail=hunted.get("message") or "Không tìm thấy bài Threads nào.")

    # Prefer posts with actual replies (score/replies > 0)
    chosen = next((p for p in posts if p.get("replies") not in ("0", "", None)), posts[0])
    scraped = await loop.run_in_executor(None, fetch_threads_top_comments, chosen["url"], req.max_comments)
    if not scraped.get("post_text"):
        scraped["post_text"] = chosen["text"]
        scraped["post_author"] = chosen["author"]
        scraped["post_avatar"] = chosen.get("avatar_url")
        scraped["post_timestamp"] = chosen.get("timestamp")
        scraped["post_likes"] = chosen.get("likes")
        scraped["post_replies"] = chosen.get("replies")

    clean_cmts = [
        c
        for c in filter_and_moderate_comments(scraped.get("comments") or [], mode="strict", vietnamese_only=True)
        if c.get("moderation_status") != "rejected"
    ]
    for c in clean_cmts:
        c["text"] = c.get("cleaned_text") or c["text"]

    plan = await generate_director_plan(
        DirectorPlanRequest(
            raw_text=scraped["post_text"],
            mood=req.mood or chosen.get("suggested_mood"),
            post_author=scraped.get("post_author"),
            post_avatar=scraped.get("post_avatar"),
            post_timestamp=scraped.get("post_timestamp"),
            post_likes=scraped.get("post_likes"),
            post_replies=scraped.get("post_replies"),
            post_images=scraped.get("images") or [],
            comments=clean_cmts,
            watermark_text=req.watermark_text,
        )
    )
    return {
        "source_url": chosen["url"],
        "script": plan.model_dump(),
    }


@app.post("/api/hunt/threads")
async def api_hunt_threads(req: HuntRequest) -> dict:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, hunt_threads_hot, req.query, req.limit)


@app.post("/api/hunt/x")
async def api_hunt_x(req: HuntRequest) -> dict:
    loop = asyncio.get_running_loop()
    q = req.query.strip() or "lang:zh min_faves:3000"
    return await loop.run_in_executor(None, hunt_x_chinese_hot, q, req.limit)


@app.post("/api/assets/fetch-real")
async def api_fetch_real_assets() -> dict:
    from scripts.fetch_real_assets import fetch_all

    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, fetch_all)
    return {"ok": True}


@app.post("/api/scrape")
async def api_scrape(req: ScrapeRequest) -> dict:
    u = req.url.strip()
    if not u:
        raise HTTPException(status_code=400, detail="URL trống, vui lòng dán link bài viết.")
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    lower = u.lower()
    loop = asyncio.get_running_loop()
    try:
        if "x.com" in lower or "twitter.com" in lower:
            return await loop.run_in_executor(None, scrape_x_url, u)
        if "youtube.com" in lower or "youtu.be" in lower:
            return await loop.run_in_executor(None, scrape_youtube_url, u, 15)
        if "bilibili.com" in lower or "b23.tv" in lower:
            return await loop.run_in_executor(None, scrape_bilibili_url, u, 12)
        if "facebook.com" in lower or "fb.watch" in lower or "fb.com" in lower:
            return await loop.run_in_executor(None, scrape_facebook_url, u, 12)
        res = await loop.run_in_executor(None, fetch_threads_top_comments, u, 32)
        if res.get("post_text") or res.get("images") or res.get("videos"):
            return res
        return await loop.run_in_executor(None, scrape_threads_url, u)
    except Exception as exc:
        msg = str(exc)
        low_msg = msg.lower()
        if "target page, context or browser has been closed" in low_msg or "singleton" in low_msg or "profile" in low_msg:
            raise HTTPException(
                status_code=503,
                detail="Trình duyệt Chrome đăng nhập đang mở nên khóa hồ sơ. Hãy đóng cửa sổ Chrome đăng nhập Threads rồi bấm Lấy bài lại nhé!",
            ) from exc
        if "timeout" in low_msg:
            raise HTTPException(
                status_code=504,
                detail="Tải bài bị quá thời gian (mạng chậm hoặc Threads chặn tạm). Bro bấm Lấy bài lại sau vài giây nhé!",
            ) from exc
        raise HTTPException(status_code=502, detail=f"Không lấy được bài từ link này: {msg[:220]}") from exc


@app.post("/api/director/plan")
async def api_director_plan(req: DirectorPlanRequest) -> dict:
    try:
        plan = await generate_director_plan(req)
        return plan.model_dump()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Lỗi dựng kịch bản: {str(exc)[:220]}") from exc


class OCRImagesRequest(BaseModel):
    images: list[str]
    caption: str = ""
    apply_euphemism: bool = True
    language: str = "vi"


class OCRScriptRequest(BaseModel):
    script: ProjectScript
    apply_euphemism: bool = True
    force: bool = True


@app.post("/api/ocr/images")
async def api_ocr_images(req: OCRImagesRequest) -> dict[str, Any]:
    """Read Vietnamese text / chat bubbles from 1..3 images attached to a single scene."""
    if not req.images:
        return {"ocr_text": "", "combined_text": req.caption, "spoken_text": req.caption, "is_chat": False, "turns": [], "engine": "none", "euphemism_hits": []}
    res = await read_images_text(req.images, max_images=3)
    ocr_txt = res.text.strip()
    hits: list[dict[str, str]] = []
    if ocr_txt and req.apply_euphemism:
        ocr_txt, hits = apply_euphemisms(ocr_txt)
    combined = combine_caption_and_ocr(req.caption, ocr_txt) if ocr_txt else req.caption
    spoken = normalize_for_tts(combined, language=req.language) if combined else ""
    return {
        "ocr_text": ocr_txt,
        "combined_text": combined,
        "spoken_text": spoken,
        "is_chat": res.is_chat,
        "turns": res.turns,
        "engine": res.engine,
        "euphemism_hits": hits,
    }


@app.post("/api/ocr/script")
async def api_ocr_script(req: OCRScriptRequest) -> dict[str, Any]:
    """Run hybrid image OCR across all scenes with attached images in the current Studio script."""
    plan = req.script.model_copy(deep=True)
    scenes_read, engine = await _enrich_script_with_image_ocr(
        plan,
        apply_euphemism=req.apply_euphemism,
        force_all=req.force,
    )
    if scenes_read > 0 and (plan.auto_meme or plan.auto_sfx):
        plan.scenes = assign_contextual_memes(
            plan.scenes,
            plan.mood,
            auto_meme=plan.auto_meme,
            auto_sfx=plan.auto_sfx,
        )
    return {
        "script": plan.model_dump(),
        "scenes_read": scenes_read,
        "engine": engine,
    }


class AutoMemesRequest(BaseModel):
    script: ProjectScript
    auto_meme: bool = True
    auto_sfx: bool = True


@app.post("/api/studio/auto-memes")
async def api_studio_auto_memes(req: AutoMemesRequest) -> dict[str, Any]:
    """Re-run contextual meme & SFX assignment on an existing Studio script on demand."""
    plan = req.script.model_copy(deep=True)
    for sc in plan.scenes:
        if sc.kind == "meme_cutaway":
            continue
        if req.auto_meme:
            sc.meme_id = None
            sc.meme_reason = None
            for m in sc.chat_messages:
                m.meme_id = None
        if req.auto_sfx:
            sc.sfx = None
            for m in sc.chat_messages:
                m.sfx = None
    plan.auto_meme = req.auto_meme
    plan.auto_sfx = req.auto_sfx
    plan.scenes = assign_contextual_memes(
        plan.scenes,
        plan.mood,
        auto_meme=req.auto_meme,
        auto_sfx=req.auto_sfx,
    )
    return {"script": plan.model_dump()}


class ConvertFormRequest(BaseModel):
    script: ProjectScript
    target_mood: MoodId


@app.post("/api/studio/convert-form")
async def api_convert_studio_form(req: ConvertFormRequest) -> dict:
    """Convert an existing Studio script's scenes into a different video format/layout while keeping bg/bgm/watermark."""
    src = req.script
    target = req.target_mood
    post_author = "user.threads"
    post_avatar = None
    post_ts = "1 giờ"
    post_likes = "1,2K"
    post_replies = "96"
    post_text = ""
    post_images: list[str] = []
    comments: list[dict[str, Any]] = []
    source_plat = "threads"

    for sc in src.scenes:
        if sc.kind in ("comment_chain", "threads_stack") and sc.chain_items:
            source_plat = "threads" if sc.kind == "threads_stack" else sc.card_platform
            for ci, it in enumerate(sc.chain_items):
                if not post_text and ci == 0 and sc.kind == "comment_chain":
                    post_author = it.author
                    post_avatar = it.avatar_url
                    post_ts = it.timestamp
                    post_likes = it.likes
                    post_text = it.text
                    post_images = list(it.images)
                else:
                    comments.append(
                        {
                            "author": it.author,
                            "avatar_url": it.avatar_url,
                            "timestamp": it.timestamp,
                            "text": it.text,
                            "images": list(it.images),
                            "likes": it.likes,
                            "is_reply": it.is_reply,
                            "is_author": bool(getattr(it, "is_author", False)),
                            "reply_to": it.reply_to,
                        }
                    )
        elif sc.kind == "chat_reveal" and sc.chat_messages:
            if not post_text:
                post_author = sc.author
                post_text = sc.display_text
            for m in sc.chat_messages:
                comments.append({"author": m.name or ("Nữ" if m.sender == "right" else "Nam"), "text": m.text})
        elif sc.kind == "photo_slide":
            post_images.extend(sc.images)
        elif sc.kind == "x_translate" and sc.x_data:
            if not post_text:
                post_author = sc.x_data.display_name
                post_text = sc.x_data.translated_text or sc.x_data.original_text
            else:
                comments.append({"author": sc.x_data.display_name, "text": sc.x_data.translated_text or sc.x_data.original_text})
        else:
            if not post_text:
                post_author = sc.author
                post_avatar = sc.avatar_url
                post_ts = sc.timestamp
                post_likes = sc.likes
                post_replies = sc.replies
                post_text = sc.display_text
                post_images.extend(sc.images)
            else:
                comments.append(
                    {
                        "author": sc.author,
                        "avatar_url": sc.avatar_url,
                        "timestamp": sc.timestamp,
                        "text": sc.display_text,
                        "images": list(sc.images),
                        "likes": sc.likes,
                        "replies": sc.replies,
                    }
                )
                for nr in (sc.nested_replies or []):
                    if nr.enabled:
                        comments.append(
                            {
                                "author": nr.author,
                                "avatar_url": nr.avatar_url,
                                "timestamp": nr.timestamp,
                                "text": nr.text,
                                "images": list(nr.images),
                                "likes": nr.likes,
                                "is_reply": True,
                                "is_author": bool(nr.is_author),
                                "reply_to": nr.reply_to or sc.author,
                                "enabled": True,
                                "auto_selected": True,
                            }
                        )

    raw_for_chat = post_text
    if target == "threads_drama_chat" and comments:
        chat_lines = [post_text] + [
            f"{'Nữ' if i % 2 == 1 else 'Nam'}: {c['text']}" for i, c in enumerate(comments[:5]) if c.get("text")
        ]
        raw_for_chat = "\n".join(chat_lines)
        comments_arg: list[dict[str, Any]] = []
    else:
        comments_arg = comments

    new_plan = await generate_director_plan(
        DirectorPlanRequest(
            raw_text=raw_for_chat or src.title,
            mood=target,
            language=src.language,
            source_platform=source_plat,
            post_author=post_author,
            post_avatar=post_avatar,
            post_timestamp=post_ts,
            post_likes=post_likes,
            post_replies=post_replies,
            post_images=post_images[:4],
            comments=comments_arg,
            watermark_text=src.watermark_text,
            watermark_avatar=src.watermark_avatar,
            watermark_style=src.watermark_style,
            auto_meme=src.auto_meme,
            auto_sfx=src.auto_sfx,
        )
    )
    new_plan.background_file = src.background_file
    new_plan.bgm_file = src.bgm_file
    new_plan.card_position = src.card_position
    new_plan.card_animation = src.card_animation
    new_plan.hook_banner_text = src.hook_banner_text
    new_plan.auto_trim_silence = src.auto_trim_silence
    new_plan.auto_meme = src.auto_meme
    new_plan.auto_sfx = src.auto_sfx
    new_plan.watermark_avatar = src.watermark_avatar
    new_plan.watermark_style = src.watermark_style
    new_plan.hide_post_author = src.hide_post_author
    new_plan.hide_comment_authors = src.hide_comment_authors
    new_plan.hide_mentioned_names = src.hide_mentioned_names
    new_plan.mask_name_style = src.mask_name_style
    new_plan.custom_mask_names = list(src.custom_mask_names or [])
    return new_plan.model_dump()


class SuggestHookRequest(BaseModel):
    mood: str = "threads_funny"
    title: str = ""
    text: str = ""


@app.post("/api/studio/suggest-hook")
async def api_suggest_hook(req: SuggestHookRequest) -> dict[str, Any]:
    """Generate punchy Vietnamese 2-second opening hook banner suggestions matched to mood & content."""
    low = f"{req.title} {req.text}".lower()
    mood = req.mood
    hooks: list[str] = []

    if any(k in low for k in ("có đá được", "rage bait", "tranh cãi", "quan điểm", "50/50", "lương dưới")):
        hooks.extend([
            "Câu hỏi gây tranh cãi nhất hôm nay 🔥",
            "Đọc tới cmt cuối mới thấy pha phản dame cực gắt 💀",
            "Cư dân mạng chia phe cãi nhau nảy lửa ⚡",
            "Phe nào đúng đây anh em? 👇",
        ])
    if mood == "comment_chain_twist":
        hooks.extend([
            "Pha phản dame đi vào lòng đất 💀",
            "Tưởng nói đùa ai ngờ plot twist cực khét ⚡",
            "Đọc tới dòng cuối mới sảng 😭",
            "Cú bẻ lái 180 độ không ai ngờ tới 🔥",
        ])
    elif mood == "threads_drama_chat":
        hooks.extend([
            "Đoạn tin nhắn khiến người xem cạn lời 💀",
            "Plot twist đoạn cuối căng cực ⚡",
            "Đọc tin nhắn này xong hết muốn yêu luôn 😭",
            "Pha quay xe đỉnh cao nhất tuần 🔥",
        ])
    elif mood == "threads_emotional":
        hooks.extend([
            "Đọc xong tự nhiên thấy sống mũi cay cay... 🌙",
            "Câu chuyện nhỏ nhưng chạm đúng tim 💔",
            "Ai từng trải qua mới hiểu cảm giác này...",
            "Một góc khuất ít ai dám nói ra 🕊️",
        ])
    elif mood == "threads_photo_roast":
        hooks.extend([
            "Nhờ chấm điểm và cái kết cười xỉu 😭",
            "Đừng bao giờ nhờ cư dân mạng chấm điểm 💀",
            "Top comment khịa không trượt phát nào 🔥",
        ])
    elif mood == "meme_rapid_list":
        hooks.extend([
            "Hợp lý một cách vô lý 😭",
            "Ai trong tình huống này chắc cũng vậy 💀",
            "Cười xỉu với mấy pha xử lý đi vào lòng đất 🤣",
        ])
    elif mood == "x_cn_translate":
        hooks.extend([
            "Bản dịch Grok khiến người xem lú cái đầu 💀",
            "Đọc xong không hiểu tiếng Trung hay tiếng Việt nữa 😭",
            "Cư dân mạng Trung Quốc lại tạo content bất ổn 🔥",
        ])
    else:
        hooks.extend([
            "Đọc tới cmt cuối mới sảng 😭",
            "Top comment Threads chưa bao giờ làm ta thất vọng 🔥",
            "Bình luận mặn hơn nước biển 💀",
            "Pha xử lý khiến dân mạng cười xỉu 🤣",
        ])

    # Deduplicate preserving order
    seen: set[str] = set()
    uniq = []
    for h in hooks:
        if h not in seen:
            seen.add(h)
            uniq.append(h)
    return {"hooks": uniq}


@app.post("/api/tts/preview")
async def api_tts_preview(text: str = Form(...), voice_id: str = Form("nu_tre"), language: str = Form("vi")) -> dict:
    spoken = normalize_for_tts(text, language=language)
    preview_name = f"preview_{uuid.uuid4().hex[:8]}.mp3"
    preview_path = WORK_DIR / preview_name
    res = await synthesize_text(spoken, voice_id, preview_path)
    return {"spoken_text": spoken, "duration_sec": res.duration_sec, "filename": preview_name}


@app.get("/api/preview-audio/{filename}")
async def api_preview_audio(filename: str) -> FileResponse:
    safe_path = WORK_DIR / Path(filename).name
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Audio preview not found")
    return FileResponse(str(safe_path), media_type="audio/mpeg")


@app.get("/api/assets")
async def api_list_assets() -> dict[str, Any]:
    backgrounds = []
    for f in sorted(BACKGROUNDS_DIR.rglob("*")):
        if f.is_file() and f.suffix.lower() in (".mp4", ".mov", ".mkv", ".webm"):
            rel = f.relative_to(ASSETS_DIR).as_posix()
            backgrounds.append({"path": rel, "name": f.name, "mood": f.parent.name, "url": f"/assets/{rel}"})

    bgm = []
    for f in sorted(BGM_DIR.rglob("*")):
        if f.is_file() and f.suffix.lower() in (".wav", ".mp3", ".m4a", ".ogg"):
            rel = f.relative_to(ASSETS_DIR).as_posix()
            bgm.append({"path": rel, "name": f.name, "mood": f.parent.name, "url": f"/assets/{rel}"})

    sfx = []
    for f in sorted(SFX_DIR.glob("*")):
        if f.is_file() and f.suffix.lower() in (".wav", ".mp3", ".ogg"):
            rel = f.relative_to(ASSETS_DIR).as_posix()
            sfx.append({"id": f.stem, "path": rel, "name": f.name, "url": f"/assets/{rel}"})

    memes = [m.model_dump() for m in load_meme_catalog()]
    LOGOS_DIR.mkdir(parents=True, exist_ok=True)
    logos = []
    for f in sorted(LOGOS_DIR.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True):
        if f.is_file() and f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"):
            rel = f.relative_to(ASSETS_DIR).as_posix()
            logos.append({"path": rel, "name": f.name, "url": f"/assets/{rel}"})
    outputs = []
    for f in sorted(OUTPUT_DIR.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]:
        cov = f.with_name(f"{f.stem}_cover.jpg")
        outputs.append(
            {
                "name": f.name,
                "size_mb": round(f.stat().st_size / (1024 * 1024), 2),
                "url": f"/output/{f.name}",
                "cover_url": f"/output/{cov.name}" if cov.exists() else None,
            }
        )

    return {
        "backgrounds": backgrounds,
        "bgm": bgm,
        "sfx": sfx,
        "memes": memes,
        "logos": logos,
        "outputs": outputs,
    }


@app.post("/api/logos/upload")
async def api_upload_logo(
    file: UploadFile = File(...),
    channel_name: str = Form(""),
) -> dict[str, Any]:
    """Upload a custom channel/watermark logo image (PNG/JPG/WebP) and optionally bind it to a channel."""
    ext = Path(file.filename or "logo.png").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ ảnh logo định dạng PNG, JPG, WEBP hoặc GIF.")
    data = await file.read()
    if not data or len(data) < 64:
        raise HTTPException(status_code=400, detail="File ảnh logo rỗng hoặc bị lỗi.")
    if len(data) > 15 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Ảnh logo quá lớn (tối đa 15MB).")

    LOGOS_DIR.mkdir(parents=True, exist_ok=True)
    safe_stem = "".join(c if c.isalnum() or c in "-_" else "_" for c in Path(file.filename or "logo").stem)[:32] or "logo"
    fname = f"{safe_stem}_{uuid.uuid4().hex[:6]}{ext}"
    dest = LOGOS_DIR / fname
    dest.write_bytes(data)
    rel_url = f"/assets/logos/{fname}"

    if channel_name.strip():
        channels = list_channels()
        ch = next((c for c in channels if c["name"] == channel_name.strip()), None)
        if ch:
            ch["watermark_avatar"] = rel_url
            upsert_channel(ch)

    save_settings({"default_watermark_avatar": rel_url})
    return {"ok": True, "url": rel_url, "name": fname}


@app.delete("/api/logos")
async def api_delete_logo(url: str) -> dict[str, Any]:
    """Remove an uploaded custom logo from assets/logos/."""
    clean = (url or "").strip().lstrip("/")
    if not clean.startswith("assets/logos/"):
        raise HTTPException(status_code=400, detail="Invalid logo path")
    target = (ASSETS_DIR.parent / clean).resolve()
    if not str(target).startswith(str(LOGOS_DIR.resolve())):
        raise HTTPException(status_code=400, detail="Invalid logo path")
    if target.exists():
        target.unlink()
    return {"ok": True}


@app.post("/api/assets/upload")
async def api_upload_asset(
    category: str = Form(...),
    subfolder: str = Form("funny"),
    meme_type: str = Form("cutaway"),
    intent_tags: str = Form(""),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    filename = Path(file.filename or "upload.bin").name
    data = await file.read()

    if category == "background":
        dest_dir = BACKGROUNDS_DIR / subfolder
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / filename
        dest.write_bytes(data)
        return {"ok": True, "path": dest.relative_to(ASSETS_DIR).as_posix()}

    if category == "bgm":
        dest_dir = BGM_DIR / subfolder
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / filename
        dest.write_bytes(data)
        return {"ok": True, "path": dest.relative_to(ASSETS_DIR).as_posix()}

    if category == "sfx":
        SFX_DIR.mkdir(parents=True, exist_ok=True)
        dest = SFX_DIR / filename
        dest.write_bytes(data)
        return {"ok": True, "path": dest.relative_to(ASSETS_DIR).as_posix()}

    if category == "meme":
        target_dir = {
            "cutaway": MEME_CUTAWAY_DIR,
            "greenscreen": MEME_GREENSCREEN_DIR,
            "sticker": MEME_STICKERS_DIR,
        }.get(meme_type, MEME_CUTAWAY_DIR)
        target_dir.mkdir(parents=True, exist_ok=True)
        dest = target_dir / filename
        dest.write_bytes(data)

        catalog = load_meme_catalog()
        meme_id = Path(filename).stem.lower().replace(" ", "_")
        tags = [t.strip() for t in intent_tags.split(",") if t.strip()] or [meme_id]
        new_item = MemeAsset(
            id=meme_id,
            name=Path(filename).stem,
            file=dest.relative_to(ASSETS_DIR).as_posix(),
            type=meme_type if meme_type in ("cutaway", "greenscreen", "sticker") else "cutaway",
            placement="during" if meme_type in ("greenscreen", "sticker") else "after",
            intent_tags=tags,
            context_examples=[],
        )
        catalog = [m for m in catalog if m.id != meme_id]
        catalog.append(new_item)
        save_meme_catalog(catalog)
        return {"ok": True, "meme": new_item.model_dump()}

    raise HTTPException(status_code=400, detail=f"Unknown category: {category}")


class GradientBgRequest(BaseModel):
    name: str = "Nen Gradient Moi"
    mood: str = "funny"
    color1: str = "#1e1b4b"
    color2: str = "#312e81"
    accent: str = "#ec4899"
    duration_sec: float = 15.0
    blur_sigma: float = 0.0
    dim_amount: float = 0.0
    add_particles: bool = True


class UrlBgRequest(BaseModel):
    url: str
    name: str = "Nen Link Moi"
    mood: str = "funny"
    fit_mode: str = "crop"
    start_sec: float = 0.0
    duration_sec: float = 45.0
    blur_sigma: float = 0.0
    dim_amount: float = 0.0


class WebpageBgRequest(BaseModel):
    url: str
    name: str = "Nen Web 3D"
    mood: str = "funny"
    duration_sec: float = 20.0
    wait_sec: float = 5.0
    hide_ui: bool = True
    blur_sigma: float = 0.0
    dim_amount: float = 0.0


@app.post("/api/backgrounds/create-gradient")
async def api_create_gradient_bg(req: GradientBgRequest) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    try:
        out_path = await loop.run_in_executor(
            None,
            lambda: create_gradient_background(
                name=req.name,
                mood=req.mood,
                color1=req.color1,
                color2=req.color2,
                accent=req.accent,
                duration_sec=req.duration_sec,
                blur_sigma=req.blur_sigma,
                dim_amount=req.dim_amount,
                add_particles=req.add_particles,
            ),
        )
        rel = out_path.relative_to(ASSETS_DIR).as_posix()
        return {"ok": True, "path": rel, "name": out_path.name, "mood": out_path.parent.name, "url": f"/assets/{rel}"}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/backgrounds/create-from-media")
async def api_create_media_bg(
    file: UploadFile = File(...),
    name: str = Form("Nen Rieng"),
    mood: str = Form("funny"),
    fit_mode: str = Form("crop"),
    start_sec: float = Form(0.0),
    duration_sec: float = Form(25.0),
    blur_sigma: float = Form(0.0),
    dim_amount: float = Form(0.0),
) -> dict[str, Any]:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    ext = Path(file.filename or "media.bin").suffix.lower()
    tmp_path = WORK_DIR / f"bg_src_{uuid.uuid4().hex[:8]}{ext or '.bin'}"
    tmp_path.write_bytes(await file.read())
    loop = asyncio.get_running_loop()
    eff_fit = "blur_pad" if fit_mode == "blur_pad" else "crop"

    try:
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            out_path = await loop.run_in_executor(
                None,
                lambda: create_image_background(
                    src_image=tmp_path,
                    name=name,
                    mood=mood,
                    fit_mode=eff_fit,
                    duration_sec=duration_sec,
                    blur_sigma=blur_sigma,
                    dim_amount=dim_amount,
                ),
            )
        elif ext in (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"):
            out_path = await loop.run_in_executor(
                None,
                lambda: create_video_background(
                    src_video=tmp_path,
                    name=name,
                    mood=mood,
                    fit_mode=eff_fit,
                    start_sec=start_sec,
                    duration_sec=duration_sec,
                    blur_sigma=blur_sigma,
                    dim_amount=dim_amount,
                ),
            )
        else:
            raise HTTPException(status_code=400, detail=f"Định dạng chưa hỗ trợ: {ext}")

        rel = out_path.relative_to(ASSETS_DIR).as_posix()
        return {"ok": True, "path": rel, "name": out_path.name, "mood": out_path.parent.name, "url": f"/assets/{rel}"}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        tmp_path.unlink(missing_ok=True)


@app.post("/api/backgrounds/create-from-url")
async def api_create_url_bg(req: UrlBgRequest) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    eff_fit = "blur_pad" if req.fit_mode == "blur_pad" else "crop"
    try:
        out_path = await loop.run_in_executor(
            None,
            lambda: create_url_background(
                url=req.url,
                name=req.name,
                mood=req.mood,
                fit_mode=eff_fit,
                start_sec=req.start_sec,
                duration_sec=req.duration_sec,
                blur_sigma=req.blur_sigma,
                dim_amount=req.dim_amount,
            ),
        )
        rel = out_path.relative_to(ASSETS_DIR).as_posix()
        return {"ok": True, "path": rel, "name": out_path.name, "mood": out_path.parent.name, "url": f"/assets/{rel}"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/backgrounds/create-from-web")
async def api_create_web_bg(req: WebpageBgRequest) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    try:
        out_path = await loop.run_in_executor(
            None,
            lambda: create_webpage_background(
                url=req.url,
                name=req.name,
                mood=req.mood,
                duration_sec=req.duration_sec,
                wait_sec=req.wait_sec,
                hide_ui=req.hide_ui,
                blur_sigma=req.blur_sigma,
                dim_amount=req.dim_amount,
            ),
        )
        rel = out_path.relative_to(ASSETS_DIR).as_posix()
        return {"ok": True, "path": rel, "name": out_path.name, "mood": out_path.parent.name, "url": f"/assets/{rel}"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.delete("/api/backgrounds")
async def api_delete_background(path: str) -> dict[str, bool]:
    base_resolved = BACKGROUNDS_DIR.resolve()
    target = (ASSETS_DIR / path).resolve()
    try:
        target.relative_to(base_resolved)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid background path") from exc
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="Background not found")
    target.unlink()
    return {"ok": True}


class ClipUrlRequest(BaseModel):
    url: str
    kind: str = "meme_cutaway"
    name: str = "Meme Moi"
    start_sec: float = 0.0
    duration_sec: float = 2.0
    mood: str = "funny"
    intent_tags: str = "hai_huoc, ca_khia"
    keep_audio: bool = True
    greenscreen_color: str = "#00FF00"


@app.post("/api/assets/clip-url")
async def api_clip_from_url(req: ClipUrlRequest) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    eff_kind = req.kind if req.kind in ("meme_cutaway", "meme_greenscreen", "bgm") else "meme_cutaway"
    tags = [t.strip() for t in (req.intent_tags or "").split(",") if t.strip()]
    try:
        return await loop.run_in_executor(
            None,
            lambda: clip_from_url(
                url=req.url,
                kind=eff_kind,  # type: ignore[arg-type]
                name=req.name,
                start_sec=req.start_sec,
                duration_sec=req.duration_sec,
                mood=req.mood,
                intent_tags=tags,
                keep_audio=req.keep_audio,
                greenscreen_color=req.greenscreen_color,
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/assets/clip-file")
async def api_clip_from_file(
    file: UploadFile = File(...),
    kind: str = Form("meme_cutaway"),
    name: str = Form("Meme Moi"),
    start_sec: float = Form(0.0),
    duration_sec: float = Form(2.0),
    mood: str = Form("funny"),
    intent_tags: str = Form("hai_huoc, ca_khia"),
    keep_audio: bool = Form(True),
    greenscreen_color: str = Form("#00FF00"),
) -> dict[str, Any]:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    ext = Path(file.filename or "clip.mp4").suffix.lower() or ".mp4"
    tmp_path = WORK_DIR / f"clip_up_{uuid.uuid4().hex[:8]}{ext}"
    tmp_path.write_bytes(await file.read())
    loop = asyncio.get_running_loop()
    tags = [t.strip() for t in (intent_tags or "").split(",") if t.strip()]
    try:
        if kind == "bgm":
            return await loop.run_in_executor(
                None,
                lambda: clip_local_to_bgm(
                    src_path=tmp_path,
                    name=name,
                    mood=mood,
                    start_sec=start_sec,
                    duration_sec=duration_sec,
                ),
            )
        mtype = "greenscreen" if kind == "meme_greenscreen" else "cutaway"
        return await loop.run_in_executor(
            None,
            lambda: clip_local_to_meme(
                src_path=tmp_path,
                name=name,
                meme_type=mtype,  # type: ignore[arg-type]
                intent_tags=tags,
                start_sec=start_sec,
                duration_sec=duration_sec,
                keep_audio=keep_audio,
                greenscreen_color=greenscreen_color,
            ),
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        tmp_path.unlink(missing_ok=True)


@app.delete("/api/memes/{meme_id}")
async def api_delete_meme(meme_id: str) -> dict[str, bool]:
    catalog = load_meme_catalog()
    target = next((m for m in catalog if m.id == meme_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Meme not found")
    new_cat = [m for m in catalog if m.id != meme_id]
    save_meme_catalog(new_cat)
    f_path = (ASSETS_DIR / target.file).resolve()
    try:
        f_path.relative_to((ASSETS_DIR / "memes").resolve())
        if f_path.exists() and f_path.is_file():
            f_path.unlink()
    except ValueError:
        pass
    return {"ok": True}


@app.delete("/api/bgm")
async def api_delete_bgm(path: str) -> dict[str, bool]:
    base_resolved = BGM_DIR.resolve()
    target = (ASSETS_DIR / path).resolve()
    try:
        target.relative_to(base_resolved)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid BGM path") from exc
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="BGM not found")
    target.unlink()
    return {"ok": True}


@app.delete("/api/sfx")
async def api_delete_sfx(path: str) -> dict[str, bool]:
    base_resolved = SFX_DIR.resolve()
    target = (ASSETS_DIR / path).resolve()
    try:
        target.relative_to(base_resolved)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid SFX path") from exc
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="SFX not found")
    target.unlink()
    return {"ok": True}


@app.get("/api/proxy-audio")
async def api_proxy_audio(url: str) -> Response:
    """Proxy online meme soundboard MP3s for CORS-free live audition in browser."""
    if not url or not is_allowed_sfx_url(url):
        raise HTTPException(status_code=400, detail="Audio URL not allowed")
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as cl:
            r = await cl.get(url, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code != 200 or not r.content:
                raise HTTPException(status_code=502, detail="Could not fetch audio")
            ct = r.headers.get("content-type", "audio/mpeg").split(";")[0]
            return Response(content=r.content, media_type=ct, headers={"Cache-Control": "public, max-age=3600"})
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/sfx/online")
async def api_search_online_sfx(q: str = "", source: str = "myinstants_vn") -> dict[str, Any]:
    """Browse/search open-source & viral meme SFX online (MyInstants VN/US + GitHub YouTube-Memes)."""
    try:
        items = await search_online_sfx(query=q, source=source)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Không kết nối được kho âm thanh online: {str(exc)[:180]}") from exc
    local_ids = {f.stem.lower() for f in SFX_DIR.glob("*") if f.is_file()}
    for it in items:
        it["already_saved"] = it["id"].lower() in local_ids
    return {"items": items, "source": source, "query": q}


class ImportOnlineSfxRequest(BaseModel):
    mp3_url: str
    name: str
    max_sec: float = 6.0


@app.post("/api/sfx/import-online")
async def api_import_online_sfx(req: ImportOnlineSfxRequest) -> dict[str, Any]:
    try:
        return await download_and_save_sfx(req.mp3_url, req.name, max_sec=req.max_sec)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# ======================== ONLINE BGM & MEME VIDEO LIBRARY ========================
@app.get("/api/proxy-bgm")
async def api_proxy_bgm(url: str) -> Response:
    """Proxy free/CC BGM MP3s for CORS-free audition in browser."""
    if not url or not is_allowed_bgm_url(url):
        raise HTTPException(status_code=400, detail="BGM URL not allowed")
    try:
        async with httpx.AsyncClient(timeout=25.0, follow_redirects=True) as cl:
            r = await cl.get(url, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code != 200 or not r.content:
                raise HTTPException(status_code=502, detail="Could not fetch BGM audio")
            ct = r.headers.get("content-type", "audio/mpeg").split(";")[0]
            return Response(content=r.content, media_type=ct, headers={"Cache-Control": "public, max-age=3600"})
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/bgm/online")
async def api_search_online_bgm(q: str = "", source: str = "incompetech", mood: str = "all") -> dict[str, Any]:
    """Browse/search 1,443 Kevin MacLeod royalty-free tracks + Openverse CC Lofi/Chill audio."""
    try:
        items = await search_online_bgm(query=q, source=source, mood=mood)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Không kết nối được kho nhạc nền online: {str(exc)[:180]}") from exc
    local_stems = {f.stem.lower() for f in BGM_DIR.rglob("*") if f.is_file()}
    for it in items:
        it["already_saved"] = it["id"].lower() in local_stems
    return {"items": items, "source": source, "mood": mood, "query": q}


class ImportOnlineBgmRequest(BaseModel):
    mp3_url: str
    name: str
    mood: str = "funny"
    max_sec: float = 75.0


@app.post("/api/bgm/import-online")
async def api_import_online_bgm(req: ImportOnlineBgmRequest) -> dict[str, Any]:
    try:
        return await download_and_save_bgm(req.mp3_url, req.name, mood=req.mood, max_sec=req.max_sec)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/memes/online")
async def api_search_online_memes(q: str = "") -> dict[str, Any]:
    """Browse/search viral reaction MP4 memes from GIPHY without API key."""
    try:
        items = await search_online_memes(query=q, limit=24)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Không kết nối được kho meme online: {str(exc)[:180]}") from exc
    local_ids = {m.id.lower() for m in load_meme_catalog()}
    for it in items:
        it["already_saved"] = it["id"].lower() in local_ids
    return {"items": items, "query": q}


class ImportOnlineMemeRequest(BaseModel):
    mp4_url: str
    name: str
    intent_tags: str = ""
    default_sfx: str = "vine_boom"
    max_sec: float = 2.4


@app.post("/api/memes/import-online")
async def api_import_online_meme(req: ImportOnlineMemeRequest) -> dict[str, Any]:
    try:
        return await download_and_save_meme(
            mp4_url=req.mp4_url,
            name=req.name,
            intent_tags=req.intent_tags,
            default_sfx=req.default_sfx,
            max_sec=req.max_sec,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


async def _run_render_job(job_id: str, script: ProjectScript) -> None:
    job = _RENDER_JOBS[job_id]
    job.status = "running"
    job.progress = 5
    job.stage = "Starting render..."

    def on_progress(pct: int, stage: str) -> None:
        job.progress = pct
        job.stage = stage

    try:
        out_path, dur = await render_project_async(script, progress_cb=on_progress)
        cov_path = out_path.with_name(f"{out_path.stem}_cover.jpg")
        job.status = "completed"
        job.progress = 100
        job.stage = "Completed"
        job.output_filename = out_path.name
        job.output_url = f"/output/{out_path.name}"
        if cov_path.exists():
            job.cover_filename = cov_path.name
            job.cover_url = f"/output/{cov_path.name}"
        job.duration_sec = round(dur, 2)
        record_rendered_video(
            {
                "job_id": job_id,
                "channel_name": script.watermark_text or "NẮNG THREADS",
                "title": script.title,
                "mood": script.mood,
                "filename": out_path.name,
                "duration_sec": round(dur, 2),
                "safety_score": 95,
                "viral_score": 85,
                "caption": script.suggested_caption,
                "hashtags": script.suggested_hashtags,
                "approval_status": "pending_approval",
            }
        )
    except Exception as exc:
        job.status = "failed"
        job.stage = "Failed"
        job.error = str(exc)


@app.post("/api/render")
async def api_render(script: ProjectScript, background_tasks: BackgroundTasks) -> dict:
    if not script.scenes:
        raise HTTPException(status_code=400, detail="Script has no scenes")
    job_id = uuid.uuid4().hex[:10]
    status = RenderJobStatus(job_id=job_id, status="queued", progress=0, stage="Queued")
    _RENDER_JOBS[job_id] = status
    background_tasks.add_task(_run_render_job, job_id, script)
    return status.model_dump()


@app.get("/api/jobs/{job_id}")
async def api_job_status(job_id: str) -> dict:
    job = _RENDER_JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job.model_dump()


# ======================== BATCH MULTI-LINK QUEUE ========================
class BatchRenderRequest(BaseModel):
    urls: list[str]
    mood: MoodId = "threads_funny"
    theme: str = "light"
    subtitle_style: str = "tiktok_pop"
    watermark_text: str = "NẮNG THREADS"
    background_file: Optional[str] = None
    apply_euphemism: bool = True


_BATCH_JOBS: dict[str, dict[str, Any]] = {}


async def _run_batch_job(batch_id: str, req: BatchRenderRequest) -> None:
    st = _BATCH_JOBS[batch_id]
    st["status"] = "running"
    clean_urls = [u.strip() for u in req.urls if u and u.strip().startswith(("http://", "https://"))][:15]
    st["total"] = len(clean_urls)

    for idx, url in enumerate(clean_urls, start=1):
        st["current_index"] = idx
        st["stage"] = f"[{idx}/{len(clean_urls)}] Đang lấy bài & comment..."
        item_res: dict[str, Any] = {"url": url, "status": "running"}
        st["items"].append(item_res)
        try:
            low = url.lower()
            loop = asyncio.get_running_loop()
            if "youtube.com" in low or "youtu.be" in low:
                scraped = await loop.run_in_executor(None, scrape_youtube_url, url, 15)
            elif "bilibili.com" in low or "b23.tv" in low:
                scraped = await loop.run_in_executor(None, scrape_bilibili_url, url, 12)
            elif "facebook.com" in low or "fb.watch" in low or "fb.com" in low:
                scraped = await loop.run_in_executor(None, scrape_facebook_url, url, 12)
            else:
                scraped = await scrape_threads_url(url)

            post_txt = str(scraped.get("post_text") or "").strip()
            vids = scraped.get("videos") or []
            if not post_txt and not vids:
                raise RuntimeError("Không lấy được nội dung bài viết")

            cmts = scraped.get("comments") or []
            if req.apply_euphemism:
                post_txt, _ = apply_euphemisms(post_txt)
                for c in cmts:
                    if isinstance(c, dict) and c.get("text"):
                        c["text"], _ = apply_euphemisms(str(c["text"]))

            st["stage"] = f"[{idx}/{len(clean_urls)}] Đang lên kịch bản & chọn meme..."
            plan = await generate_director_plan(
                DirectorPlanRequest(
                    raw_text=post_txt or "Video đang gây bão trên Threads",
                    mood=req.mood,
                    theme=req.theme if req.theme in ("light", "dark") else "light",
                    source_platform=scraped.get("platform") or "threads",
                    post_author=scraped.get("post_author"),
                    post_avatar=scraped.get("post_avatar"),
                    post_timestamp=scraped.get("post_timestamp"),
                    post_likes=scraped.get("post_likes"),
                    post_replies=scraped.get("post_replies"),
                    post_images=scraped.get("images") or [],
                    post_videos=vids,
                    comments=cmts,
                    watermark_text=req.watermark_text or "NẮNG THREADS",
                )
            )
            if req.subtitle_style in ("tiktok_pop", "emotional_soft", "off"):
                plan.subtitle_style = req.subtitle_style  # type: ignore[assignment]
            if req.background_file:
                plan.background_file = req.background_file

            st["stage"] = f"[{idx}/{len(clean_urls)}] Đang xuất video ({plan.title[:30]})..."
            out_path, dur = await render_project_async(
                plan,
                progress_cb=lambda p, m, i=idx, tot=len(clean_urls): st.__setitem__("stage", f"[{i}/{tot}] {p}% · {m}"),
            )
            record_rendered_video(
                {
                    "job_id": f"{batch_id}_{idx}",
                    "channel_name": plan.watermark_text or "NẮNG THREADS",
                    "title": plan.title,
                    "mood": plan.mood,
                    "filename": out_path.name,
                    "duration_sec": round(dur, 2),
                    "safety_score": 95,
                    "viral_score": 88,
                    "caption": plan.suggested_caption,
                    "hashtags": plan.suggested_hashtags,
                    "approval_status": "pending_approval",
                }
            )
            item_res.update({"status": "completed", "title": plan.title, "output_url": f"/output/{out_path.name}", "duration_sec": round(dur, 2)})
            st["completed"] += 1
        except Exception as exc:
            item_res.update({"status": "failed", "error": str(exc)[:220]})
            st["failed"] += 1

    st["status"] = "completed"
    st["stage"] = f"Hoàn tất lô: {st['completed']} thành công, {st['failed']} lỗi."


@app.post("/api/batch/render")
async def api_batch_render(req: BatchRenderRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
    clean_urls = [u.strip() for u in req.urls if u and u.strip().startswith(("http://", "https://"))][:15]
    if not clean_urls:
        raise HTTPException(status_code=400, detail="Cần ít nhất 1 link hợp lệ (bắt đầu bằng http/https)")
    batch_id = "batch_" + uuid.uuid4().hex[:8]
    _BATCH_JOBS[batch_id] = {
        "batch_id": batch_id,
        "status": "queued",
        "total": len(clean_urls),
        "current_index": 0,
        "completed": 0,
        "failed": 0,
        "stage": "Đang khởi động hàng đợi...",
        "items": [],
    }
    background_tasks.add_task(_run_batch_job, batch_id, req)
    return _BATCH_JOBS[batch_id]


@app.get("/api/batch/status/{batch_id}")
async def api_batch_status(batch_id: str) -> dict[str, Any]:
    st = _BATCH_JOBS.get(batch_id)
    if not st:
        raise HTTPException(status_code=404, detail="Batch job not found")
    return st


# ======================== CHANNELS & VIDEO APPROVAL INBOX ========================
class ChannelPayload(BaseModel):
    name: str
    watermark_text: str = ""
    default_mood: MoodId = "threads_funny"
    default_theme: str = "light"
    subtitle_style: str = "tiktok_pop"
    moderation_mode: str = "strict"
    voice_pair: str = "nu_tre,nam_hai"


class VideoStatusPayload(BaseModel):
    approval_status: str


@app.get("/api/channels")
async def api_list_channels() -> list[dict[str, Any]]:
    return list_channels()


@app.post("/api/channels")
async def api_upsert_channel(payload: ChannelPayload) -> dict[str, Any]:
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="Channel name required")
    return upsert_channel(payload.model_dump())


@app.delete("/api/channels/{channel_id}")
async def api_delete_channel(channel_id: int) -> dict[str, bool]:
    delete_channel(channel_id)
    return {"ok": True}


@app.get("/api/videos")
async def api_list_videos(approval_status: str = "all", limit: int = 50) -> list[dict[str, Any]]:
    rows = list_rendered_videos(approval_status=approval_status, limit=limit)
    for r in rows:
        fn = r.get("filename") or ""
        if fn:
            cov = OUTPUT_DIR / f"{Path(fn).stem}_cover.jpg"
            r["cover_url"] = f"/output/{cov.name}" if cov.exists() else None
    return rows


@app.post("/api/videos/{video_id}/status")
async def api_update_video_status(video_id: int, payload: VideoStatusPayload) -> dict[str, Any]:
    if payload.approval_status not in ("pending_approval", "approved", "rejected", "published"):
        raise HTTPException(status_code=400, detail="Invalid approval_status")
    updated = update_video_approval(video_id, payload.approval_status)
    if not updated:
        raise HTTPException(status_code=404, detail="Video not found")
    return updated


class TrimVideoRequest(BaseModel):
    source_url: str
    start_sec: float = 0.0
    end_sec: float = 15.0
    title: str = ""
    channel_name: str = "NẮNG THREADS"


@app.post("/api/videos/trim")
async def api_trim_exported_video(req: TrimVideoRequest) -> dict[str, Any]:
    """Frame-accurately trim an exported MP4 inside output/ right from the Studio or Videos inbox."""
    rel = (req.source_url or "").strip()
    if not rel.startswith("/output/"):
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ cắt video nằm trong thư mục output.")
    src_name = Path(rel[len("/output/") :]).name
    src_path = (OUTPUT_DIR / src_name).resolve()
    try:
        src_path.relative_to(OUTPUT_DIR.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Đường dẫn video không hợp lệ.") from exc
    if not src_path.exists() or not src_path.is_file():
        raise HTTPException(status_code=404, detail="Không tìm thấy file video gốc.")

    start = max(0.0, float(req.start_sec or 0.0))
    end = float(req.end_sec or 0.0)
    dur = end - start
    if dur < 0.5:
        raise HTTPException(status_code=400, detail="Đoạn cắt phải dài ít nhất 0.5 giây.")

    out_name = f"{src_path.stem[:42]}_cut_{uuid.uuid4().hex[:6]}.mp4"
    out_path = OUTPUT_DIR / out_name

    def _run_trim() -> float:
        cmd = [
            FFMPEG_BIN,
            "-y",
            "-ss",
            f"{start:.3f}",
            "-i",
            str(src_path),
            "-t",
            f"{dur:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-r",
            "30",
            "-fps_mode",
            "cfr",
            "-bf",
            "0",
            "-g",
            "30",
            "-c:a",
            "aac",
            "-ar",
            "44100",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(out_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0 or not out_path.exists() or out_path.stat().st_size < 1000:
            raise RuntimeError(f"FFmpeg cắt video thất bại: {res.stderr[-250:]}")
        pr = subprocess.run(
            [FFPROBE_BIN, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(out_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        try:
            return round(float((pr.stdout or str(dur)).strip()), 2)
        except Exception:
            return round(dur, 2)

    loop = asyncio.get_running_loop()
    try:
        actual_dur = await loop.run_in_executor(None, _run_trim)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    # Copy matching cover thumbnail if present
    src_cov = OUTPUT_DIR / f"{src_path.stem}_cover.jpg"
    cov_url = None
    if src_cov.exists():
        import shutil
        dst_cov = OUTPUT_DIR / f"{out_path.stem}_cover.jpg"
        shutil.copy2(src_cov, dst_cov)
        cov_url = f"/output/{dst_cov.name}"

    title_str = (req.title or src_path.stem).strip()
    if "(đã cắt)" not in title_str:
        title_str = f"{title_str} (đã cắt {actual_dur:.0f}s)"
    record_rendered_video(
        {
            "job_id": f"trim_{uuid.uuid4().hex[:6]}",
            "channel_name": req.channel_name or "NẮNG THREADS",
            "title": title_str,
            "mood": "threads_funny",
            "filename": out_name,
            "duration_sec": actual_dur,
            "safety_score": 95,
            "viral_score": 85,
            "caption": title_str,
            "hashtags": [],
            "approval_status": "pending_approval",
        }
    )
    return {
        "ok": True,
        "output_filename": out_name,
        "output_url": f"/output/{out_name}",
        "cover_url": cov_url,
        "duration_sec": actual_dur,
    }


@app.delete("/api/videos/{video_id}")
async def api_delete_video(video_id: int, delete_file: bool = False) -> dict[str, bool]:
    delete_rendered_video(video_id, output_dir=OUTPUT_DIR, delete_file=delete_file)
    return {"ok": True}
