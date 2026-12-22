# 🎬 ThreadShort Studio

Tool **săn bài hot & tự động edit video dọc 9:16** (TikTok / Reels / YouTube Shorts) từ **Threads, Facebook, YouTube, X**, chạy trực tiếp trên máy tính Windows với giao diện Web Studio trực quan.

---

## 📥 Tải nhanh cho người dùng (1 chạm — Không cần biết Git)

1. Vào mục **[Releases mới nhất](https://github.com/Stel1er-star/threadshort-studio/releases/latest)** và bấm tải file **`ThreadShort_Studio_Portable.zip`**.
2. **Giải nén toàn bộ file ZIP** ra một thư mục riêng (ví dụ: `D:\ThreadShort_Studio`) — *không chạy trực tiếp bên trong file ZIP*.
3. Bấm đúp **`CAI_DAT_LAN_DAU.bat`** *(chỉ cần chạy 1 lần đầu, tool tự cài Python / FFmpeg / thư viện mất khoảng 1–2 phút)*.
4. Cài xong, mỗi lần muốn mở tool chỉ cần bấm đúp **`MO_STUDIO.bat`** → trình duyệt tự mở tại `http://127.0.0.1:8787`.

> 💡 Hoặc clone nhanh bằng Git:
> ```bash
> git clone https://github.com/Stel1er-star/threadshort-studio.git
> cd threadshort-studio
> CAI_DAT_LAN_DAU.bat
> ```

---

## ✨ Tính năng nổi bật

- **🔥 Săn bài đa chủ đề & Tìm bài khớp ảnh sản phẩm (AI Visual Search)**:
  - **Thanh tìm kiếm tự do** trên **Threads VN, Facebook, YouTube, X** cho mọi chủ đề, sản phẩm, dịp lễ (*Đồ Giáng Sinh, Đồ Tết, Quà tặng, Decor phòng, Review đồ hay ho...*) kèm nút **⭐ Lưu chủ đề riêng** và **🛍️ Chế độ Săn Đồ / Review** (giữ bài hỏi mua & gợi ý thật, vẫn chặn link spam/SĐT/cờ bạc).
  - **🖼️ Chọn ảnh / 📷 Chụp camera / kéo thả / Ctrl+V ảnh sản phẩm**: AI SigLIP offline (miễn phí 100%, không cần API key; tự nâng cấp sang Gemini/OpenAI Vision nếu có key) tự nhận diện món đồ bro muốn bán, sinh từ khóa tìm bài khớp, chấm điểm **`🎯 Khớp SP %`** và gợi ý góc lồng bán hàng.
  - Hỗ trợ dán link trực tiếp **Threads / Facebook / YouTube / X** hoặc quét bảng tin theo ngách (*Topic triệu view, Rage Bait, Hài nhảm, Phản dame...*).
  - Tự động gom **comment lồng (nested replies)** theo đúng cấu trúc cây dọc Threads, cho phép tích chọn/bỏ từng phản hồi con.
  - **Bộ lọc quảng cáo & seeding 3 lớp** tự động chặn comment bán hàng, link affiliate, spam tự rep quảng cáo.
- **🎙️ Giọng đọc tiếng Việt tự nhiên + Từ điển Gen Z**:
  - Hỗ trợ đa giọng đọc (CapCut Neural TTS, VieNeu-TTS 48kHz, Edge-TTS, tuỳ chọn Gemini / ElevenLabs).
  - Tích hợp sẵn **570+ từ viết tắt & năm sinh** + **từ điển nói lái / lách từ nhạy cảm** để đọc mượt, không vấp chữ.
  - Hỗ trợ **OCR đọc chữ trong ảnh chụp màn hình / đoạn chat** ngay trong Studio (bật/tắt chủ động từng cảnh).
- **🎭 Meme, SFX & Nhịp dựng chuẩn Viral**:
  - Kho meme phông xanh, meme cắt cảnh, nhạc nền (BGM) và hiệu ứng âm thanh (SFX) tích hợp sẵn.
  - Chế độ **Tự động / Thủ công** cho Meme & SFX, khóa biên âm thanh chống tràn SFX sang comment tiếp theo, đặt SFX phản ứng đúng nhịp chốt câu.
  - Cắt ngắn clip đính kèm ngay trong trình dựng, tạo video nền 9:16 riêng, tuỳ chọn **che tên chủ bài / người comment / @tag**, tuỳ chỉnh logo kênh và xuất sẵn **Ảnh bìa 9:16 (Cover JPG)**.
- **⚡ Render GPU tăng tốc (NVENC)**:
  - Tự nhận GPU NVIDIA (`h264_nvenc`) và tự chuyển mượt sang CPU (`libx264`) nếu máy không có card rời.

---

## 🔐 Đăng nhập Threads / Facebook (Khuyên dùng)

- Mở **Cài đặt** trong Studio → bấm **Mở Chrome đăng nhập** để đăng nhập tài khoản Threads/Facebook của bạn.
- Phiên đăng nhập được lưu **cục bộ trên máy bạn** (`data/chrome_profile/`, đã chặn khỏi Git) giúp kéo đầy đủ bình luận và bài viết không bị giới hạn.

---

## 📋 Yêu cầu hệ thống

- **Windows 10 / 11** (64-bit)
- **Google Chrome** hoặc **Microsoft Edge**
- **Python 3.10 – 3.12** & **FFmpeg** *(tự động cài đặt bởi `CAI_DAT_LAN_DAU.bat`)*
