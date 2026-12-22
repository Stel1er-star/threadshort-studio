from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Optional

from app.config import ASSETS_DIR, MEME_CATALOG_PATH
from app.models import MemeAsset, MoodId, SceneItem
from app.presets import MOOD_PRESETS


def load_meme_catalog() -> list[MemeAsset]:
    if not MEME_CATALOG_PATH.exists():
        return []
    try:
        raw = json.loads(MEME_CATALOG_PATH.read_text(encoding="utf-8"))
        return [MemeAsset(**item) for item in raw]
    except Exception:
        return []


def save_meme_catalog(items: list[MemeAsset]) -> None:
    MEME_CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    MEME_CATALOG_PATH.write_text(
        json.dumps([item.model_dump() for item in items], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def get_meme_by_id(meme_id: Optional[str]) -> Optional[MemeAsset]:
    if not meme_id:
        return None
    for m in load_meme_catalog():
        if m.id == meme_id:
            return m
    return None


def resolve_meme_path(meme: MemeAsset) -> Path:
    p = Path(meme.file)
    if p.is_absolute():
        return p
    return ASSETS_DIR / p


# Rule-based Vietnamese + English semantic rules
_INTENT_RULES: list[tuple[str, list[str], str]] = [
    (
        "explosion_gs_real",
        [
            r"\bchia tay\b",
            r"\bphép chia\b",
            r"\btoang\b",
            r"\bplot twist\b",
            r"\bquay xe\b",
            r"\bcắm sừng\b",
            r"\btrà xanh\b",
            r"\bkhét\b",
            r"\bsavage\b",
            r"\bbreakup\b",
            r"\bđá\b",
            r"\bđấm khách\b",
            r"\bchửi khách\b",
            r"\bkiệt quệ\b",
            r"\bbóc phốt\b",
        ],
        "Phát hiện cú bẻ lái / câu chuyện gây sốc -> chèn nổ tung phông xanh",
    ),
    (
        "cat_eating_stare_real",
        [
            r"\bdâm\b",
            r"\b1000đ\b",
            r"\b8 chuyện\b",
            r"\bthả thính\b",
            r"\bpick me\b",
            r"\bnghi\b",
            r"\bsus\b",
            r"\bvú\b",
            r"\bvu\b",
            r"\bdư thừa năng lượng\b",
            r"\bchút được không\b",
            r"\bđừng ăn\b",
            r"\bhãm\b",
            r"\bám ảnh\b",
        ],
        "Câu thoại mặn / cảnh báo / nghi ngờ -> cắt cảnh mèo ăn hạt nhìn chằm chằm",
    ),
    (
        "laugh_cat_gs_real",
        [
            r"\bbuồn cười\b",
            r"\bbcuoi\b",
            r"\bsunsilk\b",
            r"\bmượt\b",
            r"\bcũ rồi\b",
            r"\bmáy tính\b",
            r"\bhaha\b",
            r"\b=\)\)+",
            r":\)\)\)+",
            r"\blmao\b",
            r"\broast\b",
            r"\bcà khịa\b",
            r"\bđeo kính\b",
            r"\bsáng bao giờ\b",
            r"\bchỗ sáng\b",
            r"\bkhó đỡ\b",
        ],
        "Bình luận cà khịa / gây cười -> chèn mèo cười phông xanh",
    ),
    (
        "huh_cat_real",
        [
            r"\bủa\b",
            r"\bset đánh\b",
            r"\bsét đánh\b",
            r"\btóc bết\b",
            r"\bkhó hiểu\b",
            r"\bgì vậy\b",
            r"\bgì z\b",
            r"\bhuh\b",
            r"\bwtf\b",
            r"\bbất ổn\b",
            r"\bngáo\b",
            r"\bsợ\b",
            r"\?\?+",
            r"\bhả\b",
        ],
        "Tình huống ngơ ngác / khó đỡ -> chèn mèo Huh?! phông xanh",
    ),
    (
        "ok_guy_real",
        [
            r"\b10đ\b",
            r"\bmười điểm\b",
            r"\bchấm điểm\b",
            r"\bhọc hết rồi\b",
            r"\bchuẩn\b",
            r"\bđúng rồi\b",
            r"\bhóa ra thế\b",
            r"\bhoá ra thế\b",
            r"\bagree\b",
            r"\bđỉnh\b",
            r"\bok\b",
            r"\boki\b",
        ],
        "Phản hồi gật gù / chấm điểm / đồng tình -> cắt cảnh anh da đen Okay",
    ),
    (
        "shrug_cat_gs_real",
        [
            r"\bnói chung\b",
            r"\bkhác biệt\b",
            r"\bsố đông\b",
            r"\bchịu\b",
            r"\bhết cứu\b",
            r"\brelatable\b",
            r"\bshrug\b",
            r"\bghét khách\b",
            r"\bkinh khủng\b",
        ],
        "Nhận xét đồng cảm / bất lực -> chèn mèo nhún vai phông xanh",
    ),
    (
        "shocked_cat_real",
        [
            r"\btranslated from chinese\b",
            r"\bgrok\b",
            r"\bchấn động\b",
            r"\bảo ma\b",
            r"\bdragon\b",
            r"\bemperor\b",
            r"\bunhinged\b",
            r"\bancestors\b",
            r"\bkinh tởm\b",
            r"\bkinh tỏm\b",
            r"\btởm\b",
            r"\bbồn cầu\b",
            r"\bcứt\b",
            r"\bnhà vệ sinh\b",
            r"\bđá lưỡi\b",
            r"\bthú tội\b",
            r"\b45m2\b",
            r"\b2 nam 1 nữ\b",
            r"\bđầu nhiều sừng\b",
        ],
        "Chi tiết sốc / ám ảnh / chấn động -> cắt cảnh mèo sốc tràn khung",
    ),
    (
        "shocked_guy_real",
        [
            r"\bđiên\b",
            r"\bthần kinh\b",
            r"\btiểu đường\b",
            r"\bbàn thờ\b",
            r"\bgia tiên\b",
            r"\bchết\b",
            r"\bsốc\b",
            r"\bkhông tin nổi\b",
            r"\bchịu luôn\b",
            r"\blạy\b",
            r"\bxỉu\b",
            r"\bkhấn\b",
            r"\b1%\b",
            r"\b99%\b",
        ],
        "Câu thoại quá cháy / bất ngờ -> cắt cảnh thanh niên sốc + Vine Boom",
    ),
    (
        "side_eye_dog_real",
        [
            r"\bmõm\b",
            r"\bxạo\b",
            r"\bđiêu\b",
            r"\bgiả vờ\b",
            r"\bgiả ngu\b",
            r"\bphán xét\b",
            r"\bảo tưởng\b",
            r"\bđùa\b",
            r"\bjoke\b",
            r"\bjốc\b",
            r"\bphèn\b",
            r"\bnhảm\b",
            r"\bxàm\b",
        ],
        "Màn giả vờ / khịa nhẹ -> cắt cảnh chó lườm phán xét + Bruh",
    ),
    (
        "crying_cat_real",
        [
            r"\bkhổ\b",
            r"\bđau\b",
            r"\bkhóc\b",
            r"\bquê\b",
            r"\bngại\b",
            r"\btrầm cảm\b",
            r"\bsợ\b",
            r"\bước gì\b",
            r"\bthương\b",
            r"\bbuồn\b",
            r"\bcô đơn\b",
            r"\brời đi\b",
            r"\brời xa\b",
        ],
        "Tâm trạng đau khổ / quê xệ -> cắt cảnh mèo khóc thét",
    ),
    (
        "happy_cat_real",
        [
            r"\bhọc bổng\b",
            r"\btrúng\b",
            r"\bngọt ngào\b",
            r"\bđùi gà\b",
            r"\bxúc xích\b",
            r"\bngon\b",
            r"\bvui\b",
            r"\bđỉnh nóc\b",
            r"\btuyệt vời\b",
            r"\bchúc mừng\b",
        ],
        "Chi tiết vui sướng / thắng lớn -> cắt cảnh mèo nhảy múa + Anime Wow",
    ),
    (
        "cat_vibing_real",
        [
            r"\bphần mềm\b",
            r"\bphần cứng\b",
            r"\blên voi\b",
            r"\bxuống chó\b",
            r"\bnhảy số\b",
            r"\bhề\b",
            r"\bhài\b",
            r"\bviral\b",
            r"\bgiáng sinh\b",
            r"\bnghe nhạc\b",
            r"\bquẩy\b",
        ],
        "Nhịp hài hước bắt tai -> cắt cảnh mèo lắc đầu theo nhạc + Rizz",
    ),
    (
        "anime_reaction_real",
        [
            r"\bkiểu gì\b",
            r"\bchẳng hiểu sao\b",
            r"\bkhông hiểu sao\b",
            r"\bdhs\b",
            r"\bkhs\b",
            r"\bngơ\b",
            r"\btàng hình\b",
            r"\blú\b",
            r"\bảo thật\b",
            r"\bđéo hiểu\b",
        ],
        "Tình huống cạn lời / khó hiểu -> cắt cảnh Anime bật ngửa",
    ),
    (
        "emotional_damage_meme",
        [
            r"\bphản dame\b",
            r"\bbị phũ\b",
            r"\bđau điếng\b",
            r"\bquê xệ\b",
            r"\bbẽ mặt\b",
            r"\bđâm chọt\b",
            r"\btrả treo\b",
            r"\bchí mạng\b",
            r"\bthâm\b",
            r"\bđắng\b",
        ],
        "Cú chốt sát thương cao -> cắt cảnh Steven He Emotional Damage!",
    ),
    (
        "money_rain_flex",
        [
            r"\btiền\b",
            r"\blương\b",
            r"\bgiàu\b",
            r"\bđại gia\b",
            r"\btỷ\b",
            r"\btrăm triệu\b",
            r"\bflex\b",
            r"\bhàng hiệu\b",
            r"\bprada\b",
            r"\brolex\b",
            r"\bdior\b",
            r"\bgucci\b",
        ],
        "Chủ đề tiền bạc / lương / hàng hiệu -> cắt cảnh Tung Tiền Như Mưa",
    ),
    (
        "confused_math_lady",
        [
            r"\b50/50\b",
            r"\bchia tiền\b",
            r"\btính toán\b",
            r"\btoán\b",
            r"\blãi suất\b",
            r"\bthuế\b",
            r"\btrả góp\b",
            r"\bnợ\b",
            r"\bphép tính\b",
            r"\bcông thức\b",
            r"\blogic\b",
        ],
        "Tình huống tính toán / chia tiền / hại não -> cắt cảnh Chị Tính Toán Lú Não",
    ),
    (
        "fbi_open_up_meme",
        [
            r"\bcông an\b",
            r"\bđi tù\b",
            r"\b18\+\b",
            r"\bphạm pháp\b",
            r"\bphường\b",
            r"\blên đồn\b",
            r"\bbắt giữ\b",
            r"\bnhạy cảm\b",
            r"\bfbi\b",
            r"\bcảnh sát\b",
        ],
        "Phát ngôn nguy hiểm / nhạy cảm -> cắt cảnh FBI Đạp Cửa Xông Vào",
    ),
    (
        "coffin_dance_meme",
        [
            r"\bchết chắc\b",
            r"\bđăng xuất\b",
            r"\bhết đường\b",
            r"\btới công chuyện\b",
            r"\bliều mạng\b",
            r"\bvề chầu\b",
            r"\bxong đời\b",
            r"\brip\b",
        ],
        "Pha tự hủy chuẩn bị toang -> cắt cảnh Đội Khiêng Quan Tài",
    ),
    (
        "sad_hamster_violin",
        [
            r"\bhết tiền\b",
            r"\bnghèo\b",
            r"\bcuối tháng\b",
            r"\bế\b",
            r"\btội nghiệp\b",
            r"\bđộc thân\b",
            r"\băn mì tôm\b",
            r"\bvô sản\b",
        ],
        "Cảnh ngộ nghèo / ế / tội nghiệp -> cắt cảnh Chuột Hamster + Violin",
    ),
    (
        "gigachad_sigma",
        [
            r"\bbản lĩnh\b",
            r"\bchất\b",
            r"\bngầu\b",
            r"\bsigma\b",
            r"\bchad\b",
            r"\bkhí chất\b",
            r"\bđẳng cấp\b",
            r"\bđỉnh cao\b",
        ],
        "Màn xử lý cực chất -> cắt cảnh GigaChad Bản Lĩnh",
    ),
    (
        "clown_makeup_meme",
        [
            r"\bchú hề\b",
            r"\bthằng hề\b",
            r"\bsimp\b",
            r"\btự hủy\b",
            r"\bbị lừa\b",
            r"\btin người\b",
            r"\bảo tưởng\b",
            r"\bngu người\b",
        ],
        "Pha tự ảo tưởng / tự hủy -> cắt cảnh Tự Hóa Trang Chú Hề",
    ),
    (
        "elmo_fire_chaos",
        [
            r"\bcháy\b",
            r"\bhỗn loạn\b",
            r"\btranh cãi\b",
            r"\bcombat\b",
            r"\bđấu tố\b",
            r"\bchiến\b",
            r"\bragebait\b",
            r"\bphốt\b",
        ],
        "Drama cháy khét / tranh cãi -> cắt cảnh Elmo Giữa Biển Lửa",
    ),
    (
        "doge_bonk_horny",
        [
            r"\btỉnh lại\b",
            r"\bđộng dục\b",
            r"\bthèm\b",
            r"\bmê trai\b",
            r"\bmê gái\b",
            r"\bbonk\b",
            r"\bảo mộng\b",
        ],
        "Pha thả thính / mê mẩn quá đà -> cắt cảnh Chó Cheems Đập Chày Bonk!",
    ),
    (
        "spiderman_pointing",
        [
            r"\bgiống nhau\b",
            r"\bnhư nhau\b",
            r"\bđổ lỗi\b",
            r"\by chang\b",
            r"\bnồi nào\b",
            r"\bcả hai\b",
        ],
        "Hai bên y chang nhau / đổ lỗi nhau -> cắt cảnh Hai Spider-Man Chỉ Tay",
    ),
    (
        "walter_white_falling",
        [
            r"\bsụp đổ\b",
            r"\brớt môn\b",
            r"\btrượt\b",
            r"\bmất việc\b",
            r"\bđuổi việc\b",
            r"\bsa thải\b",
            r"\bmất hết\b",
        ],
        "Cú sốc sụp đổ hoàn toàn -> cắt cảnh Walter White Ngã Quỵ",
    ),
    (
        "mr_bean_waiting",
        [
            r"\bchờ\b",
            r"\bđợi\b",
            r"\btrễ\b",
            r"\bmuộn\b",
            r"\blâu quá\b",
            r"\bcao su\b",
        ],
        "Tình huống chờ đợi mòn mỏi -> cắt cảnh Mr. Bean Nhìn Đồng Hồ",
    ),
    (
        "cat_typing_fast",
        [
            r"\bdeadline\b",
            r"\bbàn phím\b",
            r"\bnhắn tin\b",
            r"\bsoạn tin\b",
            r"\btrả lời\b",
            r"\bcomment\b",
            r"\bchửi nhau\b",
        ],
        "Combat bàn phím / chạy deadline -> cắt cảnh Mèo Gõ Phím Cực Gắt",
    ),
    (
        "khaby_lame_hands",
        [
            r"\bđơn giản\b",
            r"\bhiển nhiên\b",
            r"\bđạo lý\b",
            r"\brõ ràng\b",
            r"\bchỉ cần\b",
        ],
        "Chốt giải pháp hiển nhiên -> cắt cảnh Khaby Lame Xòe Tay",
    ),
    (
        "facepalm_picard",
        [
            r"\bbó tay\b",
            r"\bngớ ngẩn\b",
            r"\bsai lầm\b",
            r"\bchán\b",
            r"\bhết nói\b",
        ],
        "Pha xử lý cạn lời -> cắt cảnh Ôm Mặt Bất Lực (Facepalm)",
    ),
    (
        "spongebob_mocking",
        [
            r"\bmỉa mai\b",
            r"\bnhại\b",
            r"\bxéo sắc\b",
            r"\bgiả trân\b",
            r"\bthảo mai\b",
        ],
        "Giọng điệu mỉa mai -> cắt cảnh SpongeBob Bĩu Môi Cà Khịa",
    ),
    (
        "evil_cat_smirk",
        [
            r"\bâm mưu\b",
            r"\bbẫy\b",
            r"\bcao tay\b",
            r"\bthâm độc\b",
            r"\btrả thù\b",
        ],
        "Màn cao tay / âm mưu -> cắt cảnh Mèo Nhếch Mép Âm Mưu",
    ),
    (
        "oiia_cat_spin",
        [
            r"\bvô tri\b",
            r"\bnhảy số\b",
            r"\bngớ người\b",
            r"\blắc\b",
            r"\bquay vòng\b",
        ],
        "Hài nhảm vô tri -> cắt cảnh Mèo OIIA Xoay Vòng",
    ),
    (
        "pedro_raccoon_dance",
        [
            r"\bnghỉ làm\b",
            r"\blương về\b",
            r"\bthưởng\b",
            r"\btiệc\b",
            r"\bnhậu\b",
            r"\bquẩy\b",
        ],
        "Tâm trạng vui như tết -> cắt cảnh Gấu Mèo Pedro Nhảy Xoay Tròn",
    ),
    (
        "dramatic_chipmunk_meme",
        [
            r"\bbẻ lái\b",
            r"\bngỡ ngàng\b",
            r"\bai ngờ\b",
            r"\bhóa ra\b",
            r"\bhoá ra\b",
            r"\bcuối cùng\b",
        ],
        "Cú bẻ lái bất ngờ -> cắt cảnh Sóc Quay Đầu Sốc Kịch Tính",
    ),
    (
        "leo_dicaprio_laugh",
        [r"\bcười khẩy\b", r"\bcay cú\b", r"\bchơi lớn\b", r"\bđẳng cấp\b", r"\bngạo nghễ\b", r"\btưởng ngon\b"],
        "Cà khịa tự tin cực gắt -> cắt cảnh Leo DiCaprio Cười Khẩy Cầm Ly",
    ),
    (
        "mj_popcorn_drama",
        [r"\bhóng\b", r"\bhóng biến\b", r"\bđặt gạch\b", r"\btrà đá\b", r"\bngồi xem\b", r"\bcombat\b"],
        "Khán giả hóng drama -> cắt cảnh Michael Jackson Ăn Bắp Hóng Biến",
    ),
    (
        "homer_bush_hide",
        [r"\bchuồn\b", r"\bchạy mất dép\b", r"\bngại quá\b", r"\bxấu hổ\b", r"\blủi\b", r"\btàng hình\b"],
        "Tình huống quê độ muốn độn thổ -> cắt cảnh Homer Lùi Vào Bụi Cây",
    ),
    (
        "rock_eyebrow_sus",
        [r"\bnghi ngờ\b", r"\bcó biến\b", r"\blạ lắm\b", r"\bđiêu\b", r"\bthật không\b", r"\bchắc không\b"],
        "Ánh nhìn đầy nghi vấn -> cắt cảnh The Rock Nhướng Mày",
    ),
    (
        "pikachu_shocked",
        [r"\bối giời\b", r"\btrời ơi\b", r"\bkhông ngờ\b", r"\bhá hốc\b", r"\bngã ngửa\b", r"\búa\b"],
        "Cú bất ngờ hài hước -> cắt cảnh Pikachu Há Hốc Mồm",
    ),
    (
        "spongebob_panic",
        [r"\bhoảng\b", r"\bdeadline\b", r"\bcháy nhà\b", r"\bchạy gấp\b", r"\blấp liếm\b", r"\btoang rồi\b"],
        "Hoảng loạn cực độ -> cắt cảnh SpongeBob Chạy Bốc Cháy",
    ),
    (
        "cat_slap_combat",
        [r"\btát\b", r"\bđấm\b", r"\bđánh\b", r"\bcãi nhau\b", r"\bchửi nhau\b", r"\bvả\b"],
        "Combat căng đét -> cắt cảnh Mèo Tát Liên Hoàn",
    ),
    (
        "this_is_fine_dog",
        [r"\bvẫn ổn\b", r"\bổn lắm\b", r"\bbất ổn\b", r"\bkhông sao\b", r"\bcháy túi\b", r"\bthôi kệ\b"],
        "Ngoài mặt bình tĩnh trong lòng bão tố -> cắt cảnh Chó Uống Trà Giữa Nhà Cháy",
    ),
    (
        "kermit_tea_sip",
        [r"\bkhông liên quan\b", r"\bviệc ai nấy làm\b", r"\buống trà\b", r"\bxem kịch\b", r"\bchấm hóng\b"],
        "Hóng biến nhẹ nhàng -> cắt cảnh Ếch Kermit Nhấp Trà",
    ),
    (
        "roll_safe_iq",
        [r"\bhợp lý\b", r"\bhợp lí\b", r"\bthông minh\b", r"\b1000 iq\b", r"\bcao kiến\b", r"\btính trước\b"],
        "Logic đỉnh cao vô lý mà hợp lý -> cắt cảnh Anh Da Đen Chỉ Đầu 1000 IQ",
    ),
    (
        "cat_thumbs_up",
        [r"\bchấp nhận\b", r"\bđành chịu\b", r"\bok thôi\b", r"\bổn áp\b", r"\bcố lên\b", r"\bnước mắt\b"],
        "Cười gượng trong nước mắt -> cắt cảnh Mèo Giơ Ngón Like Khóc Thầm",
    ),
    (
        "john_cena_sure",
        [r"\bchắc chưa\b", r"\bchắc chắn\b", r"\bthề luôn\b", r"\bcam đoan\b", r"\bchắc nịch\b"],
        "Nghi vấn cực mạnh -> cắt cảnh John Cena 'Chắc Chưa?!'",
    ),
    (
        "monkey_puppet_awkward",
        [r"\bgiật mình\b", r"\bbị phát hiện\b", r"\blảng tránh\b", r"\bnhột\b", r"\bchột dạ\b", r"\bnhìn đi chỗ khác\b"],
        "Chột dạ quay mặt lảng tránh -> cắt cảnh Khỉ Rối Liếc Mắt",
    ),
    (
        "gordon_ramsay_roast",
        [r"\bngu\b", r"\bdốt\b", r"\bnấu ăn\b", r"\bmón ăn\b", r"\bchửi thẳng\b", r"\bmắng\b"],
        "Màn chửi thẳng cực gắt -> cắt cảnh Gordon Ramsay Roast",
    ),
    (
        "woman_yelling_cat",
        [r"\btranh cãi\b", r"\bcãi lộn\b", r"\bđổ thừa\b", r"\bđôi co\b", r"\bquát\b", r"\bchồng\b.*\bvợ\b"],
        "Đôi co kịch liệt -> cắt cảnh Chị Gái Quát vs Mèo Bàn Ăn",
    ),
    (
        "tom_newspaper_stare",
        [r"\bđọc lại\b", r"\bnhìn kỹ\b", r"\bkhoan đã\b", r"\bdừng lại\b", r"\bđợi đã\b"],
        "Khoan đã có gì sai sai -> cắt cảnh Mèo Tom Hạ Tờ Báo Nhìn Chằm Chằm",
    ),
    (
        "stonks_money_up",
        [r"\bđầu tư\b", r"\bchứng khoán\b", r"\bcoin\b", r"\blời\b", r"\blỗ\b", r"\btăng lương\b", r"\btài chính\b"],
        "Tài chính / đầu tư -> cắt cảnh Stonks",
    ),
    (
        "confused_travolta",
        [r"\bở đâu\b", r"\btìm mãi\b", r"\bmất tích\b", r"\bđâu rồi\b", r"\bkhông thấy\b"],
        "Ngơ ngác tìm kiếm -> cắt cảnh John Travolta Quay Quanh",
    ),
    (
        "anime_blush_crush",
        [r"\bcrush\b", r"\bđẹp trai\b", r"\bxinh gái\b", r"\brung động\b", r"\bthả thính\b", r"\bngười yêu\b"],
        "Tình huống crush ngọt ngào -> cắt cảnh Anime Đỏ Mặt",
    ),
    (
        "skull_dead_laugh",
        [r"\bcười xỉu\b", r"\bcười ẻ\b", r"\bcười điên\b", r"\bchết cười\b", r"\bmặn chát\b", r"\bbcuoi\b"],
        "Cười muốn xỉu -> cắt cảnh Cười Xỉu Ngang",
    ),
    (
        "cat_nodding_agree",
        [r"\bđồng ý\b", r"\bquá chuẩn\b", r"\bchí phải\b", r"\bnói đúng\b", r"\bhợp ý\b"],
        "Gật gù chuẩn không cần chỉnh -> cắt cảnh Mèo Gật Đầu",
    ),
]

_DRAMATIC_ECHO_RE = re.compile(
    r"\b(vì đó là|hơi ấm đầu tiên|lúc phần mềm|lúc dựng|hóa ra|hoá ra|ai ngờ|cuối cùng|điều ngọt ngào|bàn thờ|gia tiên|cúi xin|tàng hình|không hiểu sao|chẳng hiểu sao)\b",
    flags=re.IGNORECASE,
)
_BASS_BOOST_RE = re.compile(
    r"\b(điên|bóc phốt|toang|khét|chấn động|quay xe|chia tay|cắm sừng|tiểu đường|chết rồi|học bổng|phản dame|vãi|cực lẹ|sốc|lạy)\b",
    flags=re.IGNORECASE,
)


def match_meme_for_text(
    text: str,
    mood: MoodId,
    catalog: list[MemeAsset],
    scene_kind: str = "threads_comment",
    exclude_ids: set[str] | None = None,
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Return (meme_id, meme_reason, default_sfx) matched to text & mood."""
    preset = MOOD_PRESETS[mood]
    if not preset.allow_memes:
        return None, None, "chime_soft" if scene_kind == "threads_post" else None

    if not catalog:
        return None, None, None

    excluded = exclude_ids or set()
    catalog_map = {m.id: m for m in catalog}
    lowered = text.lower()

    for meme_id, patterns, reason in _INTENT_RULES:
        if meme_id not in catalog_map or meme_id in excluded:
            continue
        for pat in patterns:
            if re.search(pat, lowered, flags=re.IGNORECASE):
                m = catalog_map[meme_id]
                return m.id, reason, m.default_sfx

    # Fallback for X translated tweets so compilation punches nicely
    if scene_kind == "x_translate" and "shocked_cat_real" in catalog_map and "shocked_cat_real" not in excluded:
        m = catalog_map["shocked_cat_real"]
        return m.id, "Cú chốt bài dịch tự động từ tiếng Trung", m.default_sfx

    return None, None, None


def assign_contextual_memes(
    scenes: list[SceneItem],
    mood: MoodId,
    *,
    auto_meme: bool = True,
    auto_sfx: bool = True,
) -> list[SceneItem]:
    """Assign context-appropriate memes and/or SFX respecting user Auto vs Manual toggles."""
    preset = MOOD_PRESETS[mood]
    catalog = load_meme_catalog()

    if not preset.allow_memes:
        for s in scenes:
            s.meme_id = None
            s.meme_reason = "Tắt meme để giữ mạch cảm xúc trầm lắng"
            if not auto_sfx:
                s.sfx = None
            else:
                s.sfx = None
        return scenes

    if not auto_meme and not auto_sfx:
        # Pure manual mode: never auto-inject memes, SFX, or auto audio_fx
        return scenes

    last_meme_idx = -99
    last_echo_idx = -99
    echo_count = 0
    last_meme_id: Optional[str] = None
    used_recently: list[str] = []
    min_gap = 2 if mood != "threads_stack_meme" else 1
    fallback_cycle = [m.id for m in catalog]
    random.shuffle(fallback_cycle)
    catalog_map = {m.id: m for m in catalog}

    for idx, scene in enumerate(scenes):
        if scene.kind == "meme_cutaway":
            last_meme_idx = idx
            continue

        # For chat_reveal scenes in Auto Meme mode, also attach contextual mid-chat meme(s) on twist/punchline messages!
        if scene.kind == "chat_reveal" and scene.chat_messages and auto_meme:
            has_any_msg_meme = any(getattr(m, "meme_id", None) for m in scene.chat_messages)
            if not has_any_msg_meme:
                exclude_c = set(used_recently[-4:]) if used_recently else set()
                # Pick twist message (or final message) + optional mid-chat beat for long 5+ message conversations
                target_indices = []
                for mi, m in enumerate(scene.chat_messages):
                    if m.is_twist:
                        target_indices.append(mi)
                if not target_indices:
                    target_indices.append(len(scene.chat_messages) - 1)
                if len(scene.chat_messages) >= 5:
                    mid_i = len(scene.chat_messages) // 2
                    if mid_i not in target_indices and abs(mid_i - target_indices[0]) >= 2:
                        target_indices.insert(0, mid_i)
                for mi in target_indices[:2]:
                    m_txt = scene.chat_messages[mi].text or ""
                    mid_m, _, _ = match_meme_for_text(m_txt, mood=mood, catalog=catalog, scene_kind="chat_reveal", exclude_ids=exclude_c)
                    if not mid_m and fallback_cycle:
                        mid_m = next((cid for cid in fallback_cycle if cid not in exclude_c), fallback_cycle[mi % len(fallback_cycle)])
                    if mid_m:
                        scene.chat_messages[mi].meme_id = mid_m
                        exclude_c.add(mid_m)
                        used_recently.append(mid_m)
                        last_meme_idx = idx
                        last_meme_id = mid_m
                        if auto_sfx and not scene.chat_messages[mi].sfx:
                            m_obj_c = catalog_map.get(mid_m)
                            scene.chat_messages[mi].sfx = "pop" if (m_obj_c and m_obj_c.type == "cutaway") else (m_obj_c.default_sfx if m_obj_c else "pop")
            continue

        if scene.meme_id:
            last_meme_idx = idx
            last_meme_id = scene.meme_id
            used_recently.append(scene.meme_id)
            continue

        combined_text = scene.display_text
        if scene.chat_messages:
            combined_text += " " + " ".join(m.text for m in scene.chat_messages)
        if scene.chain_items:
            combined_text += " " + " ".join(it.text for it in scene.chain_items)
        if scene.x_data:
            combined_text += " " + scene.x_data.translated_text

        # Auto-apply subtle dramatic Echo / Bass Boost only when auto_sfx is enabled
        if auto_sfx and scene.audio_fx == "none" and combined_text:
            if _DRAMATIC_ECHO_RE.search(combined_text) and echo_count < 2 and (idx - last_echo_idx) >= 2:
                scene.audio_fx = "dramatic_echo"
                scene.pause_after_sec = max(scene.pause_after_sec, 0.34)
                last_echo_idx = idx
                echo_count += 1
            elif _BASS_BOOST_RE.search(combined_text) and idx > 0:
                scene.audio_fx = "bass_boost"
                scene.zoom_punch = True
                scene.pause_after_sec = max(scene.pause_after_sec, 0.30)

        if idx == 0 and scene.kind == "threads_post":
            if auto_meme and catalog and not scene.videos:
                if mood == "threads_stack_meme":
                    opener = next((m.id for m in catalog if m.id in ("laugh_cat_gs_real", "huh_cat_real")), None)
                    if opener:
                        scene.meme_id = opener
                        scene.meme_reason = "Mở màn Topic Secret Diary -> chèn reaction phông xanh dưới thẻ"
                        used_recently.append(opener)
                        last_meme_id = opener
                elif preset.meme_density == "high":
                    m0, r0, s0 = match_meme_for_text(combined_text, mood=mood, catalog=catalog, scene_kind=scene.kind)
                    if m0:
                        scene.meme_id = m0
                        scene.meme_reason = f"Mở bài mặn -> {r0}"
                        if auto_sfx:
                            m0_obj = catalog_map.get(m0)
                            scene.sfx = "pop" if (m0_obj and m0_obj.type == "cutaway") else (s0 or "vine_boom")
                        scene.pause_after_sec = max(scene.pause_after_sec, 0.34)
                        last_meme_idx = 0
                        last_meme_id = m0
                        used_recently.append(m0)
            if auto_sfx and not scene.sfx:
                scene.sfx = "pop"
            continue

        if not auto_meme:
            if auto_sfx and not scene.sfx:
                scene.sfx = "ding" if scene.kind == "photo_slide" else "pop"
            continue

        if idx - last_meme_idx < min_gap:
            if auto_sfx and not scene.sfx:
                scene.sfx = "pop"
            continue

        exclude = set(used_recently[-3:]) if used_recently else set()
        meme_id, reason, default_sfx = match_meme_for_text(
            combined_text, mood=mood, catalog=catalog, scene_kind=scene.kind, exclude_ids=exclude
        )
        # Keep viral pacing alive: ensure a punchy reaction meme every 2-3 scenes (and on final punchline!)
        is_final = idx == len(scenes) - 1 and len(scenes) >= 3
        needs_rhythm_meme = (
            (mood == "threads_stack_meme")
            or (preset.meme_density == "high" and (idx - last_meme_idx >= 3 or is_final))
        )
        if not meme_id and needs_rhythm_meme and fallback_cycle and not scene.videos:
            cand = next((mid for mid in fallback_cycle if mid not in exclude), fallback_cycle[idx % len(fallback_cycle)])
            meme_id = cand
            reason = "Chốt câu punchline cuối video -> cắt cảnh meme phản ứng" if is_final else "Giữ nhịp edit cuốn -> cắt cảnh meme phản ứng đúng chỗ dừng"
            default_sfx = (catalog_map[cand].default_sfx if cand in catalog_map else None) or "vine_boom"

        if meme_id:
            scene.meme_id = meme_id
            scene.meme_reason = reason
            scene.pause_after_sec = max(scene.pause_after_sec, 0.32)
            if auto_sfx and is_final and scene.audio_fx == "none":
                scene.audio_fx = "bass_boost"
                scene.zoom_punch = True
            if auto_sfx and not scene.sfx:
                m_obj = catalog_map.get(meme_id)
                # Cutaway memes already carry their own sound on the cut -> use clean subtle 'pop' on card to avoid double SFX!
                scene.sfx = "pop" if (m_obj and m_obj.type == "cutaway") else (default_sfx or "pop")
            last_meme_idx = idx
            last_meme_id = meme_id
            used_recently.append(meme_id)
        else:
            if auto_sfx and not scene.sfx:
                scene.sfx = "ding" if scene.kind == "photo_slide" else "pop"

    return scenes
