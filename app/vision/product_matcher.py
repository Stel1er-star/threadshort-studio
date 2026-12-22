"""Hybrid Visual Product Recognition & Viral Post Matcher for ThreadShort Studio.

Tier 1 (optional, if Gemini or OpenAI API key is configured in Settings):
    Multimodal Vision LLM returns exact Vietnamese product name, category, occasion,
    high-yield Threads/Facebook/YouTube search keywords, and selling content angles.

Tier 2 (default, 100% free & offline after one-time auto-download):
    Google SigLIP (`Xenova/siglip-base-patch16-224` quantized uint8 ONNX) zero-shot
    product + occasion visual classifier (~90 Vietnamese e-commerce & gift categories)
    combined with offline AsterNet packaging OCR for brand/label text.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import re
import threading
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from PIL import Image

from app.config import DATA_DIR, load_settings

VISION_MODEL_DIR = DATA_DIR / "vision_models" / "siglip"
_SIGLIP_REPO = "https://huggingface.co/Xenova/siglip-base-patch16-224/resolve/main"
_CATALOG_VERSION = "siglip_prod_v2"

_MODEL_LOCK = threading.Lock()
_VISION_SESS: Any = None
_CATALOG_EMBS: np.ndarray | None = None
_OCCASION_EMBS: np.ndarray | None = None


# ==================== 1. CURATED VN PRODUCT & GIFT CATALOG ====================
# Each item has:
#   - id, name_vi, category_vi, occasion_vi
#   - prompts: 2-3 visual descriptions averaged in SigLIP embedding space for high accuracy
#   - queries: real natural Vietnamese keywords people actually search/post on Threads/FB/YT
#   - match_terms: terms used to score how closely a social post matches this product
#   - angles: ready-to-use short-video content hooks for selling / affiliate

PRODUCT_CATALOG: list[dict[str, Any]] = [
    # ---- 🎄 GIÁNG SINH / NOEL ----
    {
        "id": "noel_tree_mini",
        "name_vi": "Cây thông Noel mini trang trí",
        "category_vi": "Đồ trang trí Giáng Sinh",
        "occasion_vi": "Giáng Sinh / Noel",
        "prompts": [
            "a product photo of a small tabletop christmas tree with ornaments and warm lights",
            "a mini artificial green pine christmas tree desk decoration",
            "a christmas tree decorated with red baubles, star topper, and fairy lights",
        ],
        "queries": ["cây thông mini", "decor noel", "đồ giáng sinh", "quà noel"],
        "match_terms": ["cây thông", "noel", "giáng sinh", "decor", "trang trí", "quà noel", "xmas", "đèn led", "bàn học"],
        "angles": [
            "Gắn vào topic 'Decor góc học tập / bàn làm việc đón Noel tầm 100-200k'",
            "Lồng vào bài 'Gợi ý quà Noel xinh tặng người yêu / bạn thân'",
        ],
    },
    {
        "id": "noel_wreath_ornament",
        "name_vi": "Vòng nguyệt quế & quả châu trang trí Noel",
        "category_vi": "Đồ trang trí Giáng Sinh",
        "occasion_vi": "Giáng Sinh / Noel",
        "prompts": [
            "a christmas wreath decoration with pine branches, red bow, berries and bells",
            "shiny christmas tree ornaments, baubles, santa figurines and hanging decorations",
        ],
        "queries": ["decor noel", "đồ giáng sinh", "trang trí noel", "cây thông mini"],
        "match_terms": ["nguyệt quế", "quả châu", "decor noel", "trang trí noel", "đồ giáng sinh", "noel", "giáng sinh", "cây thông"],
        "angles": [
            "Gắn vào các bài hỏi 'Tìm shop bán đồ trang trí Noel / decor phòng Giáng Sinh'",
            "Review combo phụ kiện decor Noel giá sinh viên",
        ],
    },
    {
        "id": "noel_snow_globe",
        "name_vi": "Quả cầu tuyết / Hộp nhạc Giáng Sinh",
        "category_vi": "Quà tặng Giáng Sinh",
        "occasion_vi": "Giáng Sinh / Noel",
        "prompts": [
            "a glass christmas snow globe with santa claus or snowman inside",
            "a glowing crystal ball music box gift with warm light and snow",
        ],
        "queries": ["quà noel", "đổi quà noel", "quả cầu tuyết", "đồ giáng sinh"],
        "match_terms": ["quả cầu tuyết", "hộp nhạc", "quà noel", "đổi quà", "giáng sinh", "noel", "tặng ny", "tặng người yêu"],
        "angles": [
            "Đánh vào topic 'Gợi ý quà Noel tặng người yêu / Secret Santa đổi quà'",
            "Khoe hiệu ứng đèn & tuyết rơi cực chill để dẫn vào bình luận hỏi quà",
        ],
    },
    {
        "id": "noel_hat_headband",
        "name_vi": "Mũ ông già Noel / Bờm sừng tuần lộc",
        "category_vi": "Phụ kiện chụp ảnh Noel",
        "occasion_vi": "Giáng Sinh / Noel",
        "prompts": [
            "a red and white plush santa claus christmas hat",
            "a cute reindeer antler headband for christmas party photo",
        ],
        "queries": ["đồ giáng sinh", "phụ kiện noel", "outfit noel", "chụp ảnh noel"],
        "match_terms": ["mũ noel", "bờm tuần lộc", "phụ kiện noel", "chụp ảnh noel", "outfit noel", "giáng sinh", "noel"],
        "angles": [
            "Lồng vào topic 'Gợi ý outfit & phụ kiện đi chụp ảnh Noel siêu xinh'",
            "Topic đi chơi Giáng Sinh mặc gì cho nổi bật",
        ],
    },
    {
        "id": "noel_socks_gift",
        "name_vi": "Tất vớ Giáng Sinh / Set tất hộp quà Noel",
        "category_vi": "Quà tặng Noel giá rẻ",
        "occasion_vi": "Giáng Sinh / Noel",
        "prompts": [
            "colorful christmas patterned cotton socks in a gift box with santa and reindeer",
            "cozy winter knit socks with red green holiday stripes",
        ],
        "queries": ["quà noel", "đổi quà noel", "tất noel", "đồ giáng sinh"],
        "match_terms": ["tất", "vớ", "quà noel", "đổi quà", "giáng sinh", "noel", "set quà", "tặng bạn"],
        "angles": [
            "Đánh thẳng vào topic 'Đổi quà Noel ngân sách 50k - 150k mua gì cho thiết thực?'",
            "Gợi ý quà Secret Santa cho cả nam lẫn nữ đều dùng được",
        ],
    },
    {
        "id": "fairy_string_lights",
        "name_vi": "Đèn dây LED trang trí / Đèn rèm lung linh",
        "category_vi": "Đèn Decor phòng & Dịp lễ",
        "occasion_vi": "Giáng Sinh / Noel",
        "prompts": [
            "warm yellow fairy string lights coiled up for bedroom and christmas decoration",
            "led curtain string lights glowing softly on a wall or christmas tree",
        ],
        "queries": ["decor phòng", "decor noel", "đèn led trang trí", "đồ giáng sinh"],
        "match_terms": ["đèn led", "đèn dây", "decor phòng", "decor noel", "trang trí phòng", "noel", "giáng sinh", "phòng ngủ"],
        "angles": [
            "Gắn vào bài 'Decor phòng trọ / góc học tập cực chill dưới 100k'",
            "Review đèn dây trang trí cây thông & phòng ngủ dịp Noel",
        ],
    },
    {
        "id": "gift_box_set",
        "name_vi": "Hộp quà / Set quà tặng gói sẵn",
        "category_vi": "Quà tặng Dịp lễ",
        "occasion_vi": "Quà tặng / Dịp lễ",
        "prompts": [
            "an aesthetic gift box set with ribbon, shredded paper, and wrapped presents",
            "a christmas or birthday gift box hamper ready to give",
        ],
        "queries": ["gợi ý quà", "quà noel", "đổi quà noel", "set quà tặng"],
        "match_terms": ["set quà", "hộp quà", "gợi ý quà", "tặng quà", "đổi quà", "quà noel", "quà sinh nhật", "tặng ny"],
        "angles": [
            "Đánh trúng các bài 'Topic: Gợi ý quà tặng người yêu / bạn thân / đổi quà công ty'",
            "Góc tiện lợi: mua sẵn nguyên set đóng gói đẹp không cần nghĩ nhiều",
        ],
    },
    {
        "id": "winter_sweater_scarf",
        "name_vi": "Áo len / Khăn choàng cổ mùa đông Noel",
        "category_vi": "Thời trang mùa đông / Noel",
        "occasion_vi": "Giáng Sinh / Noel",
        "prompts": [
            "a cozy knitted wool winter scarf folded neatly as a gift",
            "a warm knitted christmas sweater or red cardigan for winter outfit",
        ],
        "queries": ["quà noel", "outfit noel", "khăn choàng cổ", "áo len mùa đông"],
        "match_terms": ["khăn choàng", "áo len", "mùa đông", "outfit noel", "quà noel", "đồ noel", "tặng ny", "giữ ấm"],
        "angles": [
            "Gắn vào topic 'Quà Noel tặng người yêu ấm áp & thiết thực nhất'",
            "Topic 'Phối đồ đi chơi Giáng Sinh / mùa đông cực xinh'",
        ],
    },
    {
        "id": "christmas_sweater_beanie",
        "name_vi": "Mũ len / Găng tay giữ ấm mùa đông",
        "category_vi": "Phụ kiện mùa đông",
        "occasion_vi": "Giáng Sinh / Noel",
        "prompts": [
            "a knitted wool beanie hat and warm winter gloves",
            "cute fluffy earflap winter hat for cold weather",
        ],
        "queries": ["quà noel", "đồ mùa đông", "mũ len", "outfit noel"],
        "match_terms": ["mũ len", "găng tay", "mùa đông", "lạnh", "noel", "quà noel", "đà lạt"],
        "angles": [
            "Lồng vào topic 'Chuẩn bị đồ đi Đà Lạt / mùa lạnh / quà Noel dưới 150k'",
        ],
    },

    # ---- 🧧 TẾT NGUYÊN ĐÁN ----
    {
        "id": "tet_red_envelope",
        "name_vi": "Bao lì xì Tết thiết kế sáng tạo",
        "category_vi": "Đồ Tết Nguyên Đán",
        "occasion_vi": "Tết Nguyên Đán",
        "prompts": [
            "traditional red and gold chinese vietnamese lucky money envelopes for lunar new year",
            "cute illustrated red envelopes bao li xi for tet holiday",
        ],
        "queries": ["đồ tết", "bao lì xì", "sắm tết", "decor tết"],
        "match_terms": ["lì xì", "bao lì xì", "đồ tết", "sắm tết", "tết", "năm mới"],
        "angles": [
            "Gắn vào các bài hài hước / thảo luận chuyện lì xì Tết trên Threads",
            "Topic 'Sắm đồ Tết sớm - mấy mẫu bao lì xì độc lạ'",
        ],
    },
    {
        "id": "tet_ao_dai",
        "name_vi": "Áo dài Tết cách tân / truyền thống",
        "category_vi": "Thời trang Tết",
        "occasion_vi": "Tết Nguyên Đán",
        "prompts": [
            "a vietnamese traditional silk ao dai dress for lunar new year tet",
            "modern pastel or red vietnamese ao dai outfit",
        ],
        "queries": ["áo dài tết", "đồ tết", "sắm tết", "chụp ảnh tết"],
        "match_terms": ["áo dài", "đồ tết", "sắm tết", "tết", "chụp ảnh tết", "local brand", "xốp"],
        "angles": [
            "Đánh thẳng vào các topic 'Gợi ý shop bán áo dài Tết xinh / giá sinh viên'",
            "Topic 'Mặc gì chụp ảnh Tết năm nay?'",
        ],
    },
    {
        "id": "tet_decor_lantern",
        "name_vi": "Đèn lồng / Dây treo / Quạt giấy trang trí Tết",
        "category_vi": "Đồ trang trí Tết",
        "occasion_vi": "Tết Nguyên Đán",
        "prompts": [
            "red lunar new year paper lanterns, red tassels, and golden tet hanging decorations",
            "red chinese new year paper fans and auspicious wall decor",
        ],
        "queries": ["decor tết", "đồ tết", "trang trí tết", "sắm tết"],
        "match_terms": ["decor tết", "trang trí tết", "đèn lồng", "câu đối", "đồ tết", "sắm tết", "tết"],
        "angles": [
            "Gắn vào topic 'Gợi ý đồ decor nhà đón Tết / trang trí góc chụp ảnh Tết'",
        ],
    },
    {
        "id": "tet_lucky_cat",
        "name_vi": "Mèo thần tài vẫy tay để bàn / khai trương",
        "category_vi": "Đồ phong thủy & Quà Tết",
        "occasion_vi": "Tết Nguyên Đán",
        "prompts": [
            "a white ceramic lucky waving cat maneki neko figurine with gold coin",
            "cute lucky cat desk ornament gift for new year and shop opening",
        ],
        "queries": ["mèo thần tài", "quà tết", "decor bàn làm việc", "đồ tết"],
        "match_terms": ["mèo thần tài", "tài lộc", "quà tết", "khai trương", "decor", "bàn làm việc", "tết"],
        "angles": [
            "Gắn vào topic 'Xin vía tài lộc năm mới / đồ decor bàn làm việc hút lộc'",
        ],
    },
    {
        "id": "tet_blossom_branch",
        "name_vi": "Cành hoa mai / Hoa đào / Nụ tầm xuân trang trí Tết",
        "category_vi": "Hoa & Decor Tết",
        "occasion_vi": "Tết Nguyên Đán",
        "prompts": [
            "yellow ochna blossom or pink peach blossom branches in a vase for lunar new year",
            "colorful pussy willow branches and red berry stems for tet decoration",
        ],
        "queries": ["decor tết", "cắm hoa tết", "đồ tết", "sắm tết"],
        "match_terms": ["hoa mai", "hoa đào", "tầm xuân", "cắm hoa", "decor tết", "đồ tết", "sắm tết", "bình hoa"],
        "angles": [
            "Gắn vào bài 'Sắm đồ trang trí Tết cho phòng trọ / nhà chung cư'",
        ],
    },
    {
        "id": "tet_candy_box",
        "name_vi": "Khay đựng mứt Tết / Hộp quà bánh kẹo Tết",
        "category_vi": "Quà biếu & Đồ dùng Tết",
        "occasion_vi": "Tết Nguyên Đán",
        "prompts": [
            "a divided decorative candy tray box for lunar new year snacks and nuts",
            "a luxury red and gold tet gift hamper box with tea, wine, and cookies",
        ],
        "queries": ["quà tết", "sắm tết", "đồ tết", "biếu tết"],
        "match_terms": ["quà tết", "biếu tết", "khay mứt", "bánh kẹo", "sắm tết", "đồ tết", "bố mẹ"],
        "angles": [
            "Đánh vào topic 'Gợi ý quà biếu Tết cho bố mẹ / nhà người yêu tinh tế'",
        ],
    },

    # ---- 🎁 QUÀ TẶNG & DECOR PHÒNG (QUANH NĂM) ----
    {
        "id": "cute_night_lamp",
        "name_vi": "Đèn ngủ dễ thương / Đèn ngủ silicon để bàn",
        "category_vi": "Đèn Decor & Quà tặng",
        "occasion_vi": "Quà tặng / Decor phòng",
        "prompts": [
            "a cute glowing silicone duck, capybara, bunny, or cat bedside night lamp",
            "a warm glowing aesthetic moon lamp or tulip flower night light on a desk",
        ],
        "queries": ["đèn ngủ", "decor phòng", "gợi ý quà", "quà noel"],
        "match_terms": ["đèn ngủ", "đèn bàn", "decor phòng", "decor", "gợi ý quà", "quà tặng", "quà noel", "capybara", "tulip"],
        "angles": [
            "Lồng vào topic 'Món đồ decor phòng ngủ dưới 200k đáng tiền nhất'",
            "Gợi ý quà tặng sinh nhật / Noel / 8-3 cực dễ thương",
        ],
    },
    {
        "id": "scented_candle",
        "name_vi": "Nến thơm / Tinh dầu khuếch tán phòng",
        "category_vi": "Nến thơm & Quà tặng Chill",
        "occasion_vi": "Quà tặng / Decor phòng",
        "prompts": [
            "a scented soy candle in a glass jar with wooden lid and aesthetic label",
            "a reed diffuser fragrance bottle with wooden sticks for room scent",
        ],
        "queries": ["nến thơm", "gợi ý quà", "quà noel", "decor phòng"],
        "match_terms": ["nến thơm", "tinh dầu", "thơm phòng", "gợi ý quà", "quà noel", "đổi quà", "decor phòng", "chill"],
        "angles": [
            "Đánh trúng topic 'Gợi ý quà Noel / đổi quà công ty tinh tế cho cả nam & nữ'",
            "Review mùi nến thơm dễ chịu cho phòng ngủ mùa lạnh",
        ],
    },
    {
        "id": "plush_toy_cute",
        "name_vi": "Gấu bông / Thú nhồi bông dễ thương (Capybara, Mèo, Gấu)",
        "category_vi": "Gấu bông & Quà tặng",
        "occasion_vi": "Quà tặng / Dịp lễ",
        "prompts": [
            "a cute soft plush stuffed animal toy like capybara, teddy bear, cat, or bunny",
            "a kawaii plushie doll gift sitting on a bed or desk",
        ],
        "queries": ["gấu bông", "quà noel", "gợi ý quà", "capybara"],
        "match_terms": ["gấu bông", "thú bông", "nhồi bông", "capybara", "quà tặng", "quà noel", "sinh nhật", "tặng ny"],
        "angles": [
            "Đánh vào topic 'Gợi ý quà tặng bạn gái / sinh nhật / Noel ai cũng mê'",
            "Bắt trend thú bông hot (Capybara, Mèo, Gấu mặc đồ Noel)",
        ],
    },
    {
        "id": "blindbox_figure",
        "name_vi": "Blindbox / Mô hình Figure / Labubu / Đồ chơi sưu tầm",
        "category_vi": "Đồ chơi Blindbox & Trend",
        "occasion_vi": "Quà tặng / Xu hướng GenZ",
        "prompts": [
            "a cute collectible vinyl designer toy figure or blind box figurine like labubu popmart",
            "mini anime or cartoon desk figurine toy collectible",
        ],
        "queries": ["blindbox", "labubu", "mô hình", "gợi ý quà"],
        "match_terms": ["blindbox", "blind box", "labubu", "baby three", "popmart", "figure", "mô hình", "đập hộp", "quà"],
        "angles": [
            "Gắn vào topic 'Cơn sốt Blindbox / Baby Three / Labubu - món quà hot nhất hiện nay'",
            "Topic đổi quà Noel / sinh nhật cực cuốn giới trẻ",
        ],
    },
    {
        "id": "lego_flower_blocks",
        "name_vi": "Đồ chơi lắp ráp Lego hoa / Mô hình mini",
        "category_vi": "Đồ chơi lắp ráp & Quà tặng",
        "occasion_vi": "Quà tặng / Dịp lễ",
        "prompts": [
            "plastic building blocks flower bouquet or mini brick toy set assembled",
            "cute micro building block character or house model kit",
        ],
        "queries": ["lego hoa", "lắp ráp", "gợi ý quà", "quà noel"],
        "match_terms": ["lego", "lắp ráp", "xếp hình", "quà tặng", "quà noel", "tặng ny", "handmade", "decor"],
        "angles": [
            "Lồng vào topic 'Quà tặng người yêu vừa ý nghĩa vừa chơi chung được'",
        ],
    },
    {
        "id": "keychain_charm",
        "name_vi": "Móc khóa dễ thương / Charm treo túi xách",
        "category_vi": "Phụ kiện & Quà nhỏ xinh",
        "occasion_vi": "Quà tặng / Xu hướng GenZ",
        "prompts": [
            "a cute plush or acrylic keychain bag charm with metal keyring",
            "a small cartoon character pendant hanging on a backpack or keys",
        ],
        "queries": ["móc khóa", "phụ kiện treo túi", "quà noel", "review đồ"],
        "match_terms": ["móc khóa", "charm", "treo túi", "treo balo", "quà nhỏ", "đổi quà", "dễ thương", "cute"],
        "angles": [
            "Đánh vào topic 'Gợi ý quà tặng dưới 100k / đồ treo túi cực xinh'",
        ],
    },
    {
        "id": "flower_bouquet_gift",
        "name_vi": "Hoa sáp / Hoa len / Bó hoa quà tặng",
        "category_vi": "Hoa & Quà tặng lãng mạn",
        "occasion_vi": "Valentine / 8-3 / Sinh nhật",
        "prompts": [
            "a wrapped bouquet of crochet knitted flowers or soap roses in pastel paper",
            "a romantic gift bouquet of red roses or sunflowers with ribbon",
        ],
        "queries": ["bó hoa", "hoa len", "quà tặng người yêu", "quà 8/3"],
        "match_terms": ["hoa sáp", "hoa len", "bó hoa", "tặng hoa", "valentine", "8/3", "20/10", "kỷ niệm", "tặng ny"],
        "angles": [
            "Gắn vào topic 'Quà tặng bạn gái dịp lễ / kỷ niệm để được lâu không tàn'",
        ],
    },
    {
        "id": "thermos_mug_cup",
        "name_vi": "Bình giữ nhiệt / Ly cốc sứ dễ thương",
        "category_vi": "Đồ gia dụng & Quà thiết thực",
        "occasion_vi": "Quà tặng / Quanh năm",
        "prompts": [
            "an aesthetic insulated stainless steel thermos tumbler bottle with straw",
            "a cute ceramic coffee mug with lid and spoon on a table",
        ],
        "queries": ["bình giữ nhiệt", "ly sứ", "quà noel", "đổi quà"],
        "match_terms": ["bình giữ nhiệt", "cốc sứ", "ly sứ", "ly giữ nhiệt", "quà noel", "đổi quà", "đi làm", "văn phòng"],
        "angles": [
            "Đánh vào topic 'Món quà đổi quà Noel / tặng đồng nghiệp thiết thực ai cũng dùng hằng ngày'",
        ],
    },
    {
        "id": "ceramic_vase_decor",
        "name_vi": "Bình hoa gốm / Đồ decor tối giản",
        "category_vi": "Decor nhà cửa",
        "occasion_vi": "Decor phòng / Tết",
        "prompts": [
            "a minimalist matte ceramic flower vase for home living room decor",
            "aesthetic modern tabletop decor sculpture and dried flowers in vase",
        ],
        "queries": ["decor phòng", "bình hoa gốm", "đồ decor", "decor tết"],
        "match_terms": ["bình hoa", "lọ hoa", "gốm", "decor phòng", "decor nhà", "tối giản", "decor tết"],
        "angles": [
            "Lồng vào topic 'Decor phòng chill chuẩn Pinterest giá hạt dẻ'",
        ],
    },
    {
        "id": "pillow_blanket_rug",
        "name_vi": "Gối ôm / Chăn lông / Thảm trải sàn phòng ngủ",
        "category_vi": "Chăn ga gối & Decor phòng",
        "occasion_vi": "Decor phòng / Mùa đông",
        "prompts": [
            "a soft fluffy throw blanket, cute cushion pillow, or cozy bedroom rug",
            "a warm fleece blanket folded neatly on a bed or sofa",
        ],
        "queries": ["decor phòng", "chăn lông", "gối ôm", "món đồ đáng mua"],
        "match_terms": ["gối ôm", "chăn", "mền", "thảm", "phòng ngủ", "decor phòng", "mùa đông", "ấm áp"],
        "angles": [
            "Gắn vào bài 'Những món đồ biến phòng trọ thành khách sạn siêu êm mùa lạnh'",
        ],
    },
    {
        "id": "fluffy_slippers",
        "name_vi": "Dép bông đi trong nhà dễ thương",
        "category_vi": "Đồ đi trong nhà / Mùa đông",
        "occasion_vi": "Mùa đông / Noel",
        "prompts": [
            "a pair of cute fuzzy plush indoor house slippers with cartoon animal face",
            "warm fluffy cotton winter home slippers on the floor",
        ],
        "queries": ["dép bông", "đồ mùa đông", "quà noel", "món đồ đáng mua"],
        "match_terms": ["dép bông", "dép đi trong nhà", "mùa đông", "ấm chân", "dễ thương", "quà noel"],
        "angles": [
            "Gắn vào topic 'Đồ mùa đông siêu cưng / quà tặng mùa lạnh dưới 150k'",
        ],
    },
    {
        "id": "desk_clock_mirror",
        "name_vi": "Đồng hồ để bàn LED / Gương trang điểm decor",
        "category_vi": "Decor bàn học & Bàn trang điểm",
        "occasion_vi": "Decor phòng",
        "prompts": [
            "a sleek digital LED alarm clock on a minimalist desk setup",
            "an aesthetic irregular wave mirror or LED vanity makeup mirror on a table",
        ],
        "queries": ["decor bàn học", "gương decor", "đồng hồ led", "decor phòng"],
        "match_terms": ["đồng hồ", "gương", "bàn học", "bàn làm việc", "decor phòng", "setup", "trang điểm"],
        "angles": [
            "Lồng vào topic 'Khoe góc học tập / bàn trang điểm & món decor nhỏ mà nâng tầm'",
        ],
    },
    {
        "id": "storage_organizer",
        "name_vi": "Kệ để bàn / Hộp đựng mỹ phẩm & đồ dùng gọn gàng",
        "category_vi": "Sắp xếp & Tiện ích phòng",
        "occasion_vi": "Decor phòng",
        "prompts": [
            "a clear acrylic makeup organizer box or minimalist desktop storage shelf with drawers",
            "a folding plastic storage basket for organizing a tidy room",
        ],
        "queries": ["decor bàn học", "kệ để bàn", "hộp đựng mỹ phẩm", "món đồ đáng mua"],
        "match_terms": ["kệ", "hộp đựng", "gọn gàng", "bàn học", "bàn trang điểm", "mỹ phẩm", "decor phòng", "phòng trọ"],
        "angles": [
            "Gắn vào topic 'Đồ giúp phòng trọ / bàn học gọn gàng lên 10 lần'",
        ],
    },

    # ---- 👗 THỜI TRANG & PHỤ KIỆN ----
    {
        "id": "handbag_tote",
        "name_vi": "Túi xách / Túi tote / Túi đeo chéo",
        "category_vi": "Thời trang & Túi xách",
        "occasion_vi": "Thời trang / Quà tặng",
        "prompts": [
            "a fashionable leather crossbody handbag or shoulder purse for women",
            "a minimalist canvas tote bag or cute backpack for students",
        ],
        "queries": ["túi xách", "túi tote", "gợi ý shop túi", "review đồ"],
        "match_terms": ["túi xách", "túi tote", "túi đeo chéo", "balo", "local brand", "đi học", "đi làm", "xốp"],
        "angles": [
            "Đánh vào topic 'Xin gợi ý shop bán túi đi học / đi làm bền đẹp dưới 500k'",
        ],
    },
    {
        "id": "wallet_cardholder",
        "name_vi": "Ví da cầm tay / Ví đựng thẻ",
        "category_vi": "Phụ kiện & Quà tặng nam/nữ",
        "occasion_vi": "Quà tặng / Dịp lễ",
        "prompts": [
            "a sleek leather bifold wallet or minimalist card holder in a gift box",
            "a small pastel women leather purse wallet",
        ],
        "queries": ["ví da", "quà tặng bạn trai", "quà noel", "gợi ý quà"],
        "match_terms": ["ví da", "ví tiền", "tặng bạn trai", "tặng nam", "quà noel", "quà sinh nhật", "local brand"],
        "angles": [
            "Đánh trúng các bài 'Quà Noel / sinh nhật tặng bạn trai thiết thực nhất'",
        ],
    },
    {
        "id": "jewelry_accessories",
        "name_vi": "Trang sức (Dây chuyền, Vòng tay, Nhẫn, Bông tai)",
        "category_vi": "Trang sức & Quà tặng",
        "occasion_vi": "Quà tặng / Valentine / Noel",
        "prompts": [
            "a delicate silver or gold necklace pendant, bracelet, or ring in a jewelry box",
            "aesthetic pearl earrings and minimalist fashion jewelry pieces",
        ],
        "queries": ["dây chuyền", "vòng tay", "quà tặng người yêu", "quà noel"],
        "match_terms": ["dây chuyền", "vòng tay", "nhẫn", "bông tai", "trang sức", "bạc", "quà tặng", "quà noel", "valentine"],
        "angles": [
            "Gắn vào topic 'Gợi ý trang sức bạc xinh tặng người yêu dịp Noel / kỷ niệm'",
        ],
    },
    {
        "id": "sunglasses_eyewear",
        "name_vi": "Kính mát / Gọng kính thời trang",
        "category_vi": "Phụ kiện thời trang",
        "occasion_vi": "Thời trang / Du lịch",
        "prompts": [
            "stylish sunglasses or trendy clear frame eyeglasses on a clean background",
            "fashion eyewear glasses with protective case",
        ],
        "queries": ["gọng kính", "kính mát", "phụ kiện thời trang", "review đồ"],
        "match_terms": ["kính mát", "kính râm", "gọng kính", "kính cận", "outfit", "đi biển", "du lịch"],
        "angles": [
            "Lồng vào topic 'Gợi ý gọng kính hợp mặt tròn / mặt vuông'",
        ],
    },
    {
        "id": "hair_clip_scrunchie",
        "name_vi": "Kẹp tóc càng cua / Bờm nơ / Dây buộc tóc",
        "category_vi": "Phụ kiện tóc nữ",
        "occasion_vi": "Thời trang / Quà nhỏ xinh",
        "prompts": [
            "cute pastel claw hair clips, satin ribbon bows, and scrunchies",
            "aesthetic flower hair clip accessories arranged neatly",
        ],
        "queries": ["kẹp tóc", "phụ kiện tóc", "đồ xinh", "review đồ"],
        "match_terms": ["kẹp tóc", "kẹp càng cua", "bờm tóc", "nơ", "phụ kiện", "tóc dài"],
        "angles": [
            "Gắn vào các bài chia sẻ kiểu tóc xinh / phụ kiện nhỏ mà nâng vibe",
        ],
    },
    {
        "id": "hoodie_jacket_fashion",
        "name_vi": "Áo khoác / Hoodie / Cardigan thời trang",
        "category_vi": "Thời trang nam nữ",
        "occasion_vi": "Thời trang / Mùa đông",
        "prompts": [
            "a trendy oversized hoodie sweatshirt or streetwear varsity jacket",
            "a stylish denim jacket, blazer, or cozy knit cardigan",
        ],
        "queries": ["áo khoác", "hoodie", "local brand", "outfit mùa đông"],
        "match_terms": ["áo khoác", "hoodie", "cardigan", "local brand", "mặc gì", "outfit", "phối đồ", "mùa đông"],
        "angles": [
            "Đánh vào topic 'Gợi ý local brand bán áo khoác / hoodie form đẹp giá mềm'",
        ],
    },
    {
        "id": "sneakers_shoes",
        "name_vi": "Giày Sneaker / Giày thời trang",
        "category_vi": "Giày dép thời trang",
        "occasion_vi": "Thời trang",
        "prompts": [
            "a pair of clean modern athletic sneakers or casual white running shoes",
            "trendy chunky loafers or fashion boots",
        ],
        "queries": ["giày sneaker", "gợi ý giày", "phối đồ", "review giày"],
        "match_terms": ["giày", "sneaker", "đi học", "đi làm", "phối đồ", "outfit", "êm chân"],
        "angles": [
            "Gắn vào topic 'Xin gợi ý đôi giày đi học / đi bộ nhiều mà cực êm dưới 1 triệu'",
        ],
    },

    # ---- 💄 LÀM ĐẸP & CHĂM SÓC CÁ NHÂN ----
    {
        "id": "lipstick_makeup",
        "name_vi": "Son môi / Phấn má / Đồ trang điểm",
        "category_vi": "Mỹ phẩm & Makeup",
        "occasion_vi": "Làm đẹp / Quà tặng nữ",
        "prompts": [
            "a lipstick tube, glossy lip tint, or aesthetic eyeshadow and blush makeup palette",
            "cosmetic makeup products arranged on a vanity",
        ],
        "queries": ["son môi", "review son", "makeup", "quà tặng bạn gái"],
        "match_terms": ["son", "lip tint", "phấn má", "makeup", "trang điểm", "romand", "mỹ phẩm", "tặng bạn gái", "quà 8/3"],
        "angles": [
            "Đánh thẳng vào topic 'Gợi ý màu son tôn da / son tặng bạn gái không bao giờ trượt'",
        ],
    },
    {
        "id": "perfume_bodymist",
        "name_vi": "Nước hoa / Body mist thơm lâu",
        "category_vi": "Nước hoa & Quà tặng",
        "occasion_vi": "Quà tặng / Hẹn hò",
        "prompts": [
            "an elegant glass perfume spray bottle with cap and minimalist label",
            "a fragrance cologne or body mist spray bottle gift",
        ],
        "queries": ["nước hoa", "body mist", "gợi ý nước hoa", "quà noel"],
        "match_terms": ["nước hoa", "body mist", "mùi thơm", "thơm lâu", "quà noel", "tặng ny", "hẹn hò", "mùa đông"],
        "angles": [
            "Đánh trúng topic 'Gợi ý nước hoa mùa đông / mùi thơm đi hẹn hò siêu cuốn'",
        ],
    },
    {
        "id": "skincare_serum",
        "name_vi": "Skincare / Kem dưỡng / Serum / Kem chống nắng",
        "category_vi": "Chăm sóc da",
        "occasion_vi": "Làm đẹp",
        "prompts": [
            "skincare serum dropper bottle, moisturizer cream jar, or sunscreen tube",
            "facial cleanser and cosmetic skincare routine bottles",
        ],
        "queries": ["skincare", "kem chống nắng", "review mỹ phẩm", "chăm sóc da"],
        "match_terms": ["skincare", "serum", "kem chống nắng", "sữa rửa mặt", "dưỡng ẩm", "da dầu", "da mụn", "mỹ phẩm"],
        "angles": [
            "Gắn vào topic 'Routine skincare tối giản / đồ dưỡng ẩm mùa hanh khô đáng mua'",
        ],
    },
    {
        "id": "hair_dryer_styler",
        "name_vi": "Máy sấy tóc / Máy uốn tóc / Lược điện",
        "category_vi": "Chăm sóc tóc",
        "occasion_vi": "Làm đẹp / Quà tặng nữ",
        "prompts": [
            "a modern high-speed hair dryer or hair curling iron styler",
            "electric hair straightener brush beauty tool",
        ],
        "queries": ["máy sấy tóc", "máy uốn tóc", "chăm sóc tóc", "món đồ đáng mua"],
        "match_terms": ["máy sấy", "uốn tóc", "làm tóc", "tóc", "quà tặng", "review đồ"],
        "angles": [
            "Lồng vào topic 'Món đồ chăm sóc tóc đáng tiền nhất năm'",
        ],
    },

    # ---- 📱 CÔNG NGHỆ & SETUP GÓC LÀM VIỆC ----
    {
        "id": "phone_case",
        "name_vi": "Ốp lưng điện thoại dễ thương / chống sốc",
        "category_vi": "Phụ kiện điện thoại",
        "occasion_vi": "Phụ kiện / Quà nhỏ xinh",
        "prompts": [
            "a stylish smartphone protective phone case with cute pattern or magsafe ring",
            "aesthetic iphone case with charm strap",
        ],
        "queries": ["ốp điện thoại", "ốp lưng", "phụ kiện điện thoại", "đồ xinh"],
        "match_terms": ["ốp lưng", "ốp điện thoại", "iphone", "magsafe", "phụ kiện", "dễ thương"],
        "angles": [
            "Gắn vào topic 'Gợi ý mấy mẫu ốp điện thoại xinh / ốp đôi Noel'",
        ],
    },
    {
        "id": "headphones_earbuds",
        "name_vi": "Tai nghe Bluetooth / Tai nghe chụp tai không dây",
        "category_vi": "Đồ công nghệ & Setup",
        "occasion_vi": "Công nghệ / Quà tặng",
        "prompts": [
            "wireless over-ear bluetooth headphones on a clean desk",
            "true wireless earbuds in a compact charging case",
        ],
        "queries": ["tai nghe bluetooth", "tai nghe chụp tai", "review công nghệ", "quà tặng bạn trai"],
        "match_terms": ["tai nghe", "bluetooth", "chống ồn", "chụp tai", "airpods", "công nghệ", "tặng bạn trai", "đi học"],
        "angles": [
            "Đánh vào topic 'Gợi ý tai nghe dưới 500k - 1 triệu đáng mua nhất cho sinh viên'",
        ],
    },
    {
        "id": "mech_keyboard_mouse",
        "name_vi": "Bàn phím cơ / Chuột không dây góc Setup",
        "category_vi": "Phụ kiện máy tính & Setup",
        "occasion_vi": "Setup / Quà tặng nam",
        "prompts": [
            "a colorful mechanical keyboard with custom keycaps and rgb backlight on a desk",
            "an ergonomic wireless gaming mouse and desk mat setup",
        ],
        "queries": ["bàn phím cơ", "chuột không dây", "setup góc làm việc", "quà tặng bạn trai"],
        "match_terms": ["bàn phím", "chuột", "setup", "góc làm việc", "máy tính", "laptop", "tặng bạn trai", "gaming"],
        "angles": [
            "Gắn vào topic 'Khoe góc làm việc / gợi ý bàn phím cơ gõ êm dưới 1 triệu'",
        ],
    },
    {
        "id": "powerbank_charger",
        "name_vi": "Sạc dự phòng / Củ sạc nhanh nhỏ gọn",
        "category_vi": "Phụ kiện công nghệ",
        "occasion_vi": "Tiện ích hằng ngày",
        "prompts": [
            "a compact portable power bank battery charger with digital percentage display",
            "a small fast-charging USB-C wall adapter and braided cable",
        ],
        "queries": ["sạc dự phòng", "phụ kiện công nghệ", "món đồ đáng mua", "đi du lịch"],
        "match_terms": ["sạc dự phòng", "sạc nhanh", "pin", "công nghệ", "du lịch", "magsafe", "điện thoại"],
        "angles": [
            "Gắn vào topic 'Món đồ cứu cánh khi đi chơi / du lịch nhất định phải có'",
        ],
    },
    {
        "id": "mini_fan_speaker",
        "name_vi": "Quạt cầm tay mini / Loa Bluetooth nhỏ gọn",
        "category_vi": "Đồ công nghệ tiện ích",
        "occasion_vi": "Tiện ích / Quà tặng",
        "prompts": [
            "a compact portable handheld rechargeable mini electric fan",
            "a cute retro mini bluetooth speaker on a wooden desk",
        ],
        "queries": ["quạt cầm tay", "loa bluetooth", "món đồ đáng mua", "decor bàn làm việc"],
        "match_terms": ["quạt mini", "quạt cầm tay", "loa bluetooth", "nghe nhạc", "decor", "chill", "mùa hè"],
        "angles": [
            "Gắn vào topic 'Review đồ công nghệ mini nhỏ mà có võ'",
        ],
    },
    {
        "id": "camera_polaroid",
        "name_vi": "Máy ảnh mini / Máy ảnh chụp lấy liền Instax",
        "category_vi": "Máy ảnh & Quà tặng cao cấp",
        "occasion_vi": "Quà tặng / Du lịch / Noel",
        "prompts": [
            "a cute pastel instant film camera instax polaroid or compact digital camera",
            "a retro mini digicam camera for aesthetic photography",
        ],
        "queries": ["máy ảnh mini", "instax", "digicam", "quà noel"],
        "match_terms": ["máy ảnh", "instax", "chụp ảnh", "digicam", "kỷ niệm", "quà tặng", "quà noel", "du lịch"],
        "angles": [
            "Đánh vào trend 'Digicam / máy chụp ảnh lấy liền đi chơi Noel & Tết'",
        ],
    },

    # ---- 🍜 ĐỒ ĂN VẶT / PHA CHẾ / ĐỒ UỐNG ----
    {
        "id": "matcha_coffee_set",
        "name_vi": "Bột Matcha / Dụng cụ pha trà & cà phê tại nhà",
        "category_vi": "Đồ uống & Pha chế",
        "occasion_vi": "Trend đồ uống",
        "prompts": [
            "green matcha tea powder tin with bamboo whisk chasen and ceramic bowl",
            "home coffee brewing pour-over kettle, dripper, and roasted coffee beans",
        ],
        "queries": ["matcha", "pha matcha", "cà phê tại nhà", "review đồ uống"],
        "match_terms": ["matcha", "trà xanh", "chổi chasen", "cà phê", "pha chế", "latte", "ngon"],
        "angles": [
            "Bắt thẳng trend 'Tự pha Matcha Latte tại nhà ngon hơn ngoài quán'",
        ],
    },
    {
        "id": "snacks_sweets_box",
        "name_vi": "Đồ ăn vặt / Bánh kẹo / Set bánh quà tặng",
        "category_vi": "Đồ ăn vặt & Bánh kẹo",
        "occasion_vi": "Ăn vặt / Noel / Tết",
        "prompts": [
            "a box of delicious cookies, macarons, chocolates, or christmas gingerbread snacks",
            "packaged asian snacks, dried fruit, and tasty snack combo box",
        ],
        "queries": ["đồ ăn vặt", "bánh kẹo", "quà noel", "bánh kẹo tết"],
        "match_terms": ["ăn vặt", "bánh kẹo", "socola", "bánh quy", "ngon", "quà tết", "quà noel", "xốp"],
        "angles": [
            "Đánh vào các bài 'Gợi ý đồ ăn vặt văn phòng / bánh kẹo nhâm nhi mùa Noel & Tết'",
        ],
    },

    # ---- 🐾 THÚ CƯNG / VĂN PHÒNG PHẨM / TIỆN ÍCH ----
    {
        "id": "pet_accessories",
        "name_vi": "Quần áo / Đồ chơi / Phụ kiện chó mèo",
        "category_vi": "Đồ thú cưng",
        "occasion_vi": "Thú cưng / Dịp lễ",
        "prompts": [
            "cute pet costume clothes, collar, or plush squeaky toy for a cat or dog",
            "a cozy cat bed, pet bowl, or christmas outfit for puppy and kitten",
        ],
        "queries": ["đồ cho mèo", "đồ cho chó", "thú cưng", "quần áo chó mèo"],
        "match_terms": ["mèo", "chó", "thú cưng", "boss", "hoàng thượng", "quần áo mèo", "đồ chơi mèo"],
        "angles": [
            "Gắn vào các bài khoe boss chó mèo mặc đồ Noel / Tết cực viral trên Threads",
        ],
    },
    {
        "id": "stationery_notebook",
        "name_vi": "Sổ tay / Bút / Sticker văn phòng phẩm dễ thương",
        "category_vi": "Văn phòng phẩm & Học tập",
        "occasion_vi": "Học tập / Quà tặng",
        "prompts": [
            "an aesthetic planner notebook, colorful gel pens, washi tape, and cute stickers",
            "minimalist journal diary and pencil case on a study desk",
        ],
        "queries": ["sổ tay", "văn phòng phẩm", "decor bàn học", "quà tặng"],
        "match_terms": ["sổ tay", "planner", "bút", "sticker", "học tập", "bàn học", "năm mới", "lập kế hoạch"],
        "angles": [
            "Gắn vào topic 'Sắm sổ planner kế hoạch năm mới / đồ dùng học tập siêu xinh'",
        ],
    },
    {
        "id": "umbrella_waterbottle_lunchbox",
        "name_vi": "Ô dù gấp gọn / Hộp cơm giữ nhiệt tiện ích",
        "category_vi": "Đồ gia dụng tiện ích",
        "occasion_vi": "Tiện ích đi học / đi làm",
        "prompts": [
            "a compact foldable pastel umbrella for rain and UV sun protection",
            "a modern bento lunch box container with compartments and insulated bag",
        ],
        "queries": ["hộp cơm", "dù gấp gọn", "đồ đi làm", "món đồ đáng mua"],
        "match_terms": ["hộp cơm", "mang cơm", "ô dù", "đi làm", "văn phòng", "tiện lợi", "món đồ đáng mua"],
        "angles": [
            "Gắn vào topic 'Đồ dân văn phòng / sinh viên nên đầu tư để tiết kiệm'",
        ],
    },
    {
        "id": "halloween_midautumn",
        "name_vi": "Đồ trang trí Halloween / Lồng đèn Trung Thu",
        "category_vi": "Đồ dịp lễ theo mùa",
        "occasion_vi": "Halloween / Trung Thu",
        "prompts": [
            "a glowing jack-o-lantern pumpkin lamp, ghost decor, or halloween costume mask",
            "a colorful traditional mid-autumn festival glowing star or rabbit lantern",
        ],
        "queries": ["đồ halloween", "decor halloween", "lồng đèn trung thu", "đồ dịp lễ"],
        "match_terms": ["halloween", "bí ngô", "hóa trang", "trung thu", "lồng đèn", "decor"],
        "angles": [
            "Bắt trend dịp lễ sớm: gợi ý đồ hóa trang & decor chụp ảnh siêu nổi",
        ],
    },
]

OCCASION_CATALOG: list[dict[str, Any]] = [
    {
        "id": "noel",
        "label_vi": "Giáng Sinh / Noel",
        "prompts": [
            "christmas holiday festive red green snow santa reindeer pine tree decoration",
            "merry christmas xmas winter gift atmosphere",
        ],
        "extra_queries": ["đồ giáng sinh", "quà noel", "decor noel"],
        "match_terms": ["noel", "giáng sinh", "xmas", "cây thông", "santa"],
    },
    {
        "id": "tet",
        "label_vi": "Tết Nguyên Đán",
        "prompts": [
            "vietnamese lunar new year tet red gold lucky blossom lantern festive celebration",
            "traditional asian spring festival new year decoration",
        ],
        "extra_queries": ["đồ tết", "sắm tết", "decor tết"],
        "match_terms": ["tết", "sắm tết", "lì xì", "áo dài", "năm mới"],
    },
    {
        "id": "valentine",
        "label_vi": "Valentine / Quà tặng người yêu",
        "prompts": [
            "romantic pink red heart rose gift box for valentine day couple",
            "sweet romantic present for girlfriend or boyfriend",
        ],
        "extra_queries": ["quà tặng người yêu", "quà valentine", "gợi ý quà"],
        "match_terms": ["valentine", "người yêu", "tặng ny", "bạn gái", "bạn trai", "8/3", "20/10"],
    },
    {
        "id": "decor_room",
        "label_vi": "Decor phòng / Góc học tập",
        "prompts": [
            "cozy aesthetic bedroom desk home interior room decor minimalist",
            "warm ambient room decoration tabletop item",
        ],
        "extra_queries": ["decor phòng", "decor bàn học"],
        "match_terms": ["decor", "phòng ngủ", "phòng trọ", "bàn học", "góc làm việc"],
    },
    {
        "id": "everyday_gift",
        "label_vi": "Quà tặng / Review đồ hay ho",
        "prompts": [
            "trendy popular lifestyle product gift item review shopping",
            "cute useful daily gadget accessory gift",
        ],
        "extra_queries": ["gợi ý quà", "món đồ đáng mua", "review đồ"],
        "match_terms": ["gợi ý quà", "đáng mua", "review", "đổi quà", "xốp", "shop"],
    },
]


# ==================== 2. OFFLINE SIGLIP ONNX ENGINE ====================

def _download_siglip_file(remote_rel: str, dest: Path) -> None:
    if dest.exists() and dest.stat().st_size > 10_000:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / (dest.name + ".part")
    with httpx.Client(timeout=240.0, follow_redirects=True) as cl:
        with cl.stream("GET", f"{_SIGLIP_REPO}/{remote_rel}") as r:
            r.raise_for_status()
            with tmp.open("wb") as fh:
                for chunk in r.iter_bytes(262144):
                    fh.write(chunk)
    tmp.replace(dest)


def _tokenize_siglip(tokenizer: Any, texts: list[str], max_len: int = 64) -> np.ndarray:
    eos_id = tokenizer.token_to_id("</s>")
    if eos_id is None:
        eos_id = 1
    batch = np.full((len(texts), max_len), eos_id, dtype=np.int64)
    for i, t in enumerate(texts):
        enc = tokenizer.encode(t.strip().lower())
        ids = list(enc.ids)
        if not ids or ids[-1] != eos_id:
            ids.append(eos_id)
        ids = ids[:max_len]
        batch[i, : len(ids)] = ids
    return batch


def _to_siglip_prompt(desc: str) -> str:
    s = desc.strip()
    if s.lower().startswith("this is a photo of"):
        return s if s.endswith(".") else s + "."
    s = re.sub(r"^(?:a\s+product\s+photo\s+of\s+|a\s+photo\s+of\s+)", "", s, flags=re.I).strip()
    return f"This is a photo of {s.rstrip('.')}."


def _encode_texts_siglip(text_sess: Any, tokenizer: Any, texts: list[str]) -> np.ndarray:
    formatted = [_to_siglip_prompt(t) for t in texts]
    inp_name = text_sess.get_inputs()[0].name
    out_vecs: list[np.ndarray] = []
    chunk_size = 32
    for start in range(0, len(formatted), chunk_size):
        sub = formatted[start : start + chunk_size]
        ids = _tokenize_siglip(tokenizer, sub)
        outputs = text_sess.run(None, {inp_name: ids})
        # pooler_output is the second output ([batch, 768])
        pool = outputs[1] if len(outputs) > 1 else outputs[0]
        norms = np.linalg.norm(pool, axis=-1, keepdims=True)
        pool = pool / np.clip(norms, 1e-8, None)
        out_vecs.append(pool.astype(np.float32))
    return np.concatenate(out_vecs, axis=0)


def _catalog_fingerprint() -> str:
    h = hashlib.sha256()
    h.update(_CATALOG_VERSION.encode("utf-8"))
    for item in PRODUCT_CATALOG:
        h.update(item["id"].encode("utf-8"))
        for p in item["prompts"]:
            h.update(p.encode("utf-8"))
    for occ in OCCASION_CATALOG:
        h.update(occ["id"].encode("utf-8"))
        for p in occ["prompts"]:
            h.update(p.encode("utf-8"))
    return h.hexdigest()[:12]


def _ensure_siglip_ready() -> tuple[Any, np.ndarray, np.ndarray]:
    """Load (and auto-download on first run) SigLIP vision ONNX + cached catalog text embeddings."""
    global _VISION_SESS, _CATALOG_EMBS, _OCCASION_EMBS
    if _VISION_SESS is not None and _CATALOG_EMBS is not None and _OCCASION_EMBS is not None:
        return _VISION_SESS, _CATALOG_EMBS, _OCCASION_EMBS

    with _MODEL_LOCK:
        if _VISION_SESS is not None and _CATALOG_EMBS is not None and _OCCASION_EMBS is not None:
            return _VISION_SESS, _CATALOG_EMBS, _OCCASION_EMBS

        import onnxruntime as ort
        from tokenizers import Tokenizer

        VISION_MODEL_DIR.mkdir(parents=True, exist_ok=True)
        vision_path = VISION_MODEL_DIR / "vision_model_uint8.onnx"
        text_path = VISION_MODEL_DIR / "text_model_uint8.onnx"
        tok_path = VISION_MODEL_DIR / "tokenizer.json"
        cache_path = VISION_MODEL_DIR / f"catalog_{_catalog_fingerprint()}.npz"

        _download_siglip_file("onnx/vision_model_uint8.onnx", vision_path)
        _VISION_SESS = ort.InferenceSession(str(vision_path), providers=["CPUExecutionProvider"])

        if cache_path.exists():
            data = np.load(str(cache_path))
            _CATALOG_EMBS = data["catalog_embs"].astype(np.float32)
            _OCCASION_EMBS = data["occasion_embs"].astype(np.float32)
            return _VISION_SESS, _CATALOG_EMBS, _OCCASION_EMBS

        # Build catalog embeddings once, then cache to disk (~250 KB)
        _download_siglip_file("tokenizer.json", tok_path)
        _download_siglip_file("onnx/text_model_uint8.onnx", text_path)
        tokenizer = Tokenizer.from_file(str(tok_path))
        text_sess = ort.InferenceSession(str(text_path), providers=["CPUExecutionProvider"])

        prod_embs = []
        for item in PRODUCT_CATALOG:
            vecs = _encode_texts_siglip(text_sess, tokenizer, item["prompts"])
            mean_v = vecs.mean(axis=0)
            mean_v = mean_v / max(1e-8, float(np.linalg.norm(mean_v)))
            prod_embs.append(mean_v)
        _CATALOG_EMBS = np.stack(prod_embs, axis=0).astype(np.float32)

        occ_embs = []
        for occ in OCCASION_CATALOG:
            vecs = _encode_texts_siglip(text_sess, tokenizer, occ["prompts"])
            mean_v = vecs.mean(axis=0)
            mean_v = mean_v / max(1e-8, float(np.linalg.norm(mean_v)))
            occ_embs.append(mean_v)
        _OCCASION_EMBS = np.stack(occ_embs, axis=0).astype(np.float32)

        np.savez_compressed(str(cache_path), catalog_embs=_CATALOG_EMBS, occasion_embs=_OCCASION_EMBS)
        return _VISION_SESS, _CATALOG_EMBS, _OCCASION_EMBS


def _preprocess_siglip_image(img_bytes: bytes) -> np.ndarray:
    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    img = img.resize((224, 224), Image.Resampling.BICUBIC)
    arr = np.asarray(img, dtype=np.float32) / 255.0
    arr = (arr - 0.5) / 0.5
    arr = np.transpose(arr, (2, 0, 1))[None, ...]
    return np.ascontiguousarray(arr, dtype=np.float32)


def _extract_packaging_ocr(img_bytes: bytes) -> str:
    """Best-effort offline packaging/label text read using AsterNet (only if already installed)."""
    try:
        model_onnx = DATA_DIR / "ocr_models" / "asternet.onnx"
        if not model_onnx.exists():
            return ""
        from app.ocr.image_reader import _run_offline_ocr_sync

        res = _run_offline_ocr_sync(img_bytes)
        txt = re.sub(r"\s+", " ", (res.text or "")).strip()
        # Keep readable packaging/brand words only; discard ornament/texture OCR noise like "33 Q9 G1 B 12"
        if len(txt) < 4 or len(txt) > 120:
            return ""
        real_words = re.findall(r"[A-Za-zÀ-ỹ]{4,}", txt)
        if not real_words:
            return ""
        noise_tokens = [w for w in txt.split() if len(w) <= 2]
        if len(noise_tokens) > len(real_words) * 2:
            return ""
        return txt
    except Exception:
        return ""


def _merge_unique_str(items: list[str], limit: int = 8) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for s in items:
        clean = re.sub(r"\s+", " ", str(s or "")).strip()
        if not clean:
            continue
        low = clean.lower()
        if low not in seen:
            seen.add(low)
            out.append(clean)
        if len(out) >= limit:
            break
    return out


def _analyze_offline_siglip_sync(img_bytes: bytes, user_hint: str = "") -> dict[str, Any]:
    vision_sess, catalog_embs, occasion_embs = _ensure_siglip_ready()
    pixel_values = _preprocess_siglip_image(img_bytes)
    inp_name = vision_sess.get_inputs()[0].name
    outputs = vision_sess.run(None, {inp_name: pixel_values})
    img_vec = outputs[1] if len(outputs) > 1 else outputs[0]
    img_vec = img_vec[0].astype(np.float32)
    img_vec = img_vec / max(1e-8, float(np.linalg.norm(img_vec)))

    # Cosine similarities against ~45+ fine-grained product categories & 5 occasions
    prod_sims = catalog_embs @ img_vec  # shape [N]
    occ_sims = occasion_embs @ img_vec  # shape [M]

    # Mild boost if user typed an optional hint matching a product's terms
    hint_low = (user_hint or "").strip().lower()
    ocr_text = _extract_packaging_ocr(img_bytes)
    ocr_low = ocr_text.lower()
    text_boost = np.zeros_like(prod_sims)
    if hint_low or ocr_low:
        for idx, item in enumerate(PRODUCT_CATALOG):
            if hint_low and any(t in hint_low for t in item["match_terms"]):
                text_boost[idx] += 0.055
            if ocr_low and any(len(t) >= 4 and t in ocr_low for t in item["match_terms"]):
                text_boost[idx] += 0.035

    ranked_idx = np.argsort(prod_sims + text_boost)[::-1]
    top_idx = int(ranked_idx[0])
    second_idx = int(ranked_idx[1])
    third_idx = int(ranked_idx[2])

    top_item = PRODUCT_CATALOG[top_idx]
    top_sim = float(prod_sims[top_idx])
    second_sim = float(prod_sims[second_idx])

    # Calibrate intuitive 0-98% confidence from SigLIP official prompt cosine similarity (strong hits ~0.07-0.16)
    margin = max(0.0, top_sim - second_sim)
    conf = int(round(min(98.0, max(54.0, 52.0 + top_sim * 330.0 + margin * 320.0))))

    # Check if an independent seasonal occasion (e.g. Noel or Tet) ALSO strongly shows in the photo
    best_occ_idx = int(np.argmax(occ_sims))
    best_occ = OCCASION_CATALOG[best_occ_idx]
    best_occ_sim = float(occ_sims[best_occ_idx])

    occasion_label = top_item["occasion_vi"]
    extra_occ_queries: list[str] = []
    extra_occ_terms: list[str] = []
    if best_occ["id"] in ("noel", "tet", "valentine") and best_occ_sim >= 0.048:
        if best_occ["label_vi"].lower() not in occasion_label.lower():
            occasion_label = f"{best_occ['label_vi']} · {occasion_label}"
        extra_occ_queries = list(best_occ["extra_queries"][:2])
        extra_occ_terms = list(best_occ["match_terms"])

    queries = list(top_item["queries"])
    if hint_low and len(hint_low) <= 40:
        queries.insert(0, user_hint.strip())
    queries.extend(extra_occ_queries)
    # Only mix secondary category query when top-1 and top-2 visual scores are virtually tied
    if margin < 0.006:
        queries.append(PRODUCT_CATALOG[second_idx]["queries"][0])
    search_queries = _merge_unique_str(queries, limit=4)

    match_terms = list(top_item["match_terms"]) + extra_occ_terms + search_queries
    if hint_low:
        match_terms.extend([w for w in re.split(r"[,;/]+", hint_low) if len(w.strip()) >= 2])
    match_terms = _merge_unique_str(match_terms, limit=18)

    alternatives = [
        {
            "id": PRODUCT_CATALOG[i]["id"],
            "name_vi": PRODUCT_CATALOG[i]["name_vi"],
            "queries": PRODUCT_CATALOG[i]["queries"][:3],
            "score": round(float(prod_sims[i]), 4),
        }
        for i in (top_idx, second_idx, third_idx)
    ]

    return {
        "product_name": top_item["name_vi"],
        "category": top_item["category_vi"],
        "occasion": occasion_label,
        "confidence": conf,
        "engine": "siglip_offline",
        "ocr_text": ocr_text,
        "search_queries": search_queries,
        "match_terms": match_terms,
        "content_angles": list(top_item["angles"]),
        "alternatives": alternatives,
    }


# ==================== 3. CLOUD VISION TIER (GEMINI / OPENAI IF KEY SET) ====================

_PRODUCT_VISION_PROMPT = """Bạn là chuyên gia nội dung TikTok / Threads Affiliate tại Việt Nam.
Người bán vừa chụp/tải ảnh sản phẩm họ muốn bán. Hãy nhìn ảnh và trả về DUY NHẤT một JSON hợp lệ (không markdown) theo mẫu:
{
  "product_name": "Tên tiếng Việt ngắn gọn, rõ ràng của sản phẩm (VD: Cây thông Noel mini để bàn có đèn LED)",
  "category": "Danh mục sản phẩm tiếng Việt (VD: Đồ trang trí Giáng Sinh)",
  "occasion": "Dịp lễ / bối cảnh bán phù hợp nhất (VD: Giáng Sinh / Noel, Tết Nguyên Đán, Decor phòng, Quà tặng)",
  "search_queries": ["3 đến 5 từ khóa ngắn TỰ NHIÊN mà người Việt thật sự gõ/đăng trên Threads hoặc Facebook để hỏi mua, xin review, hoặc thảo luận về món này (VD: cây thông mini, decor noel, quà noel, đồ giáng sinh)"],
  "match_terms": ["8 đến 14 từ khóa/từ đồng nghĩa tiếng Việt ngắn để chấm điểm mức độ khớp bài đăng"],
  "content_angles": ["2 gợi ý ngắn cách lồng sản phẩm này vào video Threads/TikTok cực cuốn để kéo tương tác bán hàng"]
}
Lưu ý cực kỳ quan trọng:
- `search_queries` PHẢI là cụm 2-4 chữ ngắn gọn, tự nhiên kiểu người Việt tìm trên Threads (tuyệt đối không viết câu dài lê thê hay dịch word-by-word tiếng Anh).
- Nếu người dùng có ghi chú thêm bên dưới, hãy ưu tiên kết hợp đúng ghi chú đó."""


def _parse_json_loose(raw_text: str) -> dict[str, Any] | None:
    s = (raw_text or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I).strip()
    try:
        return json.loads(s)
    except Exception:
        m = re.search(r"\{[\s\S]*\}", s)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                return None
    return None


async def _analyze_cloud_vision(img_bytes: bytes, mime: str, user_hint: str = "") -> dict[str, Any] | None:
    settings = load_settings()
    ai_provider = str(settings.get("ai_provider", "gemini")).strip().lower()
    prompt = _PRODUCT_VISION_PROMPT
    if user_hint.strip():
        prompt += f"\nGhi chú của người bán: {user_hint.strip()}"

    gem_key = str(settings.get("gemini_api_key") or "").strip()
    oai_key = str(settings.get("openai_api_key") or "").strip()

    async def _try_gemini() -> dict[str, Any] | None:
        if not gem_key:
            return None
        model = str(settings.get("gemini_model") or "gemini-2.5-flash").strip()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gem_key}"
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt},
                        {"inlineData": {"mimeType": mime or "image/jpeg", "data": base64.b64encode(img_bytes).decode("ascii")}},
                    ]
                }
            ]
        }
        try:
            async with httpx.AsyncClient(timeout=22.0) as cl:
                r = await cl.post(url, json=payload)
                if r.status_code == 200:
                    txt = str(r.json()["candidates"][0]["content"]["parts"][0].get("text", ""))
                    parsed = _parse_json_loose(txt)
                    if parsed and parsed.get("product_name"):
                        parsed["engine"] = "gemini_vision"
                        parsed["confidence"] = 96
                        return parsed
        except Exception:
            return None
        return None

    async def _try_openai() -> dict[str, Any] | None:
        if not oai_key:
            return None
        base_url = str(settings.get("openai_base_url") or "https://api.openai.com/v1").rstrip("/")
        model = str(settings.get("openai_model") or "gpt-4o-mini").strip()
        data_uri = f"data:{mime or 'image/jpeg'};base64,{base64.b64encode(img_bytes).decode('ascii')}"
        payload = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": data_uri}},
                    ],
                }
            ],
            "max_tokens": 550,
        }
        try:
            async with httpx.AsyncClient(timeout=22.0) as cl:
                r = await cl.post(
                    f"{base_url}/chat/completions",
                    json=payload,
                    headers={"Authorization": f"Bearer {oai_key}"},
                )
                if r.status_code == 200:
                    txt = str(r.json()["choices"][0]["message"]["content"] or "")
                    parsed = _parse_json_loose(txt)
                    if parsed and parsed.get("product_name"):
                        parsed["engine"] = "openai_vision"
                        parsed["confidence"] = 95
                        return parsed
        except Exception:
            return None
        return None

    order = (_try_openai, _try_gemini) if ai_provider == "openai" else (_try_gemini, _try_openai)
    for fn in order:
        res = await fn()
        if res:
            res["search_queries"] = _merge_unique_str(list(res.get("search_queries") or []), limit=5)
            res["match_terms"] = _merge_unique_str(
                list(res.get("match_terms") or []) + res["search_queries"],
                limit=18,
            )
            res["content_angles"] = _merge_unique_str(list(res.get("content_angles") or []), limit=3)
            res.setdefault("ocr_text", "")
            res.setdefault("alternatives", [])
            return res
    return None


async def analyze_product_image(
    img_bytes: bytes,
    mime: str = "image/jpeg",
    user_hint: str = "",
) -> dict[str, Any]:
    """Identify the seller's product from a photo/camera capture & generate matched VN social search queries."""
    if not img_bytes or len(img_bytes) < 100:
        raise ValueError("Ảnh sản phẩm trống hoặc không hợp lệ.")

    # Normalize & resize oversized camera photos to clean JPEG bytes (max 1024px) for fast processing
    try:
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        im.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=88)
        clean_bytes = buf.getvalue()
        mime = "image/jpeg"
    except Exception as exc:
        raise ValueError(f"Không đọc được file ảnh: {exc}") from exc

    cloud = await _analyze_cloud_vision(clean_bytes, mime, user_hint=user_hint)
    if cloud:
        return cloud

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _analyze_offline_siglip_sync, clean_bytes, user_hint)


# ==================== 4. PRODUCT-TO-POST RELEVANCE SCORING ====================

_BUYER_INTENT_TERMS = (
    "gợi ý",
    "mua ở đâu",
    "shop nào",
    "xốp nào",
    "xốp bán",
    "recommend",
    "tặng gì",
    "mua gì",
    "đổi quà",
    "tầm giá",
    "ngân sách",
    "review",
    "đáng mua",
    "xin info",
    "giới thiệu giúp",
    "cần tìm",
    "đang tìm",
)


def score_post_product_match(post: dict[str, Any], product_profile: dict[str, Any]) -> dict[str, Any]:
    """Score 0..100 how closely a crawled Threads/FB/YT post matches the seller's uploaded product."""
    post_text = str(post.get("cleaned_text") or post.get("post_text") or "").lower()
    query_used = str(post.get("query_used") or "").lower()
    cmts = post.get("comments") or []
    cmt_blob = " ".join(str(c.get("cleaned_text") or c.get("text") or "") for c in cmts[:12]).lower()

    queries = [str(q).strip().lower() for q in (product_profile.get("search_queries") or []) if str(q).strip()]
    terms = [str(t).strip().lower() for t in (product_profile.get("match_terms") or []) if str(t).strip()]
    prod_name = str(product_profile.get("product_name") or "").strip().lower()
    occasion = str(product_profile.get("occasion") or "").strip().lower()

    score = 0.0
    reasons: list[str] = []

    # 1. Exact phrase match on primary search queries in post body (strongest signal!)
    q_hits_post = [q for q in queries if q and q in post_text]
    if q_hits_post:
        score += min(48.0, 32.0 + (len(q_hits_post) - 1) * 10.0)
        reasons.append(f"Khớp từ khóa chính: {', '.join(q_hits_post[:2])}")
    elif query_used and any(query_used == q or q in query_used for q in queries):
        score += 24.0
        reasons.append(f"Tìm đúng từ khóa: {query_used}")

    # 2. Match terms overlap in post body (attribute / product synonyms)
    t_hits_post = [t for t in terms if len(t) >= 3 and t in post_text and t not in q_hits_post]
    if t_hits_post:
        score += min(28.0, len(t_hits_post) * 9.0)
        if not q_hits_post:
            reasons.append(f"Liên quan: {', '.join(t_hits_post[:3])}")

    # 3. Comments mention product or alternatives (huge signal for review/topic posts!)
    t_hits_cmt = [t for t in (queries + terms) if len(t) >= 3 and t in cmt_blob]
    if t_hits_cmt:
        score += min(16.0, len(set(t_hits_cmt)) * 5.0)
        reasons.append(f"Bình luận nhắc tới ({len(set(t_hits_cmt))} từ khớp)")

    # 4. High buyer / recommendation / topic intent bonus
    buyer_hits = [b for b in _BUYER_INTENT_TERMS if b in post_text]
    if buyer_hits and score >= 15.0:
        score += min(16.0, 10.0 + (len(buyer_hits) - 1) * 3.0)
        reasons.append("Bài hỏi mua / xin gợi ý (nhu cầu cao)")

    # 5. Engagement quality boost when already relevant
    replies = int(post.get("replies_count") or 0)
    likes = int(post.get("likes_count") or 0)
    if score >= 20.0:
        if replies >= 20:
            score += 6.0
        elif replies >= 5:
            score += 3.0
        if likes >= 50:
            score += 3.0
        if prod_name and any(w in post_text for w in prod_name.split() if len(w) >= 4):
            score += 4.0
        if occasion and any(tok in post_text for tok in ("noel", "giáng sinh", "tết", "valentine", "decor") if tok in occasion):
            score += 4.0

    final_score = max(0, min(99, int(round(score))))
    return {
        "score": final_score,
        "reasons": reasons[:3],
    }


def rank_posts_for_product(
    posts: list[dict[str, Any]],
    product_profile: dict[str, Any],
    min_score: int = 22,
) -> list[dict[str, Any]]:
    """Attach `product_match_score` and `product_match_reasons` and sort best-matching posts first."""
    scored: list[dict[str, Any]] = []
    for p in posts:
        m = score_post_product_match(p, product_profile)
        if m["score"] < min_score:
            continue
        item = dict(p)
        item["product_match_score"] = m["score"]
        item["product_match_reasons"] = m["reasons"]
        scored.append(item)
    scored.sort(
        key=lambda x: (
            x.get("product_match_score", 0),
            int(x.get("replies_count") or 0),
            int(x.get("likes_count") or 0),
        ),
        reverse=True,
    )
    return scored
