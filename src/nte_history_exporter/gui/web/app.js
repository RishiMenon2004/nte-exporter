"use strict";

// Thin renderer: the Python bridge owns all capture logic and hands this page
// a list of render operations from poll(). See docs/gui.md.

const POLL_MS = 80;
const CHIZ_ASSET_BASE = "https://chiz.pink";

const CHAR_SLUG_OVERRIDES = {
  "1057": "akane",
};

const ARC_SLUG_OVERRIDES = {
  fork_nitsa: "e8q3",
};

const ITEM_ASSET_MAP = {
  dicenormal: "/materials/rewards/dice_standard.webp",
  dicelimite: "/materials/rewards/dice_limited.webp",
  dice_ticket_01: "/materials/rewards/lost_piece.webp",
  dice_ticket_02: "/materials/rewards/warp_piece.webp",
};

const RANK_ICON_MAP = {
  S: `${CHIZ_ASSET_BASE}/icons/ranks/epic.png`,
  A: `${CHIZ_ASSET_BASE}/icons/ranks/rare.png`,
  B: `${CHIZ_ASSET_BASE}/icons/ranks/uncommon.png`,
};

const ACTIVE_BANNERS = [
  {
    start: Date.UTC(2026, 11, 23),
    end: Date.UTC(2027, 0, 13),
    limitedBg: `${CHIZ_ASSET_BASE}/events/version1.6/gacha_nitsa.webp`,
    arcBg: `${CHIZ_ASSET_BASE}/arcs/e8q3.webp`,
    themeColor: "#617cff",
    yOffset: "17%",
  },
  {
    start: Date.UTC(2027, 0, 13),
    end: Date.UTC(2027, 1, 3),
    limitedBg: `${CHIZ_ASSET_BASE}/events/version1.6/gacha_ellie.webp`,
    arcBg: `${CHIZ_ASSET_BASE}/arcs/blossom_theater.webp`,
    themeColor: "#83d8ed",
    yOffset: "27.5%",
  },
];

// The current version's Mystery Box, which runs for both banner phases.
const MYSTERY_BOX = {
  bg: `${CHIZ_ASSET_BASE}/events/version1.6/mystery_box_camp_roam.webp`,
  themeColor: "#4f8c3c",
  yOffset: "62%",
};

function currentActiveBanner() {
  const now = Date.now();
  return ACTIVE_BANNERS.find((b) => now >= b.start && now < b.end) || ACTIVE_BANNERS[ACTIVE_BANNERS.length - 1];
}

const BANNER_TABS = [
  { id: "summary", textKey: "tab_summary", kind: "summary" },
  { id: "Lottery_LimitedCharacter", textKey: "tab_limited", kind: "limited" },
  { id: "Arc_MiracleBox", textKey: "tab_arc", kind: "arc" },
  { id: "Lottery_Permanent", textKey: "tab_standard", kind: "permanent" },
  { id: "Gashapon_MysteryBox", textKey: "tab_mystery_box", kind: "mystery_box" },
];

const $ = (id) => document.getElementById(id);
let api;
let TEXT = {};
let captureState = "idle"; // idle | running | stopping
let backend = "auto";
let logHasEntries = false;
let activeTab = "summary";
const capturedPulls = new Map(); // bannerId -> banner object
const dialogs = [];
let dialogOpen = false;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Setup ---------------------------------------------------------------------

function fillStaticText() {
  for (const node of document.querySelectorAll("[data-text]")) {
    node.textContent = TEXT[node.dataset.text];
  }
  for (const node of document.querySelectorAll("[data-placeholder]")) {
    node.placeholder = TEXT[node.dataset.placeholder];
  }
}

function buildBackends(backends) {
  const group = $("backends");
  group.setAttribute("role", "radiogroup");
  for (const name of backends) {
    const button = el("button", "", name);
    button.type = "button";
    button.setAttribute("role", "radio");
    button.addEventListener("click", () => selectBackend(name));
    group.append(button);
  }
  selectBackend(backend);
}

function buildScans(scans) {
  for (const { key, checked } of scans) {
    const label = el("label", "check");
    const input = el("input");
    input.type = "checkbox";
    input.value = key;
    input.checked = checked;
    input.addEventListener("change", () => {
      updateControls();
      if (!logHasEntries) renderInstructions();
    });
    label.append(input, el("span", "", TEXT[`scan_${key}`]));
    $("scans").append(label);
  }
}

const scanInputs = () => [...$("scans").querySelectorAll("input")];
const selectedScans = () => scanInputs().filter((input) => input.checked).map((input) => input.value);

function buildTrackers(trackers) {
  const group = $("trackers");
  group.style.display = "contents";
  for (const { key, label, disabled } of trackers) {
    const button = el("button", "link-pill", disabled ? label : `${label} ↗`);
    button.type = "button";
    if (disabled) {
      button.setAttribute("aria-disabled", "true");
      button.title = disabled;
    }
    button.addEventListener("click", () => openTracker(key, button));
    group.append(button);
  }
}

function slugifyName(name) {
  return String(name || "")
    .toLowerCase()
    .replace(/['"]/g, "")
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

function resolvePullImageUrl(rec) {
  const type = rec.reward_type || "arc";
  const id = String(rec.reward_id || "");
  const foldedId = id.toLowerCase();
  const slug = slugifyName(rec.reward_name || id);

  if (type === "character") {
    const file = CHAR_SLUG_OVERRIDES[id] || slug;
    return file ? `${CHIZ_ASSET_BASE}/characters/avatar/${file}.webp` : null;
  }
  if (type === "arc") {
    const file = ARC_SLUG_OVERRIDES[foldedId] || slug;
    return file ? `${CHIZ_ASSET_BASE}/arcs/${file}.webp` : null;
  }
  if (ITEM_ASSET_MAP[foldedId]) {
    return `${CHIZ_ASSET_BASE}${ITEM_ASSET_MAP[foldedId]}`;
  }
  if (type === "cosmetic") {
    if (foldedId.startsWith("fashion_glide_") && slug) {
      return `${CHIZ_ASSET_BASE}/materials/rewards/cosmetics/gliders/${slug}.webp`;
    }
    if (foldedId.startsWith("fashion_character_") && slug) {
      return `${CHIZ_ASSET_BASE}/materials/rewards/cosmetics/outfits/${slug}.webp`;
    }
  }
  return null;
}

function buildBannerTabs() {
  const bar = $("banner-tabs");
  const active = currentActiveBanner();
  bar.replaceChildren();
  for (const tab of BANNER_TABS) {
    const button = el("button", "banner-tab");
    button.type = "button";
    button.setAttribute("role", "tab");
    button.dataset.tab = tab.id;
    button.dataset.kind = tab.kind;
    if (tab.kind === "limited") {
      button.style.setProperty("--tab-bg", `url("${active.limitedBg}")`);
      button.style.setProperty("--tab-color", active.themeColor);
      button.style.setProperty("--tab-offset", active.yOffset);
    } else if (tab.kind === "arc") {
      button.style.setProperty("--tab-bg", `url("${active.arcBg}")`);
      button.style.setProperty("--tab-color", active.themeColor);
    } else if (tab.kind === "permanent") {
      button.style.setProperty("--tab-bg", `url("${CHIZ_ASSET_BASE}/events/gacha_permanent.webp")`);
      button.style.setProperty("--tab-offset", "50%");
    } else if (tab.kind === "mystery_box") {
      button.style.setProperty("--tab-bg", `url("${MYSTERY_BOX.bg}")`);
      button.style.setProperty("--tab-color", MYSTERY_BOX.themeColor);
      button.style.setProperty("--tab-offset", MYSTERY_BOX.yOffset);
    }
    button.append(el("span", "banner-tab-name", TEXT[tab.textKey]));
    if (tab.id !== "summary") {
      const count = el("span", "banner-tab-count", "0");
      count.hidden = true;
      button.append(count);
    }
    button.addEventListener("click", () => selectTab(tab.id));
    bar.append(button);
  }
  selectTab("summary");
}

function updateTabCounts() {
  for (const button of $("banner-tabs").children) {
    const id = button.dataset.tab;
    if (id === "summary") continue;
    const banner = capturedPulls.get(id);
    const count = banner ? banner.records.length : 0;
    const badge = button.querySelector(".banner-tab-count");
    if (badge) {
      badge.textContent = String(count);
      badge.hidden = count === 0;
    }
    button.dataset.hasData = count > 0 ? "true" : "false";
  }
}

function selectTab(tabId) {
  activeTab = tabId;
  for (const button of $("banner-tabs").children) {
    const selected = button.dataset.tab === tabId;
    button.setAttribute("aria-selected", String(selected));
    button.classList.toggle("selected", selected);
  }
  const isSummary = tabId === "summary";
  $("summary-view").hidden = !isSummary;
  $("pulls-view").hidden = isSummary;
  if (!isSummary) {
    renderPullsForBanner(tabId);
  }
}

function computePullMetrics(bannerId, records) {
  const isMonopoly = bannerId === "Lottery_LimitedCharacter" || bannerId === "Lottery_Permanent";
  const hasPity = bannerId !== "Gashapon_MysteryBox";
  const metrics = new Array(records.length);
  let pullNumber = 0;
  let pity = 0;

  // Records are newest-first; walk oldest-first to compute sequential pull numbers and pity.
  for (let i = records.length - 1; i >= 0; i--) {
    const rec = records[i];
    const countsAsPull = !isMonopoly || !rec.result_type || rec.result_type === "dice";
    if (!countsAsPull) {
      metrics[i] = { pullNumber: null, pity: null };
      continue;
    }
    pullNumber += 1;
    pity += 1;
    metrics[i] = { pullNumber, pity: hasPity ? pity : null };
    if (hasPity && rec.reward_rank === "S") {
      pity = 0;
    }
  }
  return metrics;
}

function rankClass(rank) {
  if (rank === "S") return "rank-s";
  if (rank === "A") return "rank-a";
  if (rank === "B") return "rank-b";
  return "rank-other";
}

function buildDiceBadge(rec) {
  const wrap = el("div", "pull-dice");
  const resultType = rec.result_type || "dice";
  if (resultType === "points_gift") {
    wrap.append(el("div", "non-dice", TEXT.result_points_gift));
    return wrap;
  }
  if (resultType === "chase_reward") {
    wrap.append(el("div", "non-dice", TEXT.result_chase_reward));
    return wrap;
  }
  const roll = rec.roll_result;
  if (typeof roll === "number" && roll >= 1 && roll <= 6) {
    const img = el("img", "dice-img");
    img.src = `${CHIZ_ASSET_BASE}/pulls/dice_${roll}.png`;
    img.alt = `Roll ${roll}`;
    img.title = `Roll ${roll}`;
    img.loading = "lazy";
    img.addEventListener("error", () => {
      const fallback = el("span", "dice-pip", String(roll));
      fallback.title = `Roll ${roll}`;
      img.replaceWith(fallback);
    });
    wrap.append(img);
  } else {
    wrap.append(el("div", "non-dice", "-"));
  }
  return wrap;
}

function renderPullsForBanner(bannerId) {
  const header = $("pulls-header");
  const scroll = $("pulls-scroll");
  const list = $("pulls-list");
  const empty = $("pulls-empty");
  const banner = capturedPulls.get(bannerId);
  const records = banner ? banner.records : [];

  header.replaceChildren();
  list.replaceChildren();
  if (!records.length) {
    header.hidden = true;
    scroll.hidden = true;
    empty.hidden = false;
    return;
  }

  header.hidden = false;
  scroll.hidden = false;
  empty.hidden = true;

  const isMonopoly = bannerId === "Lottery_LimitedCharacter" || bannerId === "Lottery_Permanent";
  const layout = isMonopoly ? "monopoly" : "gashapon";
  header.dataset.layout = layout;
  list.dataset.layout = layout;

  header.append(el("div", "pull-num", TEXT.col_pull_num));
  if (isMonopoly) {
    header.append(el("div", "pull-dice", TEXT.col_pull_roll));
  }
  header.append(
    el("div", "pull-name", TEXT.col_pull_reward),
    el("div", "pull-pity", TEXT.col_pull_pity),
  );

  const metrics = computePullMetrics(bannerId, records);
  const frag = document.createDocumentFragment();

  for (let i = 0; i < records.length; i++) {
    const rec = records[i];
    const { pullNumber, pity } = metrics[i];

    const numCell = el("div", "pull-num", pullNumber !== null ? String(pullNumber) : "-");

    const entry = el("div", `pull-entry ${rankClass(rec.reward_rank)}`);
    entry.dataset.rewardtype = rec.reward_type || "arc";
    if (bannerId === "Lottery_LimitedCharacter" && rec.reward_rank === "S" && rec.reward_type === "character") {
      entry.dataset.featured = "true";
    }
    const imageUrl = resolvePullImageUrl(rec);
    if (imageUrl) {
      entry.style.setProperty("--bg-image", `url("${imageUrl}")`);
      entry.append(el("div", "pull-art"));
    }
    const metaParts = [rec.timestamp, rec.pool_id].filter(Boolean);
    if (metaParts.length) {
      entry.title = metaParts.join(" · ");
    }

    if (isMonopoly) {
      entry.append(buildDiceBadge(rec));
    }

    const baseName = rec.reward_name || rec.reward_id || "Unknown";
    const qtySuffix = rec.reward_type === "item" && rec.quantity > 1 ? ` ×${rec.quantity}` : "";
    const nameCell = el("div", "pull-name");
    if (rec.reward_rank && RANK_ICON_MAP[rec.reward_rank]) {
      const rankImg = el("img", "pull-rank-icon");
      rankImg.src = RANK_ICON_MAP[rec.reward_rank];
      rankImg.alt = rec.reward_rank;
      rankImg.loading = "lazy";
      rankImg.addEventListener("error", () => {
        rankImg.replaceWith(el("span", "pull-rank-tag", rec.reward_rank));
      });
      nameCell.append(rankImg);
    } else if (rec.reward_rank) {
      nameCell.append(el("span", "pull-rank-tag", rec.reward_rank));
    }
    nameCell.append(el("span", "pull-name-text", `${baseName}${qtySuffix}`));
    entry.append(nameCell);

    entry.append(el("div", "pull-pity", pity !== null ? String(pity) : "-"));

    frag.append(numCell, entry);
  }

  list.append(frag);
  scroll.scrollTop = 0;
}

function selectBackend(name) {
  backend = name;
  for (const button of $("backends").children) {
    button.setAttribute("aria-checked", String(button.textContent === name));
  }
}

// Settings lock while capturing, and a capture needs something to look for.
function updateControls() {
  const locked = captureState !== "idle";
  const scans = selectedScans();
  for (const id of ["interface-ip", "user-uid", "debug"]) $(id).disabled = locked;
  for (const option of [...$("backends").children, ...scanInputs()]) option.disabled = locked;
  $("copy-clipboard").disabled = locked || !scans.includes("pulls"); // Only pulls are copied.
  $("capture").disabled = captureState === "stopping" || (!locked && !scans.length);
}

function renderInstructions() {
  const steps = el("div", "steps");
  steps.append(el("h3", "", TEXT.how_to));
  const list = el("ol");
  const scans = selectedScans();
  const instructions = TEXT.instructions.filter(([scan]) => !scan || scans.includes(scan));
  instructions.forEach(([, step], index) => {
    const item = el("li");
    item.append(el("span", "step-number", String(index + 1)), el("span", "", step));
    list.append(item);
  });
  steps.append(list);
  $("log").replaceChildren(steps);
  logHasEntries = false;
}

// Render operations ---------------------------------------------------------

const ops = {
  reset() {
    $("rows").replaceChildren();
    $("rows-empty").hidden = false;
    capturedPulls.clear();
    updateTabCounts();
    selectTab("summary");
    $("log").replaceChildren();
    logHasEntries = false;
  },

  pulls({ banners }) {
    capturedPulls.clear();
    for (const banner of banners || []) {
      capturedPulls.set(banner.id, banner);
    }
    updateTabCounts();
    const firstWithData = BANNER_TABS.find((t) => t.id !== "summary" && (capturedPulls.get(t.id)?.records?.length ?? 0) > 0);
    if (firstWithData) {
      selectTab(firstWithData.id);
    } else if (activeTab !== "summary") {
      renderPullsForBanner(activeTab);
    }
  },

  log({ segments }) {
    const log = $("log");
    if (!logHasEntries) {
      log.replaceChildren();
      logHasEntries = true;
    }
    const line = el("div");
    for (const [text, tag] of segments) line.append(el("span", tag, text));
    if (!segments.some(([text]) => text)) line.textContent = " ";
    log.append(line);
    log.scrollTop = log.scrollHeight;
  },

  row({ label, pages, status, tag }) {
    let row = [...$("rows").children].find((node) => node.dataset.label === label);
    if (!row) {
      row = el("div", "captured-row");
      row.dataset.label = label;
      row.append(el("span", "banner"), el("span", "pages"), el("span", "badge"));
      $("rows").append(row);
      $("rows-empty").hidden = true;
    }
    const [bannerNode, pagesNode, badge] = row.children;
    bannerNode.textContent = bannerNode.title = label;
    pagesNode.textContent = pagesNode.title = pages;
    badge.textContent = badge.title = status;
    badge.dataset.tag = tag;
    badge.hidden = !status;
  },

  status({ text }) {
    $("status").textContent = text;
  },

  state({ state }) {
    captureState = state;
    $("status-dot").dataset.state = state;
    const button = $("capture");
    button.classList.toggle("pill-primary", state === "idle");
    button.classList.toggle("pill-danger", state === "running");
    button.textContent = { idle: TEXT.start, running: TEXT.stop, stopping: TEXT.stopping }[state];
    updateControls();
  },

  update({ text, busy }) {
    $("update").textContent = text;
    $("update").disabled = busy;
    $("update").hidden = false;
  },

  async copy({ text }) {
    api.report_copy(await copyToClipboard(text));
  },

  dialog(dialog) {
    dialogs.push(dialog);
    showNextDialog();
  },
};

async function copyToClipboard(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // The async API needs window focus, which the capture usually took away.
    const area = el("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    const copied = document.execCommand("copy");
    area.remove();
    return copied;
  }
}

// Direct import -------------------------------------------------------------

// Protocol v1, described in docs/direct-import.md. The exports are gzipped, encrypted
// with AES-256-GCM and POSTed as { version: 1, ciphertext, iv }; the site answers
// { dropId }. The key stays on this machine until it is put after the # of the link,
// which browsers never send to a server.

const DROP_TIMEOUT_MS = 20000;

function toBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return btoa(binary);
}

function toBase64Url(buffer) {
  return toBase64(buffer).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function encryptDrop(plaintext) {
  const gzip = new Blob([plaintext]).stream().pipeThrough(new CompressionStream("gzip"));
  const compressed = await new Response(gzip).arrayBuffer();
  const key = crypto.getRandomValues(new Uint8Array(32));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const cryptoKey = await crypto.subtle.importKey("raw", key, "AES-GCM", false, ["encrypt"]);
  const ciphertext = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, cryptoKey, compressed);
  return { key: toBase64Url(key), ciphertext: toBase64(ciphertext), iv: toBase64(iv) };
}

async function uploadDrop({ upload_url, plaintext }) {
  const { key, ciphertext, iv } = await encryptDrop(plaintext);
  const response = await fetch(upload_url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ version: 1, ciphertext, iv }),
    signal: AbortSignal.timeout(DROP_TIMEOUT_MS),
  });
  if (response.status !== 201) throw new Error(`HTTP ${response.status}`);
  const { dropId } = await response.json();
  return `${dropId}.${key}`;
}

async function openTracker(key, button = null) {
  if (button && button.getAttribute("aria-disabled") === "true") {
    await api.open_tracker(key, null);
    return;
  }
  if (button) button.disabled = true;
  try {
    const drop = await api.import_drop(key);
    let fragment = null;
    if (drop) {
      try {
        fragment = await uploadDrop(drop);
      } catch (error) {
        await api.report_drop_failed(key, error.message);
      }
    }
    await api.open_tracker(key, fragment);
  } finally {
    if (button) button.disabled = false;
  }
}

// Dialogs -------------------------------------------------------------------

function showNextDialog() {
  if (dialogOpen || dialogs.length === 0) return;
  dialogOpen = true;
  const { kind, id, title, message, choices, buttons } = dialogs.shift();

  $("dialog-title").textContent = title;
  $("dialog-message").textContent = message;
  const input = $("dialog-input");
  input.replaceChildren();
  let readValue = () => null;

  if (kind === "prompt" && choices) {
    for (const [value, label] of choices) {
      const option = el("label", "radio");
      const radio = el("input");
      radio.type = "radio";
      radio.name = "dialog-choice";
      radio.value = value;
      option.append(radio, el("span", "", label));
      input.append(option);
    }
    readValue = () => input.querySelector("input:checked")?.value ?? null;
  } else if (kind === "prompt") {
    const field = el("input");
    field.type = "text";
    field.spellcheck = false;
    input.append(field);
    readValue = () => field.value;
  }

  const finish = (answer) => {
    document.removeEventListener("keydown", onKey);
    $("dialog").hidden = true;
    dialogOpen = false;
    if (kind === "prompt") api.answer_prompt(id, answer === "submit" ? readValue() : null);
    if (kind === "close") api.resolve_close(answer);
    if (kind === "export_choice") {
      if (answer === "save") {
        api.save_exports();
      } else if (answer && answer.startsWith("tracker:")) {
        openTracker(answer.slice("tracker:".length));
      }
    }
    showNextDialog();
  };
  const onKey = (event) => {
    if (event.key === "Escape") finish(buttons.find((button) => button.cancel)?.value ?? null);
    else if (event.key === "Enter" && event.target.tagName !== "BUTTON") {
      finish(buttons.find((button) => button.primary)?.value ?? null);
    }
  };
  document.addEventListener("keydown", onKey);

  const actions = $("dialog-actions");
  actions.replaceChildren();
  for (const button of buttons) {
    const node = el("button", button.primary ? "pill pill-primary" : "pill", button.label);
    node.type = "button";
    if (button.disabled) {
      node.disabled = true;
      if (button.title) node.title = button.title;
    } else {
      node.addEventListener("click", () => finish(button.value));
    }
    actions.append(node);
  }

  $("dialog").hidden = false;
  (input.querySelector("input") ?? actions.lastChild).focus();
}

// Events --------------------------------------------------------------------

function bindEvents() {
  $("settings").addEventListener("submit", (event) => {
    event.preventDefault();
    if (captureState === "running") {
      api.stop_capture();
    } else if (captureState === "idle") {
      api.start_capture({
        scans: selectedScans(),
        backend,
        interface_ip: $("interface-ip").value,
        user_uid: $("user-uid").value,
        copy_clipboard: $("copy-clipboard").checked,
        debug: $("debug").checked,
      });
    }
  });
  $("open-exports").addEventListener("click", () => api.open_exports());
  $("update").addEventListener("click", () => api.open_update());
  $("win-min").addEventListener("click", () => api.minimize_window());
  $("win-max").addEventListener("click", async () => {
    const maximized = await api.toggle_maximize();
    $("win-max").dataset.maximized = String(Boolean(maximized));
  });
  $("win-close").addEventListener("click", () => api.close_window());
  $("titlebar").addEventListener("dblclick", async (event) => {
    if (event.target.closest("button")) return;
    const maximized = await api.toggle_maximize();
    $("win-max").dataset.maximized = String(Boolean(maximized));
  });
  window.addEventListener("blur", () => {
    document.documentElement.dataset.focused = "false";
  });
  window.addEventListener("focus", () => {
    document.documentElement.dataset.focused = "true";
  });
}

async function pollLoop() {
  try {
    for (const { op, ...fields } of await api.poll()) ops[op](fields);
  } catch (error) {
    console.error(error);
  }
  setTimeout(pollLoop, POLL_MS);
}

window.addEventListener("pywebviewready", async () => {
  api = window.pywebview.api;
  const boot = await api.bootstrap();
  document.documentElement.dataset.platform = boot.platform || "";
  document.documentElement.dataset.focused = "true";
  TEXT = boot.text;
  fillStaticText();
  $("version").textContent = `v${boot.version}`;
  buildBackends(boot.backends);
  buildScans(boot.scans);
  buildTrackers(boot.trackers);
  buildBannerTabs();
  renderInstructions();
  bindEvents();
  ops.status({ text: TEXT.status_idle });
  ops.state({ state: "idle" });
  pollLoop();
  api.ready();
});
