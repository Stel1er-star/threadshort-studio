from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.config import DATA_DIR

DB_PATH = DATA_DIR / "studio.db"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS crawled_posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT UNIQUE NOT NULL,
                platform TEXT NOT NULL DEFAULT 'threads',
                niche_id TEXT NOT NULL DEFAULT '',
                query_used TEXT NOT NULL DEFAULT '',
                author TEXT NOT NULL DEFAULT '',
                avatar_url TEXT,
                timestamp TEXT NOT NULL DEFAULT '',
                post_text TEXT NOT NULL DEFAULT '',
                cleaned_text TEXT NOT NULL DEFAULT '',
                images_json TEXT NOT NULL DEFAULT '[]',
                videos_json TEXT NOT NULL DEFAULT '[]',
                likes_raw TEXT NOT NULL DEFAULT '0',
                likes_count INTEGER NOT NULL DEFAULT 0,
                replies_raw TEXT NOT NULL DEFAULT '0',
                replies_count INTEGER NOT NULL DEFAULT 0,
                suggested_mood TEXT NOT NULL DEFAULT 'threads_funny',
                viral_score INTEGER NOT NULL DEFAULT 0,
                safety_score INTEGER NOT NULL DEFAULT 100,
                moderation_status TEXT NOT NULL DEFAULT 'approved',
                moderation_flags_json TEXT NOT NULL DEFAULT '[]',
                moderation_reason TEXT NOT NULL DEFAULT '',
                review_state TEXT NOT NULL DEFAULT 'new',
                comments_json TEXT NOT NULL DEFAULT '[]',
                clean_comment_count INTEGER NOT NULL DEFAULT 0,
                crawled_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS crawl_runs (
                run_id TEXT PRIMARY KEY,
                platform TEXT NOT NULL DEFAULT 'threads',
                niche_id TEXT NOT NULL DEFAULT '',
                queries_json TEXT NOT NULL DEFAULT '[]',
                found_count INTEGER NOT NULL DEFAULT 0,
                new_count INTEGER NOT NULL DEFAULT 0,
                approved_count INTEGER NOT NULL DEFAULT 0,
                needs_review_count INTEGER NOT NULL DEFAULT 0,
                rejected_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'running',
                message TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL,
                finished_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                watermark_text TEXT NOT NULL DEFAULT 'NẮNG THREADS',
                default_mood TEXT NOT NULL DEFAULT 'threads_funny',
                default_theme TEXT NOT NULL DEFAULT 'light',
                subtitle_style TEXT NOT NULL DEFAULT 'tiktok_pop',
                moderation_mode TEXT NOT NULL DEFAULT 'strict',
                voice_pair TEXT NOT NULL DEFAULT 'nu_tre,nam_hai',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS rendered_videos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL DEFAULT '',
                post_id INTEGER,
                channel_name TEXT NOT NULL DEFAULT 'NẮNG THREADS',
                title TEXT NOT NULL DEFAULT '',
                mood TEXT NOT NULL DEFAULT 'threads_funny',
                filename TEXT UNIQUE NOT NULL,
                duration_sec REAL NOT NULL DEFAULT 0.0,
                safety_score INTEGER NOT NULL DEFAULT 95,
                viral_score INTEGER NOT NULL DEFAULT 80,
                caption TEXT NOT NULL DEFAULT '',
                hashtags_json TEXT NOT NULL DEFAULT '[]',
                approval_status TEXT NOT NULL DEFAULT 'pending_approval',
                source_url TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        # Safe schema migration for existing studio.db files
        cols = {row[1] for row in conn.execute("PRAGMA table_info(crawled_posts)").fetchall()}
        if "videos_json" not in cols:
            conn.execute("ALTER TABLE crawled_posts ADD COLUMN videos_json TEXT NOT NULL DEFAULT '[]'")
        ch_cols = {row[1] for row in conn.execute("PRAGMA table_info(channels)").fetchall()}
        if "watermark_avatar" not in ch_cols:
            conn.execute("ALTER TABLE channels ADD COLUMN watermark_avatar TEXT NOT NULL DEFAULT ''")
        if "watermark_style" not in ch_cols:
            conn.execute("ALTER TABLE channels ADD COLUMN watermark_style TEXT NOT NULL DEFAULT 'circle'")
        cnt = conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0]
        if cnt == 0:
            now = _now_iso()
            defaults = [
                ("NẮNG THREADS", "NẮNG THREADS", "threads_funny", "light", "tiktok_pop", "strict", "nu_tre,nam_hai", now),
                ("GÓC TÂM SỰ", "GÓC TÂM SỰ", "threads_emotional", "dark", "emotional_soft", "strict", "nu_tram,nam_tram", now),
                ("ĐỘNG THREADS", "ĐỘNG THREADS", "threads_drama_chat", "light", "tiktok_pop", "balanced", "nam_tram,nu_tre", now),
            ]
            conn.executemany(
                """
                INSERT INTO channels (
                    name, watermark_text, default_mood, default_theme,
                    subtitle_style, moderation_mode, voice_pair, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                defaults,
            )
        conn.commit()


def _row_to_post(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["images"] = json.loads(d.pop("images_json", "[]") or "[]")
    d["videos"] = json.loads(d.pop("videos_json", "[]") or "[]")
    d["moderation_flags"] = json.loads(d.pop("moderation_flags_json", "[]") or "[]")
    d["comments"] = json.loads(d.pop("comments_json", "[]") or "[]")
    return d


def upsert_crawled_post(post: dict[str, Any]) -> tuple[int, bool]:
    """Insert or update crawled post by unique URL.

    Preserves 'rejected' or 'used' review_state on existing rows so blocked/used
    content is never resurrected by future crawls.
    """
    init_db()
    now = _now_iso()
    url = str(post["url"]).strip()
    images_json = json.dumps(post.get("images") or [], ensure_ascii=False)
    videos_json = json.dumps(post.get("videos") or [], ensure_ascii=False)
    flags_json = json.dumps(post.get("moderation_flags") or [], ensure_ascii=False)
    comments_json = json.dumps(post.get("comments") or [], ensure_ascii=False)

    with _get_conn() as conn:
        existing = conn.execute(
            "SELECT id, review_state, moderation_status, comments_json, clean_comment_count, videos_json FROM crawled_posts WHERE url = ?",
            (url,),
        ).fetchone()
        if existing:
            post_id = int(existing["id"])
            old_state = existing["review_state"]
            old_mod = existing["moderation_status"]
            new_mod = str(post.get("moderation_status", "approved"))
            # Preserve comments & videos if new upsert doesn't pass them
            keep_comments_json = comments_json if (post.get("comments")) else existing["comments_json"]
            keep_videos_json = videos_json if (post.get("videos")) else (existing["videos_json"] or "[]")
            keep_clean_cnt = int(post.get("clean_comment_count") or existing["clean_comment_count"] or 0)
            # If a post was previously auto-rejected (e.g. shopping promo) and is now approved under shopping search, restore to 'new'
            if old_state == "rejected" and old_mod == "rejected" and new_mod in ("approved", "needs_review"):
                new_review_state = "new"
            else:
                new_review_state = old_state if old_state in ("rejected", "used", "approved") else post.get("review_state", "new")
            conn.execute(
                """
                UPDATE crawled_posts
                SET niche_id = ?, query_used = ?, likes_raw = ?, likes_count = ?, replies_raw = ?, replies_count = ?,
                    viral_score = ?, safety_score = ?, moderation_status = ?,
                    moderation_flags_json = ?, moderation_reason = ?,
                    review_state = ?, videos_json = ?, comments_json = ?, clean_comment_count = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    str(post.get("niche_id", "")),
                    str(post.get("query_used", "")),
                    str(post.get("likes_raw", "0")),
                    int(post.get("likes_count", 0)),
                    str(post.get("replies_raw", "0")),
                    int(post.get("replies_count", 0)),
                    int(post.get("viral_score", 0)),
                    int(post.get("safety_score", 100)),
                    new_mod,
                    flags_json,
                    str(post.get("moderation_reason", "")),
                    new_review_state,
                    keep_videos_json,
                    keep_comments_json,
                    keep_clean_cnt,
                    now,
                    post_id,
                ),
            )
            conn.commit()
            return post_id, False

        cur = conn.execute(
            """
            INSERT INTO crawled_posts (
                url, platform, niche_id, query_used, author, avatar_url, timestamp,
                post_text, cleaned_text, images_json, videos_json, likes_raw, likes_count,
                replies_raw, replies_count, suggested_mood, viral_score, safety_score,
                moderation_status, moderation_flags_json, moderation_reason,
                review_state, comments_json, clean_comment_count, crawled_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                url,
                str(post.get("platform", "threads")),
                str(post.get("niche_id", "")),
                str(post.get("query_used", "")),
                str(post.get("author", "")),
                post.get("avatar_url"),
                str(post.get("timestamp", "")),
                str(post.get("post_text", "")),
                str(post.get("cleaned_text", post.get("post_text", ""))),
                images_json,
                videos_json,
                str(post.get("likes_raw", "0")),
                int(post.get("likes_count", 0)),
                str(post.get("replies_raw", "0")),
                int(post.get("replies_count", 0)),
                str(post.get("suggested_mood", "threads_funny")),
                int(post.get("viral_score", 0)),
                int(post.get("safety_score", 100)),
                str(post.get("moderation_status", "approved")),
                flags_json,
                str(post.get("moderation_reason", "")),
                str(post.get("review_state", "new")),
                comments_json,
                int(post.get("clean_comment_count", 0)),
                now,
                now,
            ),
        )
        conn.commit()
        return int(cur.lastrowid), True


def list_crawled_posts(
    moderation_status: Optional[str] = None,
    review_state: Optional[str] = None,
    niche_id: Optional[str] = None,
    sort_by: str = "newest",
    limit: int = 50,
    offset: int = 0,
    ids: Optional[list[int]] = None,
    search: Optional[str] = None,
) -> list[dict[str, Any]]:
    init_db()
    where: list[str] = []
    params: list[Any] = []

    if ids:
        placeholders = ",".join("?" for _ in ids)
        where.append(f"id IN ({placeholders})")
        params.extend(int(i) for i in ids)
    if moderation_status and moderation_status != "all":
        where.append("moderation_status = ?")
        params.append(moderation_status)
    if review_state and review_state != "all":
        if review_state == "fresh":
            where.append("moderation_status != 'rejected' AND review_state NOT IN ('used', 'rejected')")
        else:
            where.append("review_state = ?")
            params.append(review_state)
    if niche_id and niche_id != "all":
        where.append("niche_id = ?")
        params.append(niche_id)
    if search and search.strip():
        kw = f"%{search.strip().lower()}%"
        where.append("(LOWER(post_text) LIKE ? OR LOWER(cleaned_text) LIKE ? OR LOWER(author) LIKE ?)")
        params.extend([kw, kw, kw])

    order_map = {
        "newest": "updated_at DESC, crawled_at DESC, id DESC",
        "viral_score": "viral_score DESC, likes_count DESC",
        "likes": "likes_count DESC, viral_score DESC",
        "replies": "replies_count DESC, viral_score DESC",
    }
    order_sql = order_map.get(sort_by, order_map["newest"])
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    sql = f"SELECT * FROM crawled_posts {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    with _get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_post(r) for r in rows]


def get_crawled_post(post_id: int) -> Optional[dict[str, Any]]:
    init_db()
    with _get_conn() as conn:
        row = conn.execute("SELECT * FROM crawled_posts WHERE id = ?", (post_id,)).fetchone()
    return _row_to_post(row) if row else None


def update_post_comments(post_id: int, comments: list[dict[str, Any]], clean_count: int, viral_score: int) -> None:
    init_db()
    with _get_conn() as conn:
        conn.execute(
            """
            UPDATE crawled_posts
            SET comments_json = ?, clean_comment_count = ?, viral_score = ?, updated_at = ?
            WHERE id = ?
            """,
            (json.dumps(comments, ensure_ascii=False), clean_count, viral_score, _now_iso(), post_id),
        )
        conn.commit()


def update_post_review_state(post_id: int, review_state: str) -> Optional[dict[str, Any]]:
    init_db()
    with _get_conn() as conn:
        if review_state == "rejected":
            conn.execute(
                "UPDATE crawled_posts SET review_state = ?, moderation_status = 'rejected', updated_at = ? WHERE id = ?",
                (review_state, _now_iso(), post_id),
            )
        elif review_state == "approved":
            conn.execute(
                "UPDATE crawled_posts SET review_state = ?, moderation_status = 'approved', updated_at = ? WHERE id = ?",
                (review_state, _now_iso(), post_id),
            )
        else:
            conn.execute(
                "UPDATE crawled_posts SET review_state = ?, updated_at = ? WHERE id = ?",
                (review_state, _now_iso(), post_id),
            )
        conn.commit()
    return get_crawled_post(post_id)


def delete_crawled_post(post_id: int) -> None:
    init_db()
    with _get_conn() as conn:
        conn.execute("DELETE FROM crawled_posts WHERE id = ?", (post_id,))
        conn.commit()


def get_queue_stats() -> dict[str, int]:
    init_db()
    with _get_conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM crawled_posts").fetchone()[0]
        approved = conn.execute(
            "SELECT COUNT(*) FROM crawled_posts WHERE moderation_status = 'approved' AND review_state NOT IN ('rejected','used')"
        ).fetchone()[0]
        needs_review = conn.execute(
            "SELECT COUNT(*) FROM crawled_posts WHERE moderation_status = 'needs_review' AND review_state NOT IN ('rejected','used')"
        ).fetchone()[0]
        rejected = conn.execute(
            "SELECT COUNT(*) FROM crawled_posts WHERE moderation_status = 'rejected' OR review_state = 'rejected'"
        ).fetchone()[0]
        used = conn.execute("SELECT COUNT(*) FROM crawled_posts WHERE review_state = 'used'").fetchone()[0]
    return {
        "total": int(total),
        "approved": int(approved),
        "needs_review": int(needs_review),
        "rejected": int(rejected),
        "used": int(used),
    }


def save_crawl_run(run: dict[str, Any]) -> None:
    init_db()
    with _get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO crawl_runs (
                run_id, platform, niche_id, queries_json, found_count, new_count,
                approved_count, needs_review_count, rejected_count, status, message,
                started_at, finished_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(run["run_id"]),
                str(run.get("platform", "threads")),
                str(run.get("niche_id", "")),
                json.dumps(run.get("queries") or [], ensure_ascii=False),
                int(run.get("found_count", 0)),
                int(run.get("new_count", 0)),
                int(run.get("approved_count", 0)),
                int(run.get("needs_review_count", 0)),
                int(run.get("rejected_count", 0)),
                str(run.get("status", "completed")),
                str(run.get("message", "")),
                str(run.get("started_at") or _now_iso()),
                run.get("finished_at") or _now_iso(),
            ),
        )
        conn.commit()


def list_crawl_runs(limit: int = 10) -> list[dict[str, Any]]:
    init_db()
    with _get_conn() as conn:
        rows = conn.execute("SELECT * FROM crawl_runs ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["queries"] = json.loads(d.pop("queries_json", "[]") or "[]")
        out.append(d)
    return out


# ======================== CHANNELS & VIDEO APPROVAL INBOX ========================
def list_channels() -> list[dict[str, Any]]:
    init_db()
    with _get_conn() as conn:
        rows = conn.execute("SELECT * FROM channels ORDER BY id ASC").fetchall()
    return [dict(r) for r in rows]


def upsert_channel(ch: dict[str, Any]) -> dict[str, Any]:
    init_db()
    now = _now_iso()
    name = str(ch["name"]).strip()
    with _get_conn() as conn:
        existing = conn.execute("SELECT id FROM channels WHERE name = ?", (name,)).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE channels
                SET watermark_text = ?, watermark_avatar = ?, watermark_style = ?,
                    default_mood = ?, default_theme = ?,
                    subtitle_style = ?, moderation_mode = ?, voice_pair = ?
                WHERE id = ?
                """,
                (
                    str(ch.get("watermark_text") if ch.get("watermark_text") is not None else name),
                    str(ch.get("watermark_avatar") or ""),
                    str(ch.get("watermark_style") or "circle"),
                    str(ch.get("default_mood", "threads_funny")),
                    str(ch.get("default_theme", "light")),
                    str(ch.get("subtitle_style", "tiktok_pop")),
                    str(ch.get("moderation_mode", "strict")),
                    str(ch.get("voice_pair", "nu_tre,nam_hai")),
                    int(existing["id"]),
                ),
            )
            cid = int(existing["id"])
        else:
            cur = conn.execute(
                """
                INSERT INTO channels (
                    name, watermark_text, watermark_avatar, watermark_style, default_mood, default_theme,
                    subtitle_style, moderation_mode, voice_pair, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name,
                    str(ch.get("watermark_text") if ch.get("watermark_text") is not None else name),
                    str(ch.get("watermark_avatar") or ""),
                    str(ch.get("watermark_style") or "circle"),
                    str(ch.get("default_mood", "threads_funny")),
                    str(ch.get("default_theme", "light")),
                    str(ch.get("subtitle_style", "tiktok_pop")),
                    str(ch.get("moderation_mode", "strict")),
                    str(ch.get("voice_pair", "nu_tre,nam_hai")),
                    now,
                ),
            )
            cid = int(cur.lastrowid)
        conn.commit()
        row = conn.execute("SELECT * FROM channels WHERE id = ?", (cid,)).fetchone()
    return dict(row)


def delete_channel(channel_id: int) -> None:
    init_db()
    with _get_conn() as conn:
        conn.execute("DELETE FROM channels WHERE id = ?", (channel_id,))
        conn.commit()


def _row_to_video(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["hashtags"] = json.loads(d.pop("hashtags_json", "[]") or "[]")
    d["url"] = f"/output/{d['filename']}"
    return d


def record_rendered_video(video: dict[str, Any]) -> dict[str, Any]:
    init_db()
    now = _now_iso()
    filename = str(video["filename"])
    hashtags_json = json.dumps(video.get("hashtags") or [], ensure_ascii=False)
    with _get_conn() as conn:
        existing = conn.execute("SELECT id FROM rendered_videos WHERE filename = ?", (filename,)).fetchone()
        if existing:
            vid = int(existing["id"])
            conn.execute(
                """
                UPDATE rendered_videos
                SET job_id = ?, post_id = ?, channel_name = ?, title = ?, mood = ?,
                    duration_sec = ?, safety_score = ?, viral_score = ?, caption = ?,
                    hashtags_json = ?, approval_status = ?, source_url = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    str(video.get("job_id", "")),
                    video.get("post_id"),
                    str(video.get("channel_name", "NẮNG THREADS")),
                    str(video.get("title", "")),
                    str(video.get("mood", "threads_funny")),
                    float(video.get("duration_sec", 0.0)),
                    int(video.get("safety_score", 95)),
                    int(video.get("viral_score", 80)),
                    str(video.get("caption", "")),
                    hashtags_json,
                    str(video.get("approval_status", "pending_approval")),
                    str(video.get("source_url", "")),
                    now,
                    vid,
                ),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO rendered_videos (
                    job_id, post_id, channel_name, title, mood, filename,
                    duration_sec, safety_score, viral_score, caption, hashtags_json,
                    approval_status, source_url, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(video.get("job_id", "")),
                    video.get("post_id"),
                    str(video.get("channel_name", "NẮNG THREADS")),
                    str(video.get("title", "")),
                    str(video.get("mood", "threads_funny")),
                    filename,
                    float(video.get("duration_sec", 0.0)),
                    int(video.get("safety_score", 95)),
                    int(video.get("viral_score", 80)),
                    str(video.get("caption", "")),
                    hashtags_json,
                    str(video.get("approval_status", "pending_approval")),
                    str(video.get("source_url", "")),
                    now,
                    now,
                ),
            )
            vid = int(cur.lastrowid)
        conn.commit()
        row = conn.execute("SELECT * FROM rendered_videos WHERE id = ?", (vid,)).fetchone()
    return _row_to_video(row)


def list_rendered_videos(approval_status: str = "all", limit: int = 50) -> list[dict[str, Any]]:
    init_db()
    with _get_conn() as conn:
        if approval_status and approval_status != "all":
            rows = conn.execute(
                "SELECT * FROM rendered_videos WHERE approval_status = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                (approval_status, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM rendered_videos ORDER BY created_at DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [_row_to_video(r) for r in rows]


def update_video_approval(video_id: int, approval_status: str) -> Optional[dict[str, Any]]:
    init_db()
    with _get_conn() as conn:
        conn.execute(
            "UPDATE rendered_videos SET approval_status = ?, updated_at = ? WHERE id = ?",
            (approval_status, _now_iso(), video_id),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM rendered_videos WHERE id = ?", (video_id,)).fetchone()
    return _row_to_video(row) if row else None


def delete_rendered_video(video_id: int, output_dir: Optional[Path] = None, delete_file: bool = False) -> None:
    init_db()
    with _get_conn() as conn:
        row = conn.execute("SELECT filename FROM rendered_videos WHERE id = ?", (video_id,)).fetchone()
        if row and delete_file and output_dir:
            (output_dir / row["filename"]).unlink(missing_ok=True)
        conn.execute("DELETE FROM rendered_videos WHERE id = ?", (video_id,))
        conn.commit()

