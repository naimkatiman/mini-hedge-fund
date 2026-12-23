// Mini Hedge Fund dashboard: state, rendering and connection. The hero object (two clay towers on a plinth,
// fund against buy-and-hold) lives in scene.js: WebGL when the browser has it, the same projection drawn as
// flat SVG faces when it does not. The name plates, the gap bracket and the trophy are HTML placed at the
// screen points the scene projects; the timeline strip under the plinth is a small SVG of fund against hold.
"use strict";

const ICONS = "static/assets/icons/";
const POLL_MS = 10000;
/** A published track record (``--export``): a static copy of the page that reads state.json, refreshed hourly. */
const STATIC = document.documentElement.dataset.static === "1";
const STATIC_POLL_MS = 5 * 60 * 1000;
const DAY_S = 86400;
// before this, the live comparison mostly measures entry fees: a day for 15-minute robots, a month for daily ones
const liveMinDays = (d) => ((d.strategies || []).some((s) => s.timeframe >= DAY_S) ? 30 : 1);
const ROWS = 8;
const SVG_NS = "http://www.w3.org/2000/svg";
const MINUS = "\u2212";
const $ = (id) => document.getElementById(id);

const motionQuery = matchMedia("(prefers-reduced-motion: reduce)");
const lightQuery = matchMedia("(prefers-color-scheme: light)");
const narrowQuery = matchMedia("(max-width: 640px)");
let reduced = motionQuery.matches;

const ui = {
  data: null, view: "replay", viewChosen: false, conn: "connecting", tab: null, tabChosen: false, logKind: null, showAll: false,
  lastPrices: {}, expanded: new Set(),
};

// ---------- formatting ----------
const numberFormats = {};
function fmtNum(value, minDp, maxDp) {
  const key = minDp + ":" + maxDp;
  numberFormats[key] = numberFormats[key] || new Intl.NumberFormat("en-US", { minimumFractionDigits: minDp, maximumFractionDigits: maxDp });
  return numberFormats[key].format(value);
}
const isNum = (v) => typeof v === "number" && isFinite(v);
function money(v, opts) {
  opts = opts || {};
  if (!isNum(v)) return "\u2013";
  const dp = opts.dp == null ? 2 : opts.dp;
  const tiny = Math.abs(v) < 0.5 * Math.pow(10, -dp);
  const sign = v < 0 && !tiny ? MINUS : (opts.sign && !tiny ? "+" : "");
  return sign + "$" + fmtNum(Math.abs(v), dp, dp);
}
function priceDp(v) { const a = Math.abs(v); return a >= 1000 ? 0 : a >= 1 ? 2 : a >= 0.01 ? 4 : 6; }
function price(v) { return isNum(v) ? "$" + fmtNum(v, priceDp(v), priceDp(v)) : "\u2013"; }
function qty(v) { return isNum(v) ? fmtNum(v, 0, Math.abs(v) >= 100 ? 2 : 4) : "\u2013"; }
function direction(v, dp) { if (!isNum(v) || Math.abs(v) < 0.5 * Math.pow(10, -dp)) return "flat"; return v > 0 ? "up" : "down"; }
function signedPct(v, dp) {
  dp = dp == null ? 2 : dp;
  if (!isNum(v)) return "\u2013";
  const dir = direction(v, dp);
  return (dir === "up" ? "+" : dir === "down" ? MINUS : "") + fmtNum(Math.abs(v), dp, dp) + "%";
}
function signedNum(v, dp) {
  const dir = direction(v, dp);
  return (dir === "up" ? "+" : dir === "down" ? MINUS : "") + fmtNum(Math.abs(v), dp, dp);
}
function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
/** Diagonal arrow, so a gain or loss never rests on color alone. */
function arrow(dir) {
  if (dir === "flat") return '<svg class="arw" viewBox="0 0 12 12" aria-hidden="true"><path d="M2 6h8" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';
  const d = dir === "up" ? "M3 9L9 3M4.2 3H9v4.8" : "M3 3l6 6M9 4.2V9H4.2";
  return '<svg class="arw" viewBox="0 0 12 12" aria-hidden="true"><path d="' + d + '" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';
}
function deltaHtml(v, text, dp) {
  const dir = direction(v, dp == null ? 2 : dp);
  return '<span class="dl ' + dir + '">' + arrow(dir) + esc(text) + "</span>";
}
function pill(v, dp) {
  const dir = direction(v, dp == null ? 2 : dp);
  return '<span class="pill-delta ' + dir + '">' + arrow(dir) + esc(signedPct(v, dp)) + "</span>";
}
const toMs = (iso) => { const t = Date.parse(iso); return isNaN(t) ? null : t; };
function ago(iso) {
  const t = toMs(iso); if (t == null) return "\u2013";
  const s = Math.max(0, Math.round((Date.now() - t) / 1000));
  if (s < 5) return "now";
  if (s < 60) return s + "s";
  if (s < 3600) return Math.floor(s / 60) + "m";
  if (s < 86400) return Math.floor(s / 3600) + "h";
  return Math.floor(s / 86400) + "d";
}
function until(iso) {
  const t = toMs(iso); if (t == null) return null;
  const s = Math.round((t - Date.now()) / 1000);
  if (s <= 0) return null;
  if (s < 60) return s + "s";
  const m = Math.floor(s / 60);
  return m < 60 ? m + "m " + String(s % 60).padStart(2, "0") + "s" : Math.floor(m / 60) + "h " + (m % 60) + "m";
}
const dateFmt = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
const monthFmt = new Intl.DateTimeFormat(undefined, { month: "short", year: "numeric" });
const fullFmt = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
const clockFmt = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" });
const fullTime = (iso) => { const t = toMs(iso); return t == null ? "\u2013" : fullFmt.format(t); };
const agoTag = (iso) => '<time datetime="' + esc(iso) + '" data-ago="' + esc(iso) + '" title="' + esc(fullTime(iso)) + '">' + esc(ago(iso)) + "</time>";
const SOURCE_LABELS = { kraken: "Kraken", coinbase: "Coinbase fallback", binance: "Binance backup (USDT)", demo: "Demo", twelvedata: "Twelve Data", twelve_data: "Twelve Data", swissquote: "Swissquote" };
const sourceLabel = (s) => SOURCE_LABELS[s] || (s ? String(s).charAt(0).toUpperCase() + String(s).slice(1) : "Unknown source");
/** "synthetic" in demo mode: demo data is never described as real. */
function dataWord(d) { return d && d.mode === "demo" ? "synthetic" : "real"; }
function durationWords(ms) {
  const minutes = Math.max(1, Math.round(ms / 60e3));
  if (minutes < 60) return minutes + (minutes === 1 ? " minute" : " minutes");
  const hours = Math.round(minutes / 60);
  if (hours < 48) return hours + (hours === 1 ? " hour" : " hours");
  return Math.round(hours / 24) + " days";
}
function replaySpan(bt) {
  const ms = bt ? toMs(bt.to) - toMs(bt.from) : NaN;
  if (!isFinite(ms) || ms <= 0) return "7 days";
  if (ms >= 60 * 864e5) return Math.round(ms / 864e5 / 30.44) + " months";
  return ms >= 36 * 3600e3 ? Math.round(ms / 864e5) + " days" : durationWords(ms);
}
/** The replay's length for a button: "7D", "18M". */
function replayTag(bt) {
  const days = bt ? Math.round((toMs(bt.to) - toMs(bt.from)) / 864e5) : NaN;
  return !(days > 0) ? "7D" : days < 60 ? days + "D" : Math.round(days / 30.44) + "M";
}
const youngWords = (d) => (liveMinDays(d) > 1 ? "a month" : "a day");
function sameDay(a, b) { const x = new Date(a), y = new Date(b); return x.getFullYear() === y.getFullYear() && x.getMonth() === y.getMonth() && x.getDate() === y.getDate(); }
function dayLabel(t) {
  const now = Date.now();
  if (sameDay(t, now)) return "Today";
  if (sameDay(t, now - 864e5)) return "Yesterday";
  return dateFmt.format(t);
}
/** "since 06:52" today, "since Dec 18" on an older fund. */
function sinceWords(iso) {
  const t = toMs(iso);
  if (t == null) return "";
  return "since " + (sameDay(t, Date.now()) ? clockFmt.format(t) : dateFmt.format(t));
}
const strategies = () => (ui.data && ui.data.strategies) || [];
const strategyName = (id) => { const s = strategies().find((x) => x.id === id); return s ? s.name : id; };
const STRAT_ICONS = { trend: "trend", meanrev: "meanrev", trend1d: "trend", breakout1d: "live" };
/** Plain names on the face; the engine's names (and their jargon) live behind the (i). */
const STRAT_NAMES = { trend: "Trend follower", meanrev: "Dip buyer", trend1d: "Trend follower", breakout1d: "Breakout buyer" };
const STRAT_SHORT = { trend: "Trends", meanrev: "Dips", trend1d: "Trends", breakout1d: "Breakouts" };
/** The second robot's trades sit on the lower half of the timeline. */
const isLow = (id) => id === "meanrev" || id === "breakout1d";
const plainName = (s) => STRAT_NAMES[s.id] || s.name || s.id;
const shortName = (s) => STRAT_SHORT[s.id] || s.name || s.id;
const COIN_ICONS = { BTC: "coin-btc-face", ETH: "coin-eth-face", SOL: "coin-sol-face", GOLD: "gold-face" };
const coinName = (sym) => (sym === "GOLD" ? "Gold" : sym);

// ---------- Blender icons ----------
// Every icon is a <picture>: the R10 white-clay variant (-light) for the light theme, the R09 slate one otherwise.
// The source's media follows the theme button: "all" when forced light, "not all" when forced dark, and the
// system preference in auto. Animated WebP when visible and motion is allowed, still PNG otherwise.
function themeMode() { const t = document.documentElement.dataset.theme; return t === "light" || t === "dark" ? t : "auto"; }
function isLight() { const m = themeMode(); return m === "light" || (m === "auto" && lightQuery.matches); }
function lightMedia() { const m = themeMode(); return m === "light" ? "all" : m === "dark" ? "not all" : "(prefers-color-scheme: light)"; }
const iconIO = new IntersectionObserver((entries) => {
  for (const e of entries) { e.target._vis = e.isIntersecting; applyIcon(e.target); }
}, { rootMargin: "60px" });
function applyIcon(img) {
  const anim = !reduced && img._vis && !img._noAnim && (!img.hasAttribute("data-still") || (img.hasAttribute("data-hover") && img._hover));
  const ext = anim ? ".webp" : ".png";
  const want = ICONS + img.dataset.icon + ext;
  const cur = img.getAttribute("src") || "";
  if (cur !== want && cur.replace(/\?r=\d+$/, "") !== want) img.setAttribute("src", want);
  const src = img.previousElementSibling;
  if (src && src.tagName === "SOURCE") {
    const light = ICONS + img.dataset.icon + "-light" + ext;
    if ((src.getAttribute("srcset") || "").replace(/\?r=\d+$/, "") !== light) src.setAttribute("srcset", light);
    const m = lightMedia();
    if (src.getAttribute("media") !== m) src.setAttribute("media", m);
  }
}
/**
 * One footprint for every icon in a tile: the visible (alpha) bounds of the still are measured once per
 * icon variant and fitted to the same box on the same ground line, so a small safe and a tall coin read as one set.
 */
const iconBoxes = {};
function iconBox(file) {
  if (!iconBoxes[file]) iconBoxes[file] = new Promise((resolve) => {
    const im = new Image();
    im.onload = () => {
      try {
        const W = im.naturalWidth, H = im.naturalHeight, c = document.createElement("canvas");
        c.width = W; c.height = H;
        const ctx = c.getContext("2d", { willReadFrequently: true });
        ctx.drawImage(im, 0, 0);
        const px = ctx.getImageData(0, 0, W, H).data;
        let x0 = W, y0 = H, x1 = -1, y1 = -1;
        for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
          if (px[(y * W + x) * 4 + 3] > 48) { if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; }
        }
        resolve(x1 < 0 ? null : { x0: x0 / W, y0: y0 / H, x1: (x1 + 1) / W, y1: (y1 + 1) / H });
      } catch (e) { resolve(null); }
    };
    im.onerror = () => resolve(null);
    im.src = ICONS + file + ".png";
  });
  return iconBoxes[file];
}
// In the light theme a face coin stands on its white slab (R10). In a small badge slot the slab would outweigh
// the coin, so those slots show the coin alone: fitted to the coin's measured disc and clipped to it.
const COIN_DISC = { cx: 126 / 256, cy: 103 / 256, r: 51 / 256 };
function fitIcon(img) {
  const name = img.dataset.icon, size = parseFloat(img.dataset.fit) || 0.62;
  const file = name + (isLight() ? "-light" : "");
  img._fitFor = file;
  if (img.hasAttribute("data-badge") && isLight() && /face$/.test(name)) {
    const d = COIN_DISC, k = 0.92 / (2 * d.r);
    img.style.transformOrigin = "0 0";
    img.style.transform = "translate(" + ((0.5 - k * d.cx) * 100).toFixed(2) + "%," + ((0.5 - k * d.cy) * 100).toFixed(2) + "%) scale(" + k.toFixed(3) + ")";
    img.style.clipPath = "circle(" + (d.r * 100).toFixed(2) + "% at " + (d.cx * 100).toFixed(2) + "% " + (d.cy * 100).toFixed(2) + "%)";
    return;
  }
  img.style.clipPath = "";
  iconBox(file).then((b) => {
    if (!b || img._fitFor !== file) return;
    // the same visual size for every icon: the geometric mean of its visible width and height, edge-capped
    const w = b.x1 - b.x0, h = b.y1 - b.y0;
    const k = Math.min(size / Math.sqrt(w * h), 0.9 / w, 0.86 / h, 2.2);
    const tx = (0.5 - k * (b.x0 + b.x1) / 2) * 100, ty = (0.88 - k * b.y1) * 100;
    img.style.transformOrigin = "0 0";
    img.style.transform = "translate(" + tx.toFixed(2) + "%," + ty.toFixed(2) + "%) scale(" + k.toFixed(3) + ")";
  });
}
function markLoaded(img) {
  if (img.complete && img.naturalWidth > 0) img.classList.add("ok");
}
function watchIcons(root) {
  root.querySelectorAll("img[data-icon]").forEach((img) => {
    markLoaded(img);
    if (img.hasAttribute("data-fit") && img._fitFor !== img.dataset.icon + (isLight() ? "-light" : "")) fitIcon(img);
    if (img._watched) { applyIcon(img); return; }
    img._watched = true;
    img._vis = false;
    iconIO.observe(img);
  });
}
function icon(name, size, extra) {
  return '<picture class="icp"><source media="' + lightMedia() + '" srcset="' + ICONS + esc(name) + '-light.png">' +
    '<img class="ico" data-icon="' + esc(name) + '" src="' + ICONS + esc(name) + '.png" width="' + size + '" height="' + size + '" alt="" decoding="async"' + (extra || "") + "></picture>";
}
// An icon well is never left empty: it shows a skeleton (shimmer + the asset's name) until its image has
// decoded (.ok). A frame that fails to load (a busy server, an icon being re-rendered) falls back to the
// still, and a failed still retries with backoff.
document.addEventListener("load", (e) => {
  const img = e.target;
  if (img && img.tagName === "IMG" && img.dataset && img.dataset.icon) img.classList.add("ok");
}, true);
const RETRY_MS = [250, 800, 2000, 5000];
document.addEventListener("error", (e) => {
  const img = e.target;
  if (!img || img.tagName !== "IMG" || !img.dataset || !img.dataset.icon) return;
  const src = img.currentSrc || img.getAttribute("src") || "";
  if (/\.webp(\?|$)/.test(src)) { img._noAnim = true; applyIcon(img); return; }
  const n = img._retries || 0;
  if (n < RETRY_MS.length) {
    img._retries = n + 1;
    setTimeout(() => {
      const light = isLight() && img.previousElementSibling && img.previousElementSibling.tagName === "SOURCE";
      if (light) img.previousElementSibling.setAttribute("srcset", ICONS + img.dataset.icon + "-light.png?r=" + (n + 1));
      img.setAttribute("src", ICONS + img.dataset.icon + ".png?r=" + (n + 1));
    }, RETRY_MS[n]);
  }
}, true);
/** Warm the image cache with the stills the first screens use, before the data (and the markup) arrives. */
function preloadIcons() {
  const suffix = isLight() ? "-light" : "";
  ["trend", "meanrev", "live", "coin-btc-face", "coin-eth-face", "coin-sol-face", "gold-face"].forEach((n) => {
    const im = new Image();
    im.decoding = "async";
    im.src = ICONS + n + suffix + ".png";
    (preloadIcons.keep = preloadIcons.keep || []).push(im);
  });
}
function setIcon(img, name) {
  if (!img || img.dataset.icon === name) return;
  img.dataset.icon = name;
  applyIcon(img);
  if (img.hasAttribute("data-fit")) fitIcon(img);
}
function refreshIcons() {
  document.querySelectorAll("img[data-icon]").forEach((img) => { applyIcon(img); if (img.hasAttribute("data-fit")) fitIcon(img); });
}

// ---------- header, banners ----------
function statusInfo(d) {
  if (ui.conn === "offline") return { cls: "st-err", label: "Offline" };
  if (!d) return { cls: "", label: "Connecting" };
  const st = d.status ? d.status.state : null;
  if (st === "error") return { cls: "st-err", label: "Outage" };
  if (st === "degraded") return { cls: "st-warn", label: "Degraded" };
  const demo = d.mode === "demo";
  if (STATIC) return { cls: demo ? "st-demo" : "st-live", label: demo ? "Demo record" : "Hourly record" };
  return { cls: demo ? "st-demo" : "st-live", label: demo ? "Demo" : (st === "starting" ? "Starting" : "Live") };
}
function renderHeader() {
  const d = ui.data;
  const info = statusInfo(d);
  const chip = $("mode-chip");
  chip.className = "mode " + info.cls;
  $("mode-label").textContent = info.label;
  chip.title = d && d.status
    ? (d.mode === "demo" ? "Demo: synthetic prices generated on this machine. " : "") + (d.status.message || "") + ". Paper money: no real money is ever used."
    : "Connecting to the fund";
  $("conn").hidden = !(ui.conn === "reconnecting" || ui.conn === "polling");
  updateClock();
}
function updateClock() {
  const d = ui.data;
  const prog = $("tick-prog");
  const C = 50.3;
  if (d && d.status) {
    const next = toMs(d.status.next_update), last = toMs(d.status.last_update);
    let frac = 0;
    if (next && last && next > last) frac = Math.min(1, Math.max(0, (Date.now() - last) / (next - last)));
    prog.setAttribute("stroke-dashoffset", String((C * (1 - frac)).toFixed(2)));
    const n = until(d.status.next_update);
    const label = (d.status.last_update ? "Updated " + ago(d.status.last_update) + " ago" : "No update yet") + (n ? ", next in " + n : "");
    $("tick").setAttribute("aria-label", label);
    $("tick").title = label;
  }
  document.querySelectorAll("time[data-ago]").forEach((el) => { el.textContent = ago(el.dataset.ago); });
  renderFresh();
}
function sentence(text) { text = String(text || "").trim(); return text && !/[.!?]$/.test(text) ? text + "." : text; }
function renderBanners() {
  const d = ui.data;
  const out = [];
  const add = (cls, title, body) => out.push('<div class="banner ' + cls + '">' + icon("warmup", 32, " data-still") + "<div><strong>" + esc(title) + "</strong> " + esc(body) + "</div></div>");
  if (STATIC && d && d.account) {
    add("info", "A public track record.", "This paper fund has traded on its own since " +
      new Date(toMs(d.account.inception)).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) +
      ", updated every hour. Paper money only: nothing here is advice. Run your own copy with one command.");
  }
  if (ui.conn === "offline") add("err", STATIC ? "Can't load the track record." : "Can't reach the fund.", STATIC ? "Retrying in 5 minutes." : "Retrying every 10 seconds.");
  if (d && d.status && d.status.state === "error") {
    add("err", "Prices paused.", (sentence(d.status.message) || "Every price source failed.") + " No trades until prices return." +
      (d.status.last_good_update ? " Showing the last good update." : ""));
  } else if (d && d.status && d.status.state === "degraded") {
    add("warn", "Some markets are unavailable.", sentence(d.status.message) || "The others keep trading.");
  }
  const html = out.join("");
  if ($("banners").innerHTML !== html) { $("banners").innerHTML = html; watchIcons($("banners")); }
}
// ---------- the verdict (words for screen readers, the header chip and titles) ----------
function liveAge(d) { const t = toMs(d.account && d.account.inception); return t == null ? 0 : Math.max(0, Date.now() - t); }
/** The live result becomes the headline after liveMinDays; earlier the replay answers the question. */
function liveIsMeaningful(d) { return (d.equity_curve || []).length >= 2 && liveAge(d) >= liveMinDays(d) * 864e5; }
/** The headline gap, a true percentage: how far one value sits above (+) or below (-) buy-and-hold's value. */
const gapPct = (v, hold) => (isNum(v) && isNum(hold) && hold > 0 ? (v / hold - 1) * 100 : null);
/** The same gap from two returns (in %): (1 + a) / (1 + b) - 1. */
const relGap = (ret, holdRet) => (isNum(ret) && isNum(holdRet) ? ((1 + ret / 100) / (1 + holdRet / 100) - 1) * 100 : null);
function comparison(fundPct, benchPct) {
  const gap = relGap(fundPct, benchPct);
  if (Math.abs(gap) < 0.005) return { word: "level with", cls: "flat", gap: 0 };
  return gap > 0 ? { word: "beating", cls: "up", gap: gap } : { word: "trailing", cls: "down", gap: gap };
}
const VERB_WORDS = { up: "ahead of buy & hold", down: "behind buy & hold", flat: "level with buy & hold" };
function verdictSentence(d, view, fundPct, holdPct) {
  const c = comparison(fundPct, holdPct);
  const pts = Math.abs(c.gap).toFixed(2) + "% of buy-and-hold's value";
  if (view === "live") {
    return "Since the fund started, your strategies are " + c.word + " buy-and-hold" + (c.gap ? " by " + pts : "") + " (" + signedPct(fundPct) + " vs " + signedPct(holdPct) + ")." +
      (liveIsMeaningful(d) ? "" : " Too early to tell: under " + youngWords(d) + " old, so this mostly measures entry fees.");
  }
  const verb = { beating: "beaten", trailing: "trailed", "level with": "matched" }[c.word];
  return "Over the last " + replaySpan(d.backtest) + " of " + dataWord(d) + " prices, these strategies would have " + verb + " buy-and-hold" +
    (c.gap ? " by " + pts : "") + " (" + signedPct(fundPct) + " vs " + signedPct(holdPct) + ").";
}
/** A headline figure: a true minus set tight against the digits, the unit small. */
function bigNumber(gap, cu) {
  const dir = direction(gap, 2);
  const sign = dir === "up" ? "+" : dir === "down" ? MINUS : "";
  return '<span class="sgn">' + sign + '</span><span class="val"' + (cu ? ' data-cu="' + Math.abs(gap).toFixed(2) + '"' : "") + ">" + esc(fmtNum(Math.abs(gap), 2, 2)) + "</span><small>%</small>";
}
/** Swap innerHTML only when something but the icon changed, so a playing icon never restarts. */
function patch(el, html, iconName) {
  const sig = html.replace(/<picture[\s\S]*?<\/picture>/g, "") + "|" + iconName;
  if (el._sig === sig) return;
  const oldPic = el.querySelector("picture.icp");
  el.innerHTML = html;
  const pic = el.querySelector("picture.icp");
  if (oldPic && pic && oldPic.querySelector("img").dataset.icon === pic.querySelector("img").dataset.icon) pic.replaceWith(oldPic);
  el._sig = sig;
  watchIcons(el);
}

// ---------- the hero: data ----------
const hero = {
  scene: null, state: "pending", pts: [], base: null, key: null, t0: 0, t1: 1, dom: null,
  pos: 0, anim: null, scrubbing: false, solo: null, soloPreview: null, soloTween: null, shown: null,
  yaw: 0, drag: null, introDone: false, chips: [],
};
function chooseDefaultView() {
  if (ui.viewChosen || !ui.data) return;
  // the towers show what the verdict is based on: the replay until the live fund is old enough (liveMinDays)
  const live = (ui.data.equity_curve || []).length;
  const replayReady = ui.data.backtest && (ui.data.backtest.equity_curve || []).length >= 2;
  ui.view = liveIsMeaningful(ui.data) || !replayReady ? (live >= 2 || !replayReady ? "live" : "replay") : "replay";
}
function seriesFor(view) {
  const d = ui.data;
  if (!d) return { pts: [], base: null };
  const raw = view === "live" ? d.equity_curve : d.backtest && d.backtest.equity_curve;
  const pts = (raw || []).map((p) => ({ t: toMs(p.t), f: p.equity, h: isNum(p.benchmark) ? p.benchmark : null }))
    .filter((p) => p.t != null && isNum(p.f)).sort((a, b) => a.t - b.t);
  const a = d.account || {};
  const base = view === "live" && isNum(a.starting_capital) ? a.starting_capital : (pts[0] ? pts[0].f : null);
  let last = base;
  for (const p of pts) { if (isNum(p.h)) last = p.h; else p.h = last; }
  if (pts.length === 1) pts.unshift({ t: pts[0].t - 60e3, f: base, h: base });
  return { pts, base };
}
/** Each robot on its own, as if it had run the whole fund: its return against buy-and-hold for this view. */
function strategyResults(view) {
  const d = ui.data;
  const live = view === "live";
  const replay = (d.backtest && d.backtest.strategies) || [];
  const holdRet = live ? (d.account || {}).benchmark_return_pct : d.backtest ? d.backtest.benchmark_return_pct : null;
  return strategies().map((s) => {
    const r = replay.find((x) => x.id === s.id);
    const ret = live ? s.return_pct : r ? r.return_pct : null;
    return { s, r, ret, holdRet, vs: relGap(ret, holdRet) };
  });
}
function niceStep(range) {
  const target = range / 9;
  for (const s of [10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 2500, 5000]) if (s >= target) return s;
  return 10000;
}
/** The money domain of the towers: from zero, so tower heights are in proportion to value (a 6% gap is drawn as
 *  6% of a tower); the tallest value of the period fills the scene's height. */
function heroDomain(pts, base, extra) {
  let max = base;
  for (const p of pts) max = Math.max(max, p.f, p.h);
  for (const v of extra) max = Math.max(max, v);
  return { lo: 0, hi: max, start: base, step: niceStep(max), max };
}
function sampleAt(pos) {
  const s = hero.pts, n = s.length;
  const i = Math.max(0, Math.min(n - 1, pos));
  const a = Math.floor(i), b = Math.min(n - 1, a + 1), k = i - a;
  const A = s[a], B = s[b];
  const f = A.f + (B.f - A.f) * k, h = A.h + (B.h - A.h) * k, t = A.t + (B.t - A.t) * k;
  return { t, f, h, frac: (t - hero.t0) / (hero.t1 - hero.t0 || 1) };
}
function posAtFrac(frac) {
  const s = hero.pts, t = hero.t0 + Math.max(0, Math.min(1, frac)) * (hero.t1 - hero.t0);
  let a = 0, b = s.length - 1;
  while (b - a > 1) { const m = (a + b) >> 1; if (s[m].t <= t) a = m; else b = m; }
  const span = s[b].t - s[a].t || 1;
  return a + Math.max(0, Math.min(1, (t - s[a].t) / span));
}
const atEnd = () => hero.pos >= hero.pts.length - 1.001;
/** What the towers should show now: the scrubbed moment, or one robot on its own at the end. */
function heroTarget() {
  const sid = hero.soloPreview || hero.solo;
  const end = sampleAt(hero.pts.length - 1);
  if (sid) {
    const c = hero.chips.find((x) => x.s.id === sid);
    if (c && isNum(c.ret)) return { t: end.t, f: hero.base * (1 + c.ret / 100), h: end.h, frac: 1, solo: c };
  }
  return sampleAt(hero.pos);
}

// ---------- the hero: headline, chips, overlay ----------
const sceneTheme = () => (isLight() ? "light" : "dark");
function renderHero() {
  const d = ui.data;
  renderControls();
  const { pts, base } = seriesFor(ui.view);
  const heroEl = $("hero");
  heroEl.setAttribute("data-ready", "");
  hero.chips = strategyResults(ui.view);
  if (pts.length < 2 || !isNum(base)) {
    hero.pts = []; hero.key = null;
    const outage = d.status && d.status.state === "error";
    heroEl.className = "hero flat waiting";
    patch($("h-num"), '<span class="wait">' + (outage ? "Waiting for prices" : ui.view === "live" ? "Live history starts now" : "Replaying past prices") + "</span>", "");
    $("h-verb").innerHTML = ""; $("h-usd").innerHTML = "";
    $("verdict-sr").textContent = outage ? "No prices yet, so the replay cannot run." : "Replaying " + dataWord(d) + " past prices.";
    $("ov").hidden = true;
    $("scrub").hidden = true;
    renderChips();
    renderEmptyStage(outage);
    $("mini-verdict").innerHTML = ""; $("mini-verdict").hidden = true;
    return;
  }
  renderEmptyStage(null);
  const last = pts[pts.length - 1];
  const key = ui.view + "|" + pts.length + "|" + last.t + ":" + last.f + ":" + last.h + "|" + base + "|" + hero.chips.map((c) => c.ret).join(",");
  const wasEnd = !hero.pts.length || atEnd();
  const viewChanged = hero.key && hero.key.split("|")[0] !== ui.view;
  if (key !== hero.key) {
    hero.key = key;
    hero.pts = pts; hero.base = base;
    hero.t0 = pts[0].t; hero.t1 = last.t;
    hero.dom = heroDomain(pts, base, hero.chips.filter((c) => isNum(c.ret)).map((c) => base * (1 + c.ret / 100)));
    if (wasEnd || viewChanged) hero.pos = pts.length - 1;
    else hero.pos = Math.min(hero.pos, pts.length - 1);
    if (hero.scene) hero.scene.setDomain(hero.dom);
    buildStrip();
    layoutHero();
    const lastHold = last.h, fr = (last.f / base - 1) * 100, hr = (lastHold / base - 1) * 100;
    $("verdict-sr").textContent = verdictSentence(d, ui.view, fr, hr);
    $("chart-summary").textContent = (ui.view === "live" ? "Live paper fund" : "Replay") + ": fund " + money(last.f) + " (" + signedPct(fr) + "), buy and hold " + money(lastHold) + " (" + signedPct(hr) + ").";
    heroEl.title = verdictSentence(d, ui.view, fr, hr);
    if (viewChanged && hero.scene && !reduced) runReplay(900);
  }
  renderChips();
  renderMini();
  heroEl.classList.remove("waiting");
  $("stage").classList.toggle("is-live", d.mode !== "demo");
  $("ov").hidden = !hero.scene;
  $("stage").classList.toggle("has-scene", !!hero.scene);
  $("scrub").hidden = !hero.pts.length;
  renderFresh();
  if (!hero.anim && !hero.soloTween) display(heroTarget());
  maybeIntro();
}
function renderEmptyStage(outage) {
  const box = $("chart");
  let empty = box.querySelector(".race-empty");
  if (outage === null) { if (empty) empty.remove(); box.classList.remove("empty"); return; }
  box.classList.add("empty");
  const html = "<div>" + icon(outage ? "empty" : "warmup", 120) + "</div>";
  if (!empty) { empty = document.createElement("div"); empty.className = "race-empty"; box.appendChild(empty); }
  if (empty._html !== html) { empty.innerHTML = html; empty._html = html; watchIcons(empty); }
}
function renderMini() {
  const end = sampleAt(hero.pts.length - 1);
  const gap = gapPct(end.f, end.h), cls = direction(gap, 2);
  const mini = $("mini-verdict");
  mini.className = "mini-verdict " + cls;
  patch(mini, '<b>' + arrow(cls) + esc(signedNum(gap, 2)) + "%</b><span>vs hold</span>", "");
}
function renderControls() {
  const d = ui.data;
  const liveCount = (d.equity_curve || []).length;
  $("view-live").disabled = liveCount < 2;
  $("view-live").title = liveCount < 2 ? "All: the live paper fund's history starts with the next update" : "All: the live paper fund since it started" + (liveIsMeaningful(d) ? "" : " (under " + youngWords(d) + " old: mostly entry fees so far)");
  $("view-replay").disabled = !(d.backtest && (d.backtest.equity_curve || []).length >= 2);
  const tag = replayTag(d.backtest);
  setHtml($("view-replay"), tag);
  setHtml($("act-replay"), tag);
  $("act-replay").title = "Trades from the replay of the last " + replaySpan(d.backtest);
  $("view-replay").title = tag + ": the last " + replaySpan(d.backtest) + " of " + dataWord(d) + " prices, replayed with the same code, fees and slippage";
  $("view-live").setAttribute("aria-pressed", String(ui.view === "live"));
  $("view-replay").setAttribute("aria-pressed", String(ui.view === "replay"));
}
/** One chip per robot: its Blender icon, its name, a signed bar from the hold line and its gap in %; hover previews it alone, a press pins it. */
function renderChips() {
  const box = $("chips");
  const ids = hero.chips.map((c) => c.s.id).join(",");
  if (box._ids !== ids) {
    box.innerHTML = (hero.chips.length ? '<div class="chip-ax" aria-hidden="true"><span class="sc"></span></div><div class="chip-rule" aria-hidden="true"><span class="sc"></span></div>' : "") +
      hero.chips.map((c) => '<button type="button" class="chip" data-sid="' + esc(c.s.id) + '" aria-pressed="false"><span class="well">' +
      icon(STRAT_ICONS[c.s.id] || "hold", 64, ' data-still data-fit="0.84"') + '</span><span class="cn"><span class="s">' + esc(shortName(c.s)) + '</span><span class="l">' + esc(plainName(c.s)) +
      '</span></span><i class="cb" aria-hidden="true"><i class="fill"></i></i><b class="cv"></b></button>').join("");
    box._ids = ids;
    watchIcons(box);
  }
  // one shared scale for every row, from the hold line (zero) out to a round step past the furthest robot: numbered once
  // in the panel's header and ruled straight down through every row (the solid rule is buy-and-hold, where bars start)
  const vals = hero.chips.map((c) => c.vs).filter(isNum);
  const lo0 = Math.min(0, ...vals), hi0 = Math.max(0, ...vals);
  const reach = Math.max(0.5, hi0 - lo0);
  const step = [0.5, 1, 2, 2.5, 5, 10, 20, 25, 50].find((x) => reach / x <= 2.2) || 100;
  const lo = lo0 < 0 ? -Math.ceil(-lo0 / step - 1e-9) * step : 0, hi = hi0 > 0 ? Math.ceil(hi0 / step - 1e-9) * step : 0;
  const span = hi - lo || step;
  const z = -lo / span;
  const zPct = (z * 100).toFixed(1) + "%";
  const ticks = [];
  for (let x = lo; x <= hi + 1e-9; x += step) ticks.push(x);
  const tickPct = (x) => (((x - lo) / span) * 100).toFixed(2) + "%";
  const sc = box.querySelector(".chip-ax .sc"), rule = box.querySelector(".chip-rule .sc");
  if (sc) {
    const fmtT = (x) => (Math.abs(x) < 1e-9 ? "Hold" : (x > 0 ? "+" : MINUS) + fmtNum(Math.abs(x), 0, 1) + "%");
    const end = (x, i) => (i === 0 && ticks.length > 1 ? " first" : i === ticks.length - 1 && ticks.length > 1 ? " last" : "");
    setHtml(sc, ticks.map((x, i) => '<span class="' + (Math.abs(x) < 1e-9 ? "z" : "") + end(x, i) + '" style="left:' + tickPct(x) + '">' + fmtT(x) + "</span>").join(""));
    setHtml(rule, ticks.map((x) => '<i class="' + (Math.abs(x) < 1e-9 ? "z" : "") + '" style="left:' + tickPct(x) + '"></i>').join(""));
  }
  box.title = "Each robot on its own against buy-and-hold: how far its value ends above or below holding. The solid rule is hold.";
  hero.chips.forEach((c) => {
    const b = box.querySelector('[data-sid="' + c.s.id + '"]');
    if (!b) return;
    const dir = isNum(c.vs) ? direction(c.vs, 2) : "flat";
    const bar = b.querySelector(".cb");
    bar.className = "cb " + dir;
    bar.style.setProperty("--z", zPct);
    const w = isNum(c.vs) ? (Math.abs(c.vs) / span) * 100 : 0;
    const fill = bar.querySelector(".fill");
    fill.style.width = w.toFixed(1) + "%";
    fill.style.left = dir === "down" ? "auto" : zPct;
    fill.style.right = dir === "down" ? "calc(100% - " + zPct + ")" : "auto";
    const v = b.querySelector(".cv");
    const html = isNum(c.vs) ? arrow(dir) + esc(signedNum(c.vs, 2)) + "<small>%</small>" : "\u2013";
    if (v.innerHTML !== html) v.innerHTML = html;
    v.className = "cv " + dir;
    b.setAttribute("aria-pressed", String(hero.solo === c.s.id));
    b.setAttribute("aria-label", plainName(c.s) + (isNum(c.vs) ? ": " + signedPct(c.vs) + " against buy-and-hold on its own, for the whole period. Press to show it alone." : ": no result yet"));
    b.title = plainName(c.s) + " on its own, whole period: " + (isNum(c.ret) ? signedPct(c.ret) + " vs buy-and-hold " + signedPct(c.holdRet) : "no result yet");
    b.disabled = !isNum(c.ret);
  });
}
/** Paint one moment: the headline, the towers, the overlay and the timeline strip. */
function display(v) {
  if (!hero.pts.length || !v) return;
  hero.shown = v;
  const base = hero.base;
  const gap = gapPct(v.f, v.h), cls = direction(gap, 2);
  // the opening replay is a flourish, not a question: it moves the towers but keeps the headline free of dates
  const past = !v.solo && v.frac < 0.98 && !hero.intro;
  const heroEl = $("hero");
  heroEl.className = "hero " + cls + (past ? " past" : "") + (v.solo ? " solo" : "");
  // the moment shown is named once, in the verdict line: "on 18 Dec" while looking back, the robot's name when soloed
  const when = v.solo ? '<span class="wh">' + esc(plainName(v.solo.s)) + " alone</span>" : past ? '<span class="wh">on ' + esc(dayFmt.format(v.t)) + "</span>" :
    // a replay's gap is about past prices: say so beside the number, not only on the period button
    ui.view === "replay" ? '<span class="wh">replaying ' + esc(replaySpan(ui.data.backtest)) + "</span>" : "";
  setHtml($("h-num"), bigNumber(gap));
  setHtml($("h-verb"), arrow(cls) + "<span>" + VERB_WORDS[cls] + "</span>" + when);
  const fr = (v.f / base - 1) * 100, hr = (v.h / base - 1) * 100;
  // two owned rows: what the fund is worth and what buying and holding would be worth, each with its return
  const pc = (x) => { const d = direction(x, 2); return '<i class="pc ' + d + '">' + arrow(d) + esc(signedPct(x)) + "</i>"; };
  const row = (cls, label, val, ret) => '<span class="mr ' + cls + '"><span class="lb">' + label + '</span><b class="mv">' + esc(money(val, { dp: 0 })) + "</b>" + pc(ret) + "</span>";
  setHtml($("h-usd"), row("f", "Fund", v.f, fr) + '<i class="vs" aria-hidden="true"></i>' + row("h", "Hold", v.h, hr));
  if (hero.scene) {
    hero.scene.setValues(v.f, v.h, v.frac);
    layoutOverlay(v);
    hero.scene.render();
  }
  updateStrip(v);
  updatePlayhead(v);
  const pct = Math.round(v.frac * 100);
  const chart = $("chart");
  if (chart.getAttribute("aria-valuenow") !== String(pct)) {
    chart.setAttribute("aria-valuenow", String(pct));
    chart.setAttribute("aria-valuetext", fullFmt.format(v.t) + ": fund " + signedPct(gap) + " against buy and hold");
  }
}
function setHtml(el, html) { if (el._h !== html) { el.innerHTML = html; el._h = html; } }
const isLiveMode = () => !!(ui.data && ui.data.mode !== "demo");
/** Live prices: a pulsing dot and the age of the last update under the verdict, where "right now" is answered; amber once over 2 minutes old. */
function renderFresh() {
  const el = $("fresh");
  const st = ui.data && ui.data.status;
  const last = st && (st.last_update || st.last_good_update);
  const setCls = (n, c) => { if (n.className !== c) n.className = c; };
  if (!isLiveMode() || !last) { el.hidden = true; return; }
  const age = Date.now() - (toMs(last) || 0);
  el.hidden = false;
  setCls(el, "fresh" + (age > 120e3 ? " stale" : ""));
  const a = ago(last), aw = a === "now" ? "just now" : a + " ago";
  setHtml(el, '<i class="livedot"></i>Live, updated ' + esc(aw));
  const ttl = "Prices updated " + fullTime(last) + (age > 120e3 ? ". No fresh update for over 2 minutes." : "");
  if (el.title !== ttl) el.title = ttl;
}

// the overlay: a value plaque under each tower (name with its line's swatch, value, return), on one baseline
// just under the plinth, so the towers carry their own numbers and the left column keeps only the answer
const ov = {};
function overlayEls() {
  if (ov.ready) return ov;
  for (const id of ["o-tag-f", "o-tag-h", "o-gap"]) ov[id] = $(id);
  ov.ready = true;
  return ov;
}
function at(el, x, y) { el.style.transform = "translate(" + x.toFixed(1) + "px," + y.toFixed(1) + "px)"; }
function layoutOverlay(v) {
  const A = hero.scene && hero.scene.anchors();
  if (!A) return;
  const o = overlayEls();
  const stacked = hero.scene.mode === "stacked";
  const base = hero.base;
  const tf = o["o-tag-f"], th = o["o-tag-h"];
  const fname = v.solo ? shortName(v.solo.s) : "Fund";
  const fl = tf.querySelector(".pl-n span");
  if (fl.textContent !== fname) fl.textContent = fname;
  const fr = (v.f / base - 1) * 100, hr = (v.h / base - 1) * 100;
  const fill = (el, val, ret) => {
    setHtml(el.querySelector(".pl-v"), esc(money(val, { dp: 0 })));
    const d = direction(ret, 2), pc = el.querySelector(".pc");
    setHtml(pc, arrow(d) + esc(signedPct(ret)));
    if (pc.className !== "pc " + d) pc.className = "pc " + d;
  };
  fill(tf, v.f, fr); fill(th, v.h, hr);
  tf.dataset.c = direction(v.f - v.h, 2);
  const ly = Math.max(A.footF.y, A.footH.y) + (stacked ? 8 : 18);
  at(tf, A.footF.x, ly); at(th, A.footH.x, ly);
  // the gap's dollar size, on the slice of the fund tower that is the gap (the coral glass, or the green top)
  const g = o["o-gap"], G = A.gap, dv = v.f - v.h;
  const show = !!G && Math.abs(dv) >= 0.5 && !hero.drag;
  if (g.hidden === show) g.hidden = !show;
  if (show) {
    const d = dv > 0 ? "up" : "down";
    setHtml(g, (dv > 0 ? "+" : MINUS) + esc(money(Math.abs(dv), { dp: 0 })));
    if (g.className !== "o-gap num " + d) g.className = "o-gap num " + d;
    const x = Math.min(G.lo.x, G.hi.x), y = (G.lo.y + G.hi.y) / 2;
    g.style.setProperty("--gh", Math.max(6, Math.abs(G.lo.y - G.hi.y) - 2).toFixed(1) + "px");
    at(g, x, y);
  }
  $("stage").classList.toggle("lead-up", dv > 0);
}

// ---------- the timeline strip: fund against buy-and-hold over the period, the scrubbed moment, its date ----------
const STRIP_N = 200, SVH = 64;
const dayFmt = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short" });
function spanWords(ms) {
  const d = Math.round(ms / 86400e3), h = Math.round(ms / 3600e3);
  return d >= 2 ? d + " days ago" : h >= 2 ? h + " hours ago" : "Start";
}
function buildStrip() {
  const svg = $("sc-svg");
  const n = hero.pts.length;
  if (n < 2) { svg.innerHTML = ""; hero.strip = null; return; }
  const smp = [];
  for (let i = 0; i < STRIP_N; i++) { const p = sampleAt(posAtFrac(i / (STRIP_N - 1))); smp.push({ x: (i / (STRIP_N - 1)) * 1000, f: p.f, h: p.h }); }
  let lo = hero.base, hi = hero.base;
  for (const p of smp) { lo = Math.min(lo, p.f, p.h); hi = Math.max(hi, p.f, p.h); }
  const r = Math.max(hi - lo, hero.base * 0.004);
  lo -= r * 0.1; hi += r * 0.1;
  const Y = (v) => 4 + (1 - (v - lo) / (hi - lo)) * (SVH - 8);
  const pt = (p, k) => p.x.toFixed(1) + "," + Y(p[k]).toFixed(2);
  // the space between the two lines, coloured by who leads at that moment
  let fills = "";
  let i = 0;
  const sgn = (p) => { const g = ((p.f - p.h) / hero.base) * 100; return Math.abs(g) < 0.005 ? 0 : g > 0 ? 1 : -1; };
  while (i < smp.length - 1) {
    const s = sgn(smp[i + 1]) || sgn(smp[i]);
    let j = i + 1;
    while (j < smp.length - 1 && (sgn(smp[j + 1]) || s) === s) j++;
    const seg = smp.slice(i, j + 1);
    if (s) fills += '<polygon class="' + (s > 0 ? "up" : "down") + '" points="' + seg.map((p) => pt(p, "f")).join(" ") + " " + seg.slice().reverse().map((p) => pt(p, "h")).join(" ") + '"/>';
    i = j;
  }
  const line = (k, cls) => '<polyline class="' + cls + '" points="' + smp.map((p) => pt(p, k)).join(" ") + '"/>';
  const span = hero.t1 - hero.t0 || 1;
  const ticks = tickTimes(hero.t0, hero.t1, 12).map((x) => {
    const tx = (((x.t - hero.t0) / span) * 1000).toFixed(1);
    return '<line class="tk" x1="' + tx + '" x2="' + tx + '" y1="0" y2="' + SVH + '"/>';
  }).join("");
  const by = Y(hero.base).toFixed(2);
  const end = smp[smp.length - 1];
  const fcls = direction(end.f - end.h, 2);
  // the value axis: a few round levels in % of the start, as hairlines with their figure at the right edge
  const pLo = (lo / hero.base - 1) * 100, pHi = (hi / hero.base - 1) * 100;
  const pStep = [0.25, 0.5, 1, 2, 2.5, 5, 10, 20, 25, 50].find((x) => Math.floor(pHi / x) - Math.ceil(pLo / x) + 1 <= 3) || 100;
  const levels = [];
  for (let k = Math.ceil(pLo / pStep); k * pStep <= pHi + 1e-9; k++) levels.push(k * pStep);
  const LY = (p) => Y(hero.base * (1 + p / 100));
  const grid = levels.filter((p) => Math.abs(p) > 1e-9).map((p) => '<line class="gl" x1="0" x2="1000" y1="' + LY(p).toFixed(2) + '" y2="' + LY(p).toFixed(2) + '"/>').join("");
  hero.stripLevels = levels.map((p) => ({ p, y: LY(p) }));
  const body = grid + ticks + '<line class="zr" x1="0" x2="1000" y1="' + by + '" y2="' + by + '"/>' + fills + line("h", "hl") + line("f", "fl " + fcls);
  svg.setAttribute("viewBox", "0 0 1000 " + SVH);
  svg.innerHTML = '<defs><clipPath id="sc-past"><rect id="sc-past-r" x="0" y="-4" width="1000" height="' + (SVH + 8) + '"/></clipPath>' +
    '<clipPath id="sc-fut"><rect id="sc-fut-r" x="1000" y="-4" width="0" height="' + (SVH + 8) + '"/></clipPath></defs>' +
    '<g clip-path="url(#sc-past)">' + body + '</g><g class="fut" clip-path="url(#sc-fut)">' + body + "</g>";
  hero.strip = { smp, Y };
  $("scrub").title = "Fund (coloured) against buy-and-hold (grey) over the period; the dashed line is the " + money(hero.base, { dp: 0 }) + " start. Point or drag to look back.";
  const t0 = $("sc-t0"), d0 = (hero.t1 - hero.t0 > 300 * 864e5 ? monthFmt : dayFmt).format(hero.t0);
  if (t0.textContent !== d0) t0.textContent = d0;
  t0.title = "Start of the period: " + fullFmt.format(hero.t0) + " (" + spanWords(hero.t1 - hero.t0) + ")";
}
function updateStrip(v) {
  const st = hero.strip;
  if (!st) return;
  const f = Math.max(0, Math.min(1, v.frac));
  const cx = (f * 1000).toFixed(1);
  const past = $("sc-past-r"), fut = $("sc-fut-r");
  if (past) { past.setAttribute("width", cx); fut.setAttribute("x", cx); fut.setAttribute("width", (1000 - f * 1000).toFixed(1)); }
  const el = $("scrub"), w = $("sc-svg").clientWidth || 1, svgH = $("sc-svg").clientHeight || SVH;
  const cur = $("sc-cur");
  cur.style.transform = "translateX(" + (f * w).toFixed(1) + "px)";
  const endF = st.smp[st.smp.length - 1];
  const fy = (st.Y(v.solo ? endF.f : v.f) / SVH) * svgH, hy = (st.Y(v.solo ? endF.h : v.h) / SVH) * svgH;
  cur.querySelector(".sc-dot").style.transform = "translateY(" + fy.toFixed(1) + "px)";
  cur.querySelector(".sc-hdot").style.transform = "translateY(" + hy.toFixed(1) + "px)";
  const gdir = direction(v.f - v.h, 2);
  cur.className = "sc-cur " + gdir;
  // the value axis labels, placed at their hairlines in the plot's pixel height
  const axHtml = (hero.stripLevels || []).map((l) => '<span class="' + (Math.abs(l.p) < 1e-9 ? "z" : "") + '" style="top:' + ((l.y / SVH) * svgH).toFixed(1) + 'px">' +
    (Math.abs(l.p) < 1e-9 ? "0%" : (l.p > 0 ? "+" : MINUS) + fmtNum(Math.abs(l.p), 0, 2) + "%") + "</span>").join("");
  setHtml($("sc-ax"), axHtml);
  const gap = cur.querySelector(".sc-gap");
  gap.style.top = (Math.min(fy, hy) + 6).toFixed(1) + "px";
  gap.style.height = Math.max(0, Math.abs(fy - hy) - 4).toFixed(1) + "px";
  gap.style.transform = "translateY(2px)";
  const flag = $("sc-flag");
  const on = hero.scrubbing && !hero.drag && !v.solo;
  flag.classList.toggle("on", on);
  if (on) {
    // the moment and both values, keyed to their lines; the last 2% of the track reads "Now"
    const when = f > 0.98 ? "Now" : fullFmt.format(v.t);
    const html = "<span>" + esc(when) + '</span><span class="k f"><i></i><b>' + esc(money(v.f, { dp: 0 })) + '</b></span><span class="k h"><i></i><b>' + esc(money(v.h, { dp: 0 })) + "</b></span>";
    setHtml(flag, html);
    flag.className = "sc-flag num on " + gdir;
    const fw = flag.offsetWidth || 200;
    flag.style.transform = "translateX(" + Math.max(-14, Math.min(w - fw + 14, f * w - fw / 2)).toFixed(1) + "px)";
  }
  el.classList.toggle("at-end", f > 0.985 && !on);
}

// ---------- the hero: scene lifecycle, layout, motion ----------
function hasWebGL2() {
  try {
    const c = document.createElement("canvas");
    const gl = c.getContext("webgl2");
    if (!gl) return false;
    const lose = gl.getExtension("WEBGL_lose_context");
    if (lose) lose.loseContext();
    return true;
  } catch (e) { return false; }
}
async function initScene() {
  try {
    const mod = await import("./scene.js");
    const webgl = hasWebGL2();
    try { hero.scene = mod.createTowers($("chart"), { webgl, theme: sceneTheme() }); }
    catch (err) { hero.scene = webgl ? mod.createTowers($("chart"), { webgl: false, theme: sceneTheme() }) : null; }
    hero.state = hero.scene ? (hero.scene.canvas ? "3d" : "svg") : "none";
  } catch (err) {
    hero.scene = null; hero.state = "none";
    return;
  }
  layoutHero();
  $("stage").classList.toggle("has-scene", !!hero.scene);
  if (hero.pts.length) { $("ov").hidden = false; display(heroTarget()); }
  maybeIntro();
}
function layoutHero() {
  const sc = hero.scene;
  if (!sc || !hero.dom) return;
  const box = $("chart"), w = box.clientWidth, h = box.clientHeight;
  if (w < 20 || h < 20) return;
  const mode = w >= 560 ? "wide" : "stacked";
  // the timeline has its own band under the card now: the bottom padding only holds the name labels
  // the bottom padding holds the value plaques under the plinth
  const pad = mode === "wide" ? { t: 44, r: 90, b: 104, l: 90 } : { t: 10, r: 84, b: 66, l: 84 };
  sc.layout(mode, pad, w, h);
  sc.setDomain(hero.dom);
  setBackdrop();
  if (hero.shown) display(hero.shown);
}
/** Hand the card's light to the canvas (scene.js paints it with a fixed dither), in card coordinates and theme colours. */
function setBackdrop() {
  const sc = hero.scene;
  if (!sc || !sc.canvas) return;
  const st = $("stage"), cs = getComputedStyle(st);
  const sr = st.getBoundingClientRect(), cr = sc.canvas.getBoundingClientRect();
  const rgb = (str) => {
    str = String(str || "").trim();
    let m = /^#([0-9a-f]{6})$/i.exec(str);
    if (m) { const n = parseInt(m[1], 16); return [(n >> 16) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255, 1]; }
    m = /rgba?\(([^)]+)\)/.exec(str);
    if (m) { const p = m[1].split(/[ ,/]+/).filter(Boolean).map(Number); return [p[0] / 255, p[1] / 255, p[2] / 255, p.length > 3 ? p[3] : 1]; }
    return [0, 0, 0, 0];
  };
  const narrow = narrowQuery.matches;
  sc.setBackdrop({
    off: [cr.left - sr.left - st.clientLeft, cr.top - sr.top - st.clientTop], stage: [st.clientWidth, st.clientHeight],
    at: narrow ? [0.5, 0.6] : [0.66, 0.46], r: narrow ? [0.9, 0.6] : [0.6, 0.7], mid: narrow ? 0.62 : 0.58,
    hi: rgb(cs.getPropertyValue("--stage-hi")).slice(0, 3), lo: rgb(cs.getPropertyValue("--stage-lo")).slice(0, 3), end: rgb(cs.getPropertyValue("--stage-end")).slice(0, 3),
    warm: rgb(cs.getPropertyValue("--warm")), warmAt: [0.18, 0], warmR: [0.55, 0.6],
  });
}
function stopAnim() { if (hero.anim) { cancelAnimationFrame(hero.anim.raf); hero.anim = null; } }
function animatePos(target, ms) {
  stopAnim();
  if (reduced || ms <= 0) { hero.pos = target; display(heroTarget()); return; }
  const from = hero.pos, t0 = performance.now();
  const a = { raf: 0 };
  hero.anim = a;
  const ease = (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2);
  const step = (now) => {
    if (hero.anim !== a) return;
    const k = Math.min(1, (now - t0) / ms);
    hero.pos = from + (target - from) * ease(k);
    display(heroTarget());
    if (k < 1) a.raf = requestAnimationFrame(step); else { hero.anim = null; if (hero.intro) { hero.intro = false; display(heroTarget()); } }
  };
  a.raf = requestAnimationFrame(step);
}
function runReplay(ms) {
  if (!hero.pts.length) return;
  const end = hero.pts.length - 1;
  hero.solo = null; hero.soloPreview = null; renderChips();
  if (reduced) { hero.pos = end; display(heroTarget()); return; }
  hero.scrubbing = false;
  stopAnim();
  hero.pos = 0;
  display(heroTarget());
  animatePos(end, ms);
}
function maybeIntro() {
  if (hero.introDone || !hero.scene || !hero.pts.length) return;
  hero.introDone = true;
  if (!reduced) { hero.intro = true; runReplay(1500); }
}
/** Swap the fund tower between the whole fund and one robot alone, with a short tween. */
function setSolo(id, preview) {
  if (preview) hero.soloPreview = id; else { hero.solo = id; hero.soloPreview = null; }
  stopAnim();
  hero.scrubbing = false;
  hero.pos = hero.pts.length - 1;
  renderChips();
  const to = heroTarget(), from = hero.shown || to;
  if (reduced) { display(to); return; }
  const t0 = performance.now(), tw = {};
  hero.soloTween = tw;
  const step = (now) => {
    if (hero.soloTween !== tw) return;
    const k = Math.min(1, (now - t0) / 320), e = 1 - Math.pow(1 - k, 3);
    display({ t: to.t, f: from.f + (to.f - from.f) * e, h: from.h + (to.h - from.h) * e, frac: from.frac + (to.frac - from.frac) * e, solo: to.solo || (k < 0.5 ? from.solo : null) });
    if (k < 1) requestAnimationFrame(step); else { hero.soloTween = null; display(heroTarget()); }
  };
  requestAnimationFrame(step);
}
function scrubTo(frac) {
  if (!hero.pts.length) return;
  stopAnim();
  hero.intro = false;
  hero.soloTween = null;
  if (hero.solo || hero.soloPreview) { hero.solo = null; hero.soloPreview = null; renderChips(); }
  hero.scrubbing = true;
  $("stage").classList.add("scrubbing");
  follow(posAtFrac(frac));
}
/** Scrubbing eases the towers toward the pointer (about 200 ms), so a change in the gap reads as motion, not a jump. */
function follow(goal) {
  hero.goal = goal;
  if (reduced) { hero.pos = goal; display(heroTarget()); return; }
  if (hero.followRaf) return;
  let last = performance.now();
  const step = (now) => {
    hero.followRaf = 0;
    if (!hero.scrubbing || hero.goal == null) return;
    const dt = Math.min(64, now - last); last = now;
    const k = 1 - Math.exp(-dt / 55);
    hero.pos += (hero.goal - hero.pos) * k;
    if (Math.abs(hero.goal - hero.pos) < 0.02) hero.pos = hero.goal;
    display(heroTarget());
    if (hero.pos !== hero.goal) hero.followRaf = requestAnimationFrame(step);
  };
  hero.followRaf = requestAnimationFrame(step);
}
function releaseScrub() {
  if (!hero.scrubbing) return;
  hero.scrubbing = false;
  $("stage").classList.remove("scrubbing");
  animatePos(hero.pts.length - 1, 520);
}
/** The timeline runs under the whole card: a pointer anywhere above it scrubs the moment straight below. */
function fracFromX(clientX) {
  const r = $("sc-svg").getBoundingClientRect();
  if (!r.width) return 1;
  return Math.max(0, Math.min(1, (clientX - r.left) / r.width));
}
function bindHero() {
  const box = $("chart"), hit = $("scrub");
  let grab = null;
  box.addEventListener("pointermove", (e) => {
    if (grab && grab.id === e.pointerId) { scrubTo(fracFromX(e.clientX)); return; }
    if (hero.drag && hero.drag.id === e.pointerId) {
      const dx = e.clientX - hero.drag.x, dy = e.clientY - hero.drag.y;
      if (!hero.drag.moved && Math.hypot(dx, dy) > 4) {
        hero.drag.moved = true;
        box.classList.add("dragging");
        // a turn is about the towers now: a scrubbed moment goes back to now instead of freezing mid-way
        if (hero.scrubbing || !atEnd()) { hero.scrubbing = true; releaseScrub(); }
      }
      if (hero.drag.moved && hero.scene) {
        // a gentle turn: never far enough to show the slab's underside, and it springs back on release
        hero.scene.setView(Math.max(-22, Math.min(22, dx * 0.13)), Math.max(-8, Math.min(8, -dy * 0.07)));
        display(hero.shown || heroTarget());
      }
      return;
    }
    if (e.pointerType === "mouse" && !e.buttons) scrubTo(fracFromX(e.clientX));
  });
  // the whole card is the scrub surface: a pointer anywhere over it (but its buttons and robot rows) looks back
  // to the moment straight below on the timeline; leaving the card springs back to now
  const stage = $("stage");
  stage.addEventListener("pointermove", (e) => {
    if (e.pointerType !== "mouse" || e.buttons || grab || hero.drag) return;
    if (!e.target.closest || e.target.closest("#chart, #scrub, button, a, .chip, .chips")) return;
    scrubTo(fracFromX(e.clientX));
  });
  stage.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse" && !grab && !hero.drag) releaseScrub(); });
  hit.addEventListener("pointermove", (e) => {
    if (grab && grab.id === e.pointerId) { scrubTo(fracFromX(e.clientX)); return; }
    if (e.pointerType === "mouse" && !e.buttons) scrubTo(fracFromX(e.clientX));
  });
  hit.addEventListener("pointerdown", (e) => {
    e.stopPropagation();
    grab = { id: e.pointerId };
    try { hit.setPointerCapture(e.pointerId); } catch (err) { /* gone */ }
    scrubTo(fracFromX(e.clientX));
  });
  hit.addEventListener("pointerup", (e) => end(e));
  hit.addEventListener("pointercancel", (e) => end(e));
  box.addEventListener("pointerdown", (e) => {
    if (e.pointerType !== "mouse" || e.button !== 0 || !hero.scene || !hero.scene.canvas) return;
    hero.drag = { id: e.pointerId, x: e.clientX, y: e.clientY, moved: false };
    try { box.setPointerCapture(e.pointerId); } catch (err) { /* gone */ }
  });
  function end(e) {
    if (grab && grab.id === e.pointerId) {
      grab = null;
      if (e.pointerType !== "mouse" || e.type === "pointercancel") releaseScrub();
      return;
    }
    if (hero.drag && hero.drag.id === e.pointerId) {
      const moved = hero.drag.moved;
      hero.drag = null;
      box.classList.remove("dragging");
      if (moved) springYaw();
    }
  }
  box.addEventListener("pointerup", end);
  box.addEventListener("pointercancel", end);
  box.addEventListener("keydown", (e) => {
    const n = hero.pts.length - 1;
    if (n < 1) return;
    const stepK = Math.max(1, Math.round(n / 56));
    const cur = hero.pos;
    const next = { ArrowLeft: cur - stepK, ArrowRight: cur + stepK, ArrowDown: cur - stepK, ArrowUp: cur + stepK, PageUp: cur - stepK * 6, PageDown: cur + stepK * 6, Home: 0, End: n }[e.key];
    if (e.key === "Escape") { releaseScrub(); return; }
    if (next == null) return;
    e.preventDefault();
    const p = Math.max(0, Math.min(n, next));
    scrubTo((sampleAt(p).t - hero.t0) / (hero.t1 - hero.t0 || 1));
    const v = hero.shown;
    $("chart-live").textContent = fullFmt.format(v.t) + ": fund " + money(v.f) + ", buy and hold " + money(v.h);
  });
  box.addEventListener("blur", releaseScrub);
  $("play").addEventListener("click", () => { hero.intro = false; runReplay(2400); });
  $("view-live").addEventListener("click", () => setView("live"));
  $("view-replay").addEventListener("click", () => setView("replay"));
  const chips = $("chips");
  chips.addEventListener("pointerover", (e) => {
    const b = e.target.closest(".chip");
    if (b && e.pointerType === "mouse" && !b.disabled && hero.soloPreview !== b.dataset.sid) setSolo(b.dataset.sid, true);
  });
  chips.addEventListener("pointerout", (e) => {
    const b = e.target.closest(".chip");
    if (b && !b.contains(e.relatedTarget) && hero.soloPreview) setSolo(null, true);
  });
  chips.addEventListener("click", (e) => {
    const b = e.target.closest(".chip");
    if (!b || b.disabled) return;
    setSolo(hero.solo === b.dataset.sid ? null : b.dataset.sid, false);
  });
  let pending = false;
  new ResizeObserver(() => {
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => { pending = false; layoutHero(); });
  }).observe(box);
}
function springYaw() {
  const sc = hero.scene;
  if (!sc) return;
  const fromY = sc.yaw, fromP = sc.pitch, t0 = performance.now();
  if (reduced || (!fromY && !fromP)) { sc.setView(0, 0); display(hero.shown || heroTarget()); return; }
  const step = (now) => {
    if (hero.drag) return;
    // a short spring: overshoots a touch past rest, then settles
    const k = Math.min(1, (now - t0) / 700);
    const e = 1 - Math.exp(-6 * k) * Math.cos(k * 7.5);
    sc.setView(k < 1 ? fromY * (1 - e) : 0, k < 1 ? fromP * (1 - e) : 0);
    display(hero.shown || heroTarget());
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
function setView(view) {
  if (ui.view === view) return;
  ui.view = view; ui.viewChosen = true;
  hero.solo = null; hero.soloPreview = null; hero.scrubbing = false;
  $("stage").classList.remove("scrubbing");
  renderHero();
}
/** Date labels: whole days on a week, round hours on a day. */
function tickTimes(t0, t1, max) {
  const H = 3600e3, span = t1 - t0;
  const steps = [H, 2 * H, 3 * H, 6 * H, 12 * H, 24 * H, 48 * H, 72 * H, 168 * H, 336 * H, 728 * H, 1456 * H, 2184 * H, 4368 * H, 8736 * H];
  const off = new Date(t0).getTimezoneOffset() * 60e3;
  const pad = span * 0.04;
  const list = (step) => { const out = []; for (let t = Math.ceil((t0 + pad - off) / step) * step + off; t <= t1 - pad; t += step) out.push(t); return out; };
  const step = steps.find((s) => list(s).length <= max) || steps[steps.length - 1];
  let prevMonth = null;
  return list(step).map((t) => {
    const dt = new Date(t);
    let label;
    if (span > 300 * 24 * H) label = monthFmt.format(dt); // over a year on the axis: "Oct 2025"
    else if (step >= 24 * H) {
      label = prevMonth === dt.getMonth() ? String(dt.getDate()) : dateFmt.format(dt);
      prevMonth = dt.getMonth();
    } else label = clockFmt.format(dt);
    return { t, label };
  });
}

// ---------- small visuals: sparkline, ring, mini towers, dots ----------
function sparkline(values, dir, cls, noFill) {
  const v = (values || []).filter(isNum);
  const color = dir === "up" ? "var(--up)" : dir === "down" ? "var(--down)" : "var(--text-3)";
  if (v.length < 2) return '<svg class="' + cls + '" viewBox="0 0 100 32" preserveAspectRatio="none" aria-hidden="true"><line x1="0" x2="100" y1="16" y2="16" stroke="var(--line-2)" stroke-width="1.5" stroke-dasharray="3 4" vector-effect="non-scaling-stroke"/></svg>';
  const lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
  const pts = v.map((y, i) => (i / (v.length - 1) * 100).toFixed(2) + "," + (29 - ((y - lo) / span) * 26).toFixed(2));
  const id = "g" + Math.random().toString(36).slice(2, 8);
  const last = pts[pts.length - 1].split(",");
  return '<svg class="' + cls + '" viewBox="0 0 100 32" preserveAspectRatio="none" aria-hidden="true">' +
    '<defs><linearGradient id="' + id + '" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="' + color + '" stop-opacity="0.22"/><stop offset="1" stop-color="' + color + '" stop-opacity="0"/></linearGradient></defs>' +
    (noFill ? "" : '<polygon points="0,32 ' + pts.join(" ") + ' 100,32" fill="url(#' + id + ')"/>') +
    '<polyline points="' + pts.join(" ") + '" fill="none" stroke="' + color + '" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round" stroke-linecap="round"/>' +
    '<line x1="' + last[0] + '" x2="' + last[0] + '" y1="' + last[1] + '" y2="' + last[1] + '" stroke="' + color + '" stroke-width="7" stroke-linecap="round" vector-effect="non-scaling-stroke"/></svg>';
}
function ring(pct) {
  const C = 2 * Math.PI * 7;
  const has = isNum(pct);
  const off = has ? C * (1 - Math.max(0, Math.min(100, pct)) / 100) : C;
  return '<svg viewBox="0 0 18 18" aria-hidden="true"><circle class="tr" cx="9" cy="9" r="7" fill="none" stroke-width="2.6"' + (has ? "" : ' stroke-dasharray="1.5 2.5"') + '/>' +
    '<circle class="pr" cx="9" cy="9" r="7" fill="none" stroke-width="2.6" stroke-linecap="round" stroke-dasharray="' + C.toFixed(2) + '" stroke-dashoffset="' + off.toFixed(2) + '" transform="rotate(-90 9 9)"/></svg>';
}
function dots(pct, n) {
  let s = "";
  const on = isNum(pct) ? Math.round((Math.max(0, Math.min(100, pct)) / 100) * n) : 0;
  for (let i = 0; i < n; i++) s += '<i class="' + (i < on ? "on" : "") + '"></i>';
  return '<span class="dots" aria-hidden="true">' + s + "</span>";
}
/**
 * This robot's return and buy-and-hold's as two bars on one zero-centred scale. The robot's row is labelled by
 * its swatch (the card is the robot); only Hold carries a word, matching the hero's grey Hold line.
 */
function compareBars(name, ret, hold, reach) {
  const end = (v) => (isNum(v) ? 50 + Math.sign(v) * Math.max(1.5, (Math.abs(v) / reach) * 50) : 50);
  const bar = (label, v, cls) => {
    const has = isNum(v), dir = has ? direction(v, 2) : "flat";
    const w = has ? Math.abs(end(v) - 50) : 0;
    return '<div class="cr ' + cls + '" title="' + esc((cls === "me" ? name : "Buy-and-hold") + ": " + (has ? signedPct(v) : "no result yet") + " over the period") + '">' +
      '<span class="cl"><i class="sw ' + dir + '" aria-hidden="true"></i>' + esc(label) + "</span>" +
      '<i class="cbar ' + dir + '"><i style="left:' + (dir === "down" ? 50 - w : 50).toFixed(1) + "%;width:" + w.toFixed(1) + '%"></i></i>' +
      '<b class="' + dir + '">' + (has ? esc(signedPct(v)) : "\u2013") + "</b></div>";
  };
  return '<div class="cmp">' + bar("Robot", ret, "me") + bar("Hold", hold, "hd") + "</div>";
}
/** A robot's closed trades in the period, oldest first. */
function closedTrades(kind, sid) {
  return periodTrades(kind).filter((t) => t.strategy === sid && t.side === "sell" && isNum(t.realized_pnl))
    .slice().sort((a, b) => (toMs(a.time) || 0) - (toMs(b.time) || 0));
}
const TB_MAX = 36;
/** Each closed trade as a bar above (profit) or below (loss) one zero line, newest at the right; the newest carries the knob. */
function tradeBars(list, reach, t0, t1) {
  const shown = list.slice(-TB_MAX), n = shown.length;
  if (!n) return '<div class="tb none"><i class="tb-zero"></i><span class="muted">No closed trades yet</span></div>';
  const first = toMs(shown[0].time), lastT = toMs(shown[n - 1].time);
  // no caption: profit above the line, loss below, the axis marked +$ / -$; dates and amounts come on hover
  const span = (first && lastT ? dateFmt.format(first) + " to " + dateFmt.format(lastT) : "");
  const slots = Math.max(n, 16);
  let html = '<i class="tb-zero"></i>';
  shown.forEach((t, i) => {
    const v = t.realized_pnl, dir = direction(v, 2);
    const h = Math.max(7, Math.min(100, Math.sqrt(Math.abs(v) / reach) * 100));
    const left = ((slots - n + i + 0.5) / slots) * 100;
    html += '<i class="tb-b ' + dir + (i === n - 1 ? " last" : "") + '" data-k="' + i + '" style="left:' + left.toFixed(2) + "%;--h:" + h.toFixed(1) + "%;--d:" + (i * 14) + 'ms"></i>';
  });
  html += '<span class="tb-flag num" hidden></span>';
  html += '<span class="tb-ax-l" aria-hidden="true"><b class="up">+$</b><b class="down">' + MINUS + "$</b></span>";
  const wins = shown.filter((t) => t.realized_pnl > 0).length;
  return '<div class="tb" data-slots="' + slots + '" data-n="' + n + '" role="img" title="Each closed trade: profit up, loss down' + (span ? ", " + esc(span) : "") + (list.length > n ? ", latest " + n : "") + '. Point to read one." aria-label="' +
    esc(n + " closed trades" + (span ? " from " + span : "") + ", " + wins + " in profit") + '">' + html + "</div>";
}
function miniBar(pct) {
  return '<i class="mb" aria-hidden="true"><i style="width:' + Math.max(4, Math.min(100, pct || 0)).toFixed(0) + '%"></i></i>';
}

// ---------- strategies: each card is the hero's question for one robot, no jargon on the face ----------
const PARAM_NAMES = { fast: "Fast EMA", slow: "Slow EMA", atr_period: "ATR period", atr_stop: "Trailing stop (x ATR)", window: "Average window", entry_z: "Buy below z-score", exit_z: "Sell at z-score", stop_pct: "Stop-loss %", high_days: "Buy above the high of (days)", low_days: "Sell below the low of (days)", vol_target: "Full size up to yearly swings of", vol_window: "Swings measured over (days)" };
const PLAIN_HOW = {
  trend: "Buys when a market starts climbing and holds while it keeps going up. Sells when the climb fades.",
  trend1d: "Looks once a day. Buys when a market starts climbing and holds while it keeps going up. Puts in less money when prices swing hard.",
  breakout1d: "Looks once a day. Buys when a market closes at its highest in 55 days and sells at its lowest in 20. Puts in less money when prices swing hard.",
  meanrev: "Buys when a price drops well below its usual level and sells once it bounces back.",
};
const PLAY_SVG = '<svg width="12" height="12" viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 2.8v10.4L13 8z" fill="currentColor"></path></svg>';
const INFO_SVG = '<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="3" r="1.15" fill="currentColor"/><path d="M6 5.4v4.2" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>';
/** Two opposed arrows: a trade count. */
const SWAP_SVG = '<svg class="gl" viewBox="0 0 14 14" aria-hidden="true"><path d="M2.5 4.5h8M8.2 2.2l2.3 2.3-2.3 2.3M11.5 9.5h-8M5.8 7.2L3.5 9.5l2.3 2.3" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>';
/** A drag grip: two chevrons pointing back and forth in time. */
const GRIP_SVG = '<svg class="grip" viewBox="0 0 18 10" aria-hidden="true"><path d="M6 1.5L2.5 5 6 8.5M12 1.5L15.5 5 12 8.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
/** A small robot head: what the robots realized on a market. */
const BOT_SVG = '<svg class="gl bot" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 1.6v2.2" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><circle cx="8" cy="1.6" r="1.2" fill="currentColor"/><rect x="2.6" y="4.4" width="10.8" height="8.6" rx="3" fill="none" stroke="currentColor" stroke-width="1.5"/><circle cx="6" cy="8.5" r="1.25" fill="currentColor"/><circle cx="10" cy="8.5" r="1.25" fill="currentColor"/></svg>';
function renderStrategies() {
  const d = ui.data, box = $("strategies");
  const liveBasis = liveIsMeaningful(d);
  const kind = liveBasis ? "live" : "replay";
  const rows = strategyResults(kind).map((x) => {
    const r = x.r, s = x.s;
    return Object.assign(x, { trades: liveBasis ? s.trades : r ? r.trades : s.trades, winRate: liveBasis ? s.win_rate : r ? r.win_rate : s.win_rate, closed: closedTrades(kind, s.id) });
  });
  rows.sort((a, b) => (isNum(b.vs) ? b.vs : -Infinity) - (isNum(a.vs) ? a.vs : -Infinity));
  const scored = rows.filter((x) => isNum(x.vs)), behind = scored.filter((x) => x.vs < 0).length;
  const where = kind === "replay" ? " in the replay" : "";
  const all = scored.length === 2 ? "Both robots" : "All " + scored.length + " robots";
  setHeading("strat-h", !scored.length ? "Strategies" : behind === scored.length ? all + " trail buy-and-hold" + where : behind === 0 ? all + " beat buy-and-hold" + where :
    plainName(scored[0].s) + " beats buy-and-hold, " + (scored.length - behind === 1 ? "the rest trail" : behind + " trail"));
  // one shared scale for every card's bars, centred on zero, and one for every card's trade bars
  const reach = Math.max(0.5, ...rows.flatMap((x) => [x.ret, x.holdRet]).filter(isNum).map(Math.abs));
  const pnlReach = Math.max(1, ...rows.flatMap((x) => x.closed.slice(-TB_MAX).map((t) => Math.abs(t.realized_pnl))));
  const maxTrades = Math.max(1, ...rows.map((x) => (isNum(x.trades) ? x.trades : 0)));
  const ids = rows.map((x) => x.s.id).join(",");
  if (box._ids !== ids) {
    box.innerHTML = rows.map(({ s }) => '<article class="card strat lift" id="strat-' + esc(s.id) + '" data-sid="' + esc(s.id) + '" aria-label="' + esc(plainName(s)) + '">' +
      '<div class="strat-top"></div><div class="tile well" data-glyph="' + esc(plainName(s)) + '">' + icon(STRAT_ICONS[s.id] || "hold", 160, ' data-fit="0.74"') + '</div><div class="strat-main"></div>' +
      '<div class="pop" popover id="pop-' + esc(s.id) + '"></div></article>').join("") ||
      '<div class="card empty">' + icon("empty", 84) + "<span>No strategies yet</span></div>";
    box._ids = ids;
    watchIcons(box);
  }
  ui.stratClosed = {};
  rows.forEach(({ s, r, ret, holdRet, vs, trades, winRate, closed }) => {
    const card = document.getElementById("strat-" + s.id);
    if (!card) return;
    ui.stratClosed[s.id] = closed.slice(-TB_MAX);
    const has = isNum(vs);
    const cls = has ? direction(vs, 2) : "flat";
    const exposure = isNum(s.exposure_pct) ? s.exposure_pct : 0;
    // the small facts as small visuals: a ring for wins, a bar for activity, dots for money in the market
    // only "wins" keeps a word: the trade count and the share invested read from their glyphs (names on hover)
    const tradesN = isNum(trades) ? trades : null;
    // the biggest drop from a high, beside holding's: what these rules are for
    const holdFall = (d.backtest || {}).benchmark_max_drawdown_pct;
    const fall = !liveBasis && r && isNum(r.max_drawdown_pct) ? '<span class="mm" title="' + esc("Biggest drop from a high in the replay" + (isNum(holdFall) ? ". Holding fell " + fmtNum(Math.abs(holdFall), 0, 0) + "%" : "")) + '">fell <b>' + esc(fmtNum(Math.abs(r.max_drawdown_pct), 0, 0)) + "%</b> at worst</span>" : "";
    const meta = [
      '<span class="mm" title="' + esc((isNum(winRate) ? fmtNum(winRate, 0, 0) + "% of" : "Share of") + " closed trades made money") + '">' + '<span class="ring">' + ring(winRate) + "</span><b>" + (isNum(winRate) ? esc(fmtNum(winRate, 0, 0)) + "%" : "\u2013") + "</b> won</span>",
      '<span class="mm" title="Trades in this period"><b>' + esc(String(tradesN == null ? "\u2013" : tradesN)) + "</b> trades</span>",
      fall,
      '<span class="mm" title="' + esc(fmtNum(exposure, 0, 0) + "% of its money is in the market now") + '">' + (exposure < 0.5 ? "in cash now" : "<b>" + esc(fmtNum(exposure, 0, 0)) + "%</b> invested now") + "</span>",
    ].join("");
    const head = '<h3>' + esc(plainName(s)) + '</h3><button type="button" class="info" popovertarget="pop-' + esc(s.id) + '" aria-label="How the ' + esc(plainName(s)) + ' works" title="How it works">' + INFO_SVG + "</button>" +
      '<button type="button" class="solo-btn" data-solo="' + esc(s.id) + '" title="Race it alone against buy-and-hold" aria-label="Show ' + esc(plainName(s)) + ' alone in the race"' + (isNum(ret) ? "" : " disabled") + ">" + PLAY_SVG + "</button>";
    const headEl = card.querySelector(".strat-top");
    if (headEl._html !== head) { headEl.innerHTML = head; headEl._html = head; }
    const body = '<div class="strat-v"><div class="sv-l">' +
      '<div class="vbig ' + cls + '" title="' + esc(has ? "Ends " + signedPct(vs) + " against buy-and-hold's value: its return " + signedPct(ret) + ", hold's " + signedPct(holdRet) : "No result yet") + '">' +
      (has ? bigNumber(vs, true) : "<span>\u2013</span>") + "</div>" +
      '<div class="vcap"><span class="muted">' + (has ? "vs hold" : "Waiting for its first signal") + "</span></div></div>" +
      compareBars("Robot", ret, holdRet, reach) + "</div>" +
      tradeBars(closed, pnlReach) +
      '<div class="strat-foot">' + meta + "</div>";
    const main = card.querySelector(".strat-main");
    if (main._html !== body) {
      const before = card._vs;
      main.innerHTML = body; main._html = body; watchIcons(main);
      // after the first reveal, a new result counts from the one shown before
      if (has && isNum(before) && before !== vs && card.classList.contains("rv-done")) countUp(main.querySelector(".vbig .val"), Math.abs(before), Math.abs(vs), fmtVal, 700);
    }
    card._vs = has ? vs : null;
    watchReveal(card);
    const params = s.params || {};
    const pop = "<h4>" + esc(plainName(s)) + ' <small class="muted">(' + esc(s.name) + ")</small></h4><p>" + esc(PLAIN_HOW[s.id] || s.description || "") + "</p><dl>" +
      Object.keys(params).map((k) => "<dt>" + esc(PARAM_NAMES[k] || k.replace(/_/g, " ")) + "</dt><dd>" + esc(params[k]) + "</dd>").join("") +
      "<dt>Sleeve</dt><dd>" + esc(money(s.allocation, { dp: 0 })) + " start, " + esc(money(s.equity)) + " now</dd>" +
      "<dt>Live return</dt><dd>" + esc(signedPct(s.return_pct)) + "</dd>" +
      (r ? "<dt>Replay return</dt><dd>" + esc(signedPct(r.return_pct)) + "</dd>" : "") +
      (r && isNum(r.max_drawdown_pct) ? "<dt>Replay max drawdown</dt><dd>" + esc(signedPct(r.max_drawdown_pct)) + "</dd>" : "") +
      "<dt>Live trades</dt><dd>" + esc(String(s.trades || 0)) + (isNum(s.closed_trades) ? " (" + s.closed_trades + " closed)" : "") + "</dd></dl>" +
      '<p style="margin:10px 0 0">' + esc(s.description || "") + " Long or flat only. Fees and slippage included.</p>";
    const popEl = card.querySelector(".pop");
    if (popEl._html !== pop) { popEl.innerHTML = pop; popEl._html = pop; }
  });
}
// ---------- what the robots are waiting for ----------
function renderWatch() {
  const rows = (ui.data && ui.data.watch) || [];
  $("watch").hidden = !rows.length;
  if (!rows.length) return;
  const closest = rows.find((r) => isNum(r.distance_pct));
  setHeading("watch-h", closest ? "Closest: " + coinName(closest.symbol) + ", " + fmtNum(Math.abs(closest.distance_pct), 1, 1) + "% from a paper " + closest.side : "What the robots are waiting for");
  setHtml($("watch-list"), rows.map((r) => {
    const away = isNum(r.distance_pct) ? fmtNum(Math.abs(r.distance_pct), 1, 1) + "% away" : "no level yet";
    const near = isNum(r.distance_pct) && Math.abs(r.distance_pct) <= 1;
    return '<li class="wl-i' + (near ? " near" : "") + '"><span class="wl-t">' + esc(r.text) + '</span><span class="wl-d num ' + (r.side === "buy" ? "up" : "down") + '">' + esc(away) + "</span></li>";
  }).join(""));
  const next = rows.find((r) => r.decides_at);
  setHtml($("watch-foot"), esc("Paper robots only. These lines are the robots' own rules, not advice." +
    (next ? " They decide at the next daily close, " + fullTime(next.decides_at) + "." : "")));
}

// ---------- does it hold up? (the long replays) ----------
const CANDLE_WORDS = { "15m": "15-minute candles", "1h": "hourly candles", "4h": "4-hour candles", "1d": "daily candles" };
/** Fund (teal) against buy-and-hold (grey) over one period, both from the same start. */
function huSpark(curve) {
  const pts = (curve || []).filter((p) => isNum(p.equity) && isNum(p.benchmark));
  if (pts.length < 2) return "";
  const all = pts.flatMap((p) => [p.equity, p.benchmark]);
  const lo = Math.min(...all), hi = Math.max(...all), span = hi - lo || 1;
  const line = (key) => pts.map((p, i) => (i / (pts.length - 1) * 100).toFixed(2) + "," + (22 - ((p[key] - lo) / span) * 20).toFixed(2)).join(" ");
  return '<svg class="hu-sp" viewBox="0 0 100 24" preserveAspectRatio="none" aria-hidden="true">' +
    '<polyline points="' + line("benchmark") + '" fill="none" stroke="var(--hold-line)" stroke-width="1.5" vector-effect="non-scaling-stroke" stroke-dasharray="3 3"/>' +
    '<polyline points="' + line("equity") + '" fill="none" stroke="var(--fund)" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg>';
}
function renderHoldsUp() {
  const d = ui.data, rb = d.robustness, grid = $("hu-grid");
  if (!rb || !grid) return;
  const strategies = d.strategies || [];
  const byId = Object.fromEntries(strategies.map((s) => [s.id, s]));
  const periods = rb.periods || [];
  const tally = rb.strategies || [];
  const name = (id) => (byId[id] ? plainName(byId[id]) : id);
  const longest = periods.length ? periods[periods.length - 1].span : null;
  // the heading answers the section's question in a few words
  const best = tally.slice().sort((a, b) => b.beat - a.beat || b.edge_points - a.edge_points)[0];
  let heading = "Does it hold up?";
  if (!rb.pending && best && best.of >= 2) {
    heading = best.beat === best.of ? name(best.id) + " beats buy-and-hold every time" :
      best.beat === 0 ? "No robot beats buy-and-hold over time" :
      name(best.id) + " beats buy-and-hold in " + best.beat + " of " + best.of;
  }
  setHeading("hold-h", heading);
  // the server's verdict uses the engine's names; the page says the same thing with the robots' plain names
  let lede = "Not enough candles to replay yet.";
  if (rb.pending) lede = "Replaying the same robots on hourly, 4-hour and daily candles: up to about 1.5 years of " + dataWord(d) + " prices.";
  else if (best && longest) {
    const n = best.of, others = tally.length === 2 ? "Neither robot" : "No robot";
    lede = best.beat === n && n >= 2 ? name(best.id) + " beat buy-and-hold in every period tested, up to " + longest + "." :
      best.beat * 2 > n ? name(best.id) + " beat buy-and-hold in " + best.beat + " of " + n + " periods, up to " + longest + "." :
      best.beat === 0 ? others + " beat buy-and-hold in any period, up to " + longest + ". That is a common, honest result: simple rules rarely beat holding after fees." :
      "No robot beat buy-and-hold in most periods (best: " + name(best.id) + ", " + best.beat + " of " + n + "). A good short replay can be luck.";
  }
  setHtml($("hu-lede"), esc(lede));
  const head = '<div class="hu-row hu-hd" role="row"><span role="columnheader">Period</span><span role="columnheader">Hold</span>' +
    strategies.map((s) => '<span role="columnheader">' + esc(plainName(s)) + "</span>").join("") + "</div>";
  const rows = periods.map((p) => {
    const hold = p.benchmark_return_pct;
    const cells = strategies.map((s) => {
      const r = (p.strategies || []).find((x) => x.id === s.id);
      if (!r) return '<span role="cell" class="muted">\u2013</span>';
      const gap = r.return_pct - hold, cls = r.beat_hold ? "up" : "down";
      return '<span role="cell" class="hu-c" title="' + esc(plainName(s) + ": " + signedPct(r.return_pct) + " with " + r.trades + " trades, " + signedNum(gap, 1) + " points against holding") + '">' +
        '<b class="' + cls + '">' + esc(signedPct(r.return_pct)) + '</b><small class="' + cls + '">' + esc(fmtNum(Math.abs(gap), 1, 1)) + (r.beat_hold ? " pts ahead" : " pts behind") + "</small></span>";
    }).join("");
    const missing = p.missing ? " (without " + Object.keys(p.missing).join(", ") + ")" : "";
    return '<div class="hu-row" role="row"><span role="rowheader" class="hu-p"><b>' + esc(p.span) + "</b><small class=\"muted\">" + esc((CANDLE_WORDS[p.timeframe] || p.timeframe) + missing) + "</small>" + huSpark(p.curve) + "</span>" +
      '<span role="cell" class="hu-c"><b class="' + direction(hold, 2) + '">' + esc(signedPct(hold)) + "</b></span>" + cells + "</div>";
  }).join("");
  const waiting = rb.pending ? '<div class="hu-row hu-wait" role="row"><span role="cell" class="muted">Downloading longer candles\u2026</span></div>' : "";
  setHtml(grid, head + rows + waiting);
  grid.style.setProperty("--hu-cols", String(strategies.length));
  const errs = Object.keys(rb.errors || {});
  const foot = [];
  if (errs.length) foot.push(errs.map((k) => (CANDLE_WORDS[k] || k)).join(", ").replace(/^./, (c) => c.toUpperCase()) + " not available right now.");
  const daily = strategies.some((s) => s.timeframe >= DAY_S);
  foot.push("Same code, fees and slippage as the paper fund. Long or flat only." + (!longest ? "" : daily ? " The paper fund trades on daily candles; the faster rows show what trading more often costs." : " A strategy that only wins on one candle size is probably luck."));
  if (rb.computed_at) { const a = ago(rb.computed_at); foot.push("Updated " + (a === "now" ? "just now" : a + " ago") + "."); }
  setHtml($("hu-foot"), esc(foot.join(" ")));
  $("hu-share").hidden = rb.pending || !periods.length;
}
// ---------- the strategy lab ----------
const lab = { form: null, busy: false };
const labName = (id) => STRAT_NAMES[id] || id;
function labFields(robot, values) {
  const fields = (lab.form && lab.form[robot]) || [];
  setHtml($("lab-fields"), fields.map((f) =>
    '<label class="lab-f"><span>' + esc(f.label) + '</span><input type="number" inputmode="decimal" name="' + esc(f.key) +
    '" min="' + f.min + '" max="' + f.max + '" step="' + f.step + '" value="' + esc(String(values && f.key in values ? values[f.key] : f.default)) +
    '" required></label>').join(""));
}
async function openLab() {
  if (lab.form) return;
  try {
    const res = await fetch("/api/lab", { cache: "no-store" });
    lab.form = (await res.json()).robots || {};
  } catch (err) {
    setHtml($("lab-out"), '<p class="down">' + esc("Couldn't reach the fund to load the settings.") + "</p>");
    return;
  }
  const robots = Object.keys(lab.form);
  setHtml($("lab-robot"), robots.map((id) => '<option value="' + esc(id) + '">' + esc(labName(id)) + "</option>").join(""));
  labFields(robots[0]);
}
function labCell(row, hold) {
  if (!row) return '<span role="cell" class="muted">\u2013</span>';
  const cls = row.return_pct > hold ? "up" : "down";
  return '<span role="cell" class="hu-c" title="' + esc(row.trades + " trades, worst fall " + signedPct(row.max_drawdown_pct)) + '"><b class="' + cls + '">' +
    esc(signedPct(row.return_pct)) + '</b><small class="muted">' + esc(row.trades + " trades") + "</small></span>";
}
function renderLab(r) {
  const head = '<div class="hu-row hu-hd" role="row"><span role="columnheader">Period</span><span role="columnheader">Yours</span>' +
    '<span role="columnheader">Usual</span><span role="columnheader">Hold</span></div>';
  const rows = r.periods.map((p) => '<div class="hu-row" role="row"><span role="rowheader" class="hu-p"><b>' + esc(p.label) + '</b><small class="muted">' +
    esc(p.span) + "</small></span>" + labCell(p.yours, p.hold_return_pct) + labCell(p.usual, p.hold_return_pct) +
    '<span role="cell" class="hu-c"><b class="' + direction(p.hold_return_pct, 2) + '">' + esc(signedPct(p.hold_return_pct)) + "</b></span></div>").join("");
  setHtml($("lab-out"), '<p class="lab-verdict">' + esc(r.verdict) + "</p>" +
    (r.luck_text ? '<p class="lab-luck ' + (r.luck_pct >= 5 ? "warn" : "") + '">' + esc(r.luck_text) + "</p>" : "") +
    '<div class="hu-grid lab-grid" role="table" aria-label="Your settings against the usual ones">' + head + rows + "</div>" +
    '<p class="hu-foot muted">' + esc(r.warning) + "</p>");
}
async function runLab(e) {
  e.preventDefault();
  if (lab.busy) return;
  const robot = $("lab-robot").value, params = new URLSearchParams({ robot });
  $("lab-fields").querySelectorAll("input").forEach((input) => params.set(input.name, input.value));
  lab.busy = true;
  $("lab-run").disabled = true;
  setHtml($("lab-out"), '<p class="muted">Replaying\u2026</p>');
  try {
    const res = await fetch("/api/lab?" + params.toString(), { cache: "no-store" });
    const body = await res.json();
    if (!res.ok) throw new Error(body.error || "HTTP " + res.status);
    renderLab(body);
  } catch (err) {
    setHtml($("lab-out"), '<p class="down">' + esc(sentence("Couldn't replay: " + (err && err.message ? err.message : "the fund did not answer"))) + "</p>");
  } finally {
    lab.busy = false;
    $("lab-run").disabled = false;
  }
}
function bindLab() {
  $("lab").addEventListener("toggle", () => { if ($("lab").open) openLab(); });
  $("lab-robot").addEventListener("change", () => { labFields($("lab-robot").value); setHtml($("lab-out"), ""); });
  $("lab-usual").addEventListener("click", () => { labFields($("lab-robot").value); setHtml($("lab-out"), ""); });
  $("lab-form").addEventListener("submit", runLab);
}
/** The long replays as a 1200x630 PNG: the server's SVG card, drawn onto a canvas in the browser. */
async function savePicture() {
  const btn = $("hu-png");
  btn.disabled = true;
  try {
    const res = await fetch(STATIC ? "share-card.svg" : "/api/share-card.svg", { cache: "no-store" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const url = URL.createObjectURL(new Blob([await res.text()], { type: "image/svg+xml" }));
    const img = new Image();
    await new Promise((ok, fail) => { img.onload = ok; img.onerror = fail; img.src = url; });
    const canvas = document.createElement("canvas");
    canvas.width = 2400; canvas.height = 1260;  // twice the card's size, sharp on phones
    canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
    URL.revokeObjectURL(url);
    const png = await new Promise((ok) => canvas.toBlob(ok, "image/png"));
    const a = document.createElement("a");
    a.href = URL.createObjectURL(png);
    a.download = "mini-hedge-fund-long-replay.png";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  } catch (err) {
    toast("Couldn't make the picture. The SVG link next to it still works.");
  } finally {
    btn.disabled = false;
  }
}
/** Trade bars: point at one to read it; the card's race button shows that robot alone in the hero. */
function bindStrategies() {
  const box = $("strategies");
  const pick = (e) => {
    const tb = e.target.closest && e.target.closest(".tb");
    if (!tb || tb.classList.contains("none")) return;
    const sid = tb.closest(".strat").dataset.sid, list = (ui.stratClosed || {})[sid] || [];
    const slots = +tb.dataset.slots, n = +tb.dataset.n, r = tb.getBoundingClientRect();
    const k = Math.max(0, Math.min(n - 1, Math.floor(((e.clientX - r.left) / r.width) * slots) - (slots - n)));
    const t = list[k];
    tb.querySelectorAll(".tb-b.on").forEach((b) => b.classList.remove("on"));
    const bar = tb.querySelector('.tb-b[data-k="' + k + '"]');
    if (!bar || !t) return;
    bar.classList.add("on");
    tb.classList.add("hov");
    const flag = tb.querySelector(".tb-flag");
    flag.hidden = false;
    flag.className = "tb-flag num " + direction(t.realized_pnl, 2);
    flag.innerHTML = "<b>" + arrow(direction(t.realized_pnl, 2)) + esc(money(t.realized_pnl, { sign: true })) + "</b> " + esc(coinName(t.symbol)) + " \u00B7 " + esc(dateFmt.format(toMs(t.time)));
    const x = parseFloat(bar.style.left);
    flag.style.left = Math.max(0, Math.min(100, x)).toFixed(2) + "%";
    flag.classList.toggle("flip", x > 60);
  };
  const clear = (tb) => { if (!tb) return; tb.classList.remove("hov"); tb.querySelectorAll(".tb-b.on").forEach((b) => b.classList.remove("on")); const f = tb.querySelector(".tb-flag"); if (f) f.hidden = true; };
  box.addEventListener("pointermove", pick);
  box.addEventListener("pointerout", (e) => { const tb = e.target.closest && e.target.closest(".tb"); if (tb && !tb.contains(e.relatedTarget)) clear(tb); });
  box.addEventListener("click", (e) => {
    const b = e.target.closest(".solo-btn");
    if (!b || b.disabled) return;
    setSolo(b.dataset.solo, false);
    $("stage").scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
  });
}

// ---------- markets ----------
/** 24 hours of closes against the price 24 hours ago (dashed): the area between them tinted by direction, the latest close a live knob. */
function marketSpark(values, dir) {
  const v = (values || []).filter(isNum);
  if (v.length < 2) return '<svg class="ms-svg" viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden="true"><line x1="0" x2="100" y1="20" y2="20" class="ms-base" vector-effect="non-scaling-stroke"/></svg>';
  const lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
  const Y = (y) => 36 - ((y - lo) / span) * 32;
  const pts = v.map((y, i) => (i / (v.length - 1) * 100).toFixed(2) + "," + Y(y).toFixed(2));
  const by = Y(v[0]).toFixed(2);
  const lastY = Y(v[v.length - 1]);
  return '<svg class="ms-svg" viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden="true">' +
    '<polygon class="ms-fill ' + dir + '" points="0,' + by + " " + pts.join(" ") + " 100," + by + '"/>' +
    '<line class="ms-base" x1="0" x2="100" y1="' + by + '" y2="' + by + '" vector-effect="non-scaling-stroke"/>' +
    '<polyline class="ms-line ' + dir + '" points="' + pts.join(" ") + '" vector-effect="non-scaling-stroke"/></svg>' +
    // the latest close: a ringed knob; pointing along the line reads any earlier price
    '<i class="ms-knob ' + dir + '" style="top:' + (lastY / 40 * 100).toFixed(2) + '%"></i>' +
    '<i class="ms-cur" hidden><i></i></i><span class="ms-flag num" hidden></span>';
}
/** Which trades the lower sections speak about: the replay until the live fund is old enough (the same rule as the timeline). */
function tradeKind() {
  const d = ui.data, live = d.trades || [], rep = (d.backtest && d.backtest.trades) || [];
  if (ui.tabChosen && ui.tab !== "log") return ui.tab === "trades" ? "live" : "replay";
  return (liveIsMeaningful(d) || !rep.length) && live.length ? "live" : rep.length ? "replay" : "live";
}
/** What the robots realized per market over that period (only sells carry a result). */
function netBySymbol(kind) {
  const out = {};
  for (const t of periodTrades(kind)) {
    if (!isNum(t.realized_pnl)) continue;
    out[t.symbol] = (out[t.symbol] || 0) + t.realized_pnl;
  }
  return out;
}
/** A section heading that states the answer, so the headings alone tell the story. */
function setHeading(id, text) { const el = $(id); if (el && el.textContent !== text) el.textContent = text; }
function renderMarkets() {
  const d = ui.data, box = $("markets");
  const kind = tradeKind(), nets = netBySymbol(kind);
  const syms = Object.keys(nets);
  const lost = syms.filter((k) => nets[k] < -0.005).length;
  const worst = syms.slice().sort((a, b) => nets[a] - nets[b])[0];
  setHeading("mkt-h", !syms.length ? "Markets" : lost === 0 ? "Robots gained on every market" : lost === syms.length ? "Robots lost on every market, most on " + coinName(worst) : "Robots lost on " + lost + " of " + syms.length + " markets");
  const markets = d.markets || [];
  const ids = markets.map((m) => m.symbol).join(",");
  if (box._ids !== ids) {
    box.innerHTML = markets.map((mk) => '<article class="mkt card lift" id="mkt-' + esc(mk.symbol) + '" data-coin="' + esc(mk.symbol) + '" tabindex="0" aria-label="' + esc(mk.display || mk.symbol) + '">' +
      '<div class="tile coin float" data-glyph="' + esc(coinName(mk.symbol)) + '">' + icon(COIN_ICONS[mk.symbol] || "empty", 96, ' data-still data-hover data-fit="0.86"') + '</div><div class="mkt-id"></div><div class="mkt-rob"></div><div class="mkt-sp"></div><div class="mkt-foot"></div></article>').join("") ||
      '<div class="card empty">' + icon("warmup", 84) + "<span>Waiting for prices</span></div>";
    box._ids = ids;
    watchIcons(box);
  }
  markets.forEach((mk) => {
    const card = document.getElementById("mkt-" + mk.symbol);
    if (!card) return;
    const spark = mk.sparkline || [];
    card._spark = spark.filter(isNum);
    const ch = mk.change_24h_pct;
    const dir = isNum(ch) ? direction(ch, 2) : (spark.length >= 2 ? direction(spark[spark.length - 1] - spark[0], 6) : "flat");
    const src = mk.source || "";
    const srcCls = src === "coinbase" ? "fallback" : src === "demo" ? "demo" : "";
    const srcWord = src === "coinbase" ? "Coinbase" : sourceLabel(src);
    // the header already says Demo; a card names its source only when prices come from a feed
    const srcHtml = src === "demo" ? "" : '<span class="src ' + srcCls + (mk.stale ? " stale" : "") + '" title="Price source: ' + esc(sourceLabel(src)) + '">' + esc(srcWord) + "</span>";
    // freshness: a dot beside the price (amber for synthetic demo quotes, teal for a live feed, grey when stale) that
    // rings once when a new tick lands; the age is in its title
    const fcls = mk.stale ? "stale" : src === "demo" ? "demo" : "live";
    const fTitle = (src === "demo" ? "Synthetic demo price" : "Live price from " + sourceLabel(src)) + (mk.updated ? ", updated " + fullTime(mk.updated) : "") + (mk.stale ? ". No fresh quote." : "");
    const idHtml = '<span class="sym">' + esc(coinName(mk.symbol)) + (mk.stale && isNum(mk.price) ? '<span class="tag" title="No fresh quote' + (mk.updated ? " since " + esc(fullTime(mk.updated)) : "") + '">stale</span>' : "") +
      srcHtml + "</span>" +
      '<span class="pr" title="' + esc(fTitle) + '"><span class="price num' + (mk.stale ? " stale" : "") + '">' + (isNum(mk.price) ? esc(price(mk.price)) : "\u2013") + "</span>" +
      '<i class="tick-arw" aria-hidden="true"></i>' + (isNum(ch) ? '<span class="chg ' + direction(ch, 2) + '">' + arrow(direction(ch, 2)) + esc(signedPct(ch)) + "</span>" : "") + "</span>";
    const ref = mk.reference;
    // the robots on this market over the same period as the trades: the link back to "did they beat holding?"
    const net = nets[mk.symbol];
    const robTitle = "Realized by the robots on " + coinName(mk.symbol) + " over the " + (kind === "live" ? "paper fund's life" : "last " + replaySpan(d.backtest) + ", replayed");
    // the robots' result on this market leads the card, top right, in the section headline's colour
    const robHtml = isNum(net)
      ? '<span class="rob ' + direction(net, 0) + '" title="' + esc(robTitle) + '">' + BOT_SVG + '<span class="sr-only">Robots</span><b>' + arrow(direction(net, 0)) + esc(money(net, { sign: true, dp: 0 })) + "</b></span>"
      : '<span class="rob none" title="No closed trades on this market in the period">' + BOT_SVG + '<span class="sr-only">Robots</span><b>\u2013</b></span>';
    let foot = "";
    if (ref) {
      foot += ref.error
        ? '<span class="spot" title="' + esc(ref.error) + '">spot \u2013</span>'
        : '<span class="spot" title="' + esc((ref.label || "Spot") + " from " + sourceLabel(ref.source) + ", basis " + signedPct(ref.basis_pct) + (ref.stale ? ", market closed" : "")) + '">spot <b class="num">' + esc(price(ref.price)) + "</b></span>";
    }
    let sp;
    const w = mk.warming_up;
    if (w && !isNum(mk.price)) {
      sp = '<div class="warm">' + icon("warmup", 28, " data-still") + '<div class="b"><i style="width:' + Math.max(3, Math.min(100, w.pct || 0)).toFixed(0) + '%"></i></div></div>';
    } else {
      // the price line stays neutral: green and red on these cards belong to the robots' result
      sp = marketSpark(spark, "flat");
    }
    const idEl = card.querySelector(".mkt-id"), spEl = card.querySelector(".mkt-sp"), footEl = card.querySelector(".mkt-foot"), robEl = card.querySelector(".mkt-rob");
    if (robEl._html !== robHtml) { robEl.innerHTML = robHtml; robEl._html = robHtml; }
    if (idEl._html !== idHtml) { idEl.innerHTML = idHtml; idEl._html = idHtml; }
    if (spEl._html !== sp) { spEl.innerHTML = sp; spEl._html = sp; watchIcons(spEl); }
    if (footEl._html !== foot) { footEl.innerHTML = foot; footEl._html = foot; footEl.hidden = !foot; }
    watchReveal(card);
    card.title = (mk.display || mk.symbol) + ": the last 24 hours against the price 24 hours ago (dashed). Point to read a price.";
    const prev = ui.lastPrices[mk.symbol];
    if (isNum(prev) && isNum(mk.price) && prev !== mk.price && !reduced) {
      // a tick: the price counts to its new value while an arrow and a brief tint say which way it moved
      countUp(idEl.querySelector(".price"), prev, mk.price, price, 650);
      flash(idEl.querySelector(".pr"), mk.price > prev);
    }
    ui.lastPrices[mk.symbol] = mk.price;
  });
}
/** Point along a market's sparkline to read the price at that moment. */
function bindMarkets() {
  const box = $("markets");
  box.addEventListener("pointermove", (e) => {
    const sp = e.target.closest && e.target.closest(".mkt-sp");
    if (!sp) return;
    const card = sp.closest(".mkt"), v = card._spark || [];
    if (v.length < 2) return;
    const r = sp.getBoundingClientRect();
    const fx = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
    const i = Math.round(fx * (v.length - 1));
    const lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
    const y = (36 - ((v[i] - lo) / span) * 32) / 40 * 100;
    const x = (i / (v.length - 1)) * 100;
    const cur = sp.querySelector(".ms-cur"), flag = sp.querySelector(".ms-flag");
    if (!cur || !flag) return;
    sp.classList.add("hov");
    cur.hidden = false; flag.hidden = false;
    cur.style.left = x.toFixed(2) + "%";
    cur.firstChild.style.top = y.toFixed(2) + "%";
    const mins = (v.length - 1 - i) * 15;
    const when = mins === 0 ? "now" : mins < 60 ? mins + "m ago" : Math.round(mins / 60) + "h ago";
    const dir = direction(v[i] - v[0], 6);
    flag.innerHTML = "<b>" + esc(price(v[i])) + "</b> " + esc(when);
    flag.className = "ms-flag num " + dir;
    flag.style.left = x.toFixed(2) + "%";
    flag.classList.toggle("flip", x > 55);
  });
  box.addEventListener("pointerout", (e) => {
    const sp = e.target.closest && e.target.closest(".mkt-sp");
    if (!sp || sp.contains(e.relatedTarget)) return;
    sp.classList.remove("hov");
    sp.querySelectorAll(".ms-cur, .ms-flag").forEach((x) => { x.hidden = true; });
  });
}
function flash(el, up) {
  if (!el) return;
  el.classList.remove("flash-up", "flash-down");
  const a = el.querySelector(".tick-arw");
  if (a) a.innerHTML = arrow(up ? "up" : "down");
  void el.offsetWidth;
  el.classList.add(up ? "flash-up" : "flash-down");
  clearTimeout(el._ft);
  el._ft = setTimeout(() => el.classList.remove("flash-up", "flash-down"), 1400);
}

// ---------- motion: first-sight reveals and count-ups (every one skipped under reduced motion) ----------
function tween(ms, step, done) {
  const t0 = performance.now();
  const f = (now) => { const k = Math.min(1, (now - t0) / ms); step(1 - Math.pow(1 - k, 3)); if (k < 1) requestAnimationFrame(f); else if (done) done(); };
  requestAnimationFrame(f);
}
/** Count a number's text from one value to another; the final text is always the exact formatted value. */
function countUp(el, from, to, fmt, ms) {
  if (!el || !isNum(to)) return;
  const tok = (el._cu = (el._cu || 0) + 1);
  if (reduced || !isNum(from) || from === to) { el.textContent = fmt(to); return; }
  el.textContent = fmt(from);
  tween(ms || 700, (e) => { if (el._cu === tok) el.textContent = fmt(from + (to - from) * e); }, () => { if (el._cu === tok) el.textContent = fmt(to); });
}
const fmtVal = (v) => fmtNum(Math.abs(v), 2, 2);
/**
 * A block's charts draw in (lines wipe, bars grow, numbers count up) the first time its top passes 82% of the
 * viewport height. Checked on scroll and resize, so a jump past a block (a link, a fast fling) still reveals it.
 */
const pendingReveal = new Set();
let revealRaf = 0;
function checkReveal() {
  revealRaf = 0;
  const line = innerHeight * 0.82;
  for (const el of pendingReveal) {
    if (!el.isConnected) { pendingReveal.delete(el); continue; }
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.top < line && r.left < innerWidth + 40) { pendingReveal.delete(el); reveal(el); }
  }
}
const queueReveal = () => { if (!revealRaf && pendingReveal.size) revealRaf = requestAnimationFrame(checkReveal); };
addEventListener("scroll", queueReveal, { passive: true, capture: true });
addEventListener("resize", queueReveal, { passive: true });
function reveal(el) {
  el.classList.remove("rv-wait");
  if (reduced) { el.classList.add("rv-done"); return; }
  el.classList.add("rv");
  el.querySelectorAll("[data-cu]").forEach((n) => countUp(n, 0, +n.dataset.cu, fmtVal, 700));
  setTimeout(() => { el.classList.add("rv-done"); el.classList.remove("rv"); }, 1300);
}
function watchReveal(el) {
  if (!el || el._rvw) return;
  el._rvw = true;
  if (reduced) { el.classList.add("rv-done"); return; }
  el.classList.add("rv-wait");
  pendingReveal.add(el);
  queueReveal();
}

// ---------- trades: a timeline per market (buys, sells, time held); the table lives behind Log ----------
const SIDE_SVG = { buy: '<svg viewBox="0 0 14 14" aria-hidden="true"><path d="M7 11.5V2.5M3 6.5l4-4 4 4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  sell: '<svg viewBox="0 0 14 14" aria-hidden="true"><path d="M7 2.5v9M3 7.5l4 4 4-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>' };
/** The signal behind a trade in plain words; the engine's exact rule stays in the Log. */
function signalTag(reason, side) {
  const r = String(reason || "");
  if (/^EMA .*crossed above/i.test(r)) return "Trend turned up";
  if (/^EMA .*crossed below/i.test(r)) return "Trend turned down";
  if (/^trailing stop/i.test(r)) return "Locked in after a drop";
  if (/^stop-loss/i.test(r)) return "Cut a loss";
  if (/^z-score .*below/i.test(r)) return "Price dipped";
  if (/^z-score .*above/i.test(r)) return "Price spiked";
  if (/reverted to mean|back to/i.test(r)) return "Price bounced back";
  return side === "buy" ? "Entry" : "Exit";
}
function periodTrades(kind) {
  const d = ui.data;
  return kind === "live" ? d.trades || [] : (d.backtest && d.backtest.trades) || [];
}
function periodStats(kind) {
  const d = ui.data, bt = d.backtest;
  let trades, win;
  if (kind === "replay") {
    if (!bt || !bt.account) return null;
    const ss = bt.strategies || [];
    trades = bt.account.trades;
    const tw = ss.reduce((x, s) => x + (isNum(s.win_rate) ? s.trades || 0 : 0), 0);
    win = tw ? ss.reduce((x, s) => x + (isNum(s.win_rate) ? s.win_rate * (s.trades || 0) : 0), 0) / tw : null;
  } else {
    const ss = d.strategies || [];
    trades = ss.reduce((x, s) => x + (s.trades || 0), 0);
    const closed = ss.reduce((x, s) => x + (isNum(s.win_rate) ? s.closed_trades || 0 : 0), 0);
    win = closed ? ss.reduce((x, s) => x + (isNum(s.win_rate) ? s.win_rate * (s.closed_trades || 0) : 0), 0) / closed : null;
  }
  return { trades, win };
}
const MARK_SVG = {
  up: '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3.5 8.5l5-5M4.6 3.5h3.9v3.9" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  down: '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3.5 3.5l5 5M8.5 4.6v3.9H4.6" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>',
};
/** Width of a timeline track in pixels, for clustering markers that would overlap. */
function trackWidth() {
  const tr = document.querySelector("#act-body .tl-track");
  if (tr && tr.clientWidth) return tr.clientWidth;
  const body = $("act-body");
  return Math.max(160, (body.clientWidth || 1000) - (narrowQuery.matches ? 82 : 102));
}
function timeline(kind) {
  const d = ui.data, bt = d.backtest;
  const list = periodTrades(kind).slice().sort((a, b) => (toMs(a.time) || 0) - (toMs(b.time) || 0));
  let t0, t1;
  if (kind === "replay") { t0 = toMs(bt && bt.from); t1 = toMs(bt && bt.to); }
  else { t0 = toMs(d.account && d.account.inception); t1 = toMs(d.status && d.status.last_update) || Date.now(); }
  const times = list.map((t) => toMs(t.time)).filter((x) => x != null);
  if (t0 == null && times.length) t0 = Math.min(...times);
  if (t1 == null && times.length) t1 = Math.max(...times);
  if (t0 == null || t1 == null || t1 <= t0) { ui.tlAxis = null; return emptyBlock("empty", "No trades yet"); }
  if (times.length) {
    // the axis starts at the first trade shown, so no stretch of the track is empty by construction
    const first = Math.min(...times), last = Math.max(...times);
    t1 = Math.max(t1, last);
    t0 = Math.max(t0, first - (t1 - first) * 0.03);
    t0 = Math.min(t0, first);
  }
  const span = t1 - t0;
  ui.tlAxis = { kind, t0, t1 };
  const X = (t) => (((t - t0) / span) * 100).toFixed(3) + "%";
  const syms = (d.markets || []).map((m) => m.symbol);
  list.forEach((t) => { if (!syms.includes(t.symbol)) syms.push(t.symbol); });
  const openPos = new Set((d.positions || []).map((p) => p.strategy + "|" + p.symbol));
  ui.tlTrades = list;
  // markers closer than this (in time) share one count badge
  const minGap = ((narrowQuery.matches ? 20 : 25) / trackWidth()) * span;
  // a sell's marker grows with what it realized (one scale for every row), so the trades that mattered stand out
  const maxPnl = Math.max(1, ...list.filter((t) => t.side === "sell" && isNum(t.realized_pnl)).map((t) => Math.abs(t.realized_pnl)));
  const sellSize = (v) => Math.round(12 + 10 * Math.sqrt(Math.min(1, Math.abs(v) / maxPnl)));
  let rows = "";
  for (const sym of syms) {
    const mine = list.filter((t) => t.symbol === sym);
    const net = mine.reduce((a, t) => a + (isNum(t.realized_pnl) ? t.realized_pnl : 0), 0);
    const hasNet = mine.some((t) => isNum(t.realized_pnl));
    // held spans: each buy until the next sell by the same robot in this market (or until now if still open)
    const spans = [], open = {};
    for (const t of mine) {
      const ms = toMs(t.time);
      if (t.side === "buy") { if (open[t.strategy] == null) open[t.strategy] = ms; }
      else if (open[t.strategy] != null) { spans.push({ a: open[t.strategy], b: ms, s: t.strategy }); open[t.strategy] = null; }
    }
    for (const sid of Object.keys(open)) {
      if (open[sid] != null && (kind === "replay" || openPos.has(sid + "|" + sym))) spans.push({ a: open[sid], b: t1, s: sid, open: true });
    }
    let track = '<i class="tl-line"></i>';
    for (const sp of spans) {
      track += '<i class="tl-span' + (sp.open ? " open" : "") + (isLow(sp.s) ? " lo" : "") + '" style="left:calc(' + X(sp.a) + " + 1px);width:max(2px, calc(" + X(sp.b) + " - " + X(sp.a) + ' - 2px))"></i>';
    }
    // clusters: greedy from the left, each holds every marker within minGap of its first one
    const groups = [];
    for (const t of mine) {
      const ms = toMs(t.time);
      const g = groups[groups.length - 1];
      if (g && ms - g.t0 < minGap) { g.items.push(t); g.t1 = ms; } else groups.push({ t0: ms, t1: ms, items: [t] });
    }
    // a badge sits at its group's middle, so neighbours can still touch: merge until every pair is clear
    for (let k = 1; k < groups.length;) {
      const a = groups[k - 1], b = groups[k];
      if ((b.t0 + b.t1) / 2 - (a.t0 + a.t1) / 2 < minGap) { a.items.push(...b.items); a.t1 = b.t1; groups.splice(k, 1); k = Math.max(1, k - 1); } else k++;
    }
    for (const g of groups) {
      const mid = (g.t0 + g.t1) / 2;
      if (g.items.length === 1) {
        const t = g.items[0], i = list.indexOf(t);
        const sell = t.side === "sell";
        const res = sell && isNum(t.realized_pnl) ? direction(t.realized_pnl, 2) : "flat";
        const label = (sell ? "Sold " : "Bought ") + coinName(sym) + ", " + fullTime(t.time) + (sell && isNum(t.realized_pnl) ? ", " + money(t.realized_pnl, { sign: true }) : "");
        const sz = sell && isNum(t.realized_pnl) ? ";--s:" + sellSize(t.realized_pnl) + "px" : "";
        track += '<button type="button" class="tl-m ' + (sell ? "sell " + res : "buy") + (isLow(t.strategy) ? " lo" : "") + '" style="left:' + X(mid) + sz + '" data-i="' + i + '" aria-label="' + esc(label) + '">' +
          (sell && res !== "flat" ? MARK_SVG[res] : "") + "</button>";
      } else {
        const sells = g.items.filter((t) => t.side === "sell" && isNum(t.realized_pnl));
        const pnl = sells.reduce((x, t) => x + t.realized_pnl, 0);
        const res = sells.length ? direction(pnl, 2) : "flat";
        const label = g.items.length + " trades in " + coinName(sym) + " around " + fullTime(mid) + (sells.length ? ", " + money(pnl, { sign: true }) + " realized" : "");
        // several trades close together: one small neutral dot, the count and results in its tooltip
        track += '<button type="button" class="tl-m grp" style="left:' + X(mid) + '" data-c="' + g.items.map((t) => list.indexOf(t)).join(",") + '" aria-label="' + esc(label) + '"></button>';
      }
    }
    // the coin names the row; what the robots realized on it is said once, on its market card below (and here on hover)
    const idTitle = coinName(sym) + (hasNet ? ": " + money(net, { sign: true, dp: 0 }) + " realized on the trades shown" : "");
    // each row answers its own question at the right edge: what the robots realized on that market
    const ndir = hasNet ? direction(net, 0) : "none";
    const netHtml = '<b class="tl-net ' + ndir + '" title="Realized on ' + esc(coinName(sym)) + ' in the trades shown">' + (hasNet ? arrow(ndir) + esc(money(net, { sign: true, dp: 0 })) : "\u2013") + "</b>";
    rows += '<div class="tl-row"><div class="tl-id" title="' + esc(idTitle) + '">' + icon(COIN_ICONS[sym] || "empty", 64, ' data-still data-badge data-fit="0.84"') + '<span class="sr-only">' + esc(idTitle) + "</span>" +
      '</div><div class="tl-track">' + track + "</div>" + netHtml + "</div>";
  }
  const ticks = tickTimes(t0, t1, narrowQuery.matches ? 3 : 4);
  const axis = '<div class="tl-axis"><span class="tl-gut"></span><div class="tl-ax">' + ticks.map((x) => '<span style="left:' + X(x.t) + '">' + esc(x.label) + "</span>").join("") +
    (kind === "live" ? '<span class="end" style="left:100%">Now</span>' : "") + "</div></div>";
  const play = '<div class="tl-play" hidden aria-hidden="true"><i class="tp-line"></i><i class="tp-knob"></i><span class="tp-flag num"></span></div>';
  return '<div class="tl">' + rows + axis + play + "</div>";
}
/** The hero's moment on the trades timeline: a playhead that follows the towers (and moves them when the track is pointed at). */
function updatePlayhead(v) {
  const el = document.querySelector("#act-body .tl-play");
  if (!el) return;
  const ax = ui.tlAxis, heroKind = ui.view === "live" ? "live" : "replay";
  if (!ax || !v || !hero.pts.length || ax.kind !== heroKind || v.solo || ui.tab === "log") { el.hidden = true; return; }
  const f = (v.t - ax.t0) / (ax.t1 - ax.t0);
  if (f < -0.002 || f > 1.002) { el.hidden = true; return; }
  el.hidden = false;
  el.style.setProperty("--f", Math.max(0, Math.min(1, f)).toFixed(4));
  const gap = gapPct(v.f, v.h), cls = direction(gap, 2);
  const end = v.frac > 0.999;
  el.className = "tl-play " + cls + (end ? " end" : " past") + (f > 0.8 ? " flip" : "");
  setHtml(el.querySelector(".tp-flag"), end ? "Now" : "<b>" + arrow(cls) + esc(signedNum(gap, 2)) + "%</b> " + esc(fullFmt.format(v.t)));
}
function tradeTip(btn) {
  const tip = $("tl-tip");
  if (!btn) { tip.hidden = true; return; }
  if (btn.dataset.c) {
    const items = btn.dataset.c.split(",").map((i) => (ui.tlTrades || [])[+i]).filter(Boolean);
    if (!items.length) { tip.hidden = true; return; }
    const lines = items.slice(0, 5).map((t) => {
      const sell = t.side === "sell";
      return '<div class="cl"><span class="side ' + (sell ? "sell" : "buy") + '">' + SIDE_SVG[sell ? "sell" : "buy"] + (sell ? "Sell" : "Buy") + "</span>" +
        '<span class="w">' + esc(fullTime(t.time)) + "</span>" + (sell && isNum(t.realized_pnl) ? '<span class="pp ' + direction(t.realized_pnl, 2) + '">' + esc(money(t.realized_pnl, { sign: true })) + "</span>" : "") + "</div>";
    }).join("") + (items.length > 5 ? '<div class="m">and ' + (items.length - 5) + " more</div>" : "");
    tip.innerHTML = '<div class="h"><b>' + esc(coinName(items[0].symbol)) + "</b><span class=\"muted\">" + items.length + " trades</span></div>" + lines;
    placeTradeTip(tip, btn);
    return;
  }
  const t = (ui.tlTrades || [])[+btn.dataset.i];
  if (!t) { tip.hidden = true; return; }
  const sell = t.side === "sell";
  const res = isNum(t.realized_pnl) ? '<span class="pp ' + direction(t.realized_pnl, 2) + '">' + arrow(direction(t.realized_pnl, 2)) + esc(money(t.realized_pnl, { sign: true })) + "</span>" : "";
  const s = strategies().find((x) => x.id === t.strategy);
  tip.innerHTML = '<div class="h"><span class="side ' + (sell ? "sell" : "buy") + '">' + SIDE_SVG[sell ? "sell" : "buy"] + (sell ? "Sell" : "Buy") + "</span><b>" + esc(coinName(t.symbol)) + "</b>" + res + "</div>" +
    '<div class="r">' + icon(STRAT_ICONS[t.strategy] || "hold", 28, " data-still") + "<span>" + esc(s ? plainName(s) : t.strategy) + ": " + esc(signalTag(t.reason, t.side)) + "</span></div>" +
    '<div class="m num">' + esc(money(t.notional, { dp: 0 })) + " at " + esc(price(t.price)) + " \u00B7 " + esc(fullTime(t.time)) + "</div>";
  watchIcons(tip);
  placeTradeTip(tip, btn);
}
function placeTradeTip(tip, btn) {
  tip.hidden = false;
  const card = tip.parentElement.getBoundingClientRect(), b = btn.getBoundingClientRect();
  const tw = tip.offsetWidth, th = tip.offsetHeight;
  const x = Math.max(8, Math.min(card.width - tw - 8, b.left - card.left + b.width / 2 - tw / 2));
  let y = b.top - card.top - th - 10;
  if (y < 8) y = b.bottom - card.top + 10;
  tip.style.transform = "translate(" + x.toFixed(0) + "px," + y.toFixed(0) + "px)";
}
/** Buys whose position is still open: no later sell by the same strategy in the same market. */
function openBuys(list, positions) {
  const open = new Set();
  if (positions) {
    list.forEach((t) => { if (t.side === "buy" && positions.some((p) => p.strategy === t.strategy && p.symbol === t.symbol)) open.add(t); });
    const seen = new Set();
    list.forEach((t) => { if (open.has(t)) { const k = t.strategy + "|" + t.symbol; if (seen.has(k)) open.delete(t); seen.add(k); } });
    return open;
  }
  const sold = new Set();
  list.forEach((t) => {
    const k = t.strategy + "|" + t.symbol;
    if (t.side === "sell") sold.add(k);
    else if (!sold.has(k)) { open.add(t); sold.add(k); }
  });
  return open;
}
function pnlCell(v, openWord, title) {
  if (isNum(v)) { const dir = direction(v, 2); return '<span class="pp ' + dir + '"' + (title ? ' title="' + esc(title) + '"' : "") + ">" + arrow(dir) + esc(money(v, { sign: true })) + "</span>"; }
  return '<span class="pp none" title="' + esc(title || "") + '">' + esc(openWord) + "</span>";
}
function tradeRow(t, isOpen) {
  const buy = t.side === "buy";
  const pnl = isNum(t.realized_pnl) ? pnlCell(t.realized_pnl, "", "Realized on this sell, fees included")
    : pnlCell(null, isOpen ? "open" : "closed", isOpen ? "Still held: the result is realized when it sells" : "Entry: the result shows on the sell that closed it");
  const s = strategies().find((x) => x.id === t.strategy);
  return '<li class="trow">' +
    '<span class="side ' + (buy ? "buy" : "sell") + '">' + SIDE_SVG[buy ? "buy" : "sell"] + (buy ? "Buy" : "Sell") + "</span>" +
    '<span class="asset">' + icon(COIN_ICONS[t.symbol] || "empty", 32, " data-still") + "<b>" + esc(coinName(t.symbol)) + "</b></span>" +
    '<span class="amt num" title="' + esc("Size (notional): " + qty(t.qty) + " at " + price(t.price) + ", fee " + money(t.fee)) + '">' + esc(money(t.notional, { dp: 0 })) + "</span>" +
    '<span class="px num">' + esc(price(t.price)) + "</span>" +
    '<span class="pnl num">' + pnl + "</span>" +
    '<span class="why"><b>' + esc(s ? plainName(s) : t.strategy) + "</b> " + esc(t.reason || "") + "</span>" +
    agoTag(t.time) + "</li>";
}
const THEAD = '<li class="thead" aria-hidden="true"><span>Side</span><span>Asset</span><span class="r">Size</span><span class="r">Price</span><span class="r">Result</span><span>Robot and rule</span><span class="r">Age</span></li>';
function renderActivity() {
  const d = ui.data;
  const live = d.trades || [], rep = (d.backtest && d.backtest.trades) || [], ev = d.events || [];
  // the timeline follows the verdict: replay trades until the live fund is old enough
  if (!ui.tabChosen) ui.tab = (liveIsMeaningful(d) || !rep.length) && live.length ? "trades" : rep.length ? "replay" : "trades";
  if (ui.tab !== "log") ui.logKind = ui.tab === "trades" ? "live" : "replay";
  if (!ui.logKind) ui.logKind = ui.tab === "trades" ? "live" : "replay";
  document.querySelectorAll("#act-tabs button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.tab === ui.tab)));
  const kind = ui.tab === "log" ? ui.logKind : ui.tab === "trades" ? "live" : "replay";
  const st = periodStats(kind);
  const shown = periodTrades(kind).length;
  setHeading("act-h", st && isNum(st.win) ? fmtNum(st.win, 0, 0) + "% of trades made money" : "Trades");
  const partial = st && isNum(st.trades) && st.trades > shown && ui.tab !== "log";
  // the count as a glyph and a meter: "100/144" when the track holds only the latest trades
  const stats = st ? '<span title="' + (partial ? "The track shows the latest " + shown + " of the period's " + st.trades + " trades" : "Trades in this period") + '">' +
    (partial ? "latest <b>" + esc(fmtNum(shown, 0, 0)) + "</b> of " + esc(fmtNum(st.trades, 0, 0)) + " trades"
      : "<b>" + esc(isNum(st.trades) ? fmtNum(st.trades, 0, 0) : "\u2013") + "</b> trades") + "</span>" : "";
  if ($("act-stats").innerHTML !== stats) $("act-stats").innerHTML = stats;
  const key = ui.tab === "log" ? "" : '<span title="A sell that made money; bigger means more"><i class="k sell up">' + MARK_SVG.up + '</i>Profit</span><span title="A sell that lost money; bigger means more"><i class="k sell down">' + MARK_SVG.down + "</i>Loss</span>" +
    '<span title="A buy; the line after it is the time held"><i class="k buy"></i>Buy</span>';
  setHtml($("act-key"), key);
  let html = "", total = 0;
  if (ui.tab === "log") {
    const list = kind === "live" ? live : rep;
    total = list.length;
    const open = openBuys(list, kind === "live" ? d.positions || [] : null);
    const lim = ui.showAll ? list : list.slice(0, ROWS);
    const sorted = ev.slice().sort((a, b) => (toMs(b.time) || 0) - (toMs(a.time) || 0)).slice(0, ui.showAll ? 200 : 6);
    const lv = { warning: "warn", warn: "warn", error: "err" };
    html = '<div class="log-h">' + (kind === "live" ? "Paper fund trades" : "Replay trades") + "</div>" +
      (list.length ? '<ul class="rows">' + THEAD + lim.map((t) => tradeRow(t, open.has(t))).join("") + "</ul>" : emptyBlock("empty", "No trades yet")) +
      (sorted.length ? '<div class="log-h">Engine log</div><ul class="rows">' + sorted.map((e) => '<li class="ev"><i class="d ' + (lv[e.level] || "") + '" title="' + esc(e.level || "info") + '"></i><span>' + esc(e.message) + "</span>" + agoTag(e.time) + "</li>").join("") + "</ul>" : "");
  } else {
    html = timeline(kind);
  }
  const body = $("act-body");
  if (body._html !== html) { body.innerHTML = html; body._html = html; watchIcons(body); $("tl-tip").hidden = true; updatePlayhead(hero.shown); }
  watchReveal($("act-card"));
  const more = $("act-more");
  more.hidden = ui.tab !== "log" || total <= ROWS;
  more.textContent = ui.showAll ? "Show fewer" : "Show all " + total;
}
function emptyBlock(name, text) { return '<div class="empty">' + icon(name, 84) + "<span>" + esc(text) + "</span></div>"; }
function bindActivity() {
  $("act-tabs").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-tab]");
    if (!b) return;
    ui.tab = b.dataset.tab; ui.tabChosen = true; ui.showAll = false;
    renderActivity();
  });
  const body = $("act-body");
  body.addEventListener("pointerover", (e) => tradeTip(e.target.closest(".tl-m")));
  body.addEventListener("pointerout", (e) => { if (!e.relatedTarget || !e.relatedTarget.closest || !e.relatedTarget.closest(".tl-m")) tradeTip(null); });
  body.addEventListener("focusin", (e) => tradeTip(e.target.closest(".tl-m")));
  body.addEventListener("focusout", () => tradeTip(null));
  $("act-more").addEventListener("click", () => { ui.showAll = !ui.showAll; renderActivity(); });
  // pointing along a track moves the hero to that moment; leaving the timeline springs it back to now
  body.addEventListener("pointermove", (e) => {
    const ax = ui.tlAxis, tr = body.querySelector(".tl-track");
    if (!ax || !tr || !hero.pts.length || ax.kind !== (ui.view === "live" ? "live" : "replay")) return;
    if (!e.target.closest || !e.target.closest(".tl-track, .tl-ax")) { if (ui.tlScrub) { ui.tlScrub = false; releaseScrub(); } return; }
    const r = tr.getBoundingClientRect();
    const t = ax.t0 + Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * (ax.t1 - ax.t0);
    ui.tlScrub = true;
    scrubTo((t - hero.t0) / (hero.t1 - hero.t0 || 1));
  });
  body.addEventListener("pointerleave", () => { if (ui.tlScrub) { ui.tlScrub = false; releaseScrub(); } });
  let lastW = 0;
  new ResizeObserver(() => {
    const w = Math.round(body.clientWidth / 24);
    if (w !== lastW && ui.data) { lastW = w; try { renderActivity(); } catch (err) { console.error(err); } }
  }).observe(body);
}

function renderFooter() {
  const d = ui.data;
  $("footer-src").textContent = d.mode === "demo" ? "Demo: synthetic prices" : "Kraken, Coinbase, Binance, Swissquote prices";
  // the version and start time stay one hover away
  $("footer-meta").textContent = "";
  $("footer-src").title = "v" + (d.version || "?") + (d.account && d.account.inception ? ", fund started " + fullTime(d.account.inception) : "");
  $("reset-capital").textContent = money(d.account && d.account.starting_capital, { dp: 0 });
  $("reset-replay").textContent = "The replay of the last week's " + dataWord(d) + " prices is kept.";
}

// ---------- sticky header: hairline and the compact verdict once the headline scrolls away ----------
function bindHeader() {
  const bar = document.querySelector(".topbar");
  let raf = 0;
  const update = () => {
    raf = 0;
    bar.classList.toggle("scrolled", scrollY > 4);
    const head = bar.getBoundingClientRect().bottom;
    const h = $("hero").getBoundingClientRect();
    $("hero").classList.toggle("tucked", h.top < head - 2);
    $("mini-verdict").hidden = !(h.bottom < head + 8) || !$("mini-verdict").innerHTML;
    // the phone tab bar marks the section under the upper third of the screen
    const tabs = [...document.querySelectorAll("#tabbar a")];
    if (tabs.length && tabs[0].offsetParent) {
      let cur = tabs[0];
      for (const a of tabs.slice(1)) { const t = document.querySelector(a.getAttribute("href")); if (t && t.getBoundingClientRect().top < innerHeight * 0.35) cur = a; }
      if (scrollY + innerHeight >= document.documentElement.scrollHeight - 4) cur = tabs[tabs.length - 1];
      for (const a of tabs) { const on = String(a === cur); if (a.getAttribute("aria-current") !== on) a.setAttribute("aria-current", on); }
    }
  };
  addEventListener("scroll", () => { if (!raf) raf = requestAnimationFrame(update); }, { passive: true });
  addEventListener("resize", () => { if (!raf) raf = requestAnimationFrame(update); });
  update();
}

// ---------- state + connection ----------
function onState(d) {
  if (!d || typeof d !== "object") return;
  ui.data = d;
  // warm the icon cache only after the first state: the stream and the scene must not queue behind images
  if (!ui.preloaded) { ui.preloaded = true; setTimeout(preloadIcons, 0); }
  chooseDefaultView();
  const sections = [renderHeader, renderBanners, renderHero, renderStrategies, renderWatch, renderHoldsUp, renderMarkets, renderActivity, renderFooter];
  sections.forEach((fn) => { try { fn(); } catch (err) { console.error(fn.name, err); } });
}
function setConn(conn) {
  if (ui.conn === conn) return;
  ui.conn = conn;
  renderHeader();
  renderBanners();
}
let pollTimer = null, source = null;
async function poll() {
  try {
    const res = await fetch("/api/state", { cache: "no-store" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    onState(await res.json());
    if (ui.conn !== "stream") setConn(window.EventSource ? "polling" : "stream");
  } catch (err) {
    setConn("offline");
  }
}
function startPolling() { if (!pollTimer) { poll(); pollTimer = setInterval(poll, POLL_MS); } }
function stopPolling() { if (pollTimer) { clearInterval(pollTimer); pollTimer = null; } }
async function pollStatic() {
  try {
    const res = await fetch("state.json", { cache: "no-store" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    onState(await res.json());
    setConn("stream");
  } catch (err) {
    setConn("offline");
  }
}
function connect() {
  if (STATIC) { pollStatic(); setInterval(pollStatic, STATIC_POLL_MS); return; }
  if (!window.EventSource) { startPolling(); return; }
  source = new EventSource("/api/stream");
  source.addEventListener("state", (e) => {
    try { onState(JSON.parse(e.data)); } catch (err) { console.error(err); return; }
    stopPolling();
    setConn("stream");
  });
  source.onerror = () => {
    if (ui.conn === "stream" || ui.conn === "connecting") setConn("reconnecting");
    startPolling();
    if (source.readyState === EventSource.CLOSED) { source.close(); setTimeout(connect, 5000); }
  };
}

// ---------- reset dialog, theme, toast ----------
function bindReset() {
  const dlg = $("reset-dialog"), confirmBtn = $("reset-confirm"), err = $("reset-error");
  $("reset-btn").addEventListener("click", () => { err.textContent = ""; dlg.showModal(); });
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
  confirmBtn.addEventListener("click", async () => {
    confirmBtn.disabled = true;
    confirmBtn.textContent = "Resetting";
    err.textContent = "";
    try {
      const res = await fetch("/api/reset", { method: "POST", headers: { "X-MHF-Action": "reset" } });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.error || "The server refused (HTTP " + res.status + ").");
      ui.viewChosen = false; ui.tabChosen = false; ui.lastPrices = {}; hero.key = null;
      onState(body);
      dlg.close();
      toast("Fund reset. Starting fresh with " + money(body.account && body.account.starting_capital, { dp: 0 }) + " of paper money.");
    } catch (e) {
      err.textContent = "Reset failed: " + (e && e.message ? e.message : "could not reach the fund") + " Your fund is unchanged.";
    } finally {
      confirmBtn.disabled = false;
      confirmBtn.textContent = "Reset fund";
    }
  });
}
let toastTimer = null;
function toast(text) {
  const el = $("toast");
  el.textContent = text;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 4000);
}
function themeChanged() {
  refreshIcons();
  if (hero.scene) { hero.scene.setTheme(sceneTheme()); layoutHero(); }
}
function bindTheme() {
  const btn = $("theme-btn"), order = ["auto", "light", "dark"];
  const current = () => document.documentElement.dataset.theme || "auto";
  const label = () => btn.setAttribute("aria-label", "Theme: " + (current() === "auto" ? "automatic" : current()) + ". Switch theme");
  label();
  btn.addEventListener("click", () => {
    const next = order[(order.indexOf(current()) + 1) % order.length];
    if (next === "auto") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = next;
    try { localStorage.setItem("mhf-theme", next); } catch (e) { /* private mode */ }
    label();
    btn.title = "Theme: " + next;
    themeChanged();
  });
  lightQuery.addEventListener("change", themeChanged);
  motionQuery.addEventListener("change", () => {
    reduced = motionQuery.matches;
    document.querySelectorAll("img[data-icon]").forEach(applyIcon);
    if (reduced) { stopAnim(); if (hero.pts.length) { hero.pos = hero.pts.length - 1; display(heroTarget()); } }
  });
}

watchIcons(document);
// market coins hold a steady face still and spin only while their card is hovered
function hoverIcons(card, on) { card.querySelectorAll("img[data-hover]").forEach((img) => { img._hover = on; applyIcon(img); }); }
$("markets").addEventListener("pointerover", (e) => { const c = e.target.closest(".mkt"); if (c) hoverIcons(c, true); });
$("markets").addEventListener("pointerout", (e) => { const c = e.target.closest(".mkt"); if (c && !c.contains(e.relatedTarget)) hoverIcons(c, false); });
$("markets").addEventListener("focusin", (e) => { const c = e.target.closest(".mkt"); if (c) hoverIcons(c, true); });
$("markets").addEventListener("focusout", (e) => { const c = e.target.closest(".mkt"); if (c) hoverIcons(c, false); });
bindHero();
bindStrategies();
bindMarkets();
bindActivity();
$("hu-png").addEventListener("click", savePicture);
if (STATIC) $("lab").hidden = true;  // the lab needs the running fund
else bindLab();
if (STATIC) {
  $("hu-svg").setAttribute("href", "share-card.svg");
  // nothing on a published record can be changed: no reset, and the CSV is a file beside the page
  $("reset-btn").hidden = true;
  $("ledger-note").hidden = false;
  document.querySelectorAll('a[href="/api/export.csv"]').forEach((a) => a.setAttribute("href", "trades.csv"));
} else {
  bindReset();
}
bindTheme();
bindHeader();
setInterval(updateClock, 1000);
connect();
initScene();
