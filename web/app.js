const state = {
  presets: [],
  voices: [],
  niches: [],
  channels: [],
  euphemisms: [],
  abbreviations: [],
  selectedPostIds: new Set(),
  latestCrawlPostIds: new Set(),
  expandedCommentsPostId: null,
  queueFilter: "fresh",
  videoFilter: "all",
  selectedBackground: "",
  watermarkAvatar: "",
  watermarkStyle: "circle",
  autoMeme: true,
  autoSfx: true,
  bgmVolume: 0.38,
  savedSearchTopics: [],
  userEditedThresholds: false,
  activeProductProfile: null,
  activeProductFile: null,
  activeProductPreviewUrl: "",
  activeProductSelectedQueries: [],
  productMatchPosts: [],
  productScoreMap: {},
  assets: { backgrounds: [], bgm: [], sfx: [], memes: [], logos: [], outputs: [] },
  script: null,
};

const $ = (sel) => document.querySelector(sel);

function escapeHtml(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function imgProxyUrl(u) {
  if (!u) return "";
  if (u.startsWith("http://") || u.startsWith("https://")) {
    return "/api/proxy-image?url=" + encodeURIComponent(u);
  }
  return u;
}

function videoProxyUrl(u) {
  if (!u) return "";
  if (u.startsWith("http://") || u.startsWith("https://")) {
    return "/api/proxy-video?url=" + encodeURIComponent(u);
  }
  return u;
}

async function fetchJson(url, opts) {
  const res = await fetch(url, opts);
  if (!res.ok) {
    const txt = await res.text();
    throw new Error(txt || `HTTP ${res.status}`);
  }
  return res.json();
}

function switchTab(tabName) {
  document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabName));
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `tab-${tabName}`));
  if (tabName === "assets") {
    const activePane = document.querySelector(".asset-tab.active")?.dataset.atab || "memes";
    if (activePane === "memes" && typeof loadOnlineMemes === "function" && !_onlineMemeState.loadedOnce) {
      loadOnlineMemes();
    }
    if (activePane === "audio") {
      if (typeof loadOnlineBgm === "function" && !_onlineBgmState.loadedOnce) loadOnlineBgm();
      if (typeof loadOnlineSfx === "function" && !_onlineSfxState.loadedOnce) loadOnlineSfx();
    }
  }
}

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

// Collapsible Drawers & Modals
$("#btn-toggle-crawl-filters")?.addEventListener("click", () => $("#crawl-filters-drawer").classList.toggle("hidden"));
$("#btn-toggle-manual")?.addEventListener("click", () => $("#manual-drawer").classList.toggle("hidden"));
$("#btn-toggle-style-more")?.addEventListener("click", () => $("#style-more-drawer").classList.toggle("hidden"));
$("#btn-open-upload")?.addEventListener("click", () => $("#upload-modal").classList.remove("hidden"));
$("#btn-close-upload")?.addEventListener("click", () => $("#upload-modal").classList.add("hidden"));

document.querySelectorAll(".asset-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".asset-tab").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".asset-pane").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    $(`#asset-pane-${btn.dataset.atab}`).classList.add("active");
    if (btn.dataset.atab === "memes" && typeof loadOnlineMemes === "function" && !_onlineMemeState.loadedOnce) {
      loadOnlineMemes();
    }
    if (btn.dataset.atab === "audio") {
      if (typeof loadOnlineBgm === "function" && !_onlineBgmState.loadedOnce) loadOnlineBgm();
      if (typeof loadOnlineSfx === "function" && !_onlineSfxState.loadedOnce) loadOnlineSfx();
    }
  });
});

// ======================== INIT ========================
async function init() {
  const [presets, voices, assets, settings, niches, channels, euphRes, abbrRes] = await Promise.all([
    fetchJson("/api/presets"),
    fetchJson("/api/voices"),
    fetchJson("/api/assets"),
    fetchJson("/api/settings"),
    fetchJson("/api/crawler/niches"),
    fetchJson("/api/channels"),
    fetchJson("/api/euphemisms"),
    fetchJson("/api/abbreviations"),
  ]);
  state.presets = presets;
  state.voices = voices;
  state.assets = assets;
  state.niches = niches;
  state.channels = channels;
  state.euphemisms = euphRes.rules || [];
  state.abbreviations = abbrRes.rules || [];

  populateChannelsUI();
  renderEuphemismsUI();
  renderAbbreviationsUI();

  const selNiche = $("#crawl-niche");
  selNiche.innerHTML = niches.map((n) => `<option value="${n.id}">${n.name}</option>`).join("");
  const selQueueNiche = $("#queue-niche-filter");
  if (selQueueNiche) {
    selQueueNiche.innerHTML =
      `<option value="all">Tất cả chủ đề</option>` +
      niches.map((n) => `<option value="${n.id}">${escapeHtml(n.name)}</option>`).join("");
  }
  const syncNicheInputs = () => {
    const n = niches.find((x) => x.id === selNiche.value);
    if (n) {
      $("#crawl-min-likes").value = n.min_likes;
      $("#crawl-min-replies").value = n.min_replies;
      $("#crawl-vn-only").checked = !!n.vietnamese_only;
      if ($("#crawl-platform") && n.platform) {
        $("#crawl-platform").value = n.platform;
      }
      if ($("#crawl-allow-shopping")) {
        $("#crawl-allow-shopping").checked = !!n.allow_shopping;
      }
      if (n.default_moderation_mode) {
        $("#crawl-mod-mode").value = n.default_moderation_mode;
      }
      state.userEditedThresholds = false;
      updateCrawlSearchMetaUI();
    }
  };
  selNiche.addEventListener("change", syncNicheInputs);
  syncNicheInputs();

  // Load saved custom search topics from backend settings + localStorage fallback
  let localTopics = [];
  try {
    localTopics = JSON.parse(localStorage.getItem("threadshort_saved_topics") || "[]");
  } catch {}
  const serverTopics = Array.isArray(settings.saved_search_topics) ? settings.saved_search_topics : [];
  const mergedTopics = [];
  const seenTopics = new Set();
  [...serverTopics, ...localTopics].forEach((t) => {
    const clean = String(t || "").trim();
    if (clean && !seenTopics.has(clean.toLowerCase())) {
      seenTopics.add(clean.toLowerCase());
      mergedTopics.push(clean);
    }
  });
  state.savedSearchTopics = mergedTopics;
  renderQuickTrendChips();
  initUniversalSearchBar();
  initProductVisualSearch();

  const selMood = $("#sel-mood");
  selMood.innerHTML = presets.map((p) => `<option value="${p.id}">${p.name}</option>`).join("");
  selMood.addEventListener("change", async () => {
    const p = presets.find((x) => x.id === selMood.value);
    if (!p || !state.script) return;
    syncScriptMeta();
    $("#scrape-status").textContent = `✨ Đang chuyển form sang "${p.name}"...`;
    try {
      const converted = await fetchJson("/api/studio/convert-form", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ script: state.script, target_mood: p.id }),
      });
      loadScriptIntoUI(converted);
      $("#scrape-status").textContent = `✅ Đã đổi form video sang "${p.name}"!`;
    } catch (err) {
      state.script.mood = p.id;
      $("#sel-theme").value = p.default_theme;
      $("#sel-subtitle").value = p.default_subtitle_style;
      $("#sel-lang").value = p.default_language;
      syncScriptMeta();
      $("#scrape-status").textContent = "Đã đổi preset: " + p.name;
    }
  });

  populateAssetsUI();
  populateSettingsUI(settings);
  if (settings.default_watermark_avatar && !state.watermarkAvatar) {
    state.watermarkAvatar = settings.default_watermark_avatar;
  }
  if (settings.default_watermark_style && state.watermarkStyle === "circle") {
    state.watermarkStyle = settings.default_watermark_style;
  }
  state.autoMeme = settings.auto_meme !== false;
  state.autoSfx = settings.auto_sfx !== false;
  state.bgmVolume = typeof settings.default_bgm_volume === "number" ? settings.default_bgm_volume : 0.38;
  if ($("#chk-auto-meme")) $("#chk-auto-meme").checked = state.autoMeme;
  if ($("#chk-auto-sfx")) $("#chk-auto-sfx").checked = state.autoSfx;
  if ($("#rng-bgm-vol")) {
    const pct = Math.round(state.bgmVolume * 100);
    $("#rng-bgm-vol").value = String(pct);
    if ($("#lbl-bgm-vol")) $("#lbl-bgm-vol").textContent = `${pct}%`;
  }
  updateMemeModeBadge();
  updateLogoPreviewUI();

  await Promise.all([refreshCrawlerQueue(), refreshVideosInbox()]);
  await loadDemo("threads_funny");
}

// ======================== CUSTOM LOGO & WATERMARK ========================
function updateLogoPreviewUI() {
  const wrap = $("#logo-preview-wrap");
  const clearBtn = $("#btn-clear-logo");
  const selStyle = $("#sel-watermark-style");
  const strip = $("#studio-logo-strip");
  const sidebarIcon = $("#sidebar-brand-icon");

  const wmText = ($("#inp-watermark")?.value || "").trim();
  const avatar = state.watermarkAvatar || "";
  const style = state.watermarkStyle || "circle";

  if (selStyle) selStyle.value = style;
  if (clearBtn) clearBtn.classList.toggle("hidden", !avatar);

  if (wrap) {
    wrap.classList.remove("original", "none");
    if (style === "none") {
      wrap.classList.add("none");
      wrap.innerHTML = "🚫";
    } else {
      if (style === "original") wrap.classList.add("original");
      if (avatar) {
        wrap.innerHTML = `<img src="${escapeHtml(avatar)}" alt="Logo" />`;
      } else {
        wrap.textContent = (wmText || "T").slice(0, 1).toUpperCase();
      }
    }
  }

  if (sidebarIcon) {
    if (avatar && style !== "none") {
      sidebarIcon.innerHTML = `<img src="${escapeHtml(avatar)}" alt="Logo" />`;
    } else {
      sidebarIcon.textContent = "@";
    }
  }

  if (strip) {
    const logos = state.assets.logos || [];
    if (!logos.length) {
      strip.classList.add("hidden");
      strip.innerHTML = "";
    } else {
      strip.classList.remove("hidden");
      strip.innerHTML =
        `<span class="muted-xs" style="margin-right:2px;">Logo đã lưu:</span>` +
        logos
          .slice(0, 8)
          .map(
            (lg) =>
              `<button type="button" class="logo-chip ${avatar === lg.url ? "active" : ""}" data-pick-logo="${escapeHtml(lg.url)}" title="${escapeHtml(lg.name)}"><img src="${escapeHtml(lg.url)}" /></button>`
          )
          .join("");
      strip.querySelectorAll("[data-pick-logo]").forEach((btn) => {
        btn.addEventListener("click", () => {
          state.watermarkAvatar = btn.dataset.pickLogo || "";
          if (state.watermarkStyle === "none") state.watermarkStyle = "circle";
          if (state.script) {
            state.script.watermark_avatar = state.watermarkAvatar || null;
            state.script.watermark_style = state.watermarkStyle;
          }
          updateLogoPreviewUI();
          persistActiveChannelBranding();
        });
      });
    }
  }
}

async function persistActiveChannelBranding() {
  const activeName = $("#active-channel")?.value;
  const ch = state.channels.find((c) => c.name === activeName);
  const wmText = $("#inp-watermark")?.value ?? "";
  if (ch) {
    ch.watermark_text = wmText;
    ch.watermark_avatar = state.watermarkAvatar || "";
    ch.watermark_style = state.watermarkStyle || "circle";
    try {
      await fetchJson("/api/channels", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(ch),
      });
      populateChannelsListOnly();
    } catch (_) {}
  }
  try {
    await fetchJson("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        default_watermark_text: wmText,
        default_watermark_avatar: state.watermarkAvatar || "",
        default_watermark_style: state.watermarkStyle || "circle",
      }),
    });
  } catch (_) {}
}

let _pendingLogoChannelName = "";

$("#btn-upload-logo")?.addEventListener("click", () => {
  _pendingLogoChannelName = $("#active-channel")?.value || "";
  $("#inp-logo-file")?.click();
});

$("#inp-logo-file")?.addEventListener("change", async (ev) => {
  const file = ev.target.files?.[0];
  if (!file) return;
  const btn = $("#btn-upload-logo");
  const oldTxt = btn ? btn.textContent : "";
  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳ Đang tải...";
  }
  try {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("channel_name", _pendingLogoChannelName || $("#active-channel")?.value || "");
    const res = await fetchJson("/api/logos/upload", { method: "POST", body: fd });
    if (res.url) {
      state.watermarkAvatar = res.url;
      if (state.watermarkStyle === "none") state.watermarkStyle = "circle";
      if (state.script) {
        state.script.watermark_avatar = res.url;
        state.script.watermark_style = state.watermarkStyle;
      }
      state.assets = await fetchJson("/api/assets");
      state.channels = await fetchJson("/api/channels");
      populateChannelsListOnly();
      updateLogoPreviewUI();
      if ($("#scrape-status")) $("#scrape-status").textContent = "✅ Đã đổi ảnh Logo thành công! Logo mới sẽ tự áp dụng cho video xuất ra.";
      if ($("#settings-status")) $("#settings-status").textContent = "✅ Đã cập nhật ảnh Logo kênh!";
    }
  } catch (err) {
    if ($("#scrape-status")) $("#scrape-status").textContent = "Lỗi tải ảnh Logo: " + err.message;
  } finally {
    ev.target.value = "";
    if (btn) {
      btn.disabled = false;
      btn.textContent = oldTxt || "📤 Đổi ảnh Logo";
    }
  }
});

$("#btn-clear-logo")?.addEventListener("click", () => {
  state.watermarkAvatar = "";
  if (state.script) state.script.watermark_avatar = null;
  updateLogoPreviewUI();
  persistActiveChannelBranding();
  if ($("#scrape-status")) $("#scrape-status").textContent = "↺ Đã bỏ ảnh Logo riêng, quay về chữ cái mặc định.";
});

$("#sel-watermark-style")?.addEventListener("change", (ev) => {
  state.watermarkStyle = ev.target.value || "circle";
  if (state.script) state.script.watermark_style = state.watermarkStyle;
  updateLogoPreviewUI();
  persistActiveChannelBranding();
});

let _wmSaveTimer = null;
$("#inp-watermark")?.addEventListener("input", () => {
  if (state.script) state.script.watermark_text = $("#inp-watermark").value;
  updateLogoPreviewUI();
  clearTimeout(_wmSaveTimer);
  _wmSaveTimer = setTimeout(persistActiveChannelBranding, 600);
});

window.changeChannelLogo = function (channelName) {
  _pendingLogoChannelName = channelName || "";
  $("#inp-logo-file")?.click();
};

// ======================== CHANNELS ========================
function populateChannelsListOnly() {
  const list = $("#channels-list");
  if (!list) return;
  list.innerHTML = state.channels
    .map((c) => {
      const logoHtml = c.watermark_avatar
        ? `<img class="ch-logo-mini" src="${escapeHtml(c.watermark_avatar)}" />`
        : `<span class="ch-logo-mini">${escapeHtml((c.watermark_text || c.name || "T").slice(0, 1).toUpperCase())}</span>`;
      return `
      <div class="channel-row">
        <div style="display:flex;align-items:center;gap:9px;">
          ${logoHtml}
          <div>
            <strong>${escapeHtml(c.name)}</strong>
            <div class="muted-xs">${escapeHtml(c.default_mood)} · ${escapeHtml(c.default_theme)} · Duyệt: ${escapeHtml(c.moderation_mode)}</div>
          </div>
        </div>
        <div style="display:flex;gap:6px;">
          <button class="btn ghost small" onclick="changeChannelLogo('${escapeHtml(c.name).replaceAll("'", "\\'")}')">🖼️ Logo</button>
          <button class="btn danger small" onclick="deleteChannelById(${c.id})">Xóa</button>
        </div>
      </div>`;
    })
    .join("");
}

function populateChannelsUI() {
  const sel = $("#active-channel");
  sel.innerHTML = state.channels.map((c) => `<option value="${escapeHtml(c.name)}">📺 ${escapeHtml(c.name)}</option>`).join("");
  sel.onchange = () => applyChannelProfile(sel.value);
  if (state.channels.length) applyChannelProfile(sel.value);
  populateChannelsListOnly();
}

function applyChannelProfile(name) {
  const ch = state.channels.find((c) => c.name === name);
  if (!ch) return;
  $("#inp-watermark").value = ch.watermark_text !== undefined ? ch.watermark_text : ch.name;
  state.watermarkAvatar = ch.watermark_avatar || "";
  state.watermarkStyle = ch.watermark_style || "circle";
  $("#sel-mood").value = ch.default_mood;
  $("#sel-theme").value = ch.default_theme;
  $("#sel-subtitle").value = ch.subtitle_style;
  $("#crawl-mod-mode").value = ch.moderation_mode || "strict";
  if (state.script) {
    state.script.watermark_text = $("#inp-watermark").value;
    state.script.watermark_avatar = state.watermarkAvatar || null;
    state.script.watermark_style = state.watermarkStyle;
  }
  updateLogoPreviewUI();
}

window.deleteChannelById = async function (id) {
  await fetchJson(`/api/channels/${id}`, { method: "DELETE" });
  state.channels = await fetchJson("/api/channels");
  populateChannelsUI();
};

$("#btn-add-channel")?.addEventListener("click", async () => {
  const name = $("#ch-name").value.trim();
  if (!name) return;
  await fetchJson("/api/channels", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name,
      watermark_text: name,
      default_mood: $("#ch-mood").value,
      default_theme: $("#ch-theme").value,
      moderation_mode: $("#ch-mod").value,
    }),
  });
  $("#ch-name").value = "";
  state.channels = await fetchJson("/api/channels");
  populateChannelsUI();
  $("#settings-status").textContent = `Đã lưu kênh "${name}"`;
});

const SEASONAL_SHOPPING_CHIPS = [
  { label: "🎄 Đồ Giáng Sinh", kw: "đồ giáng sinh", niche: "seasonal_noel_vn", platform: "threads", shopping: true, minLikes: 15, minReplies: 3 },
  { label: "🎁 Đổi quà Noel", kw: "quà noel, đổi quà noel", niche: "seasonal_noel_vn", platform: "threads", shopping: true, minLikes: 15, minReplies: 3 },
  { label: "🌲 Cây thông / Decor Noel", kw: "cây thông mini, decor noel", niche: "seasonal_noel_vn", platform: "threads", shopping: true, minLikes: 10, minReplies: 3 },
  { label: "🧧 Đồ Tết / Áo dài", kw: "đồ tết, áo dài tết", niche: "seasonal_tet_vn", platform: "threads", shopping: true, minLikes: 15, minReplies: 3 },
  { label: "🏮 Sắm Tết / Decor Tết", kw: "sắm tết, decor tết", niche: "seasonal_tet_vn", platform: "threads", shopping: true, minLikes: 15, minReplies: 3 },
  { label: "🏠 Decor phòng", kw: "decor phòng", niche: "shopping_review_vn", platform: "threads", shopping: true, minLikes: 15, minReplies: 3 },
  { label: "📦 Review đồ hay ho", kw: "review đồ, món đồ đáng mua", niche: "shopping_review_vn", platform: "threads", shopping: true, minLikes: 15, minReplies: 3 },
  { label: "💝 Quà Valentine / 8-3", kw: "quà valentine, quà 8/3", niche: "shopping_review_vn", platform: "threads", shopping: true, minLikes: 10, minReplies: 3 },
];

const QUICK_TRENDS = [
  { label: "🏆 Topic Kể chuyện", kw: "topic kể chuyện", niche: "topic_confession_vn" },
  { label: "🔥 Rage Bait / Tranh cãi", kw: "rage bait", niche: "ragebait_trend_vn" },
  { label: "🤣 Hài nhảm / Vô tri", kw: "hài nhảm", niche: "absurd_funny_vn" },
  { label: "💔 NYC / Hôn nhân", kw: "tình yêu / hôn nhân", niche: "drama_vn" },
  { label: "💸 Đi làm / Lương", kw: "đời sống / lương", niche: "ragebait_trend_vn" },
  { label: "❓ Hỏi ngu / Khịa", kw: "hỏi ngu", niche: "absurd_funny_vn" },
  { label: "⚡ Bảng tin For You", kw: "for you", niche: "threads_foryou_vn" },
];

const _SHOPPING_KW_RE =
  /(giáng\s*sinh|noel|christmas|xmas|cây\s*thông|đồ\s*tết|sắm\s*tết|quà\s*tết|áo\s*dài|lì\s*xì|valentine|8\/3|20\/10|20\/11|trung\s*thu|halloween|quà|đổi\s*quà|decor|trang\s*trí|đèn\s*ngủ|nến\s*thơm|gấu\s*bông|móc\s*khóa|review|đáng\s*mua|săn\s*đồ|mua\s*đồ|mỹ\s*phẩm|skincare|son|nước\s*hoa|phụ\s*kiện|túi\s*xách|giày|áo\s*len|áo\s*khoác|ốp\s*điện\s*thoại|shop|xốp|đồ\s*chơi|bánh\s*kẹo)/i;

function updateCrawlSearchMetaUI() {
  const likesVal = parseInt($("#crawl-min-likes")?.value || "10", 10);
  const repliesVal = parseInt($("#crawl-min-replies")?.value || "3", 10);
  const badge = $("#crawl-threshold-badge");
  if (badge) badge.textContent = `♥ ≥ ${Number.isNaN(likesVal) ? 0 : likesVal} · 💬 ≥ ${Number.isNaN(repliesVal) ? 0 : repliesVal}`;
  const shopCb = $("#crawl-allow-shopping");
  const shopLbl = $("#lbl-shopping-mode");
  if (shopCb && shopLbl) shopLbl.classList.toggle("is-on", !!shopCb.checked);
  const input = $("#crawl-queries");
  const clearBtn = $("#btn-clear-search");
  if (input && clearBtn) clearBtn.classList.toggle("hidden", !input.value.trim());
}

function syncAllTopicChipStates() {
  const input = $("#crawl-queries");
  if (!input) return;
  const fullVal = input.value.trim().toLowerCase();
  const curParts = fullVal.split(",").map((s) => s.trim()).filter(Boolean);
  document.querySelectorAll("#seasonal-chips .trend-chip, #trend-chips .trend-chip, #saved-topic-chips .trend-chip").forEach((c) => {
    const kw = (c.dataset.kw || "").trim().toLowerCase();
    const active = kw && (fullVal === kw || curParts.includes(kw));
    c.classList.toggle("active", !!active);
  });
}

async function persistSavedSearchTopics() {
  try {
    localStorage.setItem("threadshort_saved_topics", JSON.stringify(state.savedSearchTopics));
  } catch {}
  try {
    await fetchJson("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ saved_search_topics: state.savedSearchTopics }),
    });
  } catch {}
}

function renderSavedTopicChips() {
  const row = $("#saved-topics-row");
  const wrap = $("#saved-topic-chips");
  const input = $("#crawl-queries");
  if (!row || !wrap || !input) return;

  if (!state.savedSearchTopics.length) {
    row.classList.add("hidden");
    wrap.innerHTML = "";
    return;
  }
  row.classList.remove("hidden");
  wrap.innerHTML = "";
  state.savedSearchTopics.forEach((kw) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "trend-chip saved";
    chip.dataset.kw = kw;
    chip.title = `Bấm để nạp từ khóa "${kw}" vào thanh tìm kiếm`;
    chip.innerHTML = `<span>⭐ ${escapeHtml(kw)}</span><span class="chip-del" title="Xóa chủ đề đã lưu">×</span>`;
    chip.addEventListener("click", (ev) => {
      if (ev.target.classList.contains("chip-del")) {
        ev.stopPropagation();
        state.savedSearchTopics = state.savedSearchTopics.filter((x) => x.toLowerCase() !== kw.toLowerCase());
        renderSavedTopicChips();
        persistSavedSearchTopics();
        return;
      }
      input.value = kw;
      const isShop = _SHOPPING_KW_RE.test(kw);
      if ($("#crawl-allow-shopping")) $("#crawl-allow-shopping").checked = isShop;
      const selNiche = $("#crawl-niche");
      if (selNiche && selNiche.querySelector('option[value="custom_search_vn"]')) {
        selNiche.value = "custom_search_vn";
      }
      if (!state.userEditedThresholds) {
        $("#crawl-min-likes").value = 10;
        $("#crawl-min-replies").value = 3;
      }
      $("#crawl-mod-mode").value = "euphemism";
      updateCrawlSearchMetaUI();
      syncAllTopicChipStates();
      input.focus();
    });
    wrap.appendChild(chip);
  });
  syncAllTopicChipStates();
}

function renderQuickTrendChips() {
  const seasonalWrap = $("#seasonal-chips");
  const trendWrap = $("#trend-chips");
  const input = $("#crawl-queries");
  if (!input) return;

  if (seasonalWrap) {
    seasonalWrap.innerHTML = "";
    SEASONAL_SHOPPING_CHIPS.forEach((item) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "trend-chip seasonal";
      btn.dataset.kw = item.kw;
      btn.textContent = item.label;
      btn.title = `Săn bài hỏi mua / review / topic thật về "${item.kw}"`;
      btn.addEventListener("click", () => {
        if (input.value.trim().toLowerCase() === item.kw.toLowerCase()) {
          input.value = "";
        } else {
          input.value = item.kw;
          const selNiche = $("#crawl-niche");
          if (selNiche && item.niche && selNiche.querySelector(`option[value="${item.niche}"]`)) {
            selNiche.value = item.niche;
          }
          if ($("#crawl-platform") && item.platform) $("#crawl-platform").value = item.platform;
          if ($("#crawl-allow-shopping")) $("#crawl-allow-shopping").checked = true;
          if (!state.userEditedThresholds) {
            $("#crawl-min-likes").value = item.minLikes ?? 15;
            $("#crawl-min-replies").value = item.minReplies ?? 3;
          }
          $("#crawl-mod-mode").value = "euphemism";
        }
        updateCrawlSearchMetaUI();
        syncAllTopicChipStates();
      });
      seasonalWrap.appendChild(btn);
    });
  }

  if (trendWrap) {
    trendWrap.innerHTML = "";
    QUICK_TRENDS.forEach((item) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "trend-chip";
      btn.dataset.kw = item.kw;
      btn.textContent = item.label;
      btn.title = `Tự động mở rộng từ khóa "${item.kw}" thành loạt chủ đề VN thật trên Threads`;
      btn.addEventListener("click", () => {
        const items = input.value.split(",").map((s) => s.trim()).filter(Boolean);
        const existsIdx = items.findIndex((x) => x.toLowerCase() === item.kw.toLowerCase());
        if (existsIdx >= 0) {
          items.splice(existsIdx, 1);
        } else {
          items.push(item.kw);
          const selNiche = $("#crawl-niche");
          if (selNiche && item.niche && selNiche.querySelector(`option[value="${item.niche}"]`)) {
            selNiche.value = item.niche;
            selNiche.dispatchEvent(new Event("change"));
          }
          $("#crawl-mod-mode").value = "euphemism";
        }
        input.value = items.join(", ");
        updateCrawlSearchMetaUI();
        syncAllTopicChipStates();
      });
      trendWrap.appendChild(btn);
    });
  }

  renderSavedTopicChips();
  updateCrawlSearchMetaUI();
  syncAllTopicChipStates();
}

function initUniversalSearchBar() {
  const input = $("#crawl-queries");
  const clearBtn = $("#btn-clear-search");
  const saveBtn = $("#btn-save-topic");
  const shopCb = $("#crawl-allow-shopping");
  const likesIn = $("#crawl-min-likes");
  const repliesIn = $("#crawl-min-replies");

  input?.addEventListener("input", () => {
    const val = input.value.trim();
    if (val) {
      if (_SHOPPING_KW_RE.test(val) && shopCb) {
        shopCb.checked = true;
      }
      // If user types a custom topic while a super-strict preset (e.g. 150 likes / 40 replies) is selected,
      // auto-switch to universal custom search thresholds so custom topics never come back empty!
      const selNiche = $("#crawl-niche");
      if (!state.userEditedThresholds && selNiche) {
        const curNiche = state.niches.find((n) => n.id === selNiche.value);
        if (curNiche && (curNiche.min_likes >= 40 || curNiche.min_replies >= 10)) {
          if (selNiche.querySelector('option[value="custom_search_vn"]')) {
            selNiche.value = "custom_search_vn";
          }
          if (likesIn) likesIn.value = 10;
          if (repliesIn) repliesIn.value = 3;
        }
      }
    }
    updateCrawlSearchMetaUI();
    syncAllTopicChipStates();
  });

  input?.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      $("#btn-start-crawl")?.click();
    }
  });

  clearBtn?.addEventListener("click", () => {
    if (input) {
      input.value = "";
      input.focus();
    }
    updateCrawlSearchMetaUI();
    syncAllTopicChipStates();
  });

  saveBtn?.addEventListener("click", async () => {
    const val = (input?.value || "").trim();
    if (!val) {
      input?.focus();
      const orig = saveBtn.textContent;
      saveBtn.textContent = "Gõ từ khóa trước!";
      setTimeout(() => {
        saveBtn.textContent = orig;
      }, 1400);
      return;
    }
    if (!state.savedSearchTopics.some((x) => x.toLowerCase() === val.toLowerCase())) {
      state.savedSearchTopics.unshift(val);
      if (state.savedSearchTopics.length > 20) state.savedSearchTopics = state.savedSearchTopics.slice(0, 20);
      renderSavedTopicChips();
      await persistSavedSearchTopics();
    }
    const orig = saveBtn.textContent;
    saveBtn.textContent = "✅ Đã lưu!";
    setTimeout(() => {
      saveBtn.textContent = orig;
    }, 1400);
  });

  shopCb?.addEventListener("change", updateCrawlSearchMetaUI);
  likesIn?.addEventListener("input", () => {
    state.userEditedThresholds = true;
    updateCrawlSearchMetaUI();
  });
  repliesIn?.addEventListener("input", () => {
    state.userEditedThresholds = true;
    updateCrawlSearchMetaUI();
  });
  $("#crawl-platform")?.addEventListener("change", () => {
    const plat = $("#crawl-platform").value;
    if (plat === "x" && $("#crawl-vn-only")) $("#crawl-vn-only").checked = false;
    else if (plat === "threads" && $("#crawl-vn-only")) $("#crawl-vn-only").checked = true;
  });
}

// ======================== VISUAL PRODUCT SEARCH (PHOTO / CAMERA / PASTE / DRAG-DROP) ========================
let _cameraStream = null;
let _cameraFacingMode = "environment";

function stopProductCamera() {
  if (_cameraStream) {
    _cameraStream.getTracks().forEach((t) => {
      try {
        t.stop();
      } catch {}
    });
    _cameraStream = null;
  }
  const vid = $("#camera-video");
  if (vid) vid.srcObject = null;
}

function closeCameraModal() {
  stopProductCamera();
  $("#camera-modal")?.classList.add("hidden");
}

async function openProductCameraModal() {
  const modal = $("#camera-modal");
  const vid = $("#camera-video");
  const errBox = $("#camera-error");
  const snapBtn = $("#btn-camera-snap");
  if (!modal || !vid) return;

  modal.classList.remove("hidden");
  errBox?.classList.add("hidden");
  vid.classList.remove("hidden");
  if (snapBtn) snapBtn.disabled = false;

  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    vid.classList.add("hidden");
    if (errBox) {
      errBox.textContent = "Trình duyệt chưa hỗ trợ mở Camera trực tiếp. Bro bấm 'Chọn ảnh từ máy thay thế' hoặc nhấn Ctrl+V để dán ảnh sản phẩm nhé!";
      errBox.classList.remove("hidden");
    }
    if (snapBtn) snapBtn.disabled = true;
    return;
  }

  stopProductCamera();
  try {
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: _cameraFacingMode }, width: { ideal: 1280 }, height: { ideal: 960 } },
        audio: false,
      });
    } catch {
      stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
    }
    _cameraStream = stream;
    vid.srcObject = stream;
    await vid.play().catch(() => {});
    try {
      const devices = await navigator.mediaDevices.enumerateDevices();
      const cams = devices.filter((d) => d.kind === "videoinput");
      $("#btn-camera-switch")?.classList.toggle("hidden", cams.length < 2);
    } catch {}
  } catch (err) {
    vid.classList.add("hidden");
    if (errBox) {
      errBox.innerHTML =
        `Không tìm thấy hoặc chưa cấp quyền Camera (${escapeHtml(err.message || err.name)}).<br/>` +
        `Bro có thể cắm webcam, cấp quyền Camera ở thanh địa chỉ, hoặc bấm <strong>🖼️ Chọn ảnh từ máy thay thế</strong>!`;
      errBox.classList.remove("hidden");
    }
    if (snapBtn) snapBtn.disabled = true;
  }
}

function syncProductQueriesToSearchBar() {
  const input = $("#crawl-queries");
  if (!input) return;
  input.value = state.activeProductSelectedQueries.join(", ");
  if (state.activeProductProfile) {
    state.activeProductProfile.search_queries = [...state.activeProductSelectedQueries];
  }
  if ($("#crawl-allow-shopping")) $("#crawl-allow-shopping").checked = true;
  const selNiche = $("#crawl-niche");
  if (selNiche && selNiche.querySelector('option[value="custom_search_vn"]')) {
    selNiche.value = "custom_search_vn";
  }
  if (!state.userEditedThresholds) {
    if ($("#crawl-min-likes")) $("#crawl-min-likes").value = 10;
    if ($("#crawl-min-replies")) $("#crawl-min-replies").value = 3;
  }
  updateCrawlSearchMetaUI();
  syncAllTopicChipStates();
}

function renderProductMatchPanel(profile) {
  const panel = $("#product-match-panel");
  if (!panel || !profile) return;
  panel.classList.remove("hidden");

  $("#pm-name").textContent = profile.product_name || "Sản phẩm";
  const engineLabel =
    profile.engine === "gemini_vision"
      ? "Gemini AI"
      : profile.engine === "openai_vision"
      ? "Vision AI"
      : "SigLIP AI";
  const confEl = $("#pm-conf-pill");
  if (confEl) {
    confEl.textContent = `${engineLabel} · ${profile.confidence || 85}%`;
    confEl.classList.remove("hidden");
  }
  const occEl = $("#pm-occasion-pill");
  if (occEl) {
    occEl.textContent = `🏷️ ${profile.occasion || profile.category || "Sản phẩm"}`;
    occEl.classList.remove("hidden");
  }
  $("#pm-status").textContent = `Danh mục: ${profile.category || "Đồ bán hàng"} · Bấm "🎯 Săn bài mới khớp SP này" để quét Threads/FB/YT ngay!`;

  const ocrEl = $("#pm-ocr-line");
  if (ocrEl) {
    if (profile.ocr_text) {
      ocrEl.innerHTML = `📝 <strong>Chữ trên bao bì/nhãn:</strong> ${escapeHtml(profile.ocr_text)}`;
      ocrEl.classList.remove("hidden");
    } else {
      ocrEl.classList.add("hidden");
    }
  }

  // Alternative top-2/3 visual matches so user can switch with 1 click if needed
  const altsEl = $("#pm-alts-row");
  if (altsEl) {
    const alts = (profile.alternatives || []).slice(1);
    if (alts.length) {
      altsEl.innerHTML = `<span>Hoặc gần giống:</span>`;
      alts.forEach((alt) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "pm-alt-btn";
        b.textContent = alt.name_vi;
        b.title = "Bấm nếu món đồ của bro giống loại này hơn";
        b.addEventListener("click", () => {
          profile.product_name = alt.name_vi;
          profile.search_queries = [...(alt.queries || [])];
          profile.match_terms = Array.from(new Set([...(alt.queries || []), ...(profile.match_terms || [])]));
          state.activeProductSelectedQueries = [...profile.search_queries];
          renderProductMatchPanel(profile);
          syncProductQueriesToSearchBar();
        });
        altsEl.appendChild(b);
      });
      altsEl.classList.remove("hidden");
    } else {
      altsEl.classList.add("hidden");
    }
  }

  // Toggleable matched search query chips
  const qWrap = $("#pm-query-chips");
  if (qWrap) {
    qWrap.innerHTML = "";
    const allQs = profile.search_queries || [];
    allQs.forEach((kw) => {
      const chip = document.createElement("button");
      chip.type = "button";
      const isOn = state.activeProductSelectedQueries.some((x) => x.toLowerCase() === kw.toLowerCase());
      chip.className = `trend-chip seasonal${isOn ? " active" : ""}`;
      chip.textContent = `${isOn ? "✓ " : "+ "}${kw}`;
      chip.addEventListener("click", () => {
        const idx = state.activeProductSelectedQueries.findIndex((x) => x.toLowerCase() === kw.toLowerCase());
        if (idx >= 0) {
          if (state.activeProductSelectedQueries.length > 1) {
            state.activeProductSelectedQueries.splice(idx, 1);
          }
        } else {
          state.activeProductSelectedQueries.push(kw);
        }
        renderProductMatchPanel(profile);
        syncProductQueriesToSearchBar();
      });
      qWrap.appendChild(chip);
    });
  }

  // Selling / content angles
  const angEl = $("#pm-angles");
  if (angEl) {
    const angles = profile.content_angles || [];
    if (angles.length) {
      angEl.innerHTML = `💡 <strong>Gợi ý lồng bán hàng:</strong> ${angles.map((a) => escapeHtml(a)).join(" · ")}`;
      angEl.classList.remove("hidden");
    } else {
      angEl.classList.add("hidden");
    }
  }

  const exCnt = $("#pm-existing-cnt");
  if (exCnt) exCnt.textContent = profile.existing_matches_count ?? 0;
}

async function analyzeUploadedProductFile(file, hint = "") {
  if (!file) return;
  state.activeProductFile = file;
  if (state.activeProductPreviewUrl) {
    try {
      URL.revokeObjectURL(state.activeProductPreviewUrl);
    } catch {}
  }
  state.activeProductPreviewUrl = URL.createObjectURL(file);

  const panel = $("#product-match-panel");
  if (panel) panel.classList.remove("hidden");
  if ($("#pm-thumb")) $("#pm-thumb").src = state.activeProductPreviewUrl;
  $("#pm-name").textContent = "⏳ Đang nhận diện sản phẩm bằng AI...";
  $("#pm-conf-pill")?.classList.add("hidden");
  $("#pm-occasion-pill")?.classList.add("hidden");
  $("#pm-ocr-line")?.classList.add("hidden");
  $("#pm-alts-row")?.classList.add("hidden");
  $("#pm-angles")?.classList.add("hidden");
  if ($("#pm-query-chips")) $("#pm-query-chips").innerHTML = "";
  $("#pm-status").textContent = "Đang phân tích hình ảnh sản phẩm & tạo từ khóa khớp (lần đầu tiên có thể mất vài giây)...";

  try {
    const fd = new FormData();
    fd.append("image", file, file.name || "product.jpg");
    fd.append("hint", hint || ($("#pm-hint")?.value || "").trim());

    const res = await fetchJson("/api/vision/analyze-product", {
      method: "POST",
      body: fd,
    });
    state.activeProductProfile = res;
    state.activeProductSelectedQueries = [...(res.search_queries || [])];
    renderProductMatchPanel(res);
    syncProductQueriesToSearchBar();
  } catch (err) {
    $("#pm-name").textContent = "⚠️ Không nhận diện được ảnh";
    $("#pm-status").textContent = "Lỗi: " + err.message;
  }
}

async function matchExistingPostsForActiveProduct() {
  if (!state.activeProductProfile) return;
  const btn = $("#btn-pm-match-local");
  if (btn) btn.disabled = true;
  try {
    const res = await fetchJson("/api/crawler/match-product", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        product_profile: state.activeProductProfile,
        limit: 40,
        min_score: 24,
      }),
    });
    state.productMatchPosts = res.posts || [];
    state.productScoreMap = {};
    state.productMatchPosts.forEach((p) => {
      state.productScoreMap[String(p.id)] = {
        score: p.product_match_score || 0,
        reasons: p.product_match_reasons || [],
      };
    });
    const pmBtn = document.querySelector('[data-filter="product_match"]');
    if (pmBtn) {
      $("#pm-filter-count").textContent = state.productMatchPosts.length;
      pmBtn.classList.remove("hidden");
    }
    activateQueueFilterTab("product_match");
    await refreshCrawlerQueue();
  } catch (err) {
    $("#pm-status").textContent = "Lỗi lọc kho: " + err.message;
  } finally {
    if (btn) btn.disabled = false;
  }
}

function initProductVisualSearch() {
  const fileInp = $("#inp-product-photo");
  const photoBtn = $("#btn-product-photo");
  const camBtn = $("#btn-product-camera");
  const hub = $("#search-hub-surface");

  photoBtn?.addEventListener("click", () => fileInp?.click());
  $("#btn-pm-change")?.addEventListener("click", () => fileInp?.click());
  camBtn?.addEventListener("click", openProductCameraModal);
  $("#btn-pm-retake")?.addEventListener("click", openProductCameraModal);

  fileInp?.addEventListener("change", () => {
    const f = fileInp.files?.[0];
    if (f) analyzeUploadedProductFile(f);
    fileInp.value = "";
  });

  // Camera modal buttons
  $("#btn-close-camera")?.addEventListener("click", closeCameraModal);
  $("#btn-camera-fallback-file")?.addEventListener("click", () => {
    closeCameraModal();
    fileInp?.click();
  });
  $("#btn-camera-switch")?.addEventListener("click", () => {
    _cameraFacingMode = _cameraFacingMode === "environment" ? "user" : "environment";
    openProductCameraModal();
  });
  $("#btn-camera-snap")?.addEventListener("click", () => {
    const vid = $("#camera-video");
    const cvs = $("#camera-canvas");
    if (!vid || !cvs || !vid.videoWidth) return;
    cvs.width = vid.videoWidth;
    cvs.height = vid.videoHeight;
    const ctx2d = cvs.getContext("2d");
    ctx2d.drawImage(vid, 0, 0, cvs.width, cvs.height);
    cvs.toBlob(
      (blob) => {
        if (!blob) return;
        const captured = new File([blob], "camera_product.jpg", { type: "image/jpeg" });
        closeCameraModal();
        analyzeUploadedProductFile(captured);
      },
      "image/jpeg",
      0.9
    );
  });

  // Product match card actions
  $("#btn-pm-close")?.addEventListener("click", () => {
    $("#product-match-panel")?.classList.add("hidden");
    state.activeProductProfile = null;
    state.activeProductFile = null;
    state.activeProductSelectedQueries = [];
    if ($("#pm-hint")) $("#pm-hint").value = "";
  });
  $("#btn-pm-reanalyze")?.addEventListener("click", () => {
    if (state.activeProductFile) {
      analyzeUploadedProductFile(state.activeProductFile, ($("#pm-hint")?.value || "").trim());
    }
  });
  $("#pm-hint")?.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      $("#btn-pm-reanalyze")?.click();
    }
  });
  $("#btn-pm-match-local")?.addEventListener("click", matchExistingPostsForActiveProduct);
  $("#btn-pm-crawl")?.addEventListener("click", () => {
    syncProductQueriesToSearchBar();
    $("#btn-start-crawl")?.click();
  });

  // Drag-and-drop any product image directly onto the Search Hub!
  if (hub) {
    ["dragenter", "dragover"].forEach((evt) => {
      hub.addEventListener(evt, (ev) => {
        if (ev.dataTransfer?.types?.includes("Files")) {
          ev.preventDefault();
          hub.classList.add("is-dragover");
        }
      });
    });
    ["dragleave", "drop"].forEach((evt) => {
      hub.addEventListener(evt, () => hub.classList.remove("is-dragover"));
    });
    hub.addEventListener("drop", (ev) => {
      const f = Array.from(ev.dataTransfer?.files || []).find((x) => x.type.startsWith("image/"));
      if (f) {
        ev.preventDefault();
        analyzeUploadedProductFile(f);
      }
    });
  }

  // Ctrl+V paste product image anywhere while on Tab 1!
  document.addEventListener("paste", (ev) => {
    if (!$("#tab-crawl")?.classList.contains("active")) return;
    const items = Array.from(ev.clipboardData?.items || []);
    const imgItem = items.find((it) => it.type.startsWith("image/"));
    if (imgItem) {
      const f = imgItem.getAsFile();
      if (f) {
        ev.preventDefault();
        analyzeUploadedProductFile(f);
      }
    }
  });
}

// ======================== CRAWL QUEUE ========================
function formatRelativeCrawlTime(isoStr) {
  if (!isoStr) return "";
  const ms = Date.parse(isoStr);
  if (Number.isNaN(ms)) return "";
  const diffMin = Math.floor((Date.now() - ms) / 60000);
  if (diffMin < 1) return "Vừa cào";
  if (diffMin < 60) return `${diffMin} phút trước`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr} giờ trước`;
  const d = new Date(ms);
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getDate())}/${pad(d.getMonth() + 1)} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function isRecentlyCrawled(isoStr, minutes = 15) {
  if (!isoStr) return false;
  const ms = Date.parse(isoStr);
  return !Number.isNaN(ms) && (Date.now() - ms) <= minutes * 60000;
}

function nicheShortLabel(nicheId) {
  const n = state.niches.find((x) => x.id === nicheId);
  if (!n) return nicheId || "";
  return n.name.split("/")[0].trim();
}

function activateQueueFilterTab(filterName) {
  state.queueFilter = filterName;
  document.querySelectorAll(".queue-filter").forEach((b) => b.classList.toggle("active", b.dataset.filter === filterName));
}

const HARD_SPAM_FLAGS = new Set([
  "gambling_scam",
  "violence_selfharm",
  "illegal_finance",
  "spam_promo",
  "external_link",
  "phone_pii",
]);

function isHardSpamComment(c) {
  return (c.moderation_flags || []).some((f) => HARD_SPAM_FLAGS.has(f));
}

function commentStatusPill(c, isSpam) {
  const flags = c.moderation_flags || [];
  if (isSpam) return `<span class="pill bad">🚫 Spam</span>`;
  if (flags.includes("euphemism_applied")) return `<span class="pill warn">🎭 Đã nói lái</span>`;
  if (
    c.moderation_status === "needs_review" ||
    flags.includes("adult_nsfw") ||
    flags.includes("profanity_soft")
  ) {
    return `<span class="pill debate">🔥 Gắt/18+</span>`;
  }
  if (c.moderation_status === "rejected") return `<span class="pill warn">⚠️ Bị lọc cũ</span>`;
  return `<span class="pill safe">✅ OK</span>`;
}

async function refreshCrawlerQueue() {
  const stats = await fetchJson("/api/crawler/stats");
  const q = stats.queue || {};
  $("#kpi-total").textContent = q.total ?? 0;
  $("#kpi-approved").textContent = q.approved ?? 0;
  $("#kpi-review").textContent = q.needs_review ?? 0;
  $("#kpi-rejected").textContent = q.rejected ?? 0;
  $("#kpi-used").textContent = q.used ?? 0;
  $("#nav-pill-crawl").textContent = (q.approved ?? 0) + (q.needs_review ?? 0);

  let modParam = "all";
  let revParam = "all";
  let idsParam = "";

  if (state.queueFilter === "fresh") revParam = "fresh";
  else if (state.queueFilter === "needs_review") modParam = "needs_review";
  else if (state.queueFilter === "rejected") modParam = "rejected";
  else if (state.queueFilter === "used") revParam = "used";
  else if (state.queueFilter === "latest") {
    if (!state.latestCrawlPostIds.size) {
      $("#queue-list").innerHTML = `<div class="surface muted-xs" style="text-align:center;padding:28px;">Chưa có đợt quét mới nào trong phiên này.</div>`;
      return;
    }
    idsParam = Array.from(state.latestCrawlPostIds).join(",");
  }

  let posts = [];
  if (state.queueFilter === "product_match") {
    posts = [...(state.productMatchPosts || [])];
  } else {
    const sortBy = $("#queue-sort")?.value || "newest";
    const nicheFilter = $("#queue-niche-filter")?.value || "all";
    const qSearch = ($("#queue-search")?.value || "").trim();
    const qs = new URLSearchParams({
      moderation_status: modParam,
      review_state: revParam,
      niche_id: nicheFilter,
      sort_by: sortBy,
      limit: "60",
    });
    if (idsParam) qs.set("ids", idsParam);
    if (qSearch) qs.set("q", qSearch);

    posts = await fetchJson(`/api/crawler/posts?${qs.toString()}`);
    if (state.queueFilter === "latest" && Object.keys(state.productScoreMap || {}).length) {
      posts.sort((a, b) => {
        const sa = state.productScoreMap[String(a.id)]?.score || 0;
        const sb = state.productScoreMap[String(b.id)]?.score || 0;
        if (sb !== sa) return sb - sa;
        return (b.viral_score || 0) - (a.viral_score || 0);
      });
    }
  }

  const list = $("#queue-list");
  list.innerHTML = "";
  if (!posts.length) {
    list.innerHTML =
      state.queueFilter === "product_match"
        ? `<div class="surface muted-xs" style="text-align:center;padding:28px;">Chưa có bài khớp sản phẩm trong kho cũ. Bấm <strong>🎯 Săn bài mới khớp SP này</strong> để cào bài thật từ mạng xã hội ngay!</div>`
        : `<div class="surface muted-xs" style="text-align:center;padding:28px;">Không có bài nào trong mục này. Bấm <strong>🔍 Săn bài ngay</strong> hoặc chuyển tab <strong>Tất cả</strong>!</div>`;
    return;
  }

  posts.forEach((p) => {
    const pmInfo = state.productScoreMap[String(p.id)] || (p.product_match_score ? { score: p.product_match_score, reasons: p.product_match_reasons || [] } : null);
    const pmBadgeHtml =
      pmInfo && pmInfo.score >= 22
        ? `<span class="pill pm-match" title="${escapeHtml((pmInfo.reasons || []).join(" · "))}">🎯 Khớp SP ${pmInfo.score}%</span>`
        : "";
    const isFreshCrawl = state.latestCrawlPostIds.has(p.id) || isRecentlyCrawled(p.crawled_at, 15);
    const isHighDebate = (p.replies_count || 0) >= 15 && (p.replies_count || 0) / Math.max(p.likes_count || 1, 1) >= 0.12;
    const card = document.createElement("div");
    card.className = `queue-card status-${p.moderation_status}${isFreshCrawl ? " is-new-crawl" : ""}`;

    const badgeCls = p.moderation_status === "approved" ? "safe" : p.moderation_status === "needs_review" ? "warn" : "bad";
    const badgeTxt =
      p.moderation_status === "approved"
        ? `✅ An toàn ${p.safety_score}`
        : p.moderation_status === "needs_review"
        ? `⚠️ Cần duyệt ${p.safety_score}`
        : `❌ Chặn ${p.safety_score}`;

    const avtHtml = p.avatar_url
      ? `<img class="q-avt" src="${escapeHtml(imgProxyUrl(p.avatar_url))}" onerror="this.style.display='none'" />`
      : `<div class="q-avt">${escapeHtml((p.author || "U").slice(0, 1).toUpperCase())}</div>`;

    const allCmts = p.comments || [];
    const defaultEuph = ($("#crawl-mod-mode")?.value || "euphemism") !== "raw";
    let parentsPicked = 0;
    let lastParentPicked = false;
    const cmtDefaultChecked = allCmts.map((c) => {
      const spam = isHardSpamComment(c) || c.filter_tag === "ad";
      if (spam) {
        if (!c.is_reply) lastParentPicked = false;
        return false;
      }
      if (c.is_reply) {
        return lastParentPicked && c.auto_selected === true;
      }
      if (c.filter_tag !== "filler" && parentsPicked < 5) {
        parentsPicked += 1;
        lastParentPicked = true;
        return true;
      }
      lastParentPicked = false;
      return false;
    });
    const isCmtsExpanded = state.expandedCommentsPostId === p.id;
    const checked = state.selectedPostIds.has(p.id) ? "checked" : "";
    const crawlTime = formatRelativeCrawlTime(p.crawled_at);
    const nicheTag = nicheShortLabel(p.niche_id);
    const platBadge =
      p.platform === "youtube"
        ? "📺 YouTube"
        : p.platform === "facebook"
        ? "📘 Facebook"
        : p.platform === "x"
        ? "𝕏 X"
        : "🧵 Threads";
    const postImgsHtml = (p.images || []).length
      ? `<div class="thumb-strip">${p.images
          .slice(0, 4)
          .map((u) => `<img class="thumb-img" src="${escapeHtml(imgProxyUrl(u))}" loading="lazy" onerror="this.style.display='none'" />`)
          .join("")}</div>`
      : "";
    const postVids = (p.videos || []).filter((u) => u && !u.includes("/post/"));
    const postVidsHtml = (p.videos || []).length
      ? `<div class="thumb-strip">${postVids
          .slice(0, 2)
          .map((u) => `<video class="thumb-vid" src="${escapeHtml(videoProxyUrl(u))}" muted loop playsinline preload="metadata" onmouseenter="this.play().catch(()=>{})" onmouseleave="this.pause()"></video>`)
          .join("")}${!postVids.length ? `<span class="pill fresh">🎬 Bài có Video đính kèm</span>` : ""}</div>`
      : "";

    card.innerHTML = `
      <div class="q-head">
        <div class="q-author">
          <input type="checkbox" class="post-select-cb" ${checked} style="width:16px;height:16px;cursor:pointer;" />
          ${avtHtml}
          <div>
            <strong>@${escapeHtml(p.author)}</strong>
            <span class="pill neutral" style="margin-left:6px;">${platBadge}</span>
            ${nicheTag ? `<span class="pill niche" style="margin-left:4px;">${escapeHtml(nicheTag)}</span>` : ""}
            ${p.query_used && p.query_used !== "home" ? `<span class="pill query-tag" style="margin-left:4px;" title="Từ khóa đã tìm thấy bài này">🔎 ${escapeHtml(p.query_used)}</span>` : ""}
            <div class="muted-xs">${crawlTime ? `🕒 ${crawlTime} · ` : ""}${escapeHtml(p.timestamp)} · ♥ ${escapeHtml(p.likes_raw)} · 💬 ${escapeHtml(p.replies_raw)} · ${escapeHtml(p.moderation_reason)}</div>
          </div>
        </div>
        <div class="q-badges">
          ${pmBadgeHtml}
          ${(p.videos || []).length ? `<span class="pill fresh">🎬 Có Video</span>` : ""}
          ${isFreshCrawl ? `<span class="pill fresh">🆕 MỚI CÀO</span>` : ""}
          ${isHighDebate ? `<span class="pill debate">⚡ Tranh cãi cao</span>` : ""}
          <span class="pill viral">🔥 ${p.viral_score}</span>
          <span class="pill ${badgeCls}">${badgeTxt}</span>
          ${p.review_state === "used" ? `<span class="pill neutral">🎬 Đã dựng</span>` : ""}
        </div>
      </div>

      <div class="q-body" title="Bấm để xem đầy đủ">${escapeHtml(p.cleaned_text || p.post_text)}</div>
      ${postImgsHtml}
      ${postVidsHtml}

      ${
        allCmts.length
          ? `<button class="link-toggle" data-act="toggle-cmts">💬 Chọn & duyệt bình luận (<span class="cmt-sel-cnt">${cmtDefaultChecked.filter(Boolean).length}</span>/${allCmts.length}) ${isCmtsExpanded ? "▴" : "▾"}</button>
             <div class="q-cmts${isCmtsExpanded ? "" : " hidden"}">
               <div class="cmt-picker-bar">
                 <button type="button" class="btn ghost xs" data-cmt-act="all">Chọn tất (${allCmts.length})</button>
                 <button type="button" class="btn ghost xs" data-cmt-act="top5">Top 5</button>
                 <button type="button" class="btn ghost xs" data-cmt-act="none">Bỏ chọn</button>
                 <label class="cmt-euph-toggle" title="Tự đổi từ nhạy cảm sang từ nói lái khi đẩy vào Studio">
                   <input type="checkbox" class="cmt-euph-cb" ${defaultEuph ? "checked" : ""} />
                   <span>🎭 Tự nói lái</span>
                 </label>
               </div>
               <div class="cmt-pick-list">
                 ${allCmts
                   .map((c, idx) => {
                     const isSpam = isHardSpamComment(c);
                     const isSel = cmtDefaultChecked[idx];
                     const cImgs = (c.images || [])
                       .slice(0, 3)
                       .map((u) => `<img class="thumb-img small" src="${escapeHtml(imgProxyUrl(u))}" loading="lazy" onerror="this.style.display='none'" />`)
                       .join("");
                     const cVids = (c.videos || [])
                       .filter((u) => u && !u.includes("/post/"))
                       .slice(0, 2)
                       .map((u) => `<video class="thumb-vid small" src="${escapeHtml(videoProxyUrl(u))}" muted loop playsinline preload="metadata" onmouseenter="this.play().catch(()=>{})" onmouseleave="this.pause()"></video>`)
                       .join("");
                     const hasCVid = (c.videos || []).length > 0;
                     const rawTxt = c.text || "";
                     const cleanTxt = c.cleaned_text || rawTxt;
                     const shownTxt = defaultEuph ? cleanTxt : rawTxt;
                     const isNested = Boolean(c.is_reply);
                     const isAuth = Boolean(c.is_author);
                     const fTag = c.filter_tag || "";
                     const isAdTag = fTag === "ad";
                     const fPill =
                       fTag === "ad"
                         ? `<span class="cmt-tag-pill ad" title="${escapeHtml(c.filter_reason || "")}">🚫 Quảng cáo / Seeding</span>`
                         : fTag === "author_reply"
                         ? `<span class="cmt-tag-pill featured" title="${escapeHtml(c.filter_reason || "")}">🔥 Tác giả rep chất</span>`
                         : fTag === "featured" && isNested
                         ? `<span class="cmt-tag-pill featured" title="${escapeHtml(c.filter_reason || "")}">🔥 Rep chất</span>`
                         : fTag === "low_engagement"
                         ? `<span class="cmt-tag-pill muted" title="${escapeHtml(c.filter_reason || "")}">💬 Ít tim</span>`
                         : fTag === "filler"
                         ? `<span class="cmt-tag-pill muted" title="${escapeHtml(c.filter_reason || "")}">💬 Nhạt</span>`
                         : "";
                     return `
                       <label class="cmt-pick-row${isSel ? " selected" : ""}${isSpam || isAdTag ? " is-spam" : ""}${isNested ? " is-nested-reply" : ""}" data-spam="${isSpam || isAdTag ? "1" : "0"}" data-nested="${isNested ? "1" : "0"}" data-ftag="${escapeHtml(fTag)}" data-autosel="${c.auto_selected ? "1" : "0"}">
                         <input type="checkbox" class="cmt-pick-cb" data-cidx="${idx}" ${isSel ? "checked" : ""} />
                         <div class="cmt-pick-body">
                           <div class="cmt-pick-meta">
                             ${isNested ? `<span class="cmt-reply-tag">↳ trả lời ${c.reply_to ? "@" + escapeHtml(c.reply_to) : ""}</span>` : ""}
                             <strong>@${escapeHtml(c.author)}</strong>
                             ${isAuth ? `<span class="cmt-author-badge">✍️ Tác giả</span>` : ""}
                             <span>♥ ${escapeHtml(c.likes || "0")}</span>
                             ${fPill}
                             ${hasCVid ? `<span class="pill fresh">🎬 Video</span>` : ""}
                             ${isAdTag ? "" : commentStatusPill(c, isSpam)}
                           </div>
                           <div class="cmt-pick-text" data-raw="${escapeHtml(rawTxt)}" data-clean="${escapeHtml(cleanTxt)}">${shownTxt ? escapeHtml(shownTxt) : hasCVid ? "<i>(Bình luận video)</i>" : "<i>(Bình luận ảnh)</i>"}</div>
                           ${cImgs || cVids ? `<div class="thumb-strip">${cImgs}${cVids}</div>` : ""}
                         </div>
                       </label>`;
                   })
                   .join("")}
               </div>
             </div>`
          : ""
      }

      <div class="q-actions">
        <button class="btn primary small" data-act="to-studio">🎬 Dựng video</button>
        <button class="btn ghost small" data-act="fetch-cmts">💬 Kéo cmt</button>
        ${
          (p.images || []).length || allCmts.some((c) => (c.images || []).length)
            ? `<label class="cmt-euph-toggle" style="margin-left:2px;" title="Tích nếu muốn tự đọc chữ / tin nhắn trong ảnh ngay khi mở Studio (mặc định tắt để bro tự chủ động chọn từng cảnh)">
                 <input type="checkbox" class="post-ocr-cb" />
                 <span>📷 Đọc chữ ảnh</span>
               </label>`
            : ""
        }
        ${p.moderation_status !== "approved" ? `<button class="btn ghost small" data-act="approve">✅ Duyệt</button>` : ""}
        <button class="btn danger small" data-act="reject">✕ Bỏ</button>
        <a class="btn ghost small" href="${escapeHtml(p.url)}" target="_blank" style="margin-left:auto;">Bài gốc ↗</a>
      </div>
    `;

    card.querySelector(".q-body").addEventListener("click", (ev) => ev.target.classList.toggle("expanded"));
    const toggleBtn = card.querySelector('[data-act="toggle-cmts"]');
    const cmtsBox = card.querySelector(".q-cmts");
    const syncCmtCount = () => {
      const cbs = Array.from(card.querySelectorAll(".cmt-pick-cb"));
      let cnt = 0;
      cbs.forEach((cb) => {
        if (cb.checked) cnt += 1;
        cb.closest(".cmt-pick-row")?.classList.toggle("selected", cb.checked);
      });
      const cntEl = card.querySelector(".cmt-sel-cnt");
      if (cntEl) cntEl.textContent = String(cnt);
    };
    toggleBtn?.addEventListener("click", () => {
      const nowHidden = cmtsBox.classList.toggle("hidden");
      state.expandedCommentsPostId = nowHidden ? null : p.id;
      const cnt = card.querySelectorAll(".cmt-pick-cb:checked").length;
      toggleBtn.innerHTML = `💬 Chọn & duyệt bình luận (<span class="cmt-sel-cnt">${cnt}</span>/${allCmts.length}) ${nowHidden ? "▾" : "▴"}`;
    });
    card.querySelectorAll(".cmt-pick-cb").forEach((cb) => cb.addEventListener("change", syncCmtCount));
    card.querySelector('[data-cmt-act="all"]')?.addEventListener("click", () => {
      card.querySelectorAll(".cmt-pick-cb").forEach((cb) => (cb.checked = true));
      syncCmtCount();
    });
    card.querySelector('[data-cmt-act="top5"]')?.addEventListener("click", () => {
      let pickedParents = 0;
      let lastParentOn = false;
      card.querySelectorAll(".cmt-pick-cb").forEach((cb) => {
        const row = cb.closest(".cmt-pick-row");
        const isSpam = row?.dataset.spam === "1";
        const isNested = row?.dataset.nested === "1";
        const fTag = row?.dataset.ftag || "";
        const autoSel = row?.dataset.autosel === "1";
        if (isSpam) {
          cb.checked = false;
          if (!isNested) lastParentOn = false;
          return;
        }
        if (isNested) {
          cb.checked = lastParentOn && autoSel;
          return;
        }
        if (fTag !== "filler" && pickedParents < 5) {
          cb.checked = true;
          pickedParents += 1;
          lastParentOn = true;
        } else {
          cb.checked = false;
          lastParentOn = false;
        }
      });
      syncCmtCount();
    });
    card.querySelector('[data-cmt-act="none"]')?.addEventListener("click", () => {
      card.querySelectorAll(".cmt-pick-cb").forEach((cb) => (cb.checked = false));
      syncCmtCount();
    });
    card.querySelector(".cmt-euph-cb")?.addEventListener("change", (ev) => {
      const useClean = ev.target.checked;
      card.querySelectorAll(".cmt-pick-text").forEach((el) => {
        const txt = useClean ? el.dataset.clean : el.dataset.raw;
        el.innerHTML = txt ? escapeHtml(txt) : "<i>(Bình luận ảnh)</i>";
      });
    });

    card.querySelector(".post-select-cb").addEventListener("change", (ev) => {
      if (ev.target.checked) state.selectedPostIds.add(p.id);
      else state.selectedPostIds.delete(p.id);
      const n = state.selectedPostIds.size;
      $("#batch-count").textContent = n;
      $("#btn-batch-render").classList.toggle("hidden", n === 0);
    });

    card.querySelector('[data-act="fetch-cmts"]').addEventListener("click", async (ev) => {
      ev.target.disabled = true;
      ev.target.textContent = "Đang kéo...";
      state.expandedCommentsPostId = p.id;
      await fetchJson(`/api/crawler/posts/${p.id}/fetch-comments?moderation_mode=${$("#crawl-mod-mode").value}`, { method: "POST" });
      await refreshCrawlerQueue();
    });

    card.querySelector('[data-act="approve"]')?.addEventListener("click", async () => {
      await fetchJson(`/api/crawler/posts/${p.id}/review`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ review_state: "approved" }),
      });
      await refreshCrawlerQueue();
    });

    card.querySelector('[data-act="reject"]').addEventListener("click", async () => {
      await fetchJson(`/api/crawler/posts/${p.id}/review`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ review_state: "rejected" }),
      });
      await refreshCrawlerQueue();
    });

    card.querySelector('[data-act="to-studio"]').addEventListener("click", async (ev) => {
      ev.target.disabled = true;
      ev.target.textContent = "Đang chuyển...";
      try {
        const ocrCb = card.querySelector(".post-ocr-cb");
        const bodyPayload = {
          watermark_text: $("#inp-watermark").value,
          watermark_avatar: state.watermarkAvatar || null,
          watermark_style: state.watermarkStyle || "circle",
          moderation_mode: $("#crawl-mod-mode").value,
          auto_ocr_images: ocrCb ? ocrCb.checked : false,
          auto_meme: state.autoMeme,
          auto_sfx: state.autoSfx,
        };
        if (allCmts.length > 0) {
          bodyPayload.selected_comment_indices = Array.from(card.querySelectorAll(".cmt-pick-cb:checked"))
            .map((cb) => parseInt(cb.dataset.cidx, 10))
            .filter((n) => !Number.isNaN(n));
          const euphCb = card.querySelector(".cmt-euph-cb");
          bodyPayload.apply_euphemism = euphCb ? euphCb.checked : true;
        }
        const res = await fetchJson(`/api/crawler/posts/${p.id}/to-script`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(bodyPayload),
        });
        loadScriptIntoUI(res.script);
        switchTab("studio");
        await refreshCrawlerQueue();
      } finally {
        ev.target.disabled = false;
      }
    });

    list.appendChild(card);
  });
}

document.querySelectorAll(".queue-filter").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".queue-filter").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.queueFilter = btn.dataset.filter;
    refreshCrawlerQueue();
  });
});

$("#queue-sort")?.addEventListener("change", refreshCrawlerQueue);
$("#queue-niche-filter")?.addEventListener("change", refreshCrawlerQueue);
$("#btn-refresh-queue")?.addEventListener("click", refreshCrawlerQueue);
let _searchTimer = null;
$("#queue-search")?.addEventListener("input", () => {
  clearTimeout(_searchTimer);
  _searchTimer = setTimeout(refreshCrawlerQueue, 250);
});

$("#btn-start-crawl")?.addEventListener("click", async () => {
  const customRaw = $("#crawl-queries").value.trim();
  const customQueries = customRaw ? customRaw.split(",").map((s) => s.trim()).filter(Boolean) : [];
  const chosenPlatform = $("#crawl-platform")?.value || "threads";
  const allowShopping = !!$("#crawl-allow-shopping")?.checked;
  let nicheId = $("#crawl-niche").value;
  if (customQueries.length) {
    const nObj = state.niches.find((n) => n.id === nicheId);
    if (!nObj || nObj.platform !== chosenPlatform) {
      nicheId = "custom_search_vn";
    }
  }
  $("#btn-start-crawl").disabled = true;
  $("#crawl-progress-wrap").classList.remove("hidden");
  $("#crawl-progress-fill").style.width = "5%";
  $("#crawl-progress-text").textContent = customQueries.length
    ? `Đang săn "${customQueries.join(", ")}"...`
    : "Đang khởi động bộ quét...";

  try {
    const job = await fetchJson("/api/crawler/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        niche_id: nicheId,
        custom_queries: customQueries,
        platform: chosenPlatform,
        allow_shopping: allowShopping,
        product_profile: state.activeProductProfile || null,
        min_likes: parseInt($("#crawl-min-likes").value || "10", 10),
        min_replies: parseInt($("#crawl-min-replies").value || "3", 10),
        moderation_mode: $("#crawl-mod-mode").value,
        vietnamese_only: $("#crawl-vn-only").checked,
        max_per_query: 10,
        auto_fetch_comments_top_n: parseInt($("#crawl-auto-cmts").value || "5", 10),
      }),
    });
    const timer = setInterval(async () => {
      try {
        const st = await fetchJson(`/api/crawler/jobs/${job.job_id}`);
        $("#crawl-progress-fill").style.width = `${st.progress}%`;
        $("#crawl-progress-text").textContent = `${st.progress}% — ${st.message}`;
        if (st.status === "completed" || st.status === "failed") {
          clearInterval(timer);
          $("#btn-start-crawl").disabled = false;
          const touched = st.summary?.touched_post_ids || [];
          if (st.status === "completed" && touched.length) {
            state.latestCrawlPostIds = new Set(touched);
            if (st.summary?.product_scores) {
              state.productScoreMap = { ...(state.productScoreMap || {}), ...st.summary.product_scores };
            }
            const latestBtn = document.querySelector('[data-filter="latest"]');
            if (latestBtn) {
              $("#latest-crawl-count").textContent = touched.length;
              latestBtn.classList.remove("hidden");
            }
            $("#queue-sort").value = "newest";
            $("#queue-niche-filter").value = "all";
            $("#queue-search").value = "";
            activateQueueFilterTab("latest");
          }
          await refreshCrawlerQueue();
        }
      } catch {
        clearInterval(timer);
        $("#btn-start-crawl").disabled = false;
      }
    }, 1000);
  } catch (err) {
    $("#btn-start-crawl").disabled = false;
    $("#crawl-progress-text").textContent = "Lỗi: " + err.message;
  }
});

$("#btn-batch-render")?.addEventListener("click", async () => {
  const ids = Array.from(state.selectedPostIds);
  if (!ids.length) return;
  $("#btn-batch-render").disabled = true;
  $("#batch-progress-wrap").classList.remove("hidden");
  $("#batch-progress-fill").style.width = "5%";
  $("#batch-progress-text").textContent = `Đang render ${ids.length} video...`;
  try {
    const chName = $("#active-channel")?.value || $("#inp-watermark").value || "NẮNG THREADS";
    const job = await fetchJson("/api/crawler/batch-render", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        post_ids: ids,
        watermark_text: $("#inp-watermark").value || chName,
        channel_name: chName,
        moderation_mode: $("#crawl-mod-mode").value,
      }),
    });
    const timer = setInterval(async () => {
      try {
        const st = await fetchJson(`/api/jobs/${job.job_id}`);
        $("#batch-progress-fill").style.width = `${st.progress}%`;
        $("#batch-progress-text").textContent = `${st.progress}% — ${st.stage}`;
        if (st.status === "completed" || st.status === "failed") {
          clearInterval(timer);
          $("#btn-batch-render").disabled = false;
          state.selectedPostIds.clear();
          $("#batch-count").textContent = "0";
          $("#btn-batch-render").classList.add("hidden");
          await Promise.all([refreshCrawlerQueue(), refreshVideosInbox()]);
          if (st.status === "completed") switchTab("videos");
        }
      } catch {
        clearInterval(timer);
        $("#btn-batch-render").disabled = false;
      }
    }, 1000);
  } catch (err) {
    $("#btn-batch-render").disabled = false;
    $("#batch-progress-text").textContent = "Lỗi: " + err.message;
  }
});

// ======================== STUDIO ========================
async function loadDemo(mood) {
  const script = await fetchJson(`/api/demo/${mood}`);
  loadScriptIntoUI(script);
}

$("#sel-demo-quick")?.addEventListener("change", (ev) => {
  if (ev.target.value) {
    loadDemo(ev.target.value);
    ev.target.value = "";
  }
});

function selectStudioBackground(bgPath, showPreviewInPhone = true) {
  state.selectedBackground = bgPath || "";
  if ($("#sel-bg")) $("#sel-bg").value = state.selectedBackground;
  if (state.script) state.script.background_file = state.selectedBackground || null;

  const bgObj = state.assets.backgrounds.find((b) => b.path === state.selectedBackground);
  if ($("#active-bg-label")) {
    $("#active-bg-label").textContent = bgObj ? `${bgObj.name} (${bgObj.mood})` : "Tự động theo Mood";
  }

  document.querySelectorAll(".studio-bg-item").forEach((el) => {
    el.classList.toggle("active", (el.dataset.bgpath || "") === state.selectedBackground);
  });

  if (showPreviewInPhone) {
    const vidPlayer = $("#video-player");
    const bgPrev = $("#bg-preview-video");
    const bgTag = $("#bg-preview-tag");
    const empty = $("#phone-empty");
    if (bgObj && bgPrev) {
      vidPlayer?.classList.add("hidden");
      empty?.classList.add("hidden");
      bgPrev.classList.remove("hidden");
      bgPrev.src = bgObj.url;
      bgPrev.play().catch(() => {});
      if (bgTag) {
        bgTag.textContent = `🎮 Nền: ${bgObj.name}`;
        bgTag.classList.remove("hidden");
      }
    } else if (bgPrev && vidPlayer?.classList.contains("hidden")) {
      bgPrev.pause();
      bgPrev.classList.add("hidden");
      bgTag?.classList.add("hidden");
      empty?.classList.remove("hidden");
    }
  }
}

function renderStudioBgStrip() {
  const strip = $("#studio-bg-strip");
  if (!strip) return;
  strip.innerHTML = "";

  const autoItem = document.createElement("div");
  autoItem.className = "studio-bg-item" + (!state.selectedBackground ? " active" : "");
  autoItem.dataset.bgpath = "";
  autoItem.title = "Tự động chọn nền theo Mood";
  autoItem.innerHTML = `<div class="studio-bg-thumb">🎲</div><div class="studio-bg-name">Tự động</div>`;
  autoItem.addEventListener("click", () => selectStudioBackground("", true));
  strip.appendChild(autoItem);

  state.assets.backgrounds.forEach((b) => {
    const item = document.createElement("div");
    item.className = "studio-bg-item" + (state.selectedBackground === b.path ? " active" : "");
    item.dataset.bgpath = b.path;
    item.title = `${b.name} [${b.mood}]`;
    const shortName = b.name.replace(/\.[^.]+$/, "").replace(/_real$/i, "");
    item.innerHTML = `
      <div class="studio-bg-thumb">
        <video src="${escapeHtml(b.url)}" muted loop playsinline preload="metadata"></video>
      </div>
      <div class="studio-bg-name">${escapeHtml(shortName)}</div>
    `;
    const vid = item.querySelector("video");
    item.addEventListener("mouseenter", () => vid?.play().catch(() => {}));
    item.addEventListener("mouseleave", () => vid?.pause());
    item.addEventListener("click", () => selectStudioBackground(b.path, true));
    strip.appendChild(item);
  });
}

function loadScriptIntoUI(script) {
  state.script = script;
  $("#sel-mood").value = script.mood;
  $("#sel-theme").value = script.theme;
  $("#sel-subtitle").value = script.subtitle_style;
  $("#sel-lang").value = script.language;
  if ($("#sel-card-pos")) $("#sel-card-pos").value = script.card_position || "auto";
  if ($("#sel-card-anim")) $("#sel-card-anim").value = script.card_animation || "auto";
  if ($("#inp-hook-banner")) $("#inp-hook-banner").value = script.hook_banner_text || "";
  if ($("#chk-auto-trim")) $("#chk-auto-trim").checked = script.auto_trim_silence !== false;
  if (script.auto_meme !== undefined) {
    state.autoMeme = Boolean(script.auto_meme);
    if ($("#chk-auto-meme")) $("#chk-auto-meme").checked = state.autoMeme;
  } else {
    script.auto_meme = state.autoMeme;
  }
  if (script.auto_sfx !== undefined) {
    state.autoSfx = Boolean(script.auto_sfx);
    if ($("#chk-auto-sfx")) $("#chk-auto-sfx").checked = state.autoSfx;
  } else {
    script.auto_sfx = state.autoSfx;
  }
  updateMemeModeBadge();
  if ($("#chk-hide-post-author")) $("#chk-hide-post-author").checked = Boolean(script.hide_post_author);
  if ($("#chk-hide-cmt-authors")) $("#chk-hide-cmt-authors").checked = Boolean(script.hide_comment_authors);
  if ($("#chk-hide-mentions")) $("#chk-hide-mentions").checked = Boolean(script.hide_mentioned_names);
  if ($("#sel-mask-style")) $("#sel-mask-style").value = script.mask_name_style || "blur";
  if ($("#inp-custom-mask-names")) $("#inp-custom-mask-names").value = (script.custom_mask_names || []).join(", ");
  updatePrivacyCustomRowVisibility();
  if ($("#sel-bgm")) $("#sel-bgm").value = script.bgm_file || "";
  const volNum =
    typeof script.bgm_volume === "number"
      ? script.bgm_volume
      : typeof state.bgmVolume === "number"
      ? state.bgmVolume
      : 0.38;
  script.bgm_volume = volNum;
  if ($("#rng-bgm-vol")) {
    const pct = Math.round(volNum * 100);
    $("#rng-bgm-vol").value = String(pct);
    if ($("#lbl-bgm-vol")) $("#lbl-bgm-vol").textContent = `${pct}%`;
  }
  $("#inp-watermark").value = script.watermark_text !== undefined && script.watermark_text !== null ? script.watermark_text : $("#inp-watermark").value;
  if (script.watermark_avatar !== undefined && script.watermark_avatar !== null && script.watermark_avatar !== "") {
    state.watermarkAvatar = script.watermark_avatar;
  } else if (state.watermarkAvatar) {
    script.watermark_avatar = state.watermarkAvatar;
  }
  if (script.watermark_style) {
    state.watermarkStyle = script.watermark_style;
  } else {
    script.watermark_style = state.watermarkStyle || "circle";
  }
  updateLogoPreviewUI();
  if ($("#sel-meme-play-mode")) $("#sel-meme-play-mode").value = script.meme_play_mode || "full";
  $("#inp-title").value = script.title || "";
  $("#inp-caption").value = script.suggested_caption || "";
  const chosenBg = script.background_file || state.selectedBackground || "";
  selectStudioBackground(chosenBg, !$("#video-player") || $("#video-player").classList.contains("hidden"));
  renderScenesList();
}

function syncScriptMeta() {
  if (!state.script) return;
  state.script.mood = $("#sel-mood").value;
  state.script.theme = $("#sel-theme").value;
  state.script.subtitle_style = $("#sel-subtitle").value;
  state.script.language = $("#sel-lang").value;
  state.script.watermark_text = $("#inp-watermark").value;
  state.script.watermark_avatar = state.watermarkAvatar || null;
  state.script.watermark_style = state.watermarkStyle || "circle";
  state.script.background_file = state.selectedBackground || $("#sel-bg")?.value || null;
  state.script.bgm_file = $("#sel-bgm")?.value || null;
  if ($("#rng-bgm-vol")) {
    const v = Math.max(0, Math.min(1, parseInt($("#rng-bgm-vol").value || "38", 10) / 100));
    state.bgmVolume = v;
    state.script.bgm_volume = v;
  }
  state.script.card_position = $("#sel-card-pos")?.value || "auto";
  state.script.card_animation = $("#sel-card-anim")?.value || "auto";
  state.script.hook_banner_text = ($("#inp-hook-banner")?.value || "").trim() || null;
  state.script.auto_trim_silence = $("#chk-auto-trim") ? $("#chk-auto-trim").checked : true;
  state.script.auto_meme = state.autoMeme;
  state.script.auto_sfx = state.autoSfx;
  state.script.meme_play_mode = $("#sel-meme-play-mode")?.value || "full";
  state.script.hide_post_author = $("#chk-hide-post-author") ? $("#chk-hide-post-author").checked : false;
  state.script.hide_comment_authors = $("#chk-hide-cmt-authors") ? $("#chk-hide-cmt-authors").checked : false;
  state.script.hide_mentioned_names = $("#chk-hide-mentions") ? $("#chk-hide-mentions").checked : false;
  state.script.mask_name_style = $("#sel-mask-style")?.value || "blur";
  state.script.custom_mask_names = ($("#inp-custom-mask-names")?.value || "")
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);
  state.script.title = $("#inp-title").value;
  state.script.suggested_caption = $("#inp-caption").value;
  const preset = state.presets.find((p) => p.id === state.script.mood);
  if (preset) state.script.outro_type = preset.default_outro;
}

function updatePrivacyCustomRowVisibility() {
  const row = $("#privacy-custom-row");
  if (!row) return;
  const anyMentionOn =
    Boolean($("#chk-hide-mentions")?.checked) ||
    Boolean((state.script?.scenes || []).some((s) => s.hide_mentions));
  row.classList.toggle("hidden", !anyMentionOn);
}

["#chk-hide-post-author", "#chk-hide-cmt-authors", "#chk-hide-mentions", "#sel-mask-style"].forEach((sel) => {
  $(sel)?.addEventListener("change", () => {
    syncScriptMeta();
    updatePrivacyCustomRowVisibility();
    if (state.script) renderScenesList();
  });
});
$("#inp-custom-mask-names")?.addEventListener("input", () => syncScriptMeta());

let _bgmVolSaveTimer = null;
$("#rng-bgm-vol")?.addEventListener("input", (ev) => {
  const pct = Math.max(0, Math.min(100, parseInt(ev.target.value || "38", 10)));
  if ($("#lbl-bgm-vol")) $("#lbl-bgm-vol").textContent = `${pct}%`;
  state.bgmVolume = pct / 100;
  if (state.script) state.script.bgm_volume = state.bgmVolume;
  clearTimeout(_bgmVolSaveTimer);
  _bgmVolSaveTimer = setTimeout(() => {
    fetchJson("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ default_bgm_volume: state.bgmVolume }),
    }).catch(() => {});
  }, 400);
});
$("#sel-bgm")?.addEventListener("change", () => syncScriptMeta());

function updateMemeModeBadge() {
  const badge = $("#meme-mode-badge");
  if (!badge) return;
  if (state.autoMeme && state.autoSfx) {
    badge.textContent = "🤖 Tự động Meme & SFX";
    badge.className = "pill fresh";
  } else if (!state.autoMeme && !state.autoSfx) {
    badge.textContent = "✋ Thủ công hoàn toàn";
    badge.className = "pill neutral";
  } else if (state.autoMeme) {
    badge.textContent = "🎭 Tự động Meme · ✋ SFX thủ công";
    badge.className = "pill neutral";
  } else {
    badge.textContent = "✋ Meme thủ công · 🔔 Tự động SFX";
    badge.className = "pill neutral";
  }
}

function persistAutoMemeSfxSettings() {
  fetchJson("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ auto_meme: state.autoMeme, auto_sfx: state.autoSfx }),
  }).catch(() => {});
}

$("#chk-auto-meme")?.addEventListener("change", (ev) => {
  state.autoMeme = Boolean(ev.target.checked);
  if (state.script) state.script.auto_meme = state.autoMeme;
  updateMemeModeBadge();
  persistAutoMemeSfxSettings();
  if ($("#scrape-status")) {
    $("#scrape-status").textContent = state.autoMeme
      ? "🤖 Đã bật Tự động chèn Meme khi lấy bài mới."
      : "✋ Đã chuyển sang chọn Meme THỦ CÔNG (lấy bài mới sẽ không tự chèn meme; bấm 'Xóa hết Meme & SFX' nếu muốn làm sạch kịch bản hiện tại).";
  }
});

$("#chk-auto-sfx")?.addEventListener("change", (ev) => {
  state.autoSfx = Boolean(ev.target.checked);
  if (state.script) state.script.auto_sfx = state.autoSfx;
  updateMemeModeBadge();
  persistAutoMemeSfxSettings();
  if ($("#scrape-status")) {
    $("#scrape-status").textContent = state.autoSfx
      ? "🔔 Đã bật Tự động chèn SFX."
      : "✋ Đã chuyển sang chọn SFX THỦ CÔNG (chỉ phát SFX bạn tự chọn trên từng cảnh, không tự thêm pop/fbi/vine boom).";
  }
});

$("#sel-meme-play-mode")?.addEventListener("change", (ev) => {
  if (state.script) state.script.meme_play_mode = ev.target.value || "full";
  if ($("#scrape-status")) {
    $("#scrape-status").textContent =
      ev.target.value === "snappy"
        ? "⚡ Chế độ Meme nhịp cắt nhanh (1.2–2.2s)."
        : "🎞️ Chế độ Meme chạy trọn clip đầy đủ (không cắt bớt nội dung meme).";
  }
});

$("#btn-clear-all-meme-sfx")?.addEventListener("click", () => {
  if (!state.script || !state.script.scenes?.length) return;
  state.script.scenes = state.script.scenes.filter((sc) => sc.kind !== "meme_cutaway");
  state.script.scenes.forEach((sc) => {
    sc.meme_id = null;
    sc.meme_reason = null;
    sc.sfx = null;
    sc.audio_fx = "none";
    sc.zoom_punch = false;
    sc.plot_twist_flash = false;
    if (Array.isArray(sc.chain_items)) {
      sc.chain_items.forEach((it) => {
        it.meme_id = null;
        it.sfx = null;
        it.audio_fx = "none";
      });
    }
    if (Array.isArray(sc.nested_replies)) {
      sc.nested_replies.forEach((nr) => {
        nr.meme_id = null;
        nr.sfx = null;
        nr.audio_fx = "none";
      });
    }
    if (Array.isArray(sc.chat_messages)) {
      sc.chat_messages.forEach((m) => {
        m.meme_id = null;
        m.sfx = null;
        m.audio_fx = "none";
      });
    }
  });
  state.script.auto_meme = false;
  state.script.auto_sfx = false;
  state.autoMeme = false;
  state.autoSfx = false;
  if ($("#chk-auto-meme")) $("#chk-auto-meme").checked = false;
  if ($("#chk-auto-sfx")) $("#chk-auto-sfx").checked = false;
  updateMemeModeBadge();
  persistAutoMemeSfxSettings();
  renderScenesList();
  if ($("#scrape-status")) {
    $("#scrape-status").textContent = "🧹 Đã xóa sạch 100% Meme & SFX (kể cả fbi/vine boom đi kèm) và bật chế độ Thủ công!";
  }
});

$("#btn-auto-suggest-meme-sfx")?.addEventListener("click", async () => {
  if (!state.script || !state.script.scenes?.length) return;
  const btn = $("#btn-auto-suggest-meme-sfx");
  btn.disabled = true;
  try {
    syncScriptMeta();
    const wantMeme = state.autoMeme || !state.autoSfx;
    const wantSfx = state.autoSfx || !state.autoMeme;
    const res = await fetchJson("/api/studio/auto-memes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        script: state.script,
        auto_meme: wantMeme,
        auto_sfx: wantSfx,
      }),
    });
    if (res.script) {
      loadScriptIntoUI(res.script);
    }
    if ($("#scrape-status")) {
      $("#scrape-status").textContent = "✨ Đã tự động gợi ý lại Meme & SFX hợp ngữ cảnh cho kịch bản!";
    }
  } catch (err) {
    if ($("#scrape-status")) $("#scrape-status").textContent = "Lỗi gợi ý Meme: " + err.message;
  } finally {
    btn.disabled = false;
  }
});

function getMemeBoundSfxSet() {
  const s = new Set(["fbi_open_up", "emotional_damage", "sad_violin", "anime_wow", "bruh", "vine_boom", "explosion", "record_scratch", "fail_trombone", "cricket", "airhorn"]);
  (state.assets.memes || []).forEach((m) => {
    if (m.default_sfx) s.add(m.default_sfx);
  });
  return s;
}

function applySceneMemeChange(sc, newMemeId, cardEl, sideEl, idx) {
  const prevMeme = sc.meme_id ? (state.assets.memes || []).find((m) => m.id === sc.meme_id) : null;
  const nextMeme = newMemeId ? (state.assets.memes || []).find((m) => m.id === newMemeId) : null;
  const selMeme = cardEl.querySelector('[data-field="meme_id"]');
  const selSfx = cardEl.querySelector('[data-field="sfx"]');
  const memeSfxSet = getMemeBoundSfxSet();

  sc.meme_id = newMemeId || null;
  if (selMeme) selMeme.value = sc.meme_id || "";

  let clearedSfxName = "";
  if (!sc.meme_id) {
    sc.meme_reason = null;
    cardEl.querySelector(".meme-hint")?.remove();
    // Clear paired meme SFX (fixes residual fbi_open_up / vine_boom when removing a meme!)
    if (sc.sfx && ((prevMeme && sc.sfx === prevMeme.default_sfx) || memeSfxSet.has(sc.sfx))) {
      clearedSfxName = sc.sfx;
      sc.sfx = null;
      if (selSfx) selSfx.value = "";
    }
    // Also clear any nested chain_item meme_id & paired SFX so nothing plays secretly
    if (Array.isArray(sc.chain_items)) {
      sc.chain_items.forEach((it) => {
        if (it.meme_id) {
          const itPrev = (state.assets.memes || []).find((m) => m.id === it.meme_id);
          it.meme_id = null;
          if (it.sfx && ((itPrev && it.sfx === itPrev.default_sfx) || memeSfxSet.has(it.sfx))) {
            clearedSfxName = clearedSfxName || it.sfx;
            it.sfx = null;
          }
        }
      });
    }
    if (clearedSfxName && $("#scrape-status")) {
      $("#scrape-status").textContent = `🧹 Cảnh #${idx + 1}: Đã bỏ meme và xóa luôn tiếng SFX đi kèm (${clearedSfxName})!`;
    }
  } else {
    // Switching from Meme A -> Meme B: drop Meme A's old default_sfx so fbi_open_up doesn't stay stuck
    if (prevMeme?.default_sfx && sc.sfx === prevMeme.default_sfx) {
      sc.sfx = null;
      if (selSfx) selSfx.value = "";
    }
    // Only auto-pair nextMeme's default_sfx if Auto SFX is enabled
    if (state.autoSfx && nextMeme?.default_sfx && (!sc.sfx || sc.sfx === "pop")) {
      sc.sfx = nextMeme.default_sfx;
      if (selSfx) selSfx.value = sc.sfx;
    }
  }

  renderSceneSidePreview(sideEl, sc, idx, cardEl);
}

function playSfxPreview(sfxId) {
  if (!sfxId) return;
  const item = (state.assets.sfx || []).find((s) => s.id === sfxId);
  const url = item?.url || `/assets/sfx/${sfxId}.mp3`;
  const aud = $("#sfx-preview-audio");
  if (!aud) return;
  aud.pause();
  aud.src = url;
  aud.currentTime = 0;
  aud.play().catch(() => {});
}

let _memePickerCallback = null;
let _memePickerCurrentId = "";
let _memePickerCat = "all";
let _dockMemeCat = "all";
let _dragPayload = null;
const _rawTextModeScenes = new Set();

const MEME_CATEGORIES = [
  { id: "all", label: "✨ Tất cả" },
  { id: "funny", label: "😂 Hài / Cà khịa" },
  { id: "shock", label: "😱 Sốc / Twist" },
  { id: "sus", label: "👀 Hóng / Nghi ngờ" },
  { id: "sad", label: "😭 Đau khổ / Bất lực" },
  { id: "cool", label: "🔥 Ngầu / Cháy" },
  { id: "greenscreen", label: "🟢 Phông xanh" },
];

function getMemeCategories(m) {
  const cats = new Set();
  if (m.type === "greenscreen") cats.add("greenscreen");
  const hay = `${m.id} ${m.name} ${(m.intent_tags || []).join(" ")}`.toLowerCase();
  if (/laugh|funny|roast|ca_khia|hai|clown|mock|slap|gordon|leo|spongebob|doge|vo_tri|patrick|oiia|skull|woman_yelling|roll_safe/.test(hay)) cats.add("funny");
  if (/shock|twist|dramatic|explosion|pikachu|nani|panic|ishowspeed|walter|coffin|fbi|be_lai|chan_dong|toang|soc/.test(hay)) cats.add("shock");
  if (/sus|stare|side_eye|rock|tom|popcorn|kermit|john_cena|shrek|shiba|monkey|awkward|hong_bien|nghi_ngo|dirty|bonk|spiderman_pointing|confused|math/.test(hay)) cats.add("sus");
  if (/sad|cry|pain|bat_luc|shrug|facepalm|hamster|pepe|this_is_fine|thumbs_up|homer|mr_bean|wait|que|ngheo|co_don/.test(hay)) cats.add("sad");
  if (/chad|sigma|money|stonks|happy|dance|pedro|vibing|agree|nodding|ok_guy|elmo|chaos|evil_cat|blush|crush|10d|rizz/.test(hay)) cats.add("cool");
  if (!cats.size) cats.add("funny");
  return cats;
}

function filterMemesList(cat, query) {
  const q = (query || "").trim().toLowerCase();
  return (state.assets.memes || []).filter((m) => {
    if (cat && cat !== "all" && !getMemeCategories(m).has(cat)) return false;
    if (!q) return true;
    const hay = `${m.id} ${m.name} ${(m.intent_tags || []).join(" ")} ${m.default_sfx || ""}`.toLowerCase();
    return hay.includes(q);
  });
}

function clearDragState() {
  _dragPayload = null;
  document.body.classList.remove("is-dragging-meme", "is-dragging-scene");
  document.querySelectorAll(".drag-over-target, .is-dragging").forEach((n) => {
    n.classList.remove("drag-over-target", "is-dragging");
  });
}

function applyItemMemeChange(item, newMemeId) {
  const prevMeme = item.meme_id ? (state.assets.memes || []).find((m) => m.id === item.meme_id) : null;
  const nextMeme = newMemeId ? (state.assets.memes || []).find((m) => m.id === newMemeId) : null;
  const memeSfxSet = getMemeBoundSfxSet();
  item.meme_id = newMemeId || null;
  if (!item.meme_id) {
    if (item.sfx && ((prevMeme && item.sfx === prevMeme.default_sfx) || memeSfxSet.has(item.sfx))) {
      item.sfx = null;
    }
  } else {
    if (prevMeme?.default_sfx && item.sfx === prevMeme.default_sfx) {
      item.sfx = null;
    }
    if (nextMeme?.type === "greenscreen" && state.autoSfx && nextMeme.default_sfx && (!item.sfx || item.sfx === "pop")) {
      item.sfx = nextMeme.default_sfx;
    }
  }
}

function insertStandaloneMemeScene(memeId, insertAtIdx) {
  if (!state.script || !memeId) return;
  const m = (state.assets.memes || []).find((x) => x.id === memeId);
  const newSc = {
    id: "scene_meme_" + Date.now() + "_" + Math.floor(Math.random() * 1000),
    kind: "meme_cutaway",
    author: "MEME",
    display_text: m ? m.name : memeId,
    spoken_text: "",
    voice_id: "nam_hai",
    meme_id: memeId,
    meme_max_sec: null,
    sfx: null,
    audio_fx: "none",
    pause_after_sec: 0.1,
  };
  const pos = Math.max(0, Math.min(state.script.scenes.length, insertAtIdx));
  state.script.scenes.splice(pos, 0, newSc);
  renderScenesList();
  if ($("#scrape-status")) {
    $("#scrape-status").textContent = `🎭 Đã thả cảnh Meme "${m ? m.name : memeId}" vào vị trí #${pos + 1}!`;
  }
}

function renderStudioMemeDock() {
  const grid = $("#studio-meme-dock-grid");
  const catsEl = $("#dock-meme-cats");
  const cntEl = $("#dock-meme-count");
  if (!grid || !catsEl) return;
  const allMemes = state.assets.memes || [];
  if (cntEl) cntEl.textContent = allMemes.length;

  catsEl.innerHTML = MEME_CATEGORIES.map(
    (c) => `<button type="button" class="meme-cat-chip ${_dockMemeCat === c.id ? "active" : ""}" data-dock-cat="${c.id}">${c.label}</button>`
  ).join("");
  catsEl.querySelectorAll("[data-dock-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      _dockMemeCat = btn.dataset.dockCat || "all";
      renderStudioMemeDock();
    });
  });

  const q = $("#inp-dock-meme-search")?.value || "";
  const list = filterMemesList(_dockMemeCat, q);
  if (!list.length) {
    grid.innerHTML = `<div class="muted-xs" style="padding:12px;">Không tìm thấy meme nào khớp từ khóa "${escapeHtml(q)}". Bấm "🌐 Thêm Online" để tìm thêm từ GIPHY!</div>`;
    return;
  }
  grid.innerHTML = list
    .map((m) => {
      const isGs = m.type === "greenscreen";
      const src = `/assets/${m.file}`;
      return `
        <div class="meme-dock-tile" draggable="true" data-dock-meme="${escapeHtml(m.id)}" title="${escapeHtml(m.name)} — Kéo thả vào cảnh, tin nhắn chat hoặc khe giữa 2 cảnh!">
          <div class="meme-dock-thumb">
            <video src="${escapeHtml(src)}" muted loop playsinline preload="metadata"></video>
            <span class="meme-dock-dur">${isGs ? "🟢 " : ""}${Number(m.duration_sec || 1.8).toFixed(1)}s</span>
          </div>
          <div class="meme-dock-name">${escapeHtml(m.name)}</div>
        </div>`;
    })
    .join("");

  grid.querySelectorAll(".meme-dock-tile").forEach((tile) => {
    const vid = tile.querySelector("video");
    const mid = tile.dataset.dockMeme;
    if (vid) {
      tile.addEventListener("mouseenter", () => vid.play().catch(() => {}));
      tile.addEventListener("mouseleave", () => {
        vid.pause();
        vid.currentTime = 0;
      });
    }
    tile.addEventListener("dragstart", (ev) => {
      _dragPayload = { type: "meme", memeId: mid };
      ev.dataTransfer.effectAllowed = "copyMove";
      ev.dataTransfer.setData("text/plain", JSON.stringify(_dragPayload));
      document.body.classList.add("is-dragging-meme");
      tile.classList.add("is-dragging");
    });
    tile.addEventListener("dragend", () => clearDragState());
  });
}

$("#btn-toggle-meme-dock")?.addEventListener("click", () => {
  const dock = $("#studio-meme-dock");
  if (!dock) return;
  dock.classList.toggle("hidden");
  if (!dock.classList.contains("hidden")) renderStudioMemeDock();
});
$("#btn-close-meme-dock")?.addEventListener("click", () => {
  $("#studio-meme-dock")?.classList.add("hidden");
});
$("#inp-dock-meme-search")?.addEventListener("input", () => renderStudioMemeDock());
$("#btn-dock-open-online")?.addEventListener("click", () => {
  document.querySelector('.nav-item[data-tab="assets"]')?.click();
  document.querySelector('.asset-tab[data-atab="memes"]')?.click();
  $("#inp-online-meme-q")?.focus();
});

function renderMemePickerGrid() {
  const grid = $("#meme-picker-grid");
  const catsEl = $("#meme-picker-cats");
  if (!grid) return;
  if (catsEl) {
    catsEl.innerHTML = MEME_CATEGORIES.map(
      (c) => `<button type="button" class="meme-cat-chip ${_memePickerCat === c.id ? "active" : ""}" data-pick-cat="${c.id}">${c.label}</button>`
    ).join("");
    catsEl.querySelectorAll("[data-pick-cat]").forEach((btn) => {
      btn.addEventListener("click", () => {
        _memePickerCat = btn.dataset.pickCat || "all";
        renderMemePickerGrid();
      });
    });
  }
  const q = $("#inp-picker-meme-search")?.value || "";
  const memes = filterMemesList(_memePickerCat, q);
  grid.innerHTML =
    `<button type="button" class="meme-pick-card ${!_memePickerCurrentId ? "active" : ""}" data-pick-meme="">
       <div class="meme-pick-none">🚫</div>
       <div class="meme-corner-title">Không chèn meme</div>
       <div class="muted-xs">Bỏ meme ở vị trí này</div>
     </button>` +
    memes
      .map((m) => {
        const isGs = m.type === "greenscreen";
        const badge = isGs ? "🟢 Phông xanh" : m.type === "sticker" ? "✨ Sticker" : "🎬 Cắt cảnh";
        const src = `/assets/${m.file}`;
        return `
          <button type="button" class="meme-pick-card ${_memePickerCurrentId === m.id ? "active" : ""}" data-pick-meme="${escapeHtml(m.id)}">
            <div class="meme-stage">
              <video src="${escapeHtml(src)}" muted loop playsinline preload="metadata"></video>
              <span class="meme-type-badge ${isGs ? "gs" : "cut"}">${badge}</span>
            </div>
            <div class="meme-corner-title" title="${escapeHtml(m.name)}">${escapeHtml(m.name)}</div>
            <div class="muted-xs">⏱️ ${Number(m.duration_sec || 1.8).toFixed(1)}s${m.default_sfx ? ` · 🔔 ${escapeHtml(m.default_sfx)}` : ""}</div>
          </button>`;
      })
      .join("");

  grid.querySelectorAll(".meme-pick-card").forEach((btn) => {
    const vid = btn.querySelector("video");
    if (vid) {
      btn.addEventListener("mouseenter", () => vid.play().catch(() => {}));
      btn.addEventListener("mouseleave", () => {
        vid.pause();
        vid.currentTime = 0;
      });
    }
    btn.addEventListener("click", () => {
      const pickedId = btn.dataset.pickMeme || "";
      $("#meme-picker-modal")?.classList.add("hidden");
      if (_memePickerCallback) _memePickerCallback(pickedId);
    });
  });
}

$("#inp-picker-meme-search")?.addEventListener("input", () => renderMemePickerGrid());

function openMemePicker(sceneIdxOrTitle, currentMemeId, onPicked) {
  const modal = $("#meme-picker-modal");
  if (!modal) return;
  _memePickerCallback = onPicked;
  _memePickerCurrentId = currentMemeId || "";
  const titleEl = $("#meme-picker-title");
  if (titleEl) {
    titleEl.textContent =
      typeof sceneIdxOrTitle === "string"
        ? sceneIdxOrTitle
        : `🎭 Chọn nhanh Meme chèn vào cảnh #${sceneIdxOrTitle + 1}`;
  }
  if ($("#inp-picker-meme-search")) $("#inp-picker-meme-search").value = "";
  _memePickerCat = "all";
  renderMemePickerGrid();
  modal.classList.remove("hidden");
}

$("#btn-close-meme-picker")?.addEventListener("click", () => {
  $("#meme-picker-modal")?.classList.add("hidden");
});
$("#meme-picker-modal")?.addEventListener("click", (ev) => {
  if (ev.target.id === "meme-picker-modal") $("#meme-picker-modal").classList.add("hidden");
});

const AUDIO_FX_LABELS = {
  dramatic_echo: "🔊 Echo vang",
  bass_boost: "💥 Bass Boost",
  megaphone_roast: "📢 Loa cà khịa",
};

function renderSceneSidePreview(sideEl, sc, idx, cardEl) {
  if (!sideEl) return;
  const meme = sc.meme_id ? (state.assets.memes || []).find((m) => m.id === sc.meme_id) : null;
  sideEl.classList.toggle("has-meme", Boolean(meme));

  const fxPills = [];
  if (sc.sfx) {
    fxPills.push(`<button type="button" class="fx-pill sfx" data-play-sfx="${escapeHtml(sc.sfx)}" title="Bấm nghe thử hiệu ứng âm thanh">🔔 ${escapeHtml(sc.sfx)}</button>`);
  }
  if (sc.audio_fx && sc.audio_fx !== "none" && AUDIO_FX_LABELS[sc.audio_fx]) {
    fxPills.push(`<span class="fx-pill afx">${AUDIO_FX_LABELS[sc.audio_fx]}</span>`);
  }
  if (sc.plot_twist_flash) {
    fxPills.push(`<span class="fx-pill flash">⚡ Flash đỏ</span>`);
  }

  if (meme) {
    const isGs = meme.type === "greenscreen";
    const badge = isGs ? "🟢 Phông xanh" : meme.type === "sticker" ? "✨ Sticker" : "🎬 Cắt cảnh";
    const src = `/assets/${meme.file}`;
    sideEl.innerHTML = `
      <div class="meme-stage">
        <video class="meme-corner-vid" src="${escapeHtml(src)}" muted loop playsinline autoplay preload="metadata"></video>
        <span class="meme-type-badge ${isGs ? "gs" : "cut"}">${badge}</span>
        <div class="meme-stage-btns">
          <button type="button" class="meme-mini-btn" data-meme-act="mute" title="Bật/tắt tiếng xem trước meme">🔇</button>
          <button type="button" class="meme-mini-btn" data-meme-act="pick" title="Đổi meme trực quan">🎨</button>
          <button type="button" class="meme-mini-btn del" data-meme-act="clear" title="Bỏ meme này">✕</button>
        </div>
      </div>
      <div class="meme-corner-title" title="${escapeHtml(meme.name)}">${escapeHtml(meme.name)}</div>
      <div class="scene-fx-pills">${fxPills.join("") || `<span class="muted-xs">${Number(meme.duration_sec || 1.8).toFixed(1)}s</span>`}</div>
    `;
  } else {
    sideEl.innerHTML = `
      <button type="button" class="meme-stage-empty" data-meme-act="pick" title="Bấm để xem & chọn meme chèn vào cảnh này">
        <span style="font-size:18px;line-height:1;">🎭</span>
        <span>Chưa chèn meme</span>
        <span style="color:#818cf8;font-weight:700;">+ Chọn trực quan</span>
      </button>
      ${fxPills.length ? `<div class="scene-fx-pills">${fxPills.join("")}</div>` : ""}
    `;
  }

  const vid = sideEl.querySelector(".meme-corner-vid");
  if (vid) {
    vid.play().catch(() => {});
  }

  sideEl.querySelector('[data-meme-act="mute"]')?.addEventListener("click", (ev) => {
    if (!vid) return;
    const willUnmute = vid.muted;
    if (willUnmute) {
      document.querySelectorAll(".meme-corner-vid").forEach((v) => {
        if (v !== vid) {
          v.muted = true;
          const mb = v.closest(".meme-stage")?.querySelector('[data-meme-act="mute"]');
          if (mb) mb.textContent = "🔇";
        }
      });
    }
    vid.muted = !willUnmute;
    vid.currentTime = 0;
    vid.play().catch(() => {});
    ev.currentTarget.textContent = vid.muted ? "🔇" : "🔊";
  });

  sideEl.querySelector('[data-meme-act="pick"]')?.addEventListener("click", () => {
    openMemePicker(idx, sc.meme_id || "", (pickedId) => {
      applySceneMemeChange(sc, pickedId || "", cardEl, sideEl, idx);
    });
  });

  sideEl.querySelector('[data-meme-act="clear"]')?.addEventListener("click", () => {
    applySceneMemeChange(sc, "", cardEl, sideEl, idx);
  });

  sideEl.querySelector("[data-play-sfx]")?.addEventListener("click", (ev) => {
    playSfxPreview(ev.currentTarget.dataset.playSfx);
  });
}

function renderInlineMemeChipHtml(memeId, attrName, idxVal, placeholder = "🎭 + Chèn / Thả Meme vào dòng này") {
  const m = memeId ? (state.assets.memes || []).find((x) => x.id === memeId) : null;
  if (!m) {
    return `<button type="button" class="inline-meme-chip empty" ${attrName}="${idxVal}" title="Bấm chọn Meme hoặc kéo thả Meme từ Khay vào đây">${placeholder}</button>`;
  }
  const src = `/assets/${m.file}`;
  const isGs = m.type === "greenscreen";
  return `
    <span class="inline-meme-chip" draggable="true" ${attrName}="${idxVal}" data-drag-meme-id="${escapeHtml(m.id)}" title="${escapeHtml(m.name)} (${Number(m.duration_sec || 1.8).toFixed(1)}s) — Bấm để đổi hoặc kéo sang chỗ khác">
      <video src="${escapeHtml(src)}" muted loop playsinline preload="metadata"></video>
      <span>${isGs ? "🟢" : "🎬"} ${escapeHtml(m.name)}</span>
      <button type="button" class="inline-meme-clear" ${attrName}-clear="${idxVal}" title="Bỏ meme này">✕</button>
    </span>`;
}

function makeSceneDropGap(insertIdx, totalScenes) {
  const gap = document.createElement("div");
  gap.className = "scene-drop-gap";
  gap.dataset.dropGap = String(insertIdx);
  gap.textContent =
    insertIdx === 0
      ? "🎯 Thả Meme / Cảnh lên đầu kịch bản"
      : insertIdx >= totalScenes
      ? "🎯 Thả Meme / Cảnh xuống cuối kịch bản"
      : `🎯 Thả Meme vào giữa cảnh #${insertIdx} và #${insertIdx + 1}`;
  gap.addEventListener("dragover", (ev) => {
    if (!_dragPayload || (_dragPayload.type !== "meme" && _dragPayload.type !== "scene")) return;
    ev.preventDefault();
    ev.dataTransfer.dropEffect = _dragPayload.type === "meme" ? "copy" : "move";
    gap.classList.add("drag-over-target");
  });
  gap.addEventListener("dragleave", () => gap.classList.remove("drag-over-target"));
  gap.addEventListener("drop", (ev) => {
    ev.preventDefault();
    gap.classList.remove("drag-over-target");
    const payload = _dragPayload;
    clearDragState();
    if (!payload || !state.script) return;
    if (payload.type === "meme" && payload.memeId) {
      insertStandaloneMemeScene(payload.memeId, insertIdx);
    } else if (payload.type === "scene" && typeof payload.fromIdx === "number") {
      const from = payload.fromIdx;
      let to = insertIdx;
      if (from === to || from + 1 === to) return;
      const [moved] = state.script.scenes.splice(from, 1);
      if (from < to) to -= 1;
      state.script.scenes.splice(to, 0, moved);
      renderScenesList();
      if ($("#scrape-status")) $("#scrape-status").textContent = `↕️ Đã di chuyển cảnh sang vị trí #${to + 1}!`;
    }
  });
  return gap;
}

function renderScenesList() {
  const scenes = state.script?.scenes || [];
  $("#scene-count").textContent = scenes.length;
  const list = $("#scenes-list");
  list.innerHTML = "";

  const memeOpts = `<option value="">Không chèn meme</option>` + state.assets.memes.map((m) => `<option value="${m.id}">${m.name}</option>`).join("");
  const sfxOpts = `<option value="">Không SFX</option>` + state.assets.sfx.map((s) => `<option value="${s.id}">${s.id}</option>`).join("");
  const voiceOpts = state.voices.map((v) => `<option value="${v.id}">${v.label}</option>`).join("");

  if (scenes.length) {
    list.appendChild(makeSceneDropGap(0, scenes.length));
  }

  scenes.forEach((sc, idx) => {
    const el = document.createElement("div");
    el.className = "scene-card";
    el.dataset.sceneIdx = String(idx);

    // ----- STANDALONE DRAGGABLE MEME CUTAWAY SCENE -----
    if (sc.kind === "meme_cutaway") {
      el.classList.add("is-meme-cutaway");
      const mObj = sc.meme_id ? (state.assets.memes || []).find((m) => m.id === sc.meme_id) : null;
      const mSrc = mObj ? `/assets/${mObj.file}` : "";
      el.innerHTML = `
        <div class="scene-top">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <span class="drag-handle" draggable="true" data-drag-scene="${idx}" title="Kéo thả để di chuyển cảnh Meme này đến bất kỳ vị trí nào">⋮⋮</span>
            <span class="pill fresh">#${idx + 1} · 🎭 Cảnh cắt Meme riêng</span>
            <strong>${escapeHtml(mObj ? mObj.name : "Chưa chọn Meme")}</strong>
          </div>
          <div style="display:flex;gap:6px;align-items:center;">
            <button class="btn secondary small" data-act="pick-cutaway-meme" style="padding:3px 9px;font-size:11.5px;">🎨 Đổi Meme</button>
            <button class="btn ghost small" data-act="move-up" ${idx === 0 ? "disabled" : ""}>↑</button>
            <button class="btn ghost small" data-act="move-down" ${idx === scenes.length - 1 ? "disabled" : ""}>↓</button>
            <button class="btn danger small" data-act="del" title="Xóa cảnh meme">✕</button>
          </div>
        </div>
        <div style="display:grid;grid-template-columns:160px minmax(0,1fr);gap:12px;align-items:center;">
          <div class="meme-stage">
            ${
              mSrc
                ? `<video class="meme-corner-vid" src="${escapeHtml(mSrc)}" muted loop playsinline autoplay preload="metadata"></video>`
                : `<button type="button" class="meme-stage-empty" data-act="pick-cutaway-meme">🎭 Chọn Meme</button>`
            }
          </div>
          <div style="display:flex;flex-direction:column;gap:8px;">
            <div class="scene-controls" style="margin-top:0;">
              <select class="select-clean compact" data-field="meme_id">${memeOpts}</select>
              <select class="select-clean compact" data-field="sfx">${sfxOpts}</select>
            </div>
            <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;">
              <label class="muted-xs" style="display:inline-flex;align-items:center;gap:5px;">
                ⏱️ Thời lượng tối đa:
                <input type="number" min="0" max="8" step="0.2" class="input-clean compact" data-field="meme_max_sec" value="${sc.meme_max_sec || 0}" style="width:68px;padding:3px 6px;" />s
                <i>(0 = chạy trọn clip gốc ${mObj ? Number(mObj.duration_sec || 1.8).toFixed(1) + "s" : ""})</i>
              </label>
            </div>
          </div>
        </div>
      `;
      el.querySelector('[data-field="meme_id"]').value = sc.meme_id || "";
      el.querySelector('[data-field="sfx"]').value = sc.sfx || "";
      el.querySelector(".meme-corner-vid")?.play().catch(() => {});

      const dragH = el.querySelector("[data-drag-scene]");
      dragH?.addEventListener("dragstart", (ev) => {
        _dragPayload = { type: "scene", fromIdx: idx };
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", JSON.stringify(_dragPayload));
        document.body.classList.add("is-dragging-scene");
        el.classList.add("is-dragging");
      });
      dragH?.addEventListener("dragend", () => clearDragState());

      el.addEventListener("dragover", (ev) => {
        if (_dragPayload?.type !== "meme") return;
        ev.preventDefault();
        el.classList.add("drag-over-target");
      });
      el.addEventListener("dragleave", () => el.classList.remove("drag-over-target"));
      el.addEventListener("drop", (ev) => {
        if (_dragPayload?.type !== "meme") return;
        ev.preventDefault();
        const mid = _dragPayload.memeId;
        clearDragState();
        sc.meme_id = mid;
        const nm = (state.assets.memes || []).find((x) => x.id === mid);
        sc.display_text = nm ? nm.name : mid;
        renderScenesList();
      });

      el.querySelectorAll('[data-act="pick-cutaway-meme"]').forEach((btn) =>
        btn.addEventListener("click", () => {
          openMemePicker(`🎭 Đổi Meme cho cảnh cắt #${idx + 1}`, sc.meme_id || "", (pickedId) => {
            if (!pickedId) {
              state.script.scenes.splice(idx, 1);
            } else {
              sc.meme_id = pickedId;
              const nm = (state.assets.memes || []).find((x) => x.id === pickedId);
              sc.display_text = nm ? nm.name : pickedId;
            }
            renderScenesList();
          });
        })
      );
      el.querySelector('[data-field="meme_id"]')?.addEventListener("change", (ev) => {
        sc.meme_id = ev.target.value || null;
        renderScenesList();
      });
      el.querySelector('[data-field="sfx"]')?.addEventListener("change", (ev) => {
        sc.sfx = ev.target.value || null;
      });
      el.querySelector('[data-field="meme_max_sec"]')?.addEventListener("input", (ev) => {
        const v = parseFloat(ev.target.value) || 0;
        sc.meme_max_sec = v > 0 ? v : null;
      });
      el.querySelector('[data-act="move-up"]')?.addEventListener("click", () => {
        if (idx <= 0) return;
        [scenes[idx - 1], scenes[idx]] = [scenes[idx], scenes[idx - 1]];
        renderScenesList();
      });
      el.querySelector('[data-act="move-down"]')?.addEventListener("click", () => {
        if (idx >= scenes.length - 1) return;
        [scenes[idx], scenes[idx + 1]] = [scenes[idx + 1], scenes[idx]];
        renderScenesList();
      });
      el.querySelector('[data-act="del"]')?.addEventListener("click", () => {
        scenes.splice(idx, 1);
        renderScenesList();
      });

      list.appendChild(el);
      list.appendChild(makeSceneDropGap(idx + 1, scenes.length));
      return;
    }

    const isX = sc.kind === "x_translate" && sc.x_data;
    const isChat = sc.kind === "chat_reveal";
    const isChain = sc.kind === "comment_chain" || sc.kind === "threads_stack";
    const isRawText = _rawTextModeScenes.has(sc.id);
    const hasImages = (sc.images || []).length > 0;
    const hasOcrApplied = hasImages && (sc.spoken_text || "").trim().length > (sc.display_text || "").trim().length + 18;
    const canSplitText = (sc.kind === "threads_post" || sc.kind === "threads_comment") && (sc.display_text || "").trim().length >= 36;

    const isPostScene = sc.kind === "threads_post" || sc.kind === "x_translate" || sc.kind === "chat_reveal";
    const effHideAuthor = Boolean((isPostScene ? state.script?.hide_post_author : state.script?.hide_comment_authors) || sc.hide_author);
    const effHideMentions = Boolean((!isPostScene && state.script?.hide_mentioned_names) || sc.hide_mentions);

    const chatBubblesHtml = isChat
      ? isRawText
        ? `<div class="chat-editor-head">
             <span class="muted-xs">💬 Chế độ nhập nhanh dạng văn bản (mỗi dòng 1 tin nhắn Nam: / Nữ:)</span>
             <button type="button" class="btn secondary small" data-act="toggle-raw-mode" style="padding:2px 8px;font-size:11px;">🎭 Chuyển sang kéo-thả từng tin nhắn</button>
           </div>
           <textarea rows="4" class="input-clean" data-field="chat_lines">${escapeHtml((sc.chat_messages || []).map((m) => `${m.sender === "right" ? "Nữ" : "Nam"}: ${m.text}`).join("\n"))}</textarea>`
        : `<div class="chat-editor-head">
             <span class="muted-xs">💬 <strong>Đoạn Chat (${(sc.chat_messages || []).length} tin nhắn)</strong> — Kéo thả Meme vào bất kỳ tin nhắn nào để chèn ngay giữa cuộc trò chuyện!</span>
             <div style="display:flex;gap:5px;">
               <button type="button" class="btn ghost small" data-act="toggle-raw-mode" style="padding:2px 8px;font-size:11px;">📝 Sửa dạng text</button>
               <button type="button" class="btn secondary small" data-act="add-chat-msg" style="padding:2px 8px;font-size:11px;">+ Thêm tin nhắn</button>
             </div>
           </div>
           <div class="chat-editor-list">
             ${(sc.chat_messages || [])
               .map(
                 (m, mi) => `
                   <div class="chat-bubble-row side-${m.sender === "right" ? "right" : "left"} ${m.is_twist ? "is-twist" : ""}" data-chat-row="${mi}">
                     <div class="chat-bubble-top">
                       <span class="drag-handle" draggable="true" data-drag-chat="${mi}" title="Kéo thả để đổi thứ tự tin nhắn">⋮⋮</span>
                       <button type="button" class="chat-sender-btn ${m.sender === "right" ? "right" : "left"}" data-chat-sender="${mi}" title="Bấm để đổi bên Trái (Nam) / Phải (Nữ)">${m.sender === "right" ? "👩 Nữ (Phải)" : "👨 Nam (Trái)"}</button>
                       <select class="select-clean compact" data-chat-voice="${mi}" style="width:155px;padding:2px 6px;font-size:11px;">${voiceOpts}</select>
                       <select class="select-clean compact" data-chat-sfx="${mi}" style="width:112px;padding:2px 6px;font-size:11px;">${sfxOpts}</select>
                       <label class="muted-xs" style="display:inline-flex;align-items:center;gap:3px;cursor:pointer;margin-left:auto;" title="Nhấn Zoom Punch & Twist cho tin nhắn này">
                         <input type="checkbox" data-chat-twist="${mi}" ${m.is_twist ? "checked" : ""} />
                         <span>⚡ Twist</span>
                       </label>
                       <button type="button" class="btn ghost small" data-chat-del="${mi}" style="padding:1px 6px;font-size:11px;color:#fca5a5;" title="Xóa tin nhắn này">✕</button>
                     </div>
                     <textarea rows="1" class="input-clean nested-reply-input" data-chat-text="${mi}" placeholder="Nội dung tin nhắn...">${escapeHtml(m.text || "")}</textarea>
                     <div class="inline-meme-bar">
                       <span class="muted-xs">🎭 Meme ngay sau/trong tin nhắn #${mi + 1}:</span>
                       ${renderInlineMemeChipHtml(m.meme_id, "data-chat-meme-pick", mi, "🎭 + Chèn / Thả Meme vào tin nhắn này")}
                     </div>
                   </div>`
               )
               .join("")}
           </div>`
      : "";

    const chainItemsHtml = isChain
      ? isRawText
        ? `<div class="chat-editor-head">
             <span class="muted-xs">💡 Dòng bắt đầu bằng <code>&gt;</code> là phản hồi lồng; thêm <code>[TWIST]</code> để nhấn câu chốt</span>
             <button type="button" class="btn secondary small" data-act="toggle-raw-mode" style="padding:2px 8px;font-size:11px;">🎭 Chuyển sang kéo-thả từng dòng</button>
           </div>
           <textarea rows="4" class="input-clean" data-field="chain_lines" placeholder="Mỗi dòng 1 comment nối tiếp...">${escapeHtml(
             (sc.chain_items || [])
               .map((it) => `${it.is_reply ? "> " : ""}${it.author}: ${String(it.text || "").replace(/\s*\n+\s*/g, " ")}${it.is_twist ? " [TWIST]" : ""}`)
               .join("\n")
           )}</textarea>`
        : `<div class="chat-editor-head">
             <span class="muted-xs">🧵 <strong>Chuỗi bình luận (${(sc.chain_items || []).length} dòng)</strong> — Chèn / kéo thả Meme riêng cho từng bình luận!</span>
             <div style="display:flex;gap:5px;">
               <button type="button" class="btn ghost small" data-act="toggle-raw-mode" style="padding:2px 8px;font-size:11px;">📝 Sửa dạng text</button>
               <button type="button" class="btn secondary small" data-act="add-chain-item" style="padding:2px 8px;font-size:11px;">+ Thêm dòng</button>
             </div>
           </div>
           <div class="chain-editor-list">
             ${(sc.chain_items || [])
               .map((it, ci) => {
                 const cImgs = (it.images || [])
                   .map(
                     (u, imIdx) =>
                       `<div class="thumb-wrap"><img class="thumb-img small" src="${escapeHtml(imgProxyUrl(u))}" title="${escapeHtml(it.author)}" onerror="this.closest('.thumb-wrap')?.remove()" /><button class="thumb-del" data-del-chain-img="${ci}:${imIdx}" title="Bỏ ảnh này">✕</button></div>`
                   )
                   .join("");
                 return `
                   <div class="chain-item-row ${it.is_reply ? "is-reply" : ""} ${it.is_twist ? "is-twist" : ""}" data-chain-row="${ci}">
                     <div class="chat-bubble-top">
                       <span class="drag-handle" draggable="true" data-drag-chain="${ci}" title="Kéo thả để đổi thứ tự bình luận">⋮⋮</span>
                       <button type="button" class="chat-sender-btn ${it.is_reply ? "right" : "left"}" data-chain-rep="${ci}" title="Chuyển giữa Comment chính và Phản hồi lồng (↳)">${it.is_reply ? "↳ Rep" : "💬 Gốc"}</button>
                       <input type="text" class="input-clean compact" data-chain-author="${ci}" value="${escapeHtml(it.author || "")}" style="width:120px;padding:2px 6px;font-size:11.5px;" placeholder="Tác giả" />
                       <select class="select-clean compact" data-chain-voice="${ci}" style="width:145px;padding:2px 6px;font-size:11px;">${voiceOpts}</select>
                       <select class="select-clean compact" data-chain-sfx="${ci}" style="width:105px;padding:2px 6px;font-size:11px;">${sfxOpts}</select>
                       <label class="muted-xs" style="display:inline-flex;align-items:center;gap:3px;cursor:pointer;margin-left:auto;">
                         <input type="checkbox" data-chain-twist="${ci}" ${it.is_twist ? "checked" : ""} />
                         <span>⚡ Twist</span>
                       </label>
                       <button type="button" class="btn ghost small" data-chain-del="${ci}" style="padding:1px 6px;font-size:11px;color:#fca5a5;" title="Xóa dòng này">✕</button>
                     </div>
                     <textarea rows="1" class="input-clean nested-reply-input" data-chain-text="${ci}" placeholder="Nội dung bình luận...">${escapeHtml(it.text || "")}</textarea>
                     ${cImgs ? `<div class="thumb-strip" style="margin-top:2px;">${cImgs}</div>` : ""}
                     <div class="inline-meme-bar">
                       <span class="muted-xs">🎭 Meme dòng #${ci + 1}:</span>
                       ${renderInlineMemeChipHtml(it.meme_id, "data-chain-meme-pick", ci, "🎭 + Chèn / Thả Meme vào bình luận này")}
                     </div>
                   </div>`;
               })
               .join("")}
           </div>`
      : "";

    el.innerHTML = `
      <div class="scene-top">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <span class="drag-handle" draggable="true" data-drag-scene="${idx}" title="Kéo thả để sắp xếp lại thứ tự cảnh">⋮⋮</span>
          <span class="pill neutral">#${idx + 1} · ${sc.kind}</span>
          <strong>@${escapeHtml(sc.author || "user")}</strong>
          ${effHideAuthor ? `<span class="privacy-pill-on" title="Tên & avatar người này sẽ được che khi xuất video">🙈 Che tên</span>` : ""}
          ${effHideMentions ? `<span class="privacy-pill-on" title="Tên riêng & @tag trong nội dung cảnh này sẽ được che">🏷️ Che @/tên</span>` : ""}
          ${
            sc.kind === "comment_chain"
              ? `<select class="select-clean compact" data-field="card_platform" style="width:115px;padding:3px 7px;font-size:11px;">
                   <option value="facebook">📘 Facebook</option>
                   <option value="youtube">📺 YouTube</option>
                   <option value="tiktok">🎵 TikTok</option>
                   <option value="threads">🧵 Threads</option>
                 </select>`
              : ""
          }
        </div>
        <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
          <label class="muted-xs" style="display:flex;align-items:center;gap:3px;cursor:pointer;" title="Chọn riêng che tên & avatar người ở cảnh này">
            <input type="checkbox" data-field="hide_author" ${sc.hide_author ? "checked" : ""} />
            <span>🙈 Che tên</span>
          </label>
          <label class="muted-xs" style="display:flex;align-items:center;gap:3px;cursor:pointer;" title="Chọn riêng che @tag / tên người bên trong nội dung cảnh này">
            <input type="checkbox" data-field="hide_mentions" ${sc.hide_mentions ? "checked" : ""} />
            <span>🏷️ Che @/tên</span>
          </label>
          <label class="muted-xs" style="display:flex;align-items:center;gap:4px;cursor:pointer;" title="Nháy màn hình đỏ kiểu Plot Twist">
            <input type="checkbox" data-field="plot_twist_flash" ${sc.plot_twist_flash ? "checked" : ""} />
            <span>⚡ Flash đỏ</span>
          </label>
          ${canSplitText ? `<button class="btn ghost small" data-act="split-scene" title="Tách đoạn văn dài này làm 2 cảnh để chèn Meme vào giữa!">✂️ Tách</button>` : ""}
          <button class="btn ghost small" data-act="move-up" title="Đẩy cảnh lên trên" ${idx === 0 ? "disabled" : ""}>↑</button>
          <button class="btn ghost small" data-act="move-down" title="Đẩy cảnh xuống dưới" ${idx === scenes.length - 1 ? "disabled" : ""}>↓</button>
          <button class="btn ghost small" data-act="preview-tts" title="Nghe thử giọng đọc cảnh này">🔊</button>
          <button class="btn danger small" data-act="del" title="Xóa cảnh">✕</button>
        </div>
      </div>

      <div class="scene-layout">
        <div class="scene-main">
          ${
            isX
              ? `<div class="grid-2" style="gap:8px;">
                   <textarea rows="2" class="input-clean" data-field="x_orig" placeholder="Tiếng Trung gốc">${escapeHtml(sc.x_data.original_text)}</textarea>
                   <textarea rows="2" class="input-clean" data-field="x_trans" placeholder="Bản dịch">${escapeHtml(sc.x_data.translated_text)}</textarea>
                 </div>`
              : isChat
              ? chatBubblesHtml
              : isChain
              ? chainItemsHtml
              : `<textarea rows="2" class="input-clean" data-field="display_text" placeholder="Nội dung thẻ (có thể để trống nếu chỉ hiện ảnh)">${escapeHtml(sc.display_text)}</textarea>
                 ${
                   hasImages || (sc.videos || []).length
                     ? `<div class="thumb-strip">${(sc.images || [])
                         .map(
                           (u, imIdx) =>
                             `<div class="thumb-wrap"><img class="thumb-img" src="${escapeHtml(imgProxyUrl(u))}" onerror="this.closest('.thumb-wrap')?.remove()" /><button class="thumb-del" data-del-img="${imIdx}" title="Bỏ ảnh này">✕</button></div>`
                         )
                         .join("")}${(sc.videos || [])
                         .map((u, vIdx) =>
                           u && !u.includes("/post/")
                             ? `<div class="thumb-wrap"><video class="thumb-vid" src="${escapeHtml(videoProxyUrl(u))}" muted loop playsinline preload="metadata" onmouseenter="this.play().catch(()=>{})" onmouseleave="this.pause()"></video><button class="thumb-del" data-del-vid="${vIdx}" title="Bỏ video này">✕</button></div>`
                             : `<div class="thumb-wrap"><span class="pill fresh" style="padding:6px 10px;">🎬 Video đính kèm</span><button class="thumb-del" data-del-vid="${vIdx}" title="Bỏ video này">✕</button></div>`
                         )
                         .join("")}</div>${
                           (sc.videos || []).length
                             ? `<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:6px;">
                                  <button type="button" class="btn secondary small" data-act="trim-scene-vid" style="padding:3px 10px;font-size:11.5px;" title="Mở trình cắt clip trực quan để cắt ngắn video đính kèm">✂️ Cắt clip trực quan</button>
                                  <label class="muted-xs" style="display:inline-flex;align-items:center;gap:4px;">Từ <input type="number" min="0" step="1" class="input-clean compact" data-field="video_start_sec" value="${sc.video_start_sec || 0}" style="width:64px;padding:3px 6px;" />s</label>
                                  <label class="muted-xs" style="display:inline-flex;align-items:center;gap:4px;">Lấy tối đa <input type="number" min="0" step="1" class="input-clean compact" data-field="video_max_sec" value="${sc.video_max_sec || 0}" style="width:64px;padding:3px 6px;" />s <i>(0 = lấy hết clip gốc)</i></label>
                                </div>`
                             : ""
                         }`
                     : ""
                 }
                 <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:6px;">
                   <button class="link-toggle" data-act="toggle-tts">Chỉnh lời đọc TTS riêng ▾</button>
                   ${
                     hasImages
                       ? `<button type="button" class="btn ${hasOcrApplied ? "ghost" : "secondary"} small" data-act="ocr-scene" style="padding:2px 8px;font-size:11.5px;" title="Chủ động quét chữ / đoạn chat trong ảnh của cảnh này">${hasOcrApplied ? "🔄 Đọc lại ảnh" : "📷 Đọc chữ trong ảnh"}</button>`
                       : ""
                   }
                   ${
                     hasOcrApplied
                       ? `<button type="button" class="btn ghost small" data-act="clear-ocr-scene" style="padding:2px 8px;font-size:11.5px;color:#fca5a5;" title="Chỉ đọc caption gốc, không đọc chữ trong ảnh">🧹 Chỉ đọc caption gốc</button>`
                       : ""
                   }
                 </div>
                 <textarea rows="${hasOcrApplied ? 3 : 2}" class="input-clean ${hasOcrApplied ? "" : "hidden"}" data-field="spoken_text" style="margin-top:6px;" placeholder="Lời đọc TTS cho cảnh này...">${escapeHtml(sc.spoken_text || sc.display_text)}</textarea>
                 ${
                   sc.kind === "threads_comment" && ((sc.nested_replies || []).length || sc.blocked_reply_ads_count > 0)
                     ? (() => {
                         const nrs = sc.nested_replies || [];
                         const onCnt = nrs.filter((r) => r.enabled).length;
                         const nrRows = nrs
                           .map((nr, rIdx) => {
                             const nrTag =
                               nr.filter_tag === "author_reply"
                                 ? `<span class="cmt-tag-pill featured" title="${escapeHtml(nr.filter_reason || "")}">✍️ Tác giả rep chất</span>`
                                 : nr.filter_tag === "featured"
                                 ? `<span class="cmt-tag-pill featured" title="${escapeHtml(nr.filter_reason || "")}">🔥 Rep chất</span>`
                                 : nr.filter_tag === "filler"
                                 ? `<span class="cmt-tag-pill muted" title="${escapeHtml(nr.filter_reason || "")}">💬 Nhạt / Lạc đề</span>`
                                 : nr.filter_tag === "low_engagement"
                                 ? `<span class="cmt-tag-pill muted" title="${escapeHtml(nr.filter_reason || "")}">💬 Ít tim (tắt sẵn)</span>`
                                 : "";
                             const nrImgs = (nr.images || [])
                               .map(
                                 (u, ni) =>
                                   `<div class="thumb-wrap"><img class="thumb-img small" src="${escapeHtml(imgProxyUrl(u))}" onerror="this.closest('.thumb-wrap')?.remove()" /><button class="thumb-del" data-del-nr-img="${rIdx}:${ni}" title="Bỏ ảnh này">✕</button></div>`
                               )
                               .join("");
                             return `
                               <div class="nested-reply-row ${nr.enabled ? "is-on" : "is-off"}" data-nr-idx="${rIdx}">
                                 <input type="checkbox" class="nested-reply-cb" data-nr-toggle="${rIdx}" ${nr.enabled ? "checked" : ""} title="Tích để hiện phản hồi này ngay dưới Top Comment khi xuất video" />
                                 <div class="nested-reply-main">
                                   <div class="nested-reply-meta">
                                     <span>↳</span>
                                     <strong>@${escapeHtml(nr.author || "user")}</strong>
                                     ${nr.is_author ? `<span class="cmt-author-badge">✍️ Tác giả</span>` : ""}
                                     <span>♥ ${escapeHtml(nr.likes || "0")}</span>
                                     ${nrTag}
                                     <select class="select-clean compact" data-nr-voice="${rIdx}" style="width:155px;padding:2px 6px;font-size:11px;margin-left:auto;">${voiceOpts}</select>
                                     <label class="muted-xs" style="display:inline-flex;align-items:center;gap:3px;cursor:pointer;" title="Nhấn khung đỏ câu chốt (Twist) cho phản hồi này">
                                       <input type="checkbox" data-nr-twist="${rIdx}" ${nr.is_twist ? "checked" : ""} />
                                       <span>⚡ Twist</span>
                                     </label>
                                     <button type="button" class="btn ghost small" data-nr-del="${rIdx}" style="padding:1px 6px;font-size:11px;color:#fca5a5;" title="Xóa phản hồi này">✕</button>
                                   </div>
                                   <textarea rows="1" class="input-clean nested-reply-input" data-nr-text="${rIdx}" placeholder="Nội dung phản hồi...">${escapeHtml(nr.text || "")}</textarea>
                                   ${nrImgs ? `<div class="thumb-strip" style="margin-top:4px;">${nrImgs}</div>` : ""}
                                   <div class="inline-meme-bar">
                                     ${renderInlineMemeChipHtml(nr.meme_id, "data-nr-meme-pick", rIdx, "🎭 + Chèn / Thả Meme cho rep này")}
                                     <select class="select-clean compact" data-nr-sfx="${rIdx}" style="width:105px;padding:2px 5px;font-size:10.5px;">${sfxOpts}</select>
                                   </div>
                                 </div>
                               </div>`;
                           })
                           .join("");
                         return `
                           <div class="nested-replies-box">
                             <div class="nested-replies-head">
                               <strong>💬 Phản hồi dưới comment này (${onCnt}/${nrs.length} đang bật)</strong>
                               ${
                                 sc.blocked_reply_ads_count > 0
                                   ? `<span class="cmt-tag-pill ad" title="Hệ thống đã tự chặn các phản hồi tự rep bán hàng / quảng cáo / seeding">🛡️ Đã chặn ${sc.blocked_reply_ads_count} rep quảng cáo</span>`
                                   : ""
                               }
                               <button type="button" class="btn ghost small" data-act="add-nested-reply" style="margin-left:auto;padding:2px 8px;font-size:11px;">+ Thêm rep</button>
                             </div>
                             ${nrRows}
                           </div>`;
                       })()
                     : sc.kind === "threads_comment"
                     ? `<div style="margin-top:6px;"><button type="button" class="btn ghost small" data-act="add-nested-reply" style="padding:2px 8px;font-size:11px;opacity:0.78;">💬 + Thêm phản hồi dưới comment này</button></div>`
                     : ""
                 }`
          }

          <div class="scene-controls">
            <select class="select-clean compact" data-field="voice_id">${voiceOpts}</select>
            <select class="select-clean compact" data-field="meme_id">${memeOpts}</select>
            <select class="select-clean compact" data-field="sfx">${sfxOpts}</select>
            <select class="select-clean compact" data-field="audio_fx" title="Hiệu ứng tăng âm / Echo kịch tính">
              <option value="none">FX tiếng: Bình thường</option>
              <option value="dramatic_echo">🔊 Echo vang kịch tính</option>
              <option value="bass_boost">💥 Tăng âm Bass Boost</option>
              <option value="megaphone_roast">📢 Loa cà khịa</option>
            </select>
          </div>
          ${sc.meme_reason ? `<div class="meme-hint">💡 ${escapeHtml(sc.meme_reason)}</div>` : ""}
        </div>

        <div class="scene-side-preview" data-role="side-preview"></div>
      </div>
    `;

    el.querySelector('[data-field="voice_id"]').value = sc.voice_id || "nu_tre";
    el.querySelector('[data-field="meme_id"]').value = sc.meme_id || "";
    el.querySelector('[data-field="sfx"]').value = sc.sfx || "";
    if (el.querySelector('[data-field="audio_fx"]')) {
      el.querySelector('[data-field="audio_fx"]').value = sc.audio_fx || "none";
    }
    if (sc.kind === "comment_chain" && el.querySelector('[data-field="card_platform"]')) {
      el.querySelector('[data-field="card_platform"]').value = sc.card_platform || "facebook";
    }
    if (Array.isArray(sc.nested_replies)) {
      sc.nested_replies.forEach((nr, rIdx) => {
        const selV = el.querySelector(`[data-nr-voice="${rIdx}"]`);
        if (selV) selV.value = nr.voice_id || "nu_tre";
        const selS = el.querySelector(`[data-nr-sfx="${rIdx}"]`);
        if (selS) selS.value = nr.sfx || "";
      });
    }
    if (isChat && !isRawText && Array.isArray(sc.chat_messages)) {
      sc.chat_messages.forEach((m, mi) => {
        const sv = el.querySelector(`[data-chat-voice="${mi}"]`);
        if (sv) sv.value = m.voice_id || (m.sender === "right" ? "nu_tre" : "nam_tram");
        const ss = el.querySelector(`[data-chat-sfx="${mi}"]`);
        if (ss) ss.value = m.sfx || "";
      });
    }
    if (isChain && !isRawText && Array.isArray(sc.chain_items)) {
      sc.chain_items.forEach((it, ci) => {
        const sv = el.querySelector(`[data-chain-voice="${ci}"]`);
        if (sv) sv.value = it.voice_id || (ci % 2 === 0 ? "nam_hai" : "nu_tre");
        const ss = el.querySelector(`[data-chain-sfx="${ci}"]`);
        if (ss) ss.value = it.sfx || "";
      });
    }

    // Play mini inline meme videos on hover
    el.querySelectorAll(".inline-meme-chip video").forEach((v) => {
      const chip = v.closest(".inline-meme-chip");
      chip?.addEventListener("mouseenter", () => v.play().catch(() => {}));
      chip?.addEventListener("mouseleave", () => {
        v.pause();
        v.currentTime = 0;
      });
    });

    // Scene card drag-handle for reordering
    const sceneDragH = el.querySelector("[data-drag-scene]");
    sceneDragH?.addEventListener("dragstart", (ev) => {
      _dragPayload = { type: "scene", fromIdx: idx };
      ev.dataTransfer.effectAllowed = "move";
      ev.dataTransfer.setData("text/plain", JSON.stringify(_dragPayload));
      document.body.classList.add("is-dragging-scene");
      el.classList.add("is-dragging");
    });
    sceneDragH?.addEventListener("dragend", () => clearDragState());

    // Split long scene into 2 scenes so user can drop a meme mid-story!
    el.querySelector('[data-act="split-scene"]')?.addEventListener("click", () => {
      const raw = (sc.display_text || "").trim();
      if (!raw) return;
      const lines = raw.split(/\n+/).map((x) => x.trim()).filter(Boolean);
      let partA = "";
      let partB = "";
      if (lines.length >= 2) {
        const mid = Math.ceil(lines.length / 2);
        partA = lines.slice(0, mid).join("\n");
        partB = lines.slice(mid).join("\n");
      } else {
        const sents = raw.split(/(?<=[.!?…])\s+/).filter(Boolean);
        if (sents.length >= 2) {
          const mid = Math.ceil(sents.length / 2);
          partA = sents.slice(0, mid).join(" ");
          partB = sents.slice(mid).join(" ");
        } else {
          const words = raw.split(/\s+/);
          const mid = Math.ceil(words.length / 2);
          partA = words.slice(0, mid).join(" ");
          partB = words.slice(mid).join(" ");
        }
      }
      if (!partA || !partB) return;
      sc.display_text = partA;
      sc.spoken_text = partA;
      const second = {
        ...JSON.parse(JSON.stringify(sc)),
        id: "scene_split_" + Date.now(),
        display_text: partB,
        spoken_text: partB,
        images: [],
        videos: [],
        nested_replies: [],
        meme_reason: null,
      };
      sc.meme_id = null;
      sc.meme_reason = null;
      scenes.splice(idx + 1, 0, second);
      renderScenesList();
      if ($("#scrape-status")) {
        $("#scrape-status").textContent = `✂️ Đã tách cảnh #${idx + 1} thành 2 phần — giờ bro có thể kéo thả Meme vào giữa 2 phần này!`;
      }
    });

    // Toggle raw text vs interactive per-message mode on chat_reveal / comment_chain
    el.querySelector('[data-act="toggle-raw-mode"]')?.addEventListener("click", () => {
      if (_rawTextModeScenes.has(sc.id)) _rawTextModeScenes.delete(sc.id);
      else _rawTextModeScenes.add(sc.id);
      renderScenesList();
    });

    // ---- INTERACTIVE CHAT BUBBLE HANDLERS (mid-chat memes + drag-drop!) ----
    el.querySelector('[data-act="add-chat-msg"]')?.addEventListener("click", () => {
      if (!Array.isArray(sc.chat_messages)) sc.chat_messages = [];
      const last = sc.chat_messages[sc.chat_messages.length - 1];
      const nextRight = last ? last.sender !== "right" : false;
      sc.chat_messages.push({
        sender: nextRight ? "right" : "left",
        name: nextRight ? "Nữ" : "Nam",
        text: "",
        spoken_text: "",
        voice_id: nextRight ? "nu_tre" : "nam_tram",
        is_twist: false,
        sfx: state.autoSfx ? "pop" : null,
        audio_fx: "none",
        meme_id: null,
      });
      renderScenesList();
    });

    el.querySelectorAll("[data-chat-sender]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mi = parseInt(btn.dataset.chatSender, 10);
        const m = sc.chat_messages?.[mi];
        if (!m) return;
        const toRight = m.sender !== "right";
        m.sender = toRight ? "right" : "left";
        m.name = toRight ? "Nữ" : "Nam";
        m.voice_id = toRight ? "nu_tre" : "nam_tram";
        renderScenesList();
      });
    });
    el.querySelectorAll("[data-chat-voice]").forEach((sel) => {
      sel.addEventListener("change", (ev) => {
        const mi = parseInt(sel.dataset.chatVoice, 10);
        if (sc.chat_messages?.[mi]) sc.chat_messages[mi].voice_id = ev.target.value;
      });
    });
    el.querySelectorAll("[data-chat-sfx]").forEach((sel) => {
      sel.addEventListener("change", (ev) => {
        const mi = parseInt(sel.dataset.chatSfx, 10);
        if (sc.chat_messages?.[mi]) sc.chat_messages[mi].sfx = ev.target.value || null;
      });
    });
    el.querySelectorAll("[data-chat-twist]").forEach((cb) => {
      cb.addEventListener("change", (ev) => {
        const mi = parseInt(cb.dataset.chatTwist, 10);
        if (sc.chat_messages?.[mi]) {
          sc.chat_messages[mi].is_twist = Boolean(ev.target.checked);
          renderScenesList();
        }
      });
    });
    el.querySelectorAll("[data-chat-text]").forEach((ta) => {
      ta.addEventListener("input", (ev) => {
        const mi = parseInt(ta.dataset.chatText, 10);
        if (sc.chat_messages?.[mi]) {
          sc.chat_messages[mi].text = ev.target.value;
          sc.chat_messages[mi].spoken_text = ev.target.value;
        }
      });
    });
    el.querySelectorAll("[data-chat-del]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mi = parseInt(btn.dataset.chatDel, 10);
        sc.chat_messages?.splice(mi, 1);
        renderScenesList();
      });
    });
    el.querySelectorAll("[data-chat-meme-pick]").forEach((chip) => {
      chip.addEventListener("click", (ev) => {
        if (ev.target.closest("[data-chat-meme-pick-clear]")) return;
        const mi = parseInt(chip.dataset.chatMemePick, 10);
        const m = sc.chat_messages?.[mi];
        if (!m) return;
        openMemePicker(`🎭 Chèn Meme vào tin nhắn #${mi + 1} (Cảnh #${idx + 1})`, m.meme_id || "", (pickedId) => {
          applyItemMemeChange(m, pickedId || "");
          renderScenesList();
        });
      });
      if (chip.dataset.dragMemeId) {
        chip.addEventListener("dragstart", (ev) => {
          ev.stopPropagation();
          _dragPayload = { type: "meme", memeId: chip.dataset.dragMemeId };
          ev.dataTransfer.effectAllowed = "copyMove";
          ev.dataTransfer.setData("text/plain", JSON.stringify(_dragPayload));
          document.body.classList.add("is-dragging-meme");
        });
        chip.addEventListener("dragend", () => clearDragState());
      }
    });
    el.querySelectorAll("[data-chat-meme-pick-clear]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const mi = parseInt(btn.dataset.chatMemePickClear, 10);
        const m = sc.chat_messages?.[mi];
        if (m) {
          applyItemMemeChange(m, "");
          renderScenesList();
        }
      });
    });
    // Chat bubble drag reorder & meme drop target!
    el.querySelectorAll("[data-drag-chat]").forEach((h) => {
      h.addEventListener("dragstart", (ev) => {
        ev.stopPropagation();
        const fromMi = parseInt(h.dataset.dragChat, 10);
        _dragPayload = { type: "chat_msg", sceneIdx: idx, fromMi };
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", JSON.stringify(_dragPayload));
        h.closest(".chat-bubble-row")?.classList.add("is-dragging");
      });
      h.addEventListener("dragend", () => clearDragState());
    });
    el.querySelectorAll("[data-chat-row]").forEach((row) => {
      const mi = parseInt(row.dataset.chatRow, 10);
      row.addEventListener("dragover", (ev) => {
        if (!_dragPayload) return;
        if (_dragPayload.type === "meme" || (_dragPayload.type === "chat_msg" && _dragPayload.sceneIdx === idx)) {
          ev.preventDefault();
          ev.stopPropagation();
          row.classList.add("drag-over-target");
        }
      });
      row.addEventListener("dragleave", () => row.classList.remove("drag-over-target"));
      row.addEventListener("drop", (ev) => {
        if (!_dragPayload) return;
        if (_dragPayload.type === "meme" && _dragPayload.memeId) {
          ev.preventDefault();
          ev.stopPropagation();
          const mid = _dragPayload.memeId;
          clearDragState();
          const m = sc.chat_messages?.[mi];
          if (m) {
            applyItemMemeChange(m, mid);
            renderScenesList();
            if ($("#scrape-status")) $("#scrape-status").textContent = `🎭 Đã thả Meme vào tin nhắn #${mi + 1} trong đoạn chat!`;
          }
        } else if (_dragPayload.type === "chat_msg" && _dragPayload.sceneIdx === idx) {
          ev.preventDefault();
          ev.stopPropagation();
          const fromMi = _dragPayload.fromMi;
          clearDragState();
          if (fromMi !== mi && sc.chat_messages?.[fromMi]) {
            const [moved] = sc.chat_messages.splice(fromMi, 1);
            sc.chat_messages.splice(mi, 0, moved);
            renderScenesList();
          }
        }
      });
    });

    // ---- INTERACTIVE COMMENT CHAIN / THREADS STACK HANDLERS ----
    el.querySelector('[data-act="add-chain-item"]')?.addEventListener("click", () => {
      if (!Array.isArray(sc.chain_items)) sc.chain_items = [];
      sc.chain_items.push({
        author: "netizen_" + (sc.chain_items.length + 1),
        timestamp: "2 phút",
        text: "",
        spoken_text: "",
        voice_id: sc.chain_items.length % 2 === 0 ? "nam_hai" : "nu_tre",
        images: [],
        likes: "168",
        is_reply: sc.chain_items.length > 0,
        is_twist: false,
        sfx: state.autoSfx ? "pop" : null,
        audio_fx: "none",
        meme_id: null,
      });
      renderScenesList();
    });
    el.querySelectorAll("[data-chain-rep]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const ci = parseInt(btn.dataset.chainRep, 10);
        if (sc.chain_items?.[ci]) {
          sc.chain_items[ci].is_reply = !sc.chain_items[ci].is_reply;
          renderScenesList();
        }
      });
    });
    el.querySelectorAll("[data-chain-author]").forEach((inp) => {
      inp.addEventListener("input", (ev) => {
        const ci = parseInt(inp.dataset.chainAuthor, 10);
        if (sc.chain_items?.[ci]) sc.chain_items[ci].author = ev.target.value;
      });
    });
    el.querySelectorAll("[data-chain-voice]").forEach((sel) => {
      sel.addEventListener("change", (ev) => {
        const ci = parseInt(sel.dataset.chainVoice, 10);
        if (sc.chain_items?.[ci]) sc.chain_items[ci].voice_id = ev.target.value;
      });
    });
    el.querySelectorAll("[data-chain-sfx]").forEach((sel) => {
      sel.addEventListener("change", (ev) => {
        const ci = parseInt(sel.dataset.chainSfx, 10);
        if (sc.chain_items?.[ci]) sc.chain_items[ci].sfx = ev.target.value || null;
      });
    });
    el.querySelectorAll("[data-chain-twist]").forEach((cb) => {
      cb.addEventListener("change", (ev) => {
        const ci = parseInt(cb.dataset.chainTwist, 10);
        if (sc.chain_items?.[ci]) {
          sc.chain_items[ci].is_twist = Boolean(ev.target.checked);
          renderScenesList();
        }
      });
    });
    el.querySelectorAll("[data-chain-text]").forEach((ta) => {
      ta.addEventListener("input", (ev) => {
        const ci = parseInt(ta.dataset.chainText, 10);
        if (sc.chain_items?.[ci]) {
          sc.chain_items[ci].text = ev.target.value;
          sc.chain_items[ci].spoken_text = ev.target.value;
        }
      });
    });
    el.querySelectorAll("[data-chain-del]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const ci = parseInt(btn.dataset.chainDel, 10);
        sc.chain_items?.splice(ci, 1);
        renderScenesList();
      });
    });
    el.querySelectorAll("[data-chain-meme-pick]").forEach((chip) => {
      chip.addEventListener("click", (ev) => {
        if (ev.target.closest("[data-chain-meme-pick-clear]")) return;
        const ci = parseInt(chip.dataset.chainMemePick, 10);
        const it = sc.chain_items?.[ci];
        if (!it) return;
        openMemePicker(`🎭 Chèn Meme vào bình luận #${ci + 1} (Cảnh #${idx + 1})`, it.meme_id || "", (pickedId) => {
          applyItemMemeChange(it, pickedId || "");
          renderScenesList();
        });
      });
    });
    el.querySelectorAll("[data-chain-meme-pick-clear]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const ci = parseInt(btn.dataset.chainMemePickClear, 10);
        const it = sc.chain_items?.[ci];
        if (it) {
          applyItemMemeChange(it, "");
          renderScenesList();
        }
      });
    });
    el.querySelectorAll("[data-drag-chain]").forEach((h) => {
      h.addEventListener("dragstart", (ev) => {
        ev.stopPropagation();
        const fromCi = parseInt(h.dataset.dragChain, 10);
        _dragPayload = { type: "chain_item", sceneIdx: idx, fromCi };
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", JSON.stringify(_dragPayload));
        h.closest(".chain-item-row")?.classList.add("is-dragging");
      });
      h.addEventListener("dragend", () => clearDragState());
    });
    el.querySelectorAll("[data-chain-row]").forEach((row) => {
      const ci = parseInt(row.dataset.chainRow, 10);
      row.addEventListener("dragover", (ev) => {
        if (!_dragPayload) return;
        if (_dragPayload.type === "meme" || (_dragPayload.type === "chain_item" && _dragPayload.sceneIdx === idx)) {
          ev.preventDefault();
          ev.stopPropagation();
          row.classList.add("drag-over-target");
        }
      });
      row.addEventListener("dragleave", () => row.classList.remove("drag-over-target"));
      row.addEventListener("drop", (ev) => {
        if (!_dragPayload) return;
        if (_dragPayload.type === "meme" && _dragPayload.memeId) {
          ev.preventDefault();
          ev.stopPropagation();
          const mid = _dragPayload.memeId;
          clearDragState();
          const it = sc.chain_items?.[ci];
          if (it) {
            applyItemMemeChange(it, mid);
            renderScenesList();
            if ($("#scrape-status")) $("#scrape-status").textContent = `🎭 Đã thả Meme vào dòng bình luận #${ci + 1}!`;
          }
        } else if (_dragPayload.type === "chain_item" && _dragPayload.sceneIdx === idx) {
          ev.preventDefault();
          ev.stopPropagation();
          const fromCi = _dragPayload.fromCi;
          clearDragState();
          if (fromCi !== ci && sc.chain_items?.[fromCi]) {
            const [moved] = sc.chain_items.splice(fromCi, 1);
            sc.chain_items.splice(ci, 0, moved);
            renderScenesList();
          }
        }
      });
    });

    // ---- NESTED REPLY MEME + SFX + DRAG-DROP HANDLERS ----
    el.querySelectorAll("[data-nr-sfx]").forEach((sel) => {
      sel.addEventListener("change", (ev) => {
        const rIdx = parseInt(sel.dataset.nrSfx, 10);
        if (sc.nested_replies?.[rIdx]) sc.nested_replies[rIdx].sfx = ev.target.value || null;
      });
    });
    el.querySelectorAll("[data-nr-meme-pick]").forEach((chip) => {
      chip.addEventListener("click", (ev) => {
        if (ev.target.closest("[data-nr-meme-pick-clear]")) return;
        const rIdx = parseInt(chip.dataset.nrMemePick, 10);
        const nr = sc.nested_replies?.[rIdx];
        if (!nr) return;
        openMemePicker(`🎭 Chèn Meme cho phản hồi @${nr.author || "user"}`, nr.meme_id || "", (pickedId) => {
          applyItemMemeChange(nr, pickedId || "");
          if (pickedId) nr.enabled = true;
          renderScenesList();
        });
      });
    });
    el.querySelectorAll("[data-nr-meme-pick-clear]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const rIdx = parseInt(btn.dataset.nrMemePickClear, 10);
        const nr = sc.nested_replies?.[rIdx];
        if (nr) {
          applyItemMemeChange(nr, "");
          renderScenesList();
        }
      });
    });
    el.querySelectorAll("[data-nr-idx]").forEach((row) => {
      const rIdx = parseInt(row.dataset.nrIdx, 10);
      row.addEventListener("dragover", (ev) => {
        if (_dragPayload?.type !== "meme") return;
        ev.preventDefault();
        ev.stopPropagation();
        row.classList.add("drag-over-target");
      });
      row.addEventListener("dragleave", () => row.classList.remove("drag-over-target"));
      row.addEventListener("drop", (ev) => {
        if (_dragPayload?.type !== "meme" || !_dragPayload.memeId) return;
        ev.preventDefault();
        ev.stopPropagation();
        const mid = _dragPayload.memeId;
        clearDragState();
        const nr = sc.nested_replies?.[rIdx];
        if (nr) {
          applyItemMemeChange(nr, mid);
          nr.enabled = true;
          renderScenesList();
          if ($("#scrape-status")) $("#scrape-status").textContent = `🎭 Đã thả Meme vào phản hồi @${nr.author || "user"}!`;
        }
      });
    });

    // Drop a Meme anywhere on the Scene card (or side preview) to attach it to the scene!
    el.addEventListener("dragover", (ev) => {
      if (_dragPayload?.type !== "meme") return;
      ev.preventDefault();
      el.classList.add("drag-over-target");
    });
    el.addEventListener("dragleave", (ev) => {
      if (!el.contains(ev.relatedTarget)) el.classList.remove("drag-over-target");
    });
    el.addEventListener("drop", (ev) => {
      if (_dragPayload?.type !== "meme" || !_dragPayload.memeId) return;
      ev.preventDefault();
      const mid = _dragPayload.memeId;
      clearDragState();
      const spEl = el.querySelector('[data-role="side-preview"]');
      applySceneMemeChange(sc, mid, el, spEl, idx);
      if ($("#scrape-status")) $("#scrape-status").textContent = `🎭 Đã thả Meme vào cảnh #${idx + 1}!`;
    });

    el.querySelector('[data-act="add-nested-reply"]')?.addEventListener("click", () => {
      if (!Array.isArray(sc.nested_replies)) sc.nested_replies = [];
      sc.nested_replies.push({
        author: "netizen_rep",
        timestamp: "1 giờ",
        text: "",
        spoken_text: "",
        voice_id: sc.voice_id === "nu_tre" ? "nam_hai" : "nu_tre",
        images: [],
        likes: "120",
        reply_to: sc.author || "user",
        is_reply: true,
        is_author: false,
        is_twist: false,
        enabled: true,
        filter_tag: "featured",
        sfx: state.autoSfx ? "pop" : null,
      });
      renderScenesList();
    });

    el.querySelectorAll("[data-nr-toggle]").forEach((cb) => {
      cb.addEventListener("change", (ev) => {
        const rIdx = parseInt(cb.dataset.nrToggle, 10);
        const nr = sc.nested_replies?.[rIdx];
        if (!nr) return;
        nr.enabled = Boolean(ev.target.checked);
        renderScenesList();
      });
    });
    el.querySelectorAll("[data-nr-voice]").forEach((sel) => {
      sel.addEventListener("change", (ev) => {
        const rIdx = parseInt(sel.dataset.nrVoice, 10);
        const nr = sc.nested_replies?.[rIdx];
        if (nr) nr.voice_id = ev.target.value;
      });
    });
    el.querySelectorAll("[data-nr-twist]").forEach((cb) => {
      cb.addEventListener("change", (ev) => {
        const rIdx = parseInt(cb.dataset.nrTwist, 10);
        const nr = sc.nested_replies?.[rIdx];
        if (nr) nr.is_twist = Boolean(ev.target.checked);
      });
    });
    el.querySelectorAll("[data-nr-text]").forEach((ta) => {
      ta.addEventListener("input", (ev) => {
        const rIdx = parseInt(ta.dataset.nrText, 10);
        const nr = sc.nested_replies?.[rIdx];
        if (nr) {
          nr.text = ev.target.value;
          nr.spoken_text = ev.target.value;
        }
      });
    });
    el.querySelectorAll("[data-nr-del]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const rIdx = parseInt(btn.dataset.nrDel, 10);
        sc.nested_replies?.splice(rIdx, 1);
        renderScenesList();
      });
    });
    el.querySelectorAll("[data-del-nr-img]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const [rIdx, ni] = btn.dataset.delNrImg.split(":").map((n) => parseInt(n, 10));
        sc.nested_replies?.[rIdx]?.images?.splice(ni, 1);
        renderScenesList();
      });
    });

    const sidePreviewEl = el.querySelector('[data-role="side-preview"]');
    renderSceneSidePreview(sidePreviewEl, sc, idx, el);

    el.querySelector('[data-act="toggle-tts"]')?.addEventListener("click", () => {
      el.querySelector('[data-field="spoken_text"]').classList.toggle("hidden");
    });

    el.querySelector('[data-act="trim-scene-vid"]')?.addEventListener("click", () => {
      const rawUrl = (sc.videos || [])[0] || "";
      const playableUrl = rawUrl && !rawUrl.includes("/post/") ? videoProxyUrl(rawUrl) : "";
      openVideoTrimmer({
        mode: "scene",
        scene: sc,
        sceneIdx: idx,
        videoUrl: playableUrl,
        startSec: Number(sc.video_start_sec || 0),
        maxSec: Number(sc.video_max_sec || 0),
        title: `Cắt clip đính kèm · Cảnh #${idx + 1}`,
      });
    });

    el.querySelector('[data-act="clear-ocr-scene"]')?.addEventListener("click", () => {
      sc.spoken_text = sc.display_text || "";
      renderScenesList();
      $("#scrape-status").textContent = `🧹 Cảnh #${idx + 1}: Đã bỏ lời đọc ảnh, chỉ giữ caption gốc.`;
    });

    el.querySelector('[data-act="ocr-scene"]')?.addEventListener("click", async (ev) => {
      const btn = ev.currentTarget;
      if (!(sc.images || []).length) return;
      btn.disabled = true;
      const oldTxt = btn.textContent;
      btn.textContent = "⏳ Đang đọc ảnh...";
      $("#scrape-status").textContent = `📷 Đang quét chữ / đoạn chat trong ảnh cảnh #${idx + 1}...`;
      try {
        const res = await fetchJson("/api/ocr/images", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            images: sc.images,
            caption: sc.display_text || "",
            apply_euphemism: true,
            language: $("#sel-lang")?.value || "vi",
          }),
        });
        if (res.ocr_text) {
          sc.spoken_text = res.spoken_text || res.combined_text || res.ocr_text;
          renderScenesList();
          const engLabel = res.engine === "gemini_vision" ? "Gemini Vision" : res.engine === "openai_vision" ? "OpenAI Vision" : "Offline AsterNet VN";
          const euphNote = (res.euphemism_hits || []).length ? ` • đã lách ${res.euphemism_hits.length} từ nhạy cảm` : "";
          $("#scrape-status").textContent = `📷 Đã đọc chữ trong ảnh cảnh #${idx + 1} (${engLabel}${euphNote})!`;
        } else {
          $("#scrape-status").textContent = `⚠️ Cảnh #${idx + 1}: Không tìm thấy chữ rõ trong ảnh (nếu là ảnh tình huống không chữ, hãy thêm Gemini API Key trong Cài đặt để AI tự mô tả).`;
        }
      } catch (err) {
        $("#scrape-status").textContent = "Lỗi đọc ảnh: " + err.message;
      } finally {
        btn.disabled = false;
        btn.textContent = oldTxt;
      }
    });

    el.addEventListener("change", (ev) => {
      const f = ev.target.dataset.field;
      if (f === "plot_twist_flash") {
        sc.plot_twist_flash = ev.target.checked;
        renderSceneSidePreview(sidePreviewEl, sc, idx, el);
      }
      if (f === "hide_author") {
        sc.hide_author = ev.target.checked;
        renderScenesList();
      }
      if (f === "hide_mentions") {
        sc.hide_mentions = ev.target.checked;
        updatePrivacyCustomRowVisibility();
        renderScenesList();
      }
      if (f === "card_platform") sc.card_platform = ev.target.value;
    });

    el.addEventListener("input", (ev) => {
      const f = ev.target.dataset.field;
      const val = ev.target.value;
      if (f === "display_text") sc.display_text = val;
      if (f === "spoken_text") sc.spoken_text = val;
      if (f === "video_start_sec") sc.video_start_sec = Math.max(0, parseFloat(val) || 0);
      if (f === "video_max_sec") {
        const n = parseFloat(val) || 0;
        sc.video_max_sec = n > 0 ? n : null;
      }
      if (f === "voice_id") sc.voice_id = val;
      if (f === "meme_id") {
        applySceneMemeChange(sc, val || "", el, sidePreviewEl, idx);
      }
      if (f === "sfx") {
        sc.sfx = val || null;
        if (!sc.sfx && Array.isArray(sc.chain_items)) {
          sc.chain_items.forEach((it) => (it.sfx = null));
        } else if (sc.sfx && Array.isArray(sc.chain_items) && sc.chain_items.length) {
          sc.chain_items[sc.chain_items.length - 1].sfx = sc.sfx;
        }
        renderSceneSidePreview(sidePreviewEl, sc, idx, el);
      }
      if (f === "audio_fx") {
        sc.audio_fx = val || "none";
        renderSceneSidePreview(sidePreviewEl, sc, idx, el);
      }
      if (f === "x_orig" && sc.x_data) sc.x_data.original_text = val;
      if (f === "x_trans" && sc.x_data) {
        sc.x_data.translated_text = val;
        sc.display_text = val;
        sc.spoken_text = val;
      }
      if (f === "chain_lines") {
        const prevItems = sc.chain_items || [];
        let rootAuthor = sc.author || "Người dùng";
        sc.chain_items = val
          .split("\n")
          .map((l) => l.trim())
          .filter(Boolean)
          .map((l, ci, arr) => {
            const isRep = l.startsWith(">");
            const cleanLine = isRep ? l.slice(1).trim() : l;
            const isTwist = /\[TWIST\]/i.test(cleanLine) || (!val.includes("[TWIST]") && ci === arr.length - 1 && ci > 0);
            const noTag = cleanLine.replace(/\[TWIST\]/gi, "").trim();
            const parts = noTag.split(":");
            const auth = parts.length > 1 ? parts[0].trim() : `Bạn ${ci + 1}`;
            const txt = parts.length > 1 ? parts.slice(1).join(":").trim() : noTag;
            if (!isRep) rootAuthor = auth;
            const prev = prevItems[ci] || {};
            return {
              author: auth,
              avatar_url: prev.avatar_url || null,
              timestamp: prev.timestamp || (isRep ? "2 phút" : "5 phút"),
              text: txt,
              spoken_text: txt,
              voice_id: prev.voice_id || (ci % 2 === 0 ? "nam_tram" : "nam_hai"),
              images: prev.images || [],
              likes: prev.likes || "256",
              reply_to: isRep ? rootAuthor : null,
              is_reply: isRep,
              is_author: Boolean(prev.is_author),
              is_twist: isTwist,
              sfx: prev.sfx !== undefined ? prev.sfx : (state.autoSfx ? (isTwist ? "vine_boom" : "pop") : null),
              meme_id: prev.meme_id !== undefined ? prev.meme_id : (state.autoMeme && isTwist ? "shocked_cat_real" : null),
            };
          });
      }
      if (f === "chat_lines") {
        sc.chat_messages = val
          .split("\n")
          .map((l) => l.trim())
          .filter(Boolean)
          .map((l, mi, arr) => {
            const parts = l.split(":");
            const spk = parts.length > 1 ? parts[0].trim().toLowerCase() : "nam";
            const txt = parts.length > 1 ? parts.slice(1).join(":").trim() : l;
            const isRight = ["nữ", "nu", "em", "right", "b"].includes(spk);
            return {
              sender: isRight ? "right" : "left",
              name: spk,
              text: txt,
              spoken_text: txt,
              voice_id: isRight ? "nu_tre" : "nam_tram",
              is_twist: mi === arr.length - 1,
              sfx: mi === arr.length - 1 ? "explosion" : "pop",
            };
          });
      }
    });

    el.querySelectorAll("[data-del-img]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const imIdx = parseInt(btn.dataset.delImg, 10);
        sc.images.splice(imIdx, 1);
        renderScenesList();
      });
    });
    el.querySelectorAll("[data-del-chain-img]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const [ci, imIdx] = String(btn.dataset.delChainImg || "").split(":").map(Number);
        if (sc.chain_items?.[ci]?.images) {
          sc.chain_items[ci].images.splice(imIdx, 1);
          renderScenesList();
        }
      });
    });

    el.querySelectorAll("[data-del-vid]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const vIdx = parseInt(btn.dataset.delVid, 10);
        sc.videos.splice(vIdx, 1);
        renderScenesList();
      });
    });

    el.querySelector('[data-act="move-up"]')?.addEventListener("click", () => {
      if (idx <= 0) return;
      const arr = state.script.scenes;
      [arr[idx - 1], arr[idx]] = [arr[idx], arr[idx - 1]];
      renderScenesList();
    });

    el.querySelector('[data-act="move-down"]')?.addEventListener("click", () => {
      const arr = state.script.scenes;
      if (idx >= arr.length - 1) return;
      [arr[idx], arr[idx + 1]] = [arr[idx + 1], arr[idx]];
      renderScenesList();
    });

    el.querySelector('[data-act="del"]').addEventListener("click", () => {
      state.script.scenes.splice(idx, 1);
      renderScenesList();
    });

    el.querySelector('[data-act="preview-tts"]').addEventListener("click", async (ev) => {
      const btn = ev.currentTarget;
      const txt = sc.spoken_text || sc.display_text || (sc.chat_messages?.[0]?.text ?? "") || (sc.chain_items?.[0]?.text ?? "");
      if (!txt) {
        $("#scrape-status").textContent = "⚠️ Cảnh này không có chữ để đọc thử.";
        return;
      }
      btn.disabled = true;
      btn.textContent = "⏳";
      try {
        const fd = new FormData();
        fd.append("text", txt);
        fd.append("voice_id", sc.voice_id || "nu_tre");
        fd.append("language", $("#sel-lang").value);
        const res = await fetchJson("/api/tts/preview", { method: "POST", body: fd });
        const aud = $("#tts-preview-audio");
        aud.src = `/api/preview-audio/${res.filename}`;
        await aud.play().catch(() => {});
        $("#scrape-status").textContent = `🔊 Đang phát cảnh #${idx + 1} (${Number(res.duration_sec || 0).toFixed(1)}s): "${res.spoken_text}"`;
      } catch (err) {
        $("#scrape-status").textContent = "Lỗi nghe thử TTS: " + err.message;
      } finally {
        btn.disabled = false;
        btn.textContent = "🔊";
      }
    });

    list.appendChild(el);
    list.appendChild(makeSceneDropGap(idx + 1, scenes.length));
  });
}

$("#btn-scrape")?.addEventListener("click", async () => {
  const url = $("#scrape-url").value.trim();
  if (!url) return;
  $("#scrape-status").textContent = "Đang lấy bài viết & top comment...";
  try {
    const res = await fetchJson("/api/scrape", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
    if (res.platform === "x" && res.x_items?.length) {
      const plan = await fetchJson("/api/director/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mood: "x_cn_translate",
          language: $("#sel-lang").value,
          watermark_text: $("#inp-watermark").value,
          x_items: res.x_items,
          auto_meme: state.autoMeme,
          auto_sfx: state.autoSfx,
        }),
      });
      loadScriptIntoUI(plan);
      $("#scrape-status").textContent = `Đã lấy ${res.x_items.length} tweet từ X`;
    } else if (res.post_text || (res.videos && res.videos.length)) {
      const plan = await fetchJson("/api/director/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          raw_text: res.post_text || "Video đang gây bão mạng xã hội",
          mood: res.platform === "youtube" ? "comment_chain_twist" : "threads_funny",
          source_platform: res.platform,
          post_author: res.post_author,
          post_avatar: res.post_avatar,
          post_timestamp: res.post_timestamp,
          post_likes: res.post_likes,
          post_replies: res.post_replies,
          post_images: res.images || [],
          post_videos: res.videos || [],
          comments: res.comments || [],
          watermark_text: $("#inp-watermark").value,
          watermark_avatar: state.watermarkAvatar || null,
          watermark_style: state.watermarkStyle || "circle",
          auto_meme: state.autoMeme,
          auto_sfx: state.autoSfx,
          smart_comment_filter: $("#chk-smart-cmt-filter") ? $("#chk-smart-cmt-filter").checked : true,
        }),
      });
      loadScriptIntoUI(plan);
      const st = plan.comment_filter_stats || {};
      const parts = [`✅ Đã lấy @${res.post_author} · Giữ ${st.kept_parents ?? Math.max(0, (plan.scenes || []).length - 1)} top comment chất`];
      if (st.auto_selected_replies_count) parts.push(`${st.auto_selected_replies_count} rep chất bật sẵn`);
      if (st.blocked_ads_count) parts.push(`🛡️ chặn ${st.blocked_ads_count} quảng cáo/seeding`);
      if (st.filtered_low_replies_count) parts.push(`${st.filtered_low_replies_count} rep ít tim/nhạt tắt sẵn để bro tự chọn`);
      $("#scrape-status").textContent = parts.join(" · ");
    } else {
      $("#scrape-status").textContent = res.message || "Không lấy được nội dung.";
    }
  } catch (e) {
    $("#scrape-status").textContent = "Lỗi: " + e.message;
  }
});

$("#btn-toggle-batch")?.addEventListener("click", () => {
  $("#batch-drawer")?.classList.toggle("hidden");
  $("#manual-drawer")?.classList.add("hidden");
});

$("#btn-start-batch")?.addEventListener("click", async () => {
  const raw = ($("#batch-urls")?.value || "").trim();
  const urls = raw.split(/\r?\n/).map((u) => u.trim()).filter((u) => u.startsWith("http"));
  if (!urls.length) {
    $("#batch-status").textContent = "⚠️ Dán ít nhất 1 link hợp lệ (mỗi dòng 1 link).";
    return;
  }
  const btn = $("#btn-start-batch");
  btn.disabled = true;
  $("#batch-status").textContent = `🚀 Đang gửi lô ${urls.length} link...`;
  try {
    const startRes = await fetchJson("/api/batch/render", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        urls,
        mood: $("#sel-mood").value || "threads_funny",
        theme: $("#sel-theme").value || "light",
        subtitle_style: $("#sel-subtitle").value || "tiktok_pop",
        watermark_text: $("#inp-watermark").value || "NẮNG THREADS",
        background_file: $("#sel-bg").value || null,
        apply_euphemism: true,
      }),
    });
    const batchId = startRes.batch_id;
    const poll = setInterval(async () => {
      try {
        const st = await fetchJson(`/api/batch/status/${batchId}`);
        $("#batch-status").textContent = `${st.stage} (✅ ${st.completed}/${st.total}${st.failed ? `, ❌ ${st.failed}` : ""})`;
        if (st.status === "completed") {
          clearInterval(poll);
          btn.disabled = false;
          if (typeof loadVideos === "function") loadVideos();
        }
      } catch (err) {
        clearInterval(poll);
        btn.disabled = false;
        $("#batch-status").textContent = "Lỗi theo dõi lô: " + err.message;
      }
    }, 2200);
  } catch (err) {
    btn.disabled = false;
    $("#batch-status").textContent = "Lỗi: " + err.message;
  }
});

$("#btn-director")?.addEventListener("click", async () => {
  const raw = $("#raw-input").value.trim();
  if (!raw) return;
  $("#btn-director").disabled = true;
  try {
    const plan = await fetchJson("/api/director/plan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        raw_text: raw,
        mood: $("#sel-mood").value,
        theme: $("#sel-theme").value,
        language: $("#sel-lang").value,
        watermark_text: $("#inp-watermark").value,
        auto_meme: state.autoMeme,
        auto_sfx: state.autoSfx,
      }),
    });
    loadScriptIntoUI(plan);
    $("#manual-drawer").classList.add("hidden");
  } finally {
    $("#btn-director").disabled = false;
  }
});

$("#btn-apply-abbreviations")?.addEventListener("click", async () => {
  if (!state.script || !state.script.scenes?.length) return;
  const btn = $("#btn-apply-abbreviations");
  btn.disabled = true;
  try {
    const res = await fetchJson("/api/abbreviations/apply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        scenes: state.script.scenes,
        language: $("#sel-lang").value || "vi",
      }),
    });
    if (res.scenes) {
      state.script.scenes = res.scenes;
      renderScenesList();
    }
    const cnt = res.hits_count || 0;
    $("#scrape-status").textContent = cnt
      ? `🔤 Đã chuẩn hóa ${cnt} từ viết tắt sang lời đọc TTS tự nhiên!`
      : "🔤 Lời đọc TTS đã gọn gàng, không có từ viết tắt nào cần đổi.";
  } finally {
    btn.disabled = false;
  }
});

$("#btn-ocr-all-scenes")?.addEventListener("click", async () => {
  if (!state.script || !state.script.scenes?.length) return;
  const hasAnyImg = state.script.scenes.some(
    (s) => (s.images || []).length || (s.chain_items || []).some((c) => (c.images || []).length)
  );
  if (!hasAnyImg) {
    $("#scrape-status").textContent = "📷 Kịch bản hiện tại chưa có cảnh nào đính kèm ảnh.";
    return;
  }
  const btn = $("#btn-ocr-all-scenes");
  const oldTxt = btn.textContent;
  btn.disabled = true;
  btn.textContent = "⏳ Đang quét ảnh...";
  $("#scrape-status").textContent = "📷 Đang đọc chữ & đoạn chat trong tất cả ảnh đính kèm...";
  try {
    const res = await fetchJson("/api/ocr/script", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        script: state.script,
        apply_euphemism: true,
        force: true,
      }),
    });
    if (res.script) {
      state.script = res.script;
      renderScenesList();
    }
    const cnt = res.scenes_read || 0;
    const engLabel = res.engine === "gemini_vision" ? "Gemini Vision" : res.engine === "openai_vision" ? "OpenAI Vision" : "Offline AsterNet VN";
    $("#scrape-status").textContent = cnt
      ? `📷 Đã đọc chữ trong ảnh của ${cnt} cảnh (${engLabel}) và điền sẵn vào lời đọc TTS!`
      : "📷 Không đọc được chữ rõ trong các ảnh đính kèm (nếu ảnh không có chữ, bro có thể thêm Gemini API Key để AI tự mô tả tình huống).";
  } catch (err) {
    $("#scrape-status").textContent = "Lỗi đọc ảnh hàng loạt: " + err.message;
  } finally {
    btn.disabled = false;
    btn.textContent = oldTxt;
  }
});

$("#btn-apply-euphemisms")?.addEventListener("click", async () => {
  if (!state.script || !state.script.scenes?.length) return;
  const btn = $("#btn-apply-euphemisms");
  btn.disabled = true;
  try {
    const res = await fetchJson("/api/euphemisms/apply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        scenes: state.script.scenes,
        language: $("#sel-lang").value || "vi",
      }),
    });
    if (res.scenes) {
      state.script.scenes = res.scenes;
      renderScenesList();
    }
    const cnt = res.hits_count || 0;
    $("#scrape-status").textContent = cnt
      ? `🎭 Đã lách nói lái ${cnt} vị trí trong kịch bản!`
      : "🎭 Kịch bản không có từ nào khớp từ điển nói lái.";
  } finally {
    btn.disabled = false;
  }
});

$("#btn-add-chat-scene")?.addEventListener("click", () => {
  if (!state.script) return;
  state.script.scenes.push({
    id: "scene_chat_" + Date.now(),
    kind: "chat_reveal",
    author: "Tin nhắn drama",
    timestamp: "Vừa xong",
    display_text: "Đoạn chat gây sốc",
    spoken_text: "",
    voice_id: "nam_tram",
    chat_messages: [
      { sender: "left", name: "Nam", text: "Anh có chuyện này muốn nói...", spoken_text: "Anh có chuyện này muốn nói", voice_id: "nam_tram", is_twist: false, sfx: state.autoSfx ? "pop" : null, audio_fx: "none", meme_id: null },
      { sender: "right", name: "Nữ", text: "Chuyện gì thế anh?", spoken_text: "Chuyện gì thế anh?", voice_id: "nu_tre", is_twist: false, sfx: state.autoSfx ? "pop" : null, audio_fx: "none", meme_id: null },
      { sender: "left", name: "Nam", text: "Thật ra anh chỉ muốn mượn 500k tới cuối tháng!", spoken_text: "Thật ra anh chỉ muốn mượn năm trăm nghìn tới cuối tháng!", voice_id: "nam_tram", is_twist: true, sfx: state.autoSfx ? "vine_boom" : null, audio_fx: "none", meme_id: null },
    ],
    sfx: null,
    pause_after_sec: 0.16,
  });
  renderScenesList();
  if ($("#scrape-status")) $("#scrape-status").textContent = "💬 Đã thêm cảnh Đoạn Chat — bro có thể kéo thả Meme vào từng tin nhắn bên trong!";
});

$("#btn-add-meme-scene")?.addEventListener("click", () => {
  if (!state.script) return;
  openMemePicker("🎭 Chọn Meme để thêm thành cảnh cắt riêng (kéo thả tùy ý)", "", (pickedId) => {
    if (pickedId) insertStandaloneMemeScene(pickedId, state.script.scenes.length);
  });
});

$("#btn-add-scene")?.addEventListener("click", () => {
  if (!state.script) return;
  state.script.scenes.push({
    id: "scene_" + Date.now(),
    kind: "threads_comment",
    author: "netizen_moi",
    timestamp: "1 giờ",
    display_text: "Bình luận mới...",
    spoken_text: "Bình luận mới",
    voice_id: "nam_hai",
    likes: "99",
    replies: "4",
    reposts: "2",
    shares: "1",
    sfx: state.autoSfx ? "pop" : null,
    pause_after_sec: 0.14,
  });
  renderScenesList();
});

let _hookCycleIdx = 0;
$("#btn-suggest-hook")?.addEventListener("click", async () => {
  const mood = $("#sel-mood")?.value || "threads_funny";
  const title = $("#inp-title")?.value || "";
  const text = (state.script?.scenes || []).map((s) => s.display_text || "").join(" ").slice(0, 400);
  try {
    const res = await fetchJson("/api/studio/suggest-hook", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mood, title, text }),
    });
    const hooks = res.hooks || [];
    if (!hooks.length) return;
    const picked = hooks[_hookCycleIdx % hooks.length];
    _hookCycleIdx += 1;
    $("#inp-hook-banner").value = picked;
    if (state.script) state.script.hook_banner_text = picked;
    $("#scrape-status").textContent = `⚡ Đã chọn Hook: "${picked}" (bấm lại để đổi câu khác)`;
  } catch (err) {
    $("#scrape-status").textContent = "Lỗi gợi ý Hook: " + err.message;
  }
});

$("#btn-clear-hook")?.addEventListener("click", () => {
  $("#inp-hook-banner").value = "";
  if (state.script) state.script.hook_banner_text = null;
});

$("#btn-copy-studio-cap")?.addEventListener("click", (ev) => {
  navigator.clipboard?.writeText($("#inp-caption").value || "");
  ev.target.textContent = "✓";
  setTimeout(() => (ev.target.textContent = "📋"), 1000);
});

$("#btn-render")?.addEventListener("click", async () => {
  if (!state.script || !state.script.scenes.length) return;
  syncScriptMeta();
  $("#render-progress-wrap").classList.remove("hidden");
  $("#render-progress-fill").style.width = "5%";
  $("#render-progress-text").textContent = "Đang gửi job render...";
  $("#btn-render").disabled = true;

  try {
    const job = await fetchJson("/api/render", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(state.script),
    });
    const timer = setInterval(async () => {
      try {
        const st = await fetchJson(`/api/jobs/${job.job_id}`);
        $("#render-progress-fill").style.width = `${st.progress}%`;
        $("#render-progress-text").textContent = `${st.progress}% — ${st.stage}`;
        if (st.status === "completed") {
          clearInterval(timer);
          $("#btn-render").disabled = false;
          $("#phone-empty").classList.add("hidden");
          $("#bg-preview-video")?.pause();
          $("#bg-preview-video")?.classList.add("hidden");
          $("#bg-preview-tag")?.classList.add("hidden");
          const vid = $("#video-player");
          vid.classList.remove("hidden");
          vid.src = st.output_url;
          vid.play().catch(() => {});
          const dl = $("#btn-download");
          dl.classList.remove("hidden");
          dl.href = st.output_url;
          const trimBtn = $("#btn-trim-exported");
          if (trimBtn) {
            trimBtn.classList.remove("hidden");
            trimBtn.dataset.url = st.output_url;
            trimBtn.dataset.title = state.script?.title || "";
            trimBtn.dataset.channel = state.script?.watermark_text || "NẮNG THREADS";
          }
          const dlCov = $("#btn-download-cover");
          if (dlCov) {
            if (st.cover_url) {
              dlCov.classList.remove("hidden");
              dlCov.href = st.cover_url;
            } else {
              dlCov.classList.add("hidden");
            }
          }
          state.assets = await fetchJson("/api/assets");
          populateAssetsUI();
          await refreshVideosInbox();
        } else if (st.status === "failed") {
          clearInterval(timer);
          $("#btn-render").disabled = false;
          $("#render-progress-text").textContent = "Lỗi: " + st.error;
        }
      } catch {
        clearInterval(timer);
        $("#btn-render").disabled = false;
      }
    }, 900);
  } catch (e) {
    $("#btn-render").disabled = false;
    $("#render-progress-text").textContent = "Lỗi: " + e.message;
  }
});

// ======================== VIDEO APPROVAL INBOX ========================
async function refreshVideosInbox() {
  const videos = await fetchJson(`/api/videos?approval_status=${state.videoFilter}&limit=50`);
  const pendingCnt = videos.filter((v) => v.approval_status === "pending_approval").length;
  $("#nav-pill-videos").textContent = pendingCnt || videos.length;

  const grid = $("#videos-grid");
  grid.innerHTML = "";
  if (!videos.length) {
    grid.innerHTML = `<div class="surface muted-xs" style="grid-column:1/-1;text-align:center;padding:28px;">Chưa có video nào trong mục này.</div>`;
    return;
  }

  videos.forEach((v) => {
    const card = document.createElement("div");
    card.className = "video-card";
    const stBadge =
      v.approval_status === "approved"
        ? `<span class="pill safe">✅ Đã duyệt</span>`
        : v.approval_status === "rejected"
        ? `<span class="pill bad">❌ Đã loại</span>`
        : `<span class="pill warn">⏳ Chờ duyệt</span>`;

    card.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <span class="pill neutral">${escapeHtml(v.channel_name)}</span>
        ${stBadge}
      </div>
      <video src="${escapeHtml(v.url)}" controls playsinline preload="metadata"></video>
      <strong>${escapeHtml(v.title || v.filename)}</strong>
      <div class="muted-xs">⏱️ ${v.duration_sec}s · 🔥 ${v.viral_score} · 🛡️ ${v.safety_score}</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:auto;">
        <button class="btn primary small" data-vact="approve">✅ Duyệt</button>
        <button class="btn danger small" data-vact="reject">❌ Loại</button>
        <button class="btn secondary small" data-vact="trim" title="Cắt ngắn video này nếu quá dài">✂️ Cắt</button>
        <button class="btn ghost small" data-vact="copy">📋 Copy</button>
        <a class="btn ghost small" href="${escapeHtml(v.url)}" download title="Tải Video MP4">⬇️ MP4</a>
        ${v.cover_url ? `<a class="btn ghost small" href="${escapeHtml(v.cover_url)}" target="_blank" download title="Tải Ảnh bìa Cover 9:16">🖼️ Cover</a>` : ""}
      </div>
    `;

    card.querySelector('[data-vact="approve"]').addEventListener("click", async () => {
      await fetchJson(`/api/videos/${v.id}/status`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approval_status: "approved" }),
      });
      await refreshVideosInbox();
    });
    card.querySelector('[data-vact="reject"]').addEventListener("click", async () => {
      await fetchJson(`/api/videos/${v.id}/status`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approval_status: "rejected" }),
      });
      await refreshVideosInbox();
    });
    card.querySelector('[data-vact="trim"]')?.addEventListener("click", () => {
      openVideoTrimmer({
        mode: "output",
        sourceUrl: v.url,
        videoUrl: v.url,
        title: v.title || v.filename || "Video",
        channelName: v.channel_name || "NẮNG THREADS",
        fromStudio: false,
      });
    });
    card.querySelector('[data-vact="copy"]').addEventListener("click", (ev) => {
      navigator.clipboard?.writeText(v.caption || "");
      ev.target.textContent = "✓";
      setTimeout(() => (ev.target.textContent = "📋 Copy"), 1000);
    });
    grid.appendChild(card);
  });
}

document.querySelectorAll(".vid-filter").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".vid-filter").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.videoFilter = btn.dataset.vfilter;
    refreshVideosInbox();
  });
});
$("#btn-refresh-videos")?.addEventListener("click", refreshVideosInbox);

// ======================== ASSETS & SETTINGS ========================
function populateAssetsUI() {
  const selBg = $("#sel-bg");
  if (selBg) {
    selBg.innerHTML = `<option value="">Tự động theo Mood</option>` + state.assets.backgrounds.map((b) => `<option value="${b.path}">[${b.mood}] ${b.name}</option>`).join("");
    selBg.value = state.selectedBackground || "";
  }
  const selBgm = $("#sel-bgm");
  if (selBgm) {
    const prev = selBgm.value;
    selBgm.innerHTML =
      `<option value="">Tự động theo Mood</option><option value="none">🔇 Tắt nhạc nền</option>` +
      state.assets.bgm.map((a) => `<option value="${a.path}">[${a.mood}] ${a.name}</option>`).join("");
    selBgm.value = prev;
  }
  renderStudioBgStrip();
  renderStudioMemeDock();

  const memeCountEl = $("#local-meme-count");
  if (memeCountEl) memeCountEl.textContent = (state.assets.memes || []).length;
  $("#lib-memes").innerHTML = "";
  state.assets.memes.forEach((m) => {
    const card = document.createElement("div");
    card.className = "bg-card";
    const mUrl = `/assets/${m.file}`;
    card.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
        <span class="pill ${m.type === "greenscreen" ? "safe" : "niche"}">${escapeHtml(m.type)}</span>
        <strong style="font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;">${escapeHtml(m.name)}</strong>
        <button class="btn danger xs" data-mact="del" title="Xóa meme này">✕</button>
      </div>
      <video src="${escapeHtml(mUrl)}" muted loop playsinline preload="metadata" style="max-height:150px;object-fit:contain;" onmouseenter="this.play().catch(()=>{})" onmouseleave="this.pause()"></video>
      <div class="muted-xs">🏷️ ${escapeHtml((m.intent_tags || []).join(", "))} · ⏱️ ${m.duration_sec || 1.6}s</div>
    `;
    card.querySelector('[data-mact="del"]').addEventListener("click", async () => {
      await fetchJson(`/api/memes/${encodeURIComponent(m.id)}`, { method: "DELETE" });
      state.assets = await fetchJson("/api/assets");
      populateAssetsUI();
      if (state.script) renderScenesList();
    });
    $("#lib-memes").appendChild(card);
  });
  $("#lib-bgs").innerHTML = "";
  state.assets.backgrounds.forEach((b) => {
    const card = document.createElement("div");
    card.className = "bg-card";
    card.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
        <span class="pill niche">${escapeHtml(b.mood)}</span>
        <strong style="font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;">${escapeHtml(b.name)}</strong>
      </div>
      <video src="${escapeHtml(b.url)}" muted loop playsinline preload="metadata" onmouseenter="this.play().catch(()=>{})" onmouseleave="this.pause()"></video>
      <div style="display:flex;gap:6px;margin-top:auto;">
        <button class="btn primary small" data-bgact="use" style="flex:1;">✅ Dùng cho Studio</button>
        <button class="btn danger small" data-bgact="del" title="Xóa nền này">✕</button>
      </div>
    `;
    card.querySelector('[data-bgact="use"]').addEventListener("click", () => {
      selectStudioBackground(b.path, true);
      switchTab("studio");
      $("#scrape-status").textContent = `🎮 Đã chọn video nền: ${b.name}`;
    });
    card.querySelector('[data-bgact="del"]').addEventListener("click", async () => {
      await fetchJson(`/api/backgrounds?path=${encodeURIComponent(b.path)}`, { method: "DELETE" });
      state.assets = await fetchJson("/api/assets");
      populateAssetsUI();
    });
    $("#lib-bgs").appendChild(card);
  });
  const bgmCountEl = $("#local-bgm-count");
  if (bgmCountEl) bgmCountEl.textContent = (state.assets.bgm || []).length;
  $("#lib-audio").innerHTML = "";
  state.assets.bgm.forEach((a) => {
    const card = document.createElement("div");
    card.className = "asset-card";
    card.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:6px;">
        <span class="pill niche">🎵 BGM · ${escapeHtml(a.mood)}</span>
        <strong style="font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;">${escapeHtml(a.name)}</strong>
        <button class="btn danger xs" data-aact="del" title="Xóa nhạc nền này">✕</button>
      </div>
      <audio src="${escapeHtml(a.url)}" controls preload="none" style="width:100%;height:32px;"></audio>
    `;
    card.querySelector('[data-aact="del"]').addEventListener("click", async () => {
      await fetchJson(`/api/bgm?path=${encodeURIComponent(a.path)}`, { method: "DELETE" });
      state.assets = await fetchJson("/api/assets");
      populateAssetsUI();
    });
    $("#lib-audio").appendChild(card);
  });
  const sfxGrid = $("#lib-sfx");
  const sfxCountEl = $("#local-sfx-count");
  if (sfxCountEl) sfxCountEl.textContent = (state.assets.sfx || []).length;
  if (sfxGrid) {
    sfxGrid.innerHTML = "";
    (state.assets.sfx || []).forEach((s) => {
      const card = document.createElement("div");
      card.className = "sfx-item-card";
      card.innerHTML = `
        <div class="sfx-item-info">
          <div class="sfx-item-name" title="${escapeHtml(s.name)}">🔊 ${escapeHtml(s.id)}</div>
          <div class="muted-xs">${escapeHtml(s.name)}</div>
        </div>
        <div class="sfx-item-actions">
          <button type="button" class="btn secondary xs" data-sact="play" title="Nghe thử SFX">▶️</button>
          <button type="button" class="btn danger xs" data-sact="del" title="Xóa SFX khỏi máy">✕</button>
        </div>
      `;
      card.querySelector('[data-sact="play"]').addEventListener("click", () => {
        playSfxPreview(s.id);
      });
      card.querySelector('[data-sact="del"]').addEventListener("click", async () => {
        await fetchJson(`/api/sfx?path=${encodeURIComponent(s.path)}`, { method: "DELETE" });
        state.assets = await fetchJson("/api/assets");
        populateAssetsUI();
        if (state.script) renderScenesList();
      });
      sfxGrid.appendChild(card);
    });
  } else {
    state.assets.sfx.forEach((s) => {
      const card = document.createElement("div");
      card.className = "asset-card";
      card.innerHTML = `
        <div style="display:flex;align-items:center;gap:6px;margin-bottom:6px;">
          <span class="pill neutral">🔊 SFX</span>
          <strong style="font-size:12px;">${escapeHtml(s.name)}</strong>
        </div>
        <audio src="${escapeHtml(s.url)}" controls preload="none" style="width:100%;height:32px;"></audio>
      `;
      $("#lib-audio").appendChild(card);
    });
  }
}

// ======================== INTERACTIVE VIDEO TRIMMER ========================
const _trimmerState = {
  mode: "output", // "scene" | "output"
  scene: null,
  sceneIdx: 0,
  sourceUrl: "",
  title: "",
  channelName: "NẮNG THREADS",
  fromStudio: false,
  duration: 60,
  start: 0,
  end: 15,
  previewStopAt: null,
};

function _syncTrimmerUI() {
  const dur = Math.max(1, _trimmerState.duration || 60);
  const s = Math.max(0, Math.min(_trimmerState.start, dur - 0.5));
  const e = Math.max(s + 0.5, Math.min(_trimmerState.end, dur));
  _trimmerState.start = Math.round(s * 10) / 10;
  _trimmerState.end = Math.round(e * 10) / 10;

  const rStart = $("#trim-start-range");
  const rEnd = $("#trim-end-range");
  const nStart = $("#trim-start-num");
  const nEnd = $("#trim-end-num");
  if (rStart) {
    rStart.max = dur.toFixed(1);
    rStart.value = _trimmerState.start.toFixed(1);
  }
  if (rEnd) {
    rEnd.max = dur.toFixed(1);
    rEnd.value = _trimmerState.end.toFixed(1);
  }
  if (nStart) nStart.value = _trimmerState.start.toFixed(1);
  if (nEnd) nEnd.value = _trimmerState.end.toFixed(1);

  const hl = $("#trim-range-highlight");
  if (hl) {
    const leftPct = (_trimmerState.start / dur) * 100;
    const widthPct = ((_trimmerState.end - _trimmerState.start) / dur) * 100;
    hl.style.left = `${leftPct}%`;
    hl.style.width = `${Math.max(1, widthPct)}%`;
  }
  const len = Math.max(0, _trimmerState.end - _trimmerState.start);
  const sumEl = $("#trim-summary-label");
  if (sumEl) {
    sumEl.textContent = `Đoạn chọn: ${_trimmerState.start.toFixed(1)}s → ${_trimmerState.end.toFixed(1)}s (Dài ${len.toFixed(1)}s / Tổng ${dur.toFixed(1)}s)`;
  }
}

function closeVideoTrimmer() {
  const modal = $("#video-trimmer-modal");
  const player = $("#trim-video-player");
  _trimmerState.previewStopAt = null;
  if (player) {
    player.pause();
    player.removeAttribute("src");
    player.load();
  }
  modal?.classList.add("hidden");
}

function openVideoTrimmer(opts) {
  const modal = $("#video-trimmer-modal");
  const player = $("#trim-video-player");
  if (!modal || !player) return;

  _trimmerState.mode = opts.mode || "output";
  _trimmerState.scene = opts.scene || null;
  _trimmerState.sceneIdx = opts.sceneIdx || 0;
  _trimmerState.sourceUrl = opts.sourceUrl || opts.videoUrl || "";
  _trimmerState.title = opts.title || "Video";
  _trimmerState.channelName = opts.channelName || "NẮNG THREADS";
  _trimmerState.fromStudio = Boolean(opts.fromStudio);
  _trimmerState.previewStopAt = null;

  $("#trimmer-title").textContent = _trimmerState.mode === "scene" ? `✂️ ${opts.title || "Cắt clip đính kèm"}` : `✂️ Cắt ngắn Video MP4`;
  $("#trimmer-subtitle").textContent =
    _trimmerState.mode === "scene"
      ? "Chọn đoạn hay nhất của clip đính kèm — lúc xuất video hệ thống sẽ tự cắt đúng khoảng giây này"
      : "Cắt ngắn video thành phẩm bằng FFmpeg trong ~1–2 giây, tự lưu bản mới vào Duyệt video";
  $("#trimmer-status").textContent = "";
  $("#btn-apply-trimmer").disabled = false;
  $("#btn-apply-trimmer").textContent = _trimmerState.mode === "scene" ? "✅ Áp dụng cho cảnh này" : "✂️ Cắt & Lưu bản mới";

  const initStart = Math.max(0, Number(opts.startSec || 0));
  const initMax = Number(opts.maxSec || 0);
  _trimmerState.duration = Math.max(30, initStart + (initMax > 0 ? initMax : 30));
  _trimmerState.start = initStart;
  _trimmerState.end = initMax > 0 ? initStart + initMax : _trimmerState.duration;
  _syncTrimmerUI();

  if (opts.videoUrl) {
    $("#trim-summary-label").textContent = "⏳ Đang tải video để đo độ dài...";
    player.src = opts.videoUrl;
    player.onloadedmetadata = () => {
      const realDur = Number.isFinite(player.duration) && player.duration > 0.5 ? player.duration : 30;
      _trimmerState.duration = Math.round(realDur * 10) / 10;
      _trimmerState.start = Math.min(initStart, Math.max(0, _trimmerState.duration - 0.5));
      _trimmerState.end = initMax > 0 ? Math.min(_trimmerState.duration, _trimmerState.start + initMax) : _trimmerState.duration;
      _syncTrimmerUI();
      player.currentTime = _trimmerState.start;
    };
  } else {
    player.removeAttribute("src");
    $("#trimmer-status").textContent = "💡 Clip này sẽ tải trực tiếp từ Threads khi xuất — bạn có thể nhập số giây Từ / Kết thúc bên dưới.";
  }

  modal.classList.remove("hidden");
}

(() => {
  const player = $("#trim-video-player");
  if (!player) return;

  player.addEventListener("timeupdate", () => {
    const cur = player.currentTime || 0;
    const curEl = $("#trim-cur-time");
    if (curEl) curEl.textContent = `Vị trí phát: ${cur.toFixed(1)}s`;
    if (_trimmerState.previewStopAt !== null && cur >= _trimmerState.previewStopAt) {
      player.pause();
      _trimmerState.previewStopAt = null;
    }
  });

  const onStartChange = (val) => {
    _trimmerState.start = Math.max(0, parseFloat(val) || 0);
    if (_trimmerState.end <= _trimmerState.start + 0.5) {
      _trimmerState.end = Math.min(_trimmerState.duration, _trimmerState.start + 0.5);
    }
    _syncTrimmerUI();
    if (Number.isFinite(player.duration)) player.currentTime = _trimmerState.start;
  };
  const onEndChange = (val) => {
    _trimmerState.end = Math.max(_trimmerState.start + 0.5, parseFloat(val) || 1);
    _syncTrimmerUI();
    if (Number.isFinite(player.duration)) player.currentTime = Math.max(0, _trimmerState.end - 0.3);
  };

  $("#trim-start-range")?.addEventListener("input", (e) => onStartChange(e.target.value));
  $("#trim-start-num")?.addEventListener("change", (e) => onStartChange(e.target.value));
  $("#trim-end-range")?.addEventListener("input", (e) => onEndChange(e.target.value));
  $("#trim-end-num")?.addEventListener("change", (e) => onEndChange(e.target.value));

  $("#btn-trim-set-start")?.addEventListener("click", () => onStartChange(player.currentTime || 0));
  $("#btn-trim-set-end")?.addEventListener("click", () => onEndChange(Math.max(_trimmerState.start + 0.5, player.currentTime || 1)));
  $("#btn-trim-preview")?.addEventListener("click", () => {
    if (!player.src) return;
    player.currentTime = _trimmerState.start;
    _trimmerState.previewStopAt = _trimmerState.end;
    player.play().catch(() => {});
  });
  $("#btn-trim-reset")?.addEventListener("click", () => {
    _trimmerState.start = 0;
    _trimmerState.end = _trimmerState.duration;
    _syncTrimmerUI();
    if (Number.isFinite(player.duration)) player.currentTime = 0;
  });

  $("#btn-close-trimmer")?.addEventListener("click", closeVideoTrimmer);
  $("#btn-cancel-trimmer")?.addEventListener("click", closeVideoTrimmer);
  $("#video-trimmer-modal")?.addEventListener("click", (ev) => {
    if (ev.target.id === "video-trimmer-modal") closeVideoTrimmer();
  });

  $("#btn-apply-trimmer")?.addEventListener("click", async () => {
    const start = _trimmerState.start;
    const end = _trimmerState.end;
    const dur = Math.round((end - start) * 10) / 10;
    if (dur < 0.5) {
      $("#trimmer-status").textContent = "⚠️ Đoạn cắt phải dài ít nhất 0.5 giây.";
      return;
    }

    if (_trimmerState.mode === "scene" && _trimmerState.scene) {
      const fullClip = start <= 0.05 && end >= _trimmerState.duration - 0.15;
      _trimmerState.scene.video_start_sec = fullClip ? 0 : start;
      _trimmerState.scene.video_max_sec = fullClip ? null : dur;
      renderScenesList();
      closeVideoTrimmer();
      $("#scrape-status").textContent = fullClip
        ? `✂️ Cảnh #${_trimmerState.sceneIdx + 1}: Đã đặt lại lấy toàn bộ clip gốc.`
        : `✂️ Cảnh #${_trimmerState.sceneIdx + 1}: Đã cắt clip từ ${start.toFixed(1)}s → ${end.toFixed(1)}s (dài ${dur.toFixed(1)}s).`;
      return;
    }

    const btn = $("#btn-apply-trimmer");
    btn.disabled = true;
    btn.textContent = "⏳ Đang cắt bằng FFmpeg...";
    $("#trimmer-status").textContent = "Đang xử lý đoạn cắt chuẩn 30fps + âm thanh đồng bộ...";
    try {
      const res = await fetchJson("/api/videos/trim", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_url: _trimmerState.sourceUrl,
          start_sec: start,
          end_sec: end,
          title: _trimmerState.title,
          channel_name: _trimmerState.channelName,
        }),
      });
      if (_trimmerState.fromStudio) {
        const vid = $("#video-player");
        if (vid) {
          vid.classList.remove("hidden");
          vid.src = res.output_url;
          vid.play().catch(() => {});
        }
        const dl = $("#btn-download");
        if (dl) {
          dl.classList.remove("hidden");
          dl.href = res.output_url;
        }
        const trimBtn = $("#btn-trim-exported");
        if (trimBtn) trimBtn.dataset.url = res.output_url;
        if (res.cover_url && $("#btn-download-cover")) {
          $("#btn-download-cover").href = res.cover_url;
        }
        $("#render-progress-wrap")?.classList.remove("hidden");
        $("#render-progress-fill").style.width = "100%";
        $("#render-progress-text").textContent = `✂️ Đã cắt xong video mới dài ${res.duration_sec}s!`;
      }
      state.assets = await fetchJson("/api/assets");
      populateAssetsUI();
      await refreshVideosInbox();
      closeVideoTrimmer();
    } catch (err) {
      $("#trimmer-status").textContent = "❌ Lỗi cắt video: " + err.message;
      btn.disabled = false;
      btn.textContent = "✂️ Cắt & Lưu bản mới";
    }
  });
})();

$("#btn-trim-exported")?.addEventListener("click", (ev) => {
  const btn = ev.currentTarget;
  if (!btn.dataset.url) return;
  openVideoTrimmer({
    mode: "output",
    sourceUrl: btn.dataset.url,
    videoUrl: btn.dataset.url,
    title: btn.dataset.title || $("#inp-title")?.value || "Video",
    channelName: btn.dataset.channel || $("#inp-watermark")?.value || "NẮNG THREADS",
    fromStudio: true,
  });
});

// ======================== ONLINE OPEN-SOURCE & VIRAL MEME SFX BROWSER ========================
const _onlineSfxState = {
  source: "myinstants_vn",
  query: "",
  loadedOnce: false,
  playingUrl: "",
};

const ONLINE_SFX_QUICK_CHIPS = [
  { label: "🔥 Đang Hot", q: "" },
  { label: "🇻🇳 ối dồi ôi", q: "oi doi oi" },
  { label: "💯 10 điểm", q: "10 diem" },
  { label: "😱 cái gì zậy", q: "cai gi zay" },
  { label: "😂 cười bựa", q: "cuoi" },
  { label: "💔 emotional damage", q: "emotional damage" },
  { label: "🔨 bonk", q: "bonk" },
  { label: "🎻 sad violin", q: "sad violin" },
  { label: "💥 vine boom", q: "vine boom" },
  { label: "🗿 bruh", q: "bruh" },
  { label: "🚨 FBI", q: "fbi" },
  { label: "❓ huh", q: "huh" },
  { label: "⚡ nani", q: "nani" },
];

function renderOnlineSfxChips() {
  const box = $("#online-sfx-chips");
  if (!box) return;
  box.innerHTML = ONLINE_SFX_QUICK_CHIPS.map(
    (c) => `<button type="button" class="chip-btn" data-sfxq="${escapeHtml(c.q)}">${escapeHtml(c.label)}</button>`
  ).join("");
  box.querySelectorAll(".chip-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const q = btn.dataset.sfxq || "";
      if ($("#inp-online-sfx-q")) $("#inp-online-sfx-q").value = q;
      _onlineSfxState.query = q;
      loadOnlineSfx();
    });
  });
}

async function loadOnlineSfx() {
  const grid = $("#online-sfx-grid");
  const statusEl = $("#online-sfx-status");
  if (!grid) return;
  _onlineSfxState.loadedOnce = true;
  const q = ($("#inp-online-sfx-q")?.value || "").trim();
  _onlineSfxState.query = q;
  const src = _onlineSfxState.source || "myinstants_vn";

  if (statusEl) statusEl.textContent = "⏳ Đang kết nối kho âm thanh meme online...";
  grid.innerHTML = `<div class="muted-xs" style="grid-column:1/-1;padding:12px;">Đang tải danh sách âm thanh...</div>`;

  try {
    const res = await fetchJson(`/api/sfx/online?source=${encodeURIComponent(src)}&q=${encodeURIComponent(q)}`);
    const items = res.items || [];
    const srcLabel =
      src === "github_open" ? "GitHub Open-Source (Lexz-08/YouTube-Memes)" : src === "myinstants_us" ? "MyInstants Quốc tế" : "MyInstants Việt Nam";
    if (statusEl) {
      statusEl.textContent = items.length
        ? `Tìm thấy ${items.length} âm thanh meme từ ${srcLabel}${q ? ` cho "${q}"` : ""}. Bấm ▶️ để nghe thử, ⬇️ để tải vào máy dùng offline!`
        : `Không thấy kết quả cho "${q}" ở nguồn ${srcLabel}. Thử từ khóa khác hoặc đổi tab nguồn nhé!`;
    }
    grid.innerHTML = "";
    items.forEach((it) => {
      const card = document.createElement("div");
      card.className = "sfx-item-card";
      const badge = it.source === "github_open" ? "📦 Open-Source" : it.source === "myinstants_us" ? "🌍 Global" : "🇻🇳 VN / Viral";
      card.innerHTML = `
        <div class="sfx-item-info">
          <div class="sfx-item-name" title="${escapeHtml(it.name)}">${escapeHtml(it.name)}</div>
          <div class="muted-xs">${badge} · <code>${escapeHtml(it.id)}</code></div>
        </div>
        <div class="sfx-item-actions">
          <button type="button" class="btn secondary xs" data-osfx="play" title="Nghe thử trực tiếp">▶️</button>
          <button type="button" class="btn ${it.already_saved ? "ghost" : "primary"} xs" data-osfx="save" ${it.already_saved ? "disabled" : ""} title="Tải về kho máy & tự chuẩn hóa âm lượng">${it.already_saved ? "✅ Đã có" : "⬇️ Lưu"}</button>
        </div>
      `;

      const playBtn = card.querySelector('[data-osfx="play"]');
      playBtn.addEventListener("click", () => {
        const aud = $("#sfx-preview-audio");
        if (!aud) return;
        const proxied = `/api/proxy-audio?url=${encodeURIComponent(it.mp3_url)}`;
        if (_onlineSfxState.playingUrl === proxied && !aud.paused) {
          aud.pause();
          _onlineSfxState.playingUrl = "";
          playBtn.textContent = "▶️";
          return;
        }
        grid.querySelectorAll('[data-osfx="play"]').forEach((b) => (b.textContent = "▶️"));
        _onlineSfxState.playingUrl = proxied;
        playBtn.textContent = "⏹️";
        aud.pause();
        aud.src = proxied;
        aud.currentTime = 0;
        aud.onended = () => {
          playBtn.textContent = "▶️";
          _onlineSfxState.playingUrl = "";
        };
        aud.onerror = () => {
          playBtn.textContent = "⚠️";
          _onlineSfxState.playingUrl = "";
        };
        aud.play().catch(() => {
          playBtn.textContent = "▶️";
        });
      });

      const saveBtn = card.querySelector('[data-osfx="save"]');
      saveBtn.addEventListener("click", async () => {
        saveBtn.disabled = true;
        saveBtn.textContent = "⏳";
        try {
          const saved = await fetchJson("/api/sfx/import-online", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ mp3_url: it.mp3_url, name: it.name, max_sec: 6.0 }),
          });
          saveBtn.className = "btn ghost xs";
          saveBtn.textContent = "✅ Đã lưu";
          if (statusEl) statusEl.textContent = `✅ Đã lưu SFX "${saved.id}" (${saved.duration_sec}s) vào kho máy — dùng được ngay trong Dựng video!`;
          state.assets = await fetchJson("/api/assets");
          populateAssetsUI();
          if (state.script) renderScenesList();
        } catch (err) {
          saveBtn.disabled = false;
          saveBtn.textContent = "⬇️ Lưu";
          if (statusEl) statusEl.textContent = `❌ Tải thất bại: ${err.message}`;
        }
      });

      grid.appendChild(card);
    });
  } catch (err) {
    if (statusEl) statusEl.textContent = "❌ Không tải được kho âm thanh online: " + err.message;
    grid.innerHTML = "";
  }
}

renderOnlineSfxChips();

document.querySelectorAll(".sfx-src-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".sfx-src-tab").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    _onlineSfxState.source = btn.dataset.sfxsrc || "myinstants_vn";
    loadOnlineSfx();
  });
});

$("#btn-search-online-sfx")?.addEventListener("click", () => loadOnlineSfx());
$("#inp-online-sfx-q")?.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    loadOnlineSfx();
  }
});

$("#btn-open-online-sfx")?.addEventListener("click", () => {
  switchTab("assets");
  document.querySelectorAll(".asset-tab").forEach((b) => b.classList.toggle("active", b.dataset.atab === "audio"));
  document.querySelectorAll(".asset-pane").forEach((p) => p.classList.toggle("active", p.id === "asset-pane-audio"));
  loadOnlineSfx();
  if (!_onlineBgmState.loadedOnce) loadOnlineBgm();
});

$("#btn-picker-open-online-meme")?.addEventListener("click", () => {
  $("#meme-picker-modal")?.classList.add("hidden");
  switchTab("assets");
  document.querySelectorAll(".asset-tab").forEach((b) => b.classList.toggle("active", b.dataset.atab === "memes"));
  document.querySelectorAll(".asset-pane").forEach((p) => p.classList.toggle("active", p.id === "asset-pane-memes"));
  loadOnlineMemes();
});

// ======================== ONLINE ROYALTY-FREE BGM BROWSER ========================
const _onlineBgmState = {
  source: "incompetech",
  mood: "all",
  query: "",
  loadedOnce: false,
  playingUrl: "",
};

const ONLINE_BGM_CHIPS = [
  { label: "⭐ Huyền thoại", q: "", mood: "all" },
  { label: "😂 Sneaky / Hài", q: "sneaky", mood: "funny" },
  { label: "🛗 Nhạc thang máy", q: "elevator", mood: "all" },
  { label: "🕵️ Điều tra / Drama", q: "mystery", mood: "drama" },
  { label: "💥 Kịch tính / Action", q: "action", mood: "drama" },
  { label: "🎹 Piano buồn", q: "piano", mood: "emotional" },
  { label: "🌧️ Chill / Lofi", q: "lofi", mood: "emotional", source: "openverse" },
  { label: "🕺 Quẩy / Upbeat", q: "upbeat", mood: "funny" },
  { label: "👻 Rùng rợn", q: "dark", mood: "drama" },
];

function renderOnlineBgmChips() {
  const box = $("#online-bgm-chips");
  if (!box) return;
  box.innerHTML = ONLINE_BGM_CHIPS.map(
    (c, i) => `<button type="button" class="chip-btn" data-bgmchip="${i}">${escapeHtml(c.label)}</button>`
  ).join("");
  box.querySelectorAll(".chip-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const c = ONLINE_BGM_CHIPS[Number(btn.dataset.bgmchip)];
      if (!c) return;
      if (c.source) {
        _onlineBgmState.source = c.source;
        document.querySelectorAll(".bgm-src-tab").forEach((b) => b.classList.toggle("active", b.dataset.bgmsrc === c.source));
      }
      if ($("#inp-online-bgm-q")) $("#inp-online-bgm-q").value = c.q || "";
      if ($("#sel-online-bgm-mood")) $("#sel-online-bgm-mood").value = c.mood || "all";
      _onlineBgmState.mood = c.mood || "all";
      loadOnlineBgm();
    });
  });
}

async function loadOnlineBgm() {
  const grid = $("#online-bgm-grid");
  const statusEl = $("#online-bgm-status");
  if (!grid) return;
  _onlineBgmState.loadedOnce = true;
  const q = ($("#inp-online-bgm-q")?.value || "").trim();
  const mood = $("#sel-online-bgm-mood")?.value || _onlineBgmState.mood || "all";
  const src = _onlineBgmState.source || "incompetech";
  _onlineBgmState.query = q;
  _onlineBgmState.mood = mood;

  if (statusEl) statusEl.textContent = "⏳ Đang tìm nhạc nền miễn phí...";
  grid.innerHTML = `<div class="muted-xs" style="grid-column:1/-1;padding:10px;">Đang tải danh sách nhạc nền...</div>`;

  try {
    const res = await fetchJson(
      `/api/bgm/online?source=${encodeURIComponent(src)}&mood=${encodeURIComponent(mood)}&q=${encodeURIComponent(q)}`
    );
    const items = res.items || [];
    const srcName = src === "openverse" ? "Openverse CC (Freesound & Jamendo)" : "Kevin MacLeod Incompetech (1,443 bài)";
    if (statusEl) {
      statusEl.textContent = items.length
        ? `Tìm thấy ${items.length} bản nhạc từ ${srcName}. Bấm ▶️ nghe thử, chọn Mood rồi bấm ⬇️ để tải về dùng offline!`
        : `Không thấy bản nhạc phù hợp cho "${q}" ở ${srcName}. Thử từ khóa tiếng Anh (piano, comedy, dark, lofi...) nhé!`;
    }
    grid.innerHTML = "";
    items.forEach((it) => {
      const card = document.createElement("div");
      card.className = "sfx-item-card";
      const sugMood = it.suggested_mood || "funny";
      card.innerHTML = `
        <div class="sfx-item-info">
          <div class="sfx-item-name" title="${escapeHtml(it.name)}">🎵 ${escapeHtml(it.name)}</div>
          <div class="muted-xs" title="${escapeHtml(it.feel || "")}" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(it.feel || "")}${it.length ? ` · ⏱️ ${escapeHtml(it.length)}` : ""}</div>
        </div>
        <div class="sfx-item-actions">
          <select class="bgm-mood-mini" data-obgm="mood" title="Thư mục Mood khi lưu">
            <option value="funny" ${sugMood === "funny" ? "selected" : ""}>😂</option>
            <option value="drama" ${sugMood === "drama" ? "selected" : ""}>🔥</option>
            <option value="emotional" ${sugMood === "emotional" ? "selected" : ""}>🌧️</option>
          </select>
          <button type="button" class="btn secondary xs" data-obgm="play" title="Nghe thử nhạc nền">▶️</button>
          <button type="button" class="btn ${it.already_saved ? "ghost" : "primary"} xs" data-obgm="save" ${it.already_saved ? "disabled" : ""} title="Tải về kho BGM & tự chuẩn hóa 75s">${it.already_saved ? "✅ Đã có" : "⬇️ Lưu"}</button>
        </div>
      `;

      const playBtn = card.querySelector('[data-obgm="play"]');
      playBtn.addEventListener("click", () => {
        const aud = $("#sfx-preview-audio");
        if (!aud) return;
        const proxied = `/api/proxy-bgm?url=${encodeURIComponent(it.mp3_url)}`;
        if (_onlineBgmState.playingUrl === proxied && !aud.paused) {
          aud.pause();
          _onlineBgmState.playingUrl = "";
          playBtn.textContent = "▶️";
          return;
        }
        grid.querySelectorAll('[data-obgm="play"]').forEach((b) => (b.textContent = "▶️"));
        _onlineBgmState.playingUrl = proxied;
        playBtn.textContent = "⏹️";
        aud.pause();
        aud.src = proxied;
        aud.currentTime = 0;
        aud.onended = () => {
          playBtn.textContent = "▶️";
          _onlineBgmState.playingUrl = "";
        };
        aud.onerror = () => {
          playBtn.textContent = "⚠️";
          _onlineBgmState.playingUrl = "";
        };
        aud.play().catch(() => {
          playBtn.textContent = "▶️";
        });
      });

      const saveBtn = card.querySelector('[data-obgm="save"]');
      saveBtn.addEventListener("click", async () => {
        const chosenMood = card.querySelector('[data-obgm="mood"]')?.value || sugMood;
        saveBtn.disabled = true;
        saveBtn.textContent = "⏳";
        try {
          const saved = await fetchJson("/api/bgm/import-online", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ mp3_url: it.mp3_url, name: it.name, mood: chosenMood, max_sec: 75.0 }),
          });
          saveBtn.className = "btn ghost xs";
          saveBtn.textContent = "✅ Đã lưu";
          if (statusEl) statusEl.textContent = `✅ Đã lưu nhạc nền "${saved.name}" vào thư mục [${saved.mood}] — dùng được ngay trong Dựng video!`;
          state.assets = await fetchJson("/api/assets");
          populateAssetsUI();
        } catch (err) {
          saveBtn.disabled = false;
          saveBtn.textContent = "⬇️ Lưu";
          if (statusEl) statusEl.textContent = `❌ Tải nhạc thất bại: ${err.message}`;
        }
      });

      grid.appendChild(card);
    });
  } catch (err) {
    if (statusEl) statusEl.textContent = "❌ Không kết nối được kho nhạc nền online: " + err.message;
    grid.innerHTML = "";
  }
}

renderOnlineBgmChips();
document.querySelectorAll(".bgm-src-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".bgm-src-tab").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    _onlineBgmState.source = btn.dataset.bgmsrc || "incompetech";
    loadOnlineBgm();
  });
});
$("#btn-search-online-bgm")?.addEventListener("click", () => loadOnlineBgm());
$("#sel-online-bgm-mood")?.addEventListener("change", () => loadOnlineBgm());
$("#inp-online-bgm-q")?.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    loadOnlineBgm();
  }
});

// ======================== ONLINE VIRAL MEME VIDEO BROWSER (GIPHY) ========================
const _onlineMemeState = {
  query: "",
  loadedOnce: false,
};

const ONLINE_MEME_CHIPS = [
  { label: "🔥 Viral Hot", q: "viral meme reaction" },
  { label: "🐱 Mèo bựa", q: "cat meme funny" },
  { label: "🐶 Doge / Cheems", q: "doge meme" },
  { label: "😱 Sốc / WTF", q: "shocked meme" },
  { label: "😂 Cười cà khịa", q: "laughing meme" },
  { label: "😭 Khóc / Đau khổ", q: "crying meme" },
  { label: "💰 Tiền / Flex", q: "money rain rich" },
  { label: "🤡 Chú hề / Tự hủy", q: "clown meme" },
  { label: "🔥 Drama / Cháy", q: "elmo fire chaos" },
  { label: "🗿 GigaChad / Sigma", q: "gigachad sigma" },
  { label: "🤔 Lú não", q: "confused math meme" },
  { label: "💃 Quẩy vui", q: "funny dance meme" },
  { label: "💀 Skeleton", q: "skeleton meme" },
  { label: "🎭 Anime", q: "anime shocked reaction" },
];

function renderOnlineMemeChips() {
  const box = $("#online-meme-chips");
  if (!box) return;
  box.innerHTML = ONLINE_MEME_CHIPS.map(
    (c) => `<button type="button" class="chip-btn" data-memeq="${escapeHtml(c.q)}">${escapeHtml(c.label)}</button>`
  ).join("");
  box.querySelectorAll(".chip-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const q = btn.dataset.memeq || "";
      if ($("#inp-online-meme-q")) $("#inp-online-meme-q").value = q;
      loadOnlineMemes();
    });
  });
}

async function loadOnlineMemes() {
  const grid = $("#online-meme-grid");
  const statusEl = $("#online-meme-status");
  if (!grid) return;
  _onlineMemeState.loadedOnce = true;
  const q = ($("#inp-online-meme-q")?.value || "").trim();
  _onlineMemeState.query = q;

  if (statusEl) statusEl.textContent = "⏳ Đang tìm video meme viral từ GIPHY...";
  grid.innerHTML = `<div class="muted-xs" style="grid-column:1/-1;padding:10px;">Đang tải meme video...</div>`;

  try {
    const res = await fetchJson(`/api/memes/online?q=${encodeURIComponent(q)}`);
    const items = res.items || [];
    if (statusEl) {
      statusEl.textContent = items.length
        ? `Tìm thấy ${items.length} video meme${q ? ` cho "${q}"` : ""}. Di chuột xem chạy thử, bấm ⬇️ Lưu để thêm vào kho dựng video!`
        : `Không thấy meme nào cho "${q}". Thử từ khóa tiếng Anh ngắn (cat, shocked, crying, doge...) nhé!`;
    }
    grid.innerHTML = "";
    items.forEach((it) => {
      const card = document.createElement("div");
      card.className = "online-meme-card";
      card.innerHTML = `
        <video src="${escapeHtml(it.preview_url || it.mp4_url)}" muted loop playsinline preload="metadata"></video>
        <div class="sfx-item-name" title="${escapeHtml(it.name)}">${escapeHtml(it.name)}</div>
        <div class="online-meme-foot">
          <span class="muted-xs">🎬 MP4</span>
          <button type="button" class="btn ${it.already_saved ? "ghost" : "primary"} xs" data-omeme="save" ${it.already_saved ? "disabled" : ""}>${it.already_saved ? "✅ Đã có" : "⬇️ Lưu Meme"}</button>
        </div>
      `;

      const vid = card.querySelector("video");
      if (vid) {
        card.addEventListener("mouseenter", () => vid.play().catch(() => {}));
        card.addEventListener("mouseleave", () => {
          vid.pause();
          vid.currentTime = 0;
        });
      }

      const saveBtn = card.querySelector('[data-omeme="save"]');
      saveBtn.addEventListener("click", async () => {
        saveBtn.disabled = true;
        saveBtn.textContent = "⏳ Đang lưu...";
        const defSfx = $("#sel-online-meme-sfx")?.value || "vine_boom";
        try {
          const saved = await fetchJson("/api/memes/import-online", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              mp4_url: it.mp4_url,
              name: it.name,
              intent_tags: (q || it.name).replace(/\s+/g, ", "),
              default_sfx: defSfx,
              max_sec: 2.2,
            }),
          });
          saveBtn.className = "btn ghost xs";
          saveBtn.textContent = "✅ Đã lưu";
          if (statusEl) statusEl.textContent = `✅ Đã thêm meme "${saved.meme?.name}" vào kho máy — dùng được ngay trong Dựng video!`;
          state.assets = await fetchJson("/api/assets");
          populateAssetsUI();
          if (state.script) renderScenesList();
        } catch (err) {
          saveBtn.disabled = false;
          saveBtn.textContent = "⬇️ Lưu Meme";
          if (statusEl) statusEl.textContent = `❌ Lưu meme thất bại: ${err.message}`;
        }
      });

      grid.appendChild(card);
    });
  } catch (err) {
    if (statusEl) statusEl.textContent = "❌ Không tải được kho meme online: " + err.message;
    grid.innerHTML = "";
  }
}

renderOnlineMemeChips();
$("#btn-search-online-meme")?.addEventListener("click", () => loadOnlineMemes());
$("#inp-online-meme-q")?.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    loadOnlineMemes();
  }
});

$("#upload-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  $("#upload-status").textContent = "Đang tải lên...";
  try {
    await fetchJson("/api/assets/upload", { method: "POST", body: fd });
    state.assets = await fetchJson("/api/assets");
    populateAssetsUI();
    $("#upload-status").textContent = "Tải lên thành công!";
    e.target.reset();
    setTimeout(() => $("#upload-modal").classList.add("hidden"), 600);
  } catch (err) {
    $("#upload-status").textContent = "Lỗi: " + err.message;
  }
});

function populateSettingsUI(s) {
  $("#set-ai-provider").value = s.ai_provider || "gemini";
  $("#set-gemini-key").value = s.gemini_api_key || "";
  $("#set-gemini-model").value = s.gemini_model || "gemini-2.5-flash";
  $("#set-openai-key").value = s.openai_api_key || "";
  $("#set-tts-provider").value = s.tts_provider || "capcut";
  $("#set-el-key").value = s.elevenlabs_api_key || "";
  if ($("#set-auto-ocr")) $("#set-auto-ocr").checked = s.auto_ocr_images === true;
}

$("#btn-save-settings")?.addEventListener("click", async () => {
  const payload = {
    ai_provider: $("#set-ai-provider").value,
    gemini_api_key: $("#set-gemini-key").value,
    gemini_model: $("#set-gemini-model").value,
    openai_api_key: $("#set-openai-key").value,
    tts_provider: $("#set-tts-provider").value,
    elevenlabs_api_key: $("#set-el-key").value,
    auto_ocr_images: $("#set-auto-ocr") ? $("#set-auto-ocr").checked : false,
  };
  await fetchJson("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  $("#settings-status").textContent = "Đã lưu cài đặt!";
});

$("#btn-login-threads")?.addEventListener("click", async () => {
  await fetchJson("/api/chrome-login?url=" + encodeURIComponent("https://www.threads.com"), { method: "POST" });
  $("#settings-status").textContent = "Đã mở Chrome để bạn đăng nhập Threads!";
});

$("#btn-login-facebook")?.addEventListener("click", async () => {
  await fetchJson("/api/chrome-login?url=" + encodeURIComponent("https://www.facebook.com"), { method: "POST" });
  $("#settings-status").textContent = "Đã mở Chrome để bạn đăng nhập Facebook!";
});

$("#btn-login-bilibili")?.addEventListener("click", async () => {
  await fetchJson("/api/chrome-login?url=" + encodeURIComponent("https://www.bilibili.com"), { method: "POST" });
  $("#settings-status").textContent = "Đã mở Chrome để bạn đăng nhập Bilibili (giúp lấy nhiều top comment hơn)!";
});

$("#btn-login-x")?.addEventListener("click", async () => {
  await fetchJson("/api/chrome-login?url=" + encodeURIComponent("https://x.com"), { method: "POST" });
  $("#settings-status").textContent = "Đã mở Chrome để bạn đăng nhập X!";
});

// ======================== ABBREVIATIONS DICTIONARY ========================
async function persistAbbreviations(rules) {
  const res = await fetchJson("/api/abbreviations", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rules }),
  });
  state.abbreviations = res.rules || [];
  renderAbbreviationsUI();
}

function renderAbbreviationsUI() {
  const list = $("#abbr-list");
  if (!list) return;
  const q = ($("#abbr-search")?.value || "").trim().toLowerCase();
  list.innerHTML = "";
  state.abbreviations.forEach((rule, idx) => {
    if (q && !rule.source.toLowerCase().includes(q) && !rule.replacement.toLowerCase().includes(q)) {
      return;
    }
    const row = document.createElement("div");
    row.className = "euph-row";
    row.innerHTML = `
      <input type="checkbox" ${rule.enabled !== false ? "checked" : ""} title="Bật / tắt" />
      <input type="text" class="input-clean abbr-s" value="${escapeHtml(rule.source)}" />
      <span class="muted-xs" style="text-align:center;">→</span>
      <input type="text" class="input-clean abbr-r" value="${escapeHtml(rule.replacement)}" />
      <button class="btn danger small" title="Xóa">✕</button>
    `;
    const cb = row.querySelector('input[type="checkbox"]');
    const inS = row.querySelector(".abbr-s");
    const inR = row.querySelector(".abbr-r");
    const delBtn = row.querySelector("button");

    const saveRow = async () => {
      const next = state.abbreviations.map((r, i) =>
        i === idx
          ? { source: inS.value.trim(), replacement: inR.value.trim(), enabled: cb.checked }
          : r
      );
      await persistAbbreviations(next);
    };
    cb.addEventListener("change", saveRow);
    inS.addEventListener("change", saveRow);
    inR.addEventListener("change", saveRow);
    delBtn.addEventListener("click", async () => {
      const next = state.abbreviations.filter((_, i) => i !== idx);
      await persistAbbreviations(next);
    });
    list.appendChild(row);
  });
}

$("#abbr-search")?.addEventListener("input", renderAbbreviationsUI);

$("#btn-add-abbreviation")?.addEventListener("click", async () => {
  const src = $("#abbr-src").value.trim();
  const rep = $("#abbr-rep").value.trim();
  if (!src || !rep) return;
  const next = [{ source: src, replacement: rep, enabled: true }, ...state.abbreviations];
  await persistAbbreviations(next);
  $("#abbr-src").value = "";
  $("#abbr-rep").value = "";
});

$("#btn-reset-abbreviations")?.addEventListener("click", async () => {
  const res = await fetchJson("/api/abbreviations/reset", { method: "POST" });
  state.abbreviations = res.rules || [];
  renderAbbreviationsUI();
  $("#abbr-test-out").textContent = "Đã khôi phục bộ từ điển viết tắt mặc định.";
});

$("#btn-test-abbreviation")?.addEventListener("click", async () => {
  const text = $("#abbr-test-in").value.trim();
  if (!text) return;
  const res = await fetchJson("/api/abbreviations/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, language: "vi" }),
  });
  $("#abbr-test-out").textContent = `TTS đọc (${res.hits_count || 0} từ viết tắt): ${res.text}`;
});

// ======================== EUPHEMISMS DICTIONARY ========================
async function persistEuphemisms(rules) {
  const res = await fetchJson("/api/euphemisms", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rules }),
  });
  state.euphemisms = res.rules || [];
  renderEuphemismsUI();
}

function renderEuphemismsUI() {
  const list = $("#euph-list");
  if (!list) return;
  list.innerHTML = "";
  state.euphemisms.forEach((rule, idx) => {
    const row = document.createElement("div");
    row.className = "euph-row";
    row.innerHTML = `
      <input type="checkbox" ${rule.enabled !== false ? "checked" : ""} title="Bật / tắt" />
      <input type="text" class="input-clean euph-s" value="${escapeHtml(rule.source)}" />
      <span class="muted-xs" style="text-align:center;">→</span>
      <input type="text" class="input-clean euph-r" value="${escapeHtml(rule.replacement)}" />
      <button class="btn danger small" title="Xóa">✕</button>
    `;
    const cb = row.querySelector('input[type="checkbox"]');
    const inS = row.querySelector(".euph-s");
    const inR = row.querySelector(".euph-r");
    const delBtn = row.querySelector("button");

    const saveRow = async () => {
      const next = state.euphemisms.map((r, i) =>
        i === idx
          ? {
              source: inS.value.trim(),
              replacement: inR.value.trim(),
              enabled: cb.checked,
            }
          : r
      );
      await persistEuphemisms(next);
    };

    cb.addEventListener("change", saveRow);
    inS.addEventListener("change", saveRow);
    inR.addEventListener("change", saveRow);
    delBtn.addEventListener("click", async () => {
      const next = state.euphemisms.filter((_, i) => i !== idx);
      await persistEuphemisms(next);
    });
    list.appendChild(row);
  });
}

$("#btn-add-euphemism")?.addEventListener("click", async () => {
  const src = $("#euph-src").value.trim();
  const rep = $("#euph-rep").value.trim();
  if (!src || !rep) return;
  const next = [{ source: src, replacement: rep, enabled: true }, ...state.euphemisms];
  await persistEuphemisms(next);
  $("#euph-src").value = "";
  $("#euph-rep").value = "";
});

$("#btn-reset-euphemisms")?.addEventListener("click", async () => {
  const res = await fetchJson("/api/euphemisms/reset", { method: "POST" });
  state.euphemisms = res.rules || [];
  renderEuphemismsUI();
  $("#euph-test-out").textContent = "Đã khôi phục danh sách từ điển nói lái mặc định.";
});

$("#btn-test-euphemism")?.addEventListener("click", async () => {
  const text = $("#euph-test-in").value.trim();
  if (!text) return;
  const res = await fetchJson("/api/euphemisms/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });
  $("#euph-test-out").textContent = `Kết quả (${res.hits_count || 0} từ được lách): ${res.text}`;
});

// ======================== CUSTOM BACKGROUND CREATOR ========================
const BG_GRAD_PRESETS = [
  { name: "Neon Tim", mood: "funny", c1: "#1e1b4b", c2: "#312e81", accent: "#ec4899" },
  { name: "Chua Lanh", mood: "emotional", c1: "#0f172a", c2: "#1e293b", accent: "#38bdf8" },
  { name: "Hoang Hon", mood: "emotional", c1: "#451a03", c2: "#7c2d12", accent: "#f59e0b" },
  { name: "Drama Do Den", mood: "drama", c1: "#18181b", c2: "#450a0a", accent: "#ef4444" },
  { name: "Rung Xanh", mood: "funny", c1: "#022c22", c2: "#064e3b", accent: "#10b981" },
  { name: "Toi Gian", mood: "drama", c1: "#09090b", c2: "#18181b", accent: "#6366f1" },
];

function updateGradPreview() {
  const box = $("#bg-grad-preview");
  if (!box) return;
  const c1 = $("#bg-grad-c1").value;
  const c2 = $("#bg-grad-c2").value;
  const ac = $("#bg-grad-accent").value;
  box.style.background = `radial-gradient(circle at 72% 34%, ${ac}99 0%, transparent 58%), linear-gradient(155deg, ${c1}, ${c2})`;
}

function openBgCreatorModal() {
  $("#bg-creator-status").textContent = "";
  updateGradPreview();
  $("#bg-creator-modal").classList.remove("hidden");
}

$("#btn-open-bg-creator")?.addEventListener("click", openBgCreatorModal);
$("#btn-open-bg-creator-studio")?.addEventListener("click", openBgCreatorModal);
$("#btn-close-bg-creator")?.addEventListener("click", () => $("#bg-creator-modal").classList.add("hidden"));

document.querySelectorAll(".bg-mode-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".bg-mode-tab").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".bg-mode-pane").forEach((p) => p.classList.add("hidden"));
    document.querySelectorAll(".bg-mode-pane").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    const pane = $(`#bg-pane-${btn.dataset.bgmode}`);
    pane?.classList.remove("hidden");
    pane?.classList.add("active");
  });
});

if ($("#bg-preset-row")) {
  $("#bg-preset-row").innerHTML = "";
  BG_GRAD_PRESETS.forEach((p) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "bg-preset-chip";
    chip.innerHTML = `<span class="bg-swatch" style="background:linear-gradient(135deg,${p.c1},${p.accent});"></span>${escapeHtml(p.name)}`;
    chip.addEventListener("click", () => {
      $("#bg-grad-c1").value = p.c1;
      $("#bg-grad-c2").value = p.c2;
      $("#bg-grad-accent").value = p.accent;
      $("#bg-grad-name").value = "Nen " + p.name;
      $("#bg-grad-mood").value = p.mood;
      updateGradPreview();
    });
    $("#bg-preset-row").appendChild(chip);
  });
}

["#bg-grad-c1", "#bg-grad-c2", "#bg-grad-accent"].forEach((sel) => {
  $(sel)?.addEventListener("input", updateGradPreview);
});

async function finishBgCreated(res) {
  state.assets = await fetchJson("/api/assets");
  populateAssetsUI();
  if (res.path) {
    selectStudioBackground(res.path, true);
  }
  $("#bg-creator-status").textContent = `✅ Đã tạo & chọn nền "${res.name}"!`;
  setTimeout(() => $("#bg-creator-modal").classList.add("hidden"), 800);
}

$("#btn-create-gradient")?.addEventListener("click", async () => {
  const btn = $("#btn-create-gradient");
  btn.disabled = true;
  $("#bg-creator-status").textContent = "Đang dựng video nền Gradient...";
  try {
    const res = await fetchJson("/api/backgrounds/create-gradient", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: $("#bg-grad-name").value || "Nen Gradient",
        mood: $("#bg-grad-mood").value,
        color1: $("#bg-grad-c1").value,
        color2: $("#bg-grad-c2").value,
        accent: $("#bg-grad-accent").value,
        duration_sec: parseFloat($("#bg-grad-dur").value || "15"),
        add_particles: $("#bg-grad-particles").checked,
      }),
    });
    await finishBgCreated(res);
  } catch (err) {
    $("#bg-creator-status").textContent = "Lỗi: " + err.message;
  } finally {
    btn.disabled = false;
  }
});

$("#bg-media-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const submitBtn = e.target.querySelector('button[type="submit"]');
  if (submitBtn) submitBtn.disabled = true;
  $("#bg-creator-status").textContent = "Đang xử lý ảnh/video sang chuẩn 9:16...";
  try {
    const res = await fetchJson("/api/backgrounds/create-from-media", { method: "POST", body: fd });
    e.target.reset();
    await finishBgCreated(res);
  } catch (err) {
    $("#bg-creator-status").textContent = "Lỗi: " + err.message;
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
});

$("#btn-create-url")?.addEventListener("click", async () => {
  const url = $("#bg-url-url").value.trim();
  if (!url) return;
  const btn = $("#btn-create-url");
  btn.disabled = true;
  $("#bg-creator-status").textContent = "Đang tải & cắt đoạn video 9:16 (có thể mất 15-40s)...";
  try {
    const res = await fetchJson("/api/backgrounds/create-from-url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url,
        name: $("#bg-url-name").value || "Nen Link",
        mood: $("#bg-url-mood").value,
        fit_mode: $("#bg-url-fit").value,
        start_sec: parseFloat($("#bg-url-start").value || "0"),
        duration_sec: parseFloat($("#bg-url-dur").value || "45"),
        blur_sigma: parseFloat($("#bg-url-blur").value || "0"),
        dim_amount: parseFloat($("#bg-url-dim").value || "0.05"),
      }),
    });
    $("#bg-url-url").value = "";
    await finishBgCreated(res);
  } catch (err) {
    $("#bg-creator-status").textContent = "Lỗi: " + err.message;
  } finally {
    btn.disabled = false;
  }
});

$("#btn-create-web")?.addEventListener("click", async () => {
  const url = $("#bg-web-url").value.trim();
  if (!url) return;
  const btn = $("#btn-create-web");
  btn.disabled = true;
  $("#bg-creator-status").textContent = "Đang mở Chrome quay sân khấu Web 3D 1080×1920 (chờ đúng thời lượng quay + vài giây nén)...";
  try {
    const res = await fetchJson("/api/backgrounds/create-from-web", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url,
        name: $("#bg-web-name").value || "Nen Web 3D",
        mood: $("#bg-web-mood").value,
        duration_sec: parseFloat($("#bg-web-dur").value || "20"),
        hide_ui: $("#bg-web-hide-ui").checked,
      }),
    });
    await finishBgCreated(res);
  } catch (err) {
    $("#bg-creator-status").textContent = "Lỗi: " + err.message;
  } finally {
    btn.disabled = false;
  }
});

// ======================== 1-CLICK MEME & BGM CLIPPER ========================
$("#btn-open-clipper")?.addEventListener("click", () => {
  $("#clipper-modal").classList.remove("hidden");
  $("#clipper-status").textContent = "";
});
$("#btn-close-clipper")?.addEventListener("click", () => $("#clipper-modal").classList.add("hidden"));

document.querySelectorAll(".clip-src-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    const src = btn.dataset.csrc;
    document.querySelectorAll(".clip-src-tab").forEach((b) => b.classList.toggle("active", b === btn));
    ["url", "file"].forEach((k) => {
      const pane = $(`#clip-pane-${k}`);
      if (!pane) return;
      pane.classList.toggle("active", k === src);
      pane.classList.toggle("hidden", k !== src);
    });
  });
});

$("#clip-url-kind")?.addEventListener("change", (ev) => {
  if (ev.target.value === "bgm") {
    $("#clip-url-dur").value = "35";
    $("#clip-url-name").value = "Nhac Nen Trend";
  } else {
    $("#clip-url-dur").value = "2.2";
    $("#clip-url-name").value = "Meme Trend Moi";
  }
});
$("#clip-file-kind")?.addEventListener("change", (ev) => {
  $("#clip-file-dur").value = ev.target.value === "bgm" ? "35" : "2.2";
});

async function finishClipCreated(res) {
  state.assets = await fetchJson("/api/assets");
  populateAssetsUI();
  if (state.script) renderScenesList();
  const label = res.kind === "bgm" ? `Nhạc nền "${res.name}"` : `Meme "${res.meme?.name || "Mới"}"`;
  $("#clipper-status").textContent = `✅ Đã cắt & thêm ${label} vào Kho tư liệu!`;
}

$("#btn-run-clip-url")?.addEventListener("click", async () => {
  const url = $("#clip-url-input").value.trim();
  if (!url) return;
  const btn = $("#btn-run-clip-url");
  btn.disabled = true;
  $("#clipper-status").textContent = "Đang tải & cắt clip từ link (chờ 10-30s)...";
  try {
    const res = await fetchJson("/api/assets/clip-url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url,
        kind: $("#clip-url-kind").value,
        name: $("#clip-url-name").value || "Clip Moi",
        start_sec: parseFloat($("#clip-url-start").value || "0"),
        duration_sec: parseFloat($("#clip-url-dur").value || "2.2"),
        mood: $("#clip-url-mood").value,
        intent_tags: $("#clip-url-tags").value,
        keep_audio: $("#clip-url-audio").checked,
        greenscreen_color: $("#clip-url-gs").value || "#00FF00",
      }),
    });
    $("#clip-url-input").value = "";
    await finishClipCreated(res);
  } catch (err) {
    $("#clipper-status").textContent = "Lỗi: " + err.message;
  } finally {
    btn.disabled = false;
  }
});

$("#clip-file-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const submitBtn = e.target.querySelector('button[type="submit"]');
  if (submitBtn) submitBtn.disabled = true;
  $("#clipper-status").textContent = "Đang cắt file & thêm vào Kho...";
  try {
    const res = await fetchJson("/api/assets/clip-file", { method: "POST", body: fd });
    e.target.reset();
    await finishClipCreated(res);
  } catch (err) {
    $("#clipper-status").textContent = "Lỗi: " + err.message;
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
});

init();
