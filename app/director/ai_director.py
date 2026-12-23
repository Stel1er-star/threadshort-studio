from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any, Optional

import httpx

from app.config import load_settings
from app.director.meme_matcher import assign_contextual_memes, load_meme_catalog
from app.moderation.comment_curator import curate_threads_comments
from app.moderation.content_guard import is_shopping_query
from app.moderation.euphemisms import apply_euphemisms
from app.models import (
    CardPlatform,
    ChainCommentItem,
    ChatMessage,
    DirectorPlanRequest,
    MoodId,
    ProjectScript,
    SceneItem,
    XTranslateData,
)
from app.ocr.image_reader import combine_caption_and_ocr, read_images_text, should_auto_ocr
from app.presets import MOOD_PRESETS
from app.tts.normalizer import clean_shop_links_for_display, normalize_for_tts


def detect_mood_heuristic(raw_text: str, req: DirectorPlanRequest) -> MoodId:
    if req.mood:
        return req.mood
    if req.x_items or re.search(r"[\u4e00-\u9fff]{3,}", raw_text):
        return "x_cn_translate"
    lowered = raw_text.lower()
    if any(k in lowered for k in ["nhắn tin", "tin nhắn", "chat:", "nam:", "nữ:", "dm:"]):
        return "threads_drama_chat"
    if any(k in lowered for k in ["mất", "khóc", "tâm sự", "cảm động", "bố mẹ", "ngày xưa", "chữa lành", "cô đơn"]):
        return "threads_emotional"
    if req.post_images:
        return "threads_photo_roast"
    return "threads_funny"


def _default_hashtags(mood: MoodId) -> list[str]:
    mapping = {
        "threads_stack_meme": ["#threads", "#topcomment", "#memes", "#haihuoc", "#viral", "#shorts"],
        "threads_funny": ["#threads", "#topcomment", "#haihuoc", "#viral", "#shorts"],
        "threads_drama_chat": ["#threads", "#tinnhan", "#drama", "#topcomment", "#shorts"],
        "threads_emotional": ["#threads", "#threadstory", "#tamsu", "#chualanh", "#camdong"],
        "threads_photo_roast": ["#threads", "#chamdiem", "#funny", "#viral", "#shorts"],
        "x_cn_translate": ["#twitter", "#translatedfromchinese", "#grok", "#meme", "#shorts"],
        "comment_chain_twist": ["#topcomment", "#phandame", "#plottwist", "#haihuoc", "#shorts"],
        "meme_rapid_list": ["#reels", "#meme", "#haihuoc", "#viral", "#shorts"],
    }
    return mapping.get(mood, ["#threads", "#shorts"])


def _build_nested_replies_list(
    replies: list[dict[str, Any]],
    *,
    parent_author: str,
    voices: list[str],
    voice_start_idx: int,
    lang: str,
    auto_sfx: bool,
) -> tuple[list[ChainCommentItem], int]:
    """Convert curated nested replies into selectable ChainCommentItem toggles attached to a Top Comment."""
    out: list[ChainCommentItem] = []
    v_cur = voice_start_idx
    for ri, r in enumerate(replies[:4]):
        body = str(r.get("text", "")).strip()
        r_imgs = [str(u) for u in (r.get("images") or []) if u][:4]
        r_vids = [str(u) for u in (r.get("videos") or []) if u][:2]
        if not body and not r_imgs and not r_vids:
            continue
        disp_body = clean_shop_links_for_display(body)
        v = voices[v_cur % len(voices)]
        v_cur += 1
        enabled_val = bool(r.get("enabled", r.get("auto_selected", True)))
        out.append(
            ChainCommentItem(
                author=str(r.get("author") or f"user_rep_{ri+1}"),
                avatar_url=r.get("avatar_url"),
                timestamp=str(r.get("timestamp") or "1 giờ"),
                text=disp_body,
                spoken_text=normalize_for_tts(body, language=lang) if body else "",
                voice_id=v,
                images=r_imgs,
                videos=r_vids,
                likes=str(r.get("likes") or "0"),
                reply_to=str(r.get("reply_to") or parent_author),
                is_reply=True,
                is_author=bool(r.get("is_author", False)),
                is_twist=False,
                enabled=enabled_val,
                filter_tag=str(r.get("filter_tag") or "ok"),
                filter_reason=r.get("filter_reason"),
                score=int(r.get("score") or 0),
                sfx=("pop" if auto_sfx else None),
            )
        )
    return out, v_cur


def _build_rule_based_plan(req: DirectorPlanRequest) -> ProjectScript:
    mood = detect_mood_heuristic(req.raw_text, req)
    preset = MOOD_PRESETS[mood]
    theme = req.theme or preset.default_theme
    lang = req.language or preset.default_language
    settings_def = load_settings()
    eff_auto_meme = bool(settings_def.get("auto_meme", True)) if req.auto_meme is None else bool(req.auto_meme)
    eff_auto_sfx = bool(settings_def.get("auto_sfx", True)) if req.auto_sfx is None else bool(req.auto_sfx)
    plat_raw = (req.source_platform or "threads").lower()
    thread_card_plat: CardPlatform = plat_raw if plat_raw in ("threads", "facebook", "youtube", "tiktok") else "threads"
    eff_allow_shopping = is_shopping_query(req.raw_text) or (not req.smart_comment_filter)
    scenes: list[SceneItem] = []
    filter_stats: dict[str, int] = {}

    if mood == "threads_stack_meme":
        # Secret Diary / Động Threads format: short opening Topic + progressive 2-3 stacked short comments + top comments with toggleable nested replies
        lines = [ln.strip() for ln in req.raw_text.splitlines() if ln.strip()]
        if req.comments:
            post_text = "\n".join(lines) if lines else "TOPIC: Hãy kể 1 chuyện khó đỡ nhất bạn từng làm"
            extra_lines: list[str] = []
        else:
            post_text = lines[0] if lines else "TOPIC: Hãy kể 1 chuyện khó đỡ nhất bạn từng làm"
            extra_lines = lines[1:]

        voices = preset.default_voices or ["nu_tre", "nam_hai", "nu_ke_chuyen", "nam_review"]
        scenes.append(
            SceneItem(
                id=f"scene_topic_{uuid.uuid4().hex[:6]}",
                kind="threads_post",
                author=req.post_author or "secret.threads",
                avatar_url=req.post_avatar,
                timestamp=req.post_timestamp or "18/10",
                display_text=clean_shop_links_for_display(post_text),
                spoken_text=normalize_for_tts(post_text, language=lang),
                voice_id=voices[0],
                images=req.post_images[:4],
                videos=req.post_videos[:2],
                likes=req.post_likes or "12K",
                replies=req.post_replies or "1,4K",
                reposts="284",
                shares="510",
                sfx="pop" if eff_auto_sfx else None,
                pause_after_sec=0.10,
            )
        )

        comment_objs: list[dict[str, Any]] = list(req.comments)
        for rc in extra_lines:
            if "|" in rc:
                auth, body = [x.strip() for x in rc.split("|", 1)]
            else:
                auth, body = f"netizen_{len(comment_objs)+1}", rc
            comment_objs.append({"author": auth, "text": body})

        curated = curate_threads_comments(
            comment_objs,
            post_author=req.post_author or "",
            smart_filter=req.smart_comment_filter,
            max_parents=12,
            allow_shopping=eff_allow_shopping,
        )
        filter_stats = curated["stats"]
        curated_threads = curated["threads"]

        short_buf: list[dict[str, Any]] = []
        voice_cursor = 1

        def _flush_short_buf() -> None:
            nonlocal voice_cursor
            if not short_buf:
                return
            if len(short_buf) == 1:
                c = short_buf[0]
                body = str(c.get("text", "")).strip()
                v = voices[voice_cursor % len(voices)]
                voice_cursor += 1
                scenes.append(
                    SceneItem(
                        id=f"scene_scmt_{uuid.uuid4().hex[:6]}",
                        kind="threads_comment",
                        card_platform=thread_card_plat,
                        author=str(c.get("author") or "user"),
                        avatar_url=c.get("avatar_url"),
                        timestamp=str(c.get("timestamp") or "1 giờ"),
                        display_text=clean_shop_links_for_display(body),
                        spoken_text=normalize_for_tts(body, language=lang) if body else "",
                        voice_id=v,
                        images=[str(u) for u in (c.get("images") or []) if u][:4],
                        videos=[str(u) for u in (c.get("videos") or []) if u][:2],
                        likes=str(c.get("likes") or "128"),
                        replies=str(c.get("replies") or "6"),
                        sfx="pop" if eff_auto_sfx else None,
                        pause_after_sec=preset.default_pause_sec,
                    )
                )
            else:
                stack_items: list[ChainCommentItem] = []
                for si, c in enumerate(short_buf):
                    body = str(c.get("text", "")).strip()
                    v = voices[voice_cursor % len(voices)]
                    voice_cursor += 1
                    is_last = si == len(short_buf) - 1
                    stack_items.append(
                        ChainCommentItem(
                            author=str(c.get("author") or f"user_{si+1}"),
                            avatar_url=c.get("avatar_url"),
                            timestamp=str(c.get("timestamp") or "1 giờ"),
                            text=clean_shop_links_for_display(body),
                            spoken_text=normalize_for_tts(body, language=lang),
                            voice_id=v,
                            likes=str(c.get("likes") or "89"),
                            is_reply=False,
                            is_author=bool(c.get("is_author", False)),
                            is_twist=is_last,
                            sfx=("vine_boom" if is_last else "pop") if eff_auto_sfx else None,
                        )
                    )
                scenes.append(
                    SceneItem(
                        id=f"scene_stack_{uuid.uuid4().hex[:6]}",
                        kind="threads_stack",
                        author=stack_items[0].author,
                        display_text=" | ".join(it.text for it in stack_items),
                        spoken_text="",
                        voice_id=stack_items[0].voice_id or voices[1],
                        chain_items=stack_items,
                        sfx=None,
                        pause_after_sec=preset.default_pause_sec,
                    )
                )
            short_buf.clear()

        for ci, th in enumerate(curated_threads):
            c = th["parent"]
            reps = th["replies"]
            blocked_ads = th["blocked_ads"]
            body = str(c.get("text", "")).strip()
            c_imgs = [str(u) for u in (c.get("images") or []) if u][:4]
            c_vids = [str(u) for u in (c.get("videos") or []) if u][:2]
            if not reps and not c_imgs and not c_vids and len(body) <= 105:
                short_buf.append(c)
                if len(short_buf) >= 3:
                    _flush_short_buf()
            else:
                _flush_short_buf()
                v = voices[voice_cursor % len(voices)]
                voice_cursor += 1
                nested_list, voice_cursor = _build_nested_replies_list(
                    reps,
                    parent_author=str(c.get("author") or f"user_{ci+1}"),
                    voices=voices,
                    voice_start_idx=voice_cursor,
                    lang=lang,
                    auto_sfx=eff_auto_sfx,
                )
                is_final = ci == len(curated_threads) - 1
                scenes.append(
                    SceneItem(
                        id=f"scene_lcmt_{ci+1}_{uuid.uuid4().hex[:6]}",
                        kind="threads_comment",
                        card_platform=thread_card_plat,
                        author=str(c.get("author") or f"user_{ci+1}"),
                        avatar_url=c.get("avatar_url"),
                        timestamp=str(c.get("timestamp") or "1 giờ"),
                        display_text=clean_shop_links_for_display(body),
                        spoken_text=normalize_for_tts(body, language=lang) if body else "",
                        voice_id=v,
                        images=c_imgs,
                        videos=c_vids,
                        likes=str(c.get("likes") or "240"),
                        replies=str(c.get("replies") or "9"),
                        nested_replies=nested_list,
                        blocked_reply_ads_count=len(blocked_ads),
                        sfx=("vine_boom" if is_final else "pop") if eff_auto_sfx else None,
                        zoom_punch=is_final and eff_auto_sfx,
                        pause_after_sec=preset.default_pause_sec,
                    )
                )
        _flush_short_buf()

    elif mood == "comment_chain_twist":
        lines = [ln.strip() for ln in req.raw_text.splitlines() if ln.strip()]
        post_text = " ".join(lines) if req.comments else (lines[0] if lines else "Bình luận gây chấn động")
        extra_lines = [] if req.comments else lines[1:]
        plat_raw_c = (req.source_platform or "facebook").lower()
        card_plat: CardPlatform = plat_raw_c if plat_raw_c in ("threads", "facebook", "youtube", "tiktok") else "facebook"
        voices = preset.default_voices or ["nam_hai", "nu_tre", "nam_tram"]

        chain_items: list[ChainCommentItem] = [
            ChainCommentItem(
                author=req.post_author or "Minh Đức",
                avatar_url=req.post_avatar,
                timestamp=req.post_timestamp or "5 phút",
                text=post_text,
                spoken_text=normalize_for_tts(post_text, language=lang),
                voice_id=voices[0],
                images=req.post_images[:4],
                likes=req.post_likes or "320",
                is_reply=False,
                sfx="pop" if eff_auto_sfx else None,
            )
        ]

        comment_objs: list[dict[str, Any]] = list(req.comments)
        for rc in extra_lines:
            if "|" in rc:
                auth, body = [x.strip() for x in rc.split("|", 1)]
            elif ":" in rc and len(rc.split(":", 1)[0].strip()) <= 26:
                auth, body = [x.strip() for x in rc.split(":", 1)]
            else:
                auth, body = f"Người dùng {len(comment_objs)+1}", rc
            comment_objs.append({"author": auth, "text": body, "is_reply": True})

        for ci, c in enumerate(comment_objs[:4]):
            body = str(c.get("text", "")).strip()
            c_imgs = [str(u) for u in (c.get("images") or []) if u][:4]
            if not body and not c_imgs:
                continue
            is_twist = (ci == min(len(comment_objs[:4]) - 1, 1)) or bool(c_imgs)
            chain_items.append(
                ChainCommentItem(
                    author=str(c.get("author") or f"Bạn {ci+1}"),
                    avatar_url=c.get("avatar_url"),
                    timestamp=str(c.get("timestamp") or "2 phút"),
                    text=body,
                    spoken_text=normalize_for_tts(body, language=lang) if body else "",
                    voice_id=voices[(ci + 1) % len(voices)],
                    images=c_imgs,
                    likes=str(c.get("likes") or str(890 - ci * 120)),
                    reply_to=str(c.get("reply_to") or chain_items[0].author),
                    is_reply=True,
                    is_author=bool(c.get("is_author", False)),
                    is_twist=is_twist,
                    sfx=("vine_boom" if is_twist else "pop") if eff_auto_sfx else None,
                    meme_id=("shocked_cat_real" if is_twist else None) if eff_auto_meme else None,
                )
            )

        scenes.append(
            SceneItem(
                id=f"scene_chain_{uuid.uuid4().hex[:6]}",
                kind="comment_chain",
                card_platform=card_plat,
                author=chain_items[0].author,
                display_text=post_text,
                spoken_text="",
                voice_id=voices[0],
                chain_items=chain_items,
                sfx=None,
                pause_after_sec=preset.default_pause_sec,
                plot_twist_flash=eff_auto_sfx,
            )
        )
    elif mood == "meme_rapid_list":
        lines = [ln.strip() for ln in req.raw_text.splitlines() if ln.strip()]
        if req.comments:
            lines.extend(str(c.get("text", "")).strip() for c in req.comments if str(c.get("text", "")).strip())
        if not lines:
            lines = ['Khi được khen "Giỏi quá"', "Lại chả!", "Chuyện!", "Còn phải nói!"]
        voices = preset.default_voices or ["nam_hai", "nu_tre"]
        for i, ln in enumerate(lines[:12]):
            is_punch = i == len(lines[:12]) - 1
            scenes.append(
                SceneItem(
                    id=f"scene_mc_{i+1}_{uuid.uuid4().hex[:6]}",
                    kind="meme_card",
                    author=f"#{i+1}",
                    display_text=ln,
                    spoken_text=normalize_for_tts(ln, language=lang),
                    voice_id=voices[i % len(voices)],
                    sfx=("vine_boom" if is_punch else "pop") if eff_auto_sfx else None,
                    zoom_punch=is_punch and eff_auto_sfx,
                    plot_twist_flash=is_punch and eff_auto_sfx,
                    pause_after_sec=preset.default_pause_sec,
                )
            )
    elif mood == "x_cn_translate":
        items = req.x_items or []
        if not items and req.raw_text.strip():
            # Split blocks separated by blank lines or '---'
            blocks = [b.strip() for b in re.split(r"\n\s*---\s*\n|\n\n+", req.raw_text.strip()) if b.strip()]
            for b in blocks:
                lines = [ln.strip() for ln in b.splitlines() if ln.strip()]
                if len(lines) >= 2:
                    items.append({"original_text": lines[0], "translated_text": " ".join(lines[1:])})
                else:
                    items.append({"original_text": lines[0], "translated_text": lines[0]})

        for i, item in enumerate(items):
            orig = item.get("original_text", "").strip()
            trans = item.get("translated_text", "").strip() or orig
            voice = preset.default_voices[i % len(preset.default_voices)]
            tap_label = "Dịch bài đăng" if lang == "vi" else "Translate post"
            trans_label = "Được dịch từ Tiếng Trung bởi Grok" if lang == "vi" else "Translated from Chinese by Grok"
            scenes.append(
                SceneItem(
                    id=f"scene_{i+1}_{uuid.uuid4().hex[:6]}",
                    kind="x_translate",
                    author=item.get("display_name", "Netizen CN"),
                    display_text=trans,
                    spoken_text=normalize_for_tts(trans, language=lang),
                    voice_id=voice,
                    x_data=XTranslateData(
                        display_name=item.get("display_name", f"CN User {i+1}"),
                        handle=item.get("handle", f"@weibo_moment_{i+1}"),
                        original_text=orig,
                        translated_text=trans,
                        tap_label=tap_label,
                        translate_label=trans_label,
                        likes=item.get("likes", "42.1K"),
                        reposts=item.get("reposts", "8.7K"),
                        replies=item.get("replies", "1.2K"),
                    ),
                    sfx="vine_boom" if eff_auto_sfx else None,
                    pause_after_sec=preset.default_pause_sec,
                    zoom_punch=eff_auto_sfx,
                )
            )
    else:
        lines = [ln.strip() for ln in req.raw_text.splitlines() if ln.strip()]
        if req.comments:
            # Real scraped comments provided: keep entire raw_text as the main post body
            post_text = "\n".join(lines) if lines else "Topic hôm nay trên Threads"
            extra_lines: list[str] = []
        else:
            post_text = lines[0] if lines else "Topic hôm nay trên Threads"
            extra_lines = lines[1:]
        post_voice = preset.default_voices[0] if preset.default_voices else "nu_tre"

        scenes.append(
            SceneItem(
                id=f"scene_post_{uuid.uuid4().hex[:6]}",
                kind="threads_post",
                author=req.post_author or "user.threads",
                avatar_url=req.post_avatar,
                timestamp=req.post_timestamp or "2 giờ",
                display_text=clean_shop_links_for_display(post_text),
                spoken_text=normalize_for_tts(post_text, language=lang),
                voice_id=post_voice,
                images=req.post_images[:4],
                videos=req.post_videos[:2],
                likes=req.post_likes or "2,4K",
                replies=req.post_replies or "184",
                reposts="96",
                shares="51",
                sfx=("chime_soft" if mood == "threads_emotional" else "pop") if eff_auto_sfx else None,
                pause_after_sec=preset.default_pause_sec,
            )
        )

        # If photo_roast and there are images, add photo slides
        if mood == "threads_photo_roast" and req.post_images:
            for idx, img_path in enumerate(req.post_images[:3]):
                scenes.append(
                    SceneItem(
                        id=f"scene_photo_{idx+1}_{uuid.uuid4().hex[:6]}",
                        kind="photo_slide",
                        author=req.post_author or "user.threads",
                        display_text="",
                        spoken_text="",
                        voice_id=post_voice,
                        images=[img_path],
                        sfx="ding" if eff_auto_sfx else None,
                        pause_after_sec=0.1,
                    )
                )

        # Chat messages if drama_chat and lines look like Speaker: text
        chat_lines = [ln for ln in extra_lines if ":" in ln and ln.split(":", 1)[0].strip().lower() in ("nam", "nữ", "nu", "a", "b", "left", "right", "anh", "em")]
        if mood == "threads_drama_chat" and chat_lines:
            msgs: list[ChatMessage] = []
            for ci, ln in enumerate(chat_lines):
                spk, body = [x.strip() for x in ln.split(":", 1)]
                spkl = spk.lower()
                is_right = spkl in ("nữ", "nu", "b", "right", "em")
                voice = "nu_tre" if is_right else "nam_tram"
                is_twist = ci == len(chat_lines) - 1
                msgs.append(
                    ChatMessage(
                        sender="right" if is_right else "left",
                        name=spk,
                        text=body,
                        spoken_text=normalize_for_tts(body, language=lang),
                        voice_id=voice,
                        is_twist=is_twist,
                        sfx=("explosion" if is_twist else "pop") if eff_auto_sfx else None,
                    )
                )
            scenes.append(
                SceneItem(
                    id=f"scene_chat_{uuid.uuid4().hex[:6]}",
                    kind="chat_reveal",
                    author=req.post_author or "drama.threads",
                    display_text=post_text,
                    spoken_text="",
                    voice_id="nam_tram",
                    chat_messages=msgs,
                    sfx=None,
                    pause_after_sec=0.25,
                )
            )
            remaining_comments = [ln for ln in extra_lines if ln not in chat_lines]
        else:
            remaining_comments = extra_lines

        # Merge scraped comments if provided, keeping nested comment replies glued as Threads comment_chain!
        comment_objs: list[dict[str, Any]] = list(req.comments)
        for rc in remaining_comments:
            if "|" in rc:
                auth, body = [x.strip() for x in rc.split("|", 1)]
            else:
                auth, body = f"netizen_{len(comment_objs)+1}", rc
            comment_objs.append({"author": auth, "text": body})

        # Curate comments logically: block ads/seeding, keep Top Comments as clean `threads_comment` scenes with toggleable `nested_replies`!
        curated = curate_threads_comments(
            comment_objs,
            post_author=req.post_author or "",
            smart_filter=req.smart_comment_filter,
            max_parents=12,
            allow_shopping=eff_allow_shopping,
        )
        filter_stats = curated["stats"]
        curated_threads = curated["threads"]

        voices = preset.default_voices or ["nu_tre", "nam_hai"]
        voice_cursor = 1
        for ci, th in enumerate(curated_threads):
            c = th["parent"]
            reps = th["replies"]
            blocked_ads = th["blocked_ads"]
            body = str(c.get("text", "")).strip()
            c_imgs = [str(u) for u in (c.get("images") or []) if u][:4]
            c_vids = [str(u) for u in (c.get("videos") or []) if u][:2]
            voice = voices[voice_cursor % len(voices)]
            voice_cursor += 1
            nested_list, voice_cursor = _build_nested_replies_list(
                reps,
                parent_author=str(c.get("author") or f"user_{ci+1}"),
                voices=voices,
                voice_start_idx=voice_cursor,
                lang=lang,
                auto_sfx=eff_auto_sfx,
            )
            scenes.append(
                SceneItem(
                    id=f"scene_cmt_{ci+1}_{uuid.uuid4().hex[:6]}",
                    kind="threads_comment",
                    card_platform=thread_card_plat,
                    author=str(c.get("author") or f"user_{ci+1}"),
                    avatar_url=c.get("avatar_url"),
                    timestamp=str(c.get("timestamp") or "1 giờ"),
                    display_text=clean_shop_links_for_display(body),
                    spoken_text=normalize_for_tts(body, language=lang) if body else "",
                    voice_id=voice,
                    images=c_imgs,
                    videos=c_vids,
                    likes=str(c.get("likes") or str(320 - ci * 45)),
                    replies=str(c.get("replies") or "12"),
                    reposts=str(c.get("reposts") or "5"),
                    shares="3",
                    nested_replies=nested_list,
                    blocked_reply_ads_count=len(blocked_ads),
                    sfx=("pop" if not body and (c_imgs or c_vids) else None) if eff_auto_sfx else None,
                    pause_after_sec=preset.default_pause_sec,
                )
            )

    scenes = assign_contextual_memes(scenes, mood, auto_meme=eff_auto_meme, auto_sfx=eff_auto_sfx)
    title_src = scenes[0].display_text if scenes else "ThreadShort Video"
    short_title = (title_src[:52] + "...") if len(title_src) > 55 else title_src

    wm_avatar = req.watermark_avatar if req.watermark_avatar is not None else (settings_def.get("default_watermark_avatar") or None)
    wm_style = req.watermark_style or settings_def.get("default_watermark_style") or "circle"
    def_bgm_vol = settings_def.get("default_bgm_volume")
    eff_bgm_vol = float(def_bgm_vol) if isinstance(def_bgm_vol, (int, float)) else preset.bgm_volume
    return ProjectScript(
        title=short_title or "ThreadShort Video",
        mood=mood,
        theme=theme,
        subtitle_style=preset.default_subtitle_style,
        language=lang,
        watermark_text=req.watermark_text if req.watermark_text is not None else "NẮNG THREADS",
        watermark_avatar=wm_avatar or None,
        watermark_style=wm_style,
        bgm_volume=eff_bgm_vol,
        auto_meme=eff_auto_meme,
        auto_sfx=eff_auto_sfx,
        comment_filter_stats=filter_stats,
        outro_type=preset.default_outro,
        suggested_caption=f"{short_title} {' '.join(_default_hashtags(mood))}",
        suggested_hashtags=_default_hashtags(mood),
        scenes=scenes,
    )


async def _call_gemini_director(prompt: str, api_key: str, model: str) -> Optional[dict[str, Any]]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.6},
    }
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)


async def _call_openai_director(prompt: str, api_key: str, base_url: str, model: str) -> Optional[dict[str, Any]]:
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": "You are a viral TikTok/Shorts video director. Return strict JSON only."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.6,
    }
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        text = data["choices"][0]["message"]["content"]
        return json.loads(text)


async def _enrich_script_with_image_ocr(
    plan: ProjectScript,
    *,
    apply_euphemism: bool = True,
    force_all: bool = False,
) -> tuple[int, str]:
    """Extract Vietnamese text from attached chat screenshots & image-based scenes into spoken_text."""
    scenes_read = 0
    engine_used = "none"

    for s in plan.scenes:
        if s.kind in ("threads_post", "threads_comment") and s.images and not s.videos:
            if force_all or should_auto_ocr(s.display_text, s.images):
                ocr_res = await read_images_text(s.images, max_images=2)
                if ocr_res.text.strip():
                    ocr_txt = ocr_res.text.strip()
                    if apply_euphemism:
                        ocr_txt, _ = apply_euphemisms(ocr_txt)
                    base_cap = s.display_text if force_all else (s.display_text or s.spoken_text)
                    merged = combine_caption_and_ocr(base_cap, ocr_txt)
                    s.spoken_text = normalize_for_tts(merged, language=plan.language)
                    scenes_read += 1
                    engine_used = ocr_res.engine
        elif s.kind in ("comment_chain", "threads_stack") and s.chain_items:
            for citem in s.chain_items:
                if citem.images and (force_all or should_auto_ocr(citem.text, citem.images)):
                    ocr_res = await read_images_text(citem.images, max_images=2)
                    if ocr_res.text.strip():
                        ocr_txt = ocr_res.text.strip()
                        if apply_euphemism:
                            ocr_txt, _ = apply_euphemisms(ocr_txt)
                        base_cap = citem.text if force_all else (citem.text or citem.spoken_text)
                        merged = combine_caption_and_ocr(base_cap, ocr_txt)
                        citem.spoken_text = normalize_for_tts(merged, language=plan.language)
                        scenes_read += 1
                        engine_used = ocr_res.engine

    return scenes_read, engine_used


async def generate_director_plan(req: DirectorPlanRequest) -> ProjectScript:
    """Use configured LLM if API key is set, otherwise smart local rule-based director."""
    base_plan = _build_rule_based_plan(req)
    settings = load_settings()

    ai_provider = settings.get("ai_provider", "gemini")
    gemini_key = settings.get("gemini_api_key", "").strip()
    openai_key = settings.get("openai_api_key", "").strip()

    # Hybrid Image OCR is opt-in by default (user controls per-scene or toggles auto_ocr_images)
    auto_ocr = settings.get("auto_ocr_images", False) if req.auto_ocr_images is None else bool(req.auto_ocr_images)
    if auto_ocr:
        try:
            ocr_count, _ = await _enrich_script_with_image_ocr(
                base_plan,
                apply_euphemism=req.apply_euphemism,
                force_all=False,
            )
            if ocr_count > 0:
                base_plan.scenes = assign_contextual_memes(
                    base_plan.scenes,
                    base_plan.mood,
                    auto_meme=base_plan.auto_meme,
                    auto_sfx=base_plan.auto_sfx,
                )
        except Exception:
            pass

    if not ((ai_provider == "gemini" and gemini_key) or (ai_provider == "openai" and openai_key)):
        return base_plan

    catalog = load_meme_catalog()
    meme_summary = [
        {"id": m.id, "name": m.name, "tags": m.intent_tags, "examples": m.context_examples}
        for m in catalog
    ]

    prompt = f"""
You are a viral short-form video director specializing in Threads storytelling/top-comment videos and the X "Translated from Chinese by Grok" meme trend.
Given this draft script JSON and available meme catalog, refine:
1. For x_cn_translate: if original_text is Chinese and translated_text is still Chinese or stiff, translate it in "{req.translate_style}" style (for "unhinged_grok": hilariously literal/dramatic auto-translate vibe; for "natural_vi": natural Gen Z Vietnamese).
2. For each scene, polish spoken_text so TTS reads naturally (expand abbreviations like mng->mọi người, hsg->học sinh giỏi, 10đ->mười điểm) while keeping display_text authentic.
3. Choose context-matched meme_id ONLY from the meme catalog below (do NOT spam every scene; if mood == "threads_emotional", meme_id MUST be null for all scenes). Include a concise Vietnamese meme_reason explaining why the meme fits that scene's context.
4. Suggest a catchy TikTok/Shorts title and 4-6 hashtags.

Meme catalog:
{json.dumps(meme_summary, ensure_ascii=False)}

Draft plan:
{base_plan.model_dump_json(ensure_ascii=False)}

Return JSON with keys:
{{"title": str, "suggested_caption": str, "suggested_hashtags": [str], "scenes": [{{"id": str, "display_text": str, "spoken_text": str, "translated_text": str|null, "voice_id": str, "meme_id": str|null, "meme_reason": str|null, "sfx": str|null}}]}}
"""
    try:
        if ai_provider == "gemini" and gemini_key:
            result = await _call_gemini_director(prompt, gemini_key, settings.get("gemini_model", "gemini-2.5-flash"))
        else:
            result = await _call_openai_director(
                prompt,
                openai_key,
                settings.get("openai_base_url", "https://api.openai.com/v1"),
                settings.get("openai_model", "gpt-4o-mini"),
            )
        if not result or "scenes" not in result:
            return base_plan

        valid_meme_ids = {m.id for m in catalog}
        allow_memes = MOOD_PRESETS[base_plan.mood].allow_memes
        updates_by_id = {s.get("id"): s for s in result.get("scenes", []) if isinstance(s, dict)}
        for s in base_plan.scenes:
            upd = updates_by_id.get(s.id)
            if not upd:
                continue
            if upd.get("display_text"):
                s.display_text = str(upd["display_text"])
            if upd.get("spoken_text"):
                s.spoken_text = str(upd["spoken_text"])
            if s.x_data and upd.get("translated_text"):
                s.x_data.translated_text = str(upd["translated_text"])
                s.display_text = s.x_data.translated_text
            if upd.get("voice_id"):
                s.voice_id = str(upd["voice_id"])
            if allow_memes and base_plan.auto_meme:
                mid = upd.get("meme_id")
                s.meme_id = mid if mid in valid_meme_ids else s.meme_id
                if upd.get("meme_reason"):
                    s.meme_reason = str(upd["meme_reason"])
            elif not allow_memes:
                s.meme_id = None
            if base_plan.auto_sfx and upd.get("sfx") is not None:
                s.sfx = upd["sfx"]

        if result.get("title"):
            base_plan.title = str(result["title"])
        if result.get("suggested_caption"):
            base_plan.suggested_caption = str(result["suggested_caption"])
        if result.get("suggested_hashtags"):
            base_plan.suggested_hashtags = [str(h) for h in result["suggested_hashtags"]]
        return base_plan
    except Exception:
        return base_plan
