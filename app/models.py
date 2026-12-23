from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


MoodId = Literal[
    "threads_stack_meme",
    "threads_funny",
    "threads_drama_chat",
    "threads_emotional",
    "threads_photo_roast",
    "x_cn_translate",
    "comment_chain_twist",
    "meme_rapid_list",
]

ThemeMode = Literal["light", "dark"]
SubtitleStyle = Literal["tiktok_pop", "emotional_soft", "off"]
SceneKind = Literal[
    "threads_post",
    "threads_comment",
    "threads_stack",
    "chat_reveal",
    "photo_slide",
    "x_translate",
    "comment_chain",
    "meme_card",
    "meme_cutaway",
]
CardPlatform = Literal["threads", "facebook", "youtube", "tiktok"]
MemeType = Literal["cutaway", "greenscreen", "sticker"]
MemePlacement = Literal["after", "during"]


class ChainCommentItem(BaseModel):
    author: str = "Người dùng"
    avatar_url: Optional[str] = None
    timestamp: str = "4 phút"
    text: str = ""
    spoken_text: Optional[str] = None
    voice_id: Optional[str] = None
    images: list[str] = Field(default_factory=list)
    videos: list[str] = Field(default_factory=list)
    video_start_sec: float = 0.0
    video_max_sec: Optional[float] = None
    likes: str = "128"
    reply_to: Optional[str] = None
    is_reply: bool = False
    is_author: bool = False
    is_twist: bool = False
    enabled: bool = True
    filter_tag: str = "ok"
    filter_reason: Optional[str] = None
    score: int = 0
    sfx: Optional[str] = None
    audio_fx: Literal["none", "dramatic_echo", "bass_boost", "megaphone_roast"] = "none"
    meme_id: Optional[str] = None
    meme_max_sec: Optional[float] = None


class ChatMessage(BaseModel):
    sender: Literal["left", "right"] = "left"
    name: str = ""
    text: str
    spoken_text: Optional[str] = None
    voice_id: Optional[str] = None
    is_twist: bool = False
    sfx: Optional[str] = None
    audio_fx: Literal["none", "dramatic_echo", "bass_boost", "megaphone_roast"] = "none"
    meme_id: Optional[str] = None
    meme_max_sec: Optional[float] = None


class XTranslateData(BaseModel):
    display_name: str = "Anonymous"
    handle: str = "@anon_cn"
    avatar_url: Optional[str] = None
    verified: bool = True
    original_text: str
    translated_text: str
    translate_label: str = "Translated from Chinese by Grok"
    tap_label: str = "Translate post"
    likes: str = "18.4K"
    reposts: str = "3.2K"
    replies: str = "642"
    timestamp: str = "11:42 PM"


class MemeAsset(BaseModel):
    id: str
    name: str
    file: str
    type: MemeType = "cutaway"
    placement: MemePlacement = "after"
    intent_tags: list[str] = Field(default_factory=list)
    context_examples: list[str] = Field(default_factory=list)
    default_sfx: Optional[str] = None
    duration_sec: float = 1.6
    greenscreen_color: str = "0x00FF00"
    greenscreen_similarity: float = 0.28
    greenscreen_blend: float = 0.12
    scale_width: int = 560


class SceneItem(BaseModel):
    id: str
    kind: SceneKind = "threads_comment"
    author: str = "user_threads"
    avatar_url: Optional[str] = None
    timestamp: str = "2 giờ"
    display_text: str = ""
    spoken_text: str = ""
    voice_id: str = "nu_tre"
    images: list[str] = Field(default_factory=list)
    videos: list[str] = Field(default_factory=list)
    video_start_sec: float = 0.0
    video_max_sec: Optional[float] = None
    likes: str = "128"
    replies: str = "14"
    reposts: str = "9"
    shares: str = "4"
    chat_messages: list[ChatMessage] = Field(default_factory=list)
    chain_items: list[ChainCommentItem] = Field(default_factory=list)
    nested_replies: list[ChainCommentItem] = Field(default_factory=list)
    blocked_reply_ads_count: int = 0
    card_platform: CardPlatform = "facebook"
    x_data: Optional[XTranslateData] = None
    meme_id: Optional[str] = None
    meme_reason: Optional[str] = None
    meme_max_sec: Optional[float] = None
    sfx: Optional[str] = None
    audio_fx: Literal["none", "dramatic_echo", "bass_boost", "megaphone_roast"] = "none"
    pause_after_sec: float = 0.24
    zoom_punch: bool = False
    plot_twist_flash: bool = False
    hide_author: bool = False
    hide_mentions: bool = False


class ProjectScript(BaseModel):
    title: str = "ThreadShort Video"
    mood: MoodId = "threads_funny"
    theme: ThemeMode = "dark"
    subtitle_style: SubtitleStyle = "tiktok_pop"
    language: Literal["vi", "en"] = "vi"
    watermark_text: str = "NẮNG THREADS"
    watermark_avatar: Optional[str] = None
    watermark_style: Literal["circle", "original", "none"] = "circle"
    background_file: Optional[str] = None
    bgm_file: Optional[str] = None
    bgm_volume: Optional[float] = None
    card_position: Literal["auto", "top", "center", "bottom"] = "auto"
    card_animation: Literal["auto", "pop", "slide", "fade", "none"] = "auto"
    hook_banner_text: Optional[str] = None
    auto_trim_silence: bool = True
    auto_meme: bool = True
    auto_sfx: bool = True
    meme_play_mode: Literal["full", "snappy"] = "full"
    comment_filter_stats: dict[str, int] = Field(default_factory=dict)
    hide_post_author: bool = False
    hide_comment_authors: bool = False
    hide_mentioned_names: bool = False
    mask_name_style: Literal["blur", "anonymous", "stars"] = "blur"
    custom_mask_names: list[str] = Field(default_factory=list)
    outro_type: Literal["tv_static", "fade", "none"] = "tv_static"
    suggested_caption: str = ""
    suggested_hashtags: list[str] = Field(default_factory=list)
    scenes: list[SceneItem] = Field(default_factory=list)


class VoicePersona(BaseModel):
    id: str
    label: str
    language: Literal["vi", "en"]
    gender: Literal["male", "female"]
    edge_voice: str
    vieneu_voice: str = "Viral Nữ Pro"
    capcut_voice: str = "BV074_streaming"
    rate: str = "+10%"
    pitch: str = "+0Hz"
    style_hint: str = ""


class MoodPreset(BaseModel):
    id: MoodId
    name: str
    description: str
    default_theme: ThemeMode
    default_subtitle_style: SubtitleStyle
    default_language: Literal["vi", "en"] = "vi"
    background_folder: str
    bgm_folder: str
    bgm_volume: float = 0.38
    bgm_duck_volume: float = 0.24
    dim_background: float = 0.0
    blur_background: float = 0.0
    card_animation: Literal["pop", "fade", "slide"] = "pop"
    allow_memes: bool = True
    meme_density: Literal["high", "medium", "low", "none"] = "medium"
    default_pause_sec: float = 0.15
    default_outro: Literal["tv_static", "fade", "none"] = "tv_static"
    default_voices: list[str] = Field(default_factory=list)


class ScrapeRequest(BaseModel):
    url: str


class DirectorPlanRequest(BaseModel):
    raw_text: str = ""
    mood: Optional[MoodId] = None
    theme: Optional[ThemeMode] = None
    language: Literal["vi", "en"] = "vi"
    translate_style: Literal["unhinged_grok", "natural_vi"] = "unhinged_grok"
    watermark_text: str = "NẮNG THREADS"
    watermark_avatar: Optional[str] = None
    watermark_style: Literal["circle", "original", "none"] = "circle"
    post_author: Optional[str] = None
    post_avatar: Optional[str] = None
    post_timestamp: Optional[str] = None
    post_likes: Optional[str] = None
    post_replies: Optional[str] = None
    post_images: list[str] = Field(default_factory=list)
    post_videos: list[str] = Field(default_factory=list)
    source_platform: Optional[str] = None
    comments: list[dict] = Field(default_factory=list)
    x_items: list[dict] = Field(default_factory=list)
    apply_euphemism: bool = True
    auto_ocr_images: Optional[bool] = None
    auto_meme: Optional[bool] = None
    auto_sfx: Optional[bool] = None
    smart_comment_filter: bool = True


class RenderJobStatus(BaseModel):
    job_id: str
    status: Literal["queued", "running", "completed", "failed"] = "queued"
    progress: int = 0
    stage: str = "Queued"
    output_filename: Optional[str] = None
    output_url: Optional[str] = None
    cover_filename: Optional[str] = None
    cover_url: Optional[str] = None
    error: Optional[str] = None
    duration_sec: Optional[float] = None
