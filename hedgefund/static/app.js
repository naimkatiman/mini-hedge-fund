// Mini Hedge Fund dashboard: state, rendering and connection. The main chart (fund against buy-and-hold) is drawn
// by chart.js as plain SVG. Every number on the page comes from the state JSON; nothing is estimated here.
"use strict";

import { drawChart } from "./chart.js";

const POLL_MS = 10000;
/** A published track record (``--export``): a static copy of the page that reads state.json, refreshed hourly. */
const STATIC = document.documentElement.dataset.static === "1";
const STATIC_POLL_MS = 5 * 60 * 1000;
const DAY_S = 86400;
// before this, the live comparison mostly measures entry fees: a day for 15-minute robots, a month for daily ones
const liveMinDays = (d) => ((d.strategies || []).some((s) => s.timeframe >= DAY_S) ? 30 : 1);
const ROWS = 8;
const MINUS = "\u2212";
const $ = (id) => document.getElementById(id);

const motionQuery = matchMedia("(prefers-reduced-motion: reduce)");
const phoneQuery = matchMedia("(max-width: 700px)");
let reduced = motionQuery.matches;

const ui = {
  data: null, view: "replay", viewChosen: false, conn: "connecting", tab: null, tabChosen: false, logKind: null, showAll: false,
  lastPrices: {},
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
  const d = dir === "flat" ? "M2 6h8" : dir === "up" ? "M3 9l6-6M4.2 3H9v4.8" : "M3 3l6 6M9 4.2V9H4.2";
  return '<svg class="arw" viewBox="0 0 12 12" aria-hidden="true"><path d="' + d + '"/></svg>';
}
/** A signed figure with its arrow, in the gain or loss colour. */
function delta(v, text, dp) {
  if (!isNum(v)) return "\u2013";
  const dir = direction(v, dp == null ? 2 : dp);
  return '<span class="dl ' + dir + '">' + arrow(dir) + esc(text) + "</span>";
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
const agoWords = (iso) => { const a = ago(iso); return a === "now" ? "just now" : a + " ago"; };
const agoTag = (iso) => '<time datetime="' + esc(iso) + '" data-ago="' + esc(iso) + '" title="' + esc(fullTime(iso)) + '">' + esc(agoWords(iso)) + "</time>";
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
const youngWords = (d) => (liveMinDays(d) > 1 ? "a month" : "a day");
function sameDay(a, b) { const x = new Date(a), y = new Date(b); return x.getFullYear() === y.getFullYear() && x.getMonth() === y.getMonth() && x.getDate() === y.getDate(); }
/** "since 06:52" today, "since Dec 18" on an older fund. */
function sinceWords(iso) {
  const t = toMs(iso);
  if (t == null) return "";
  return "since " + (sameDay(t, Date.now()) ? clockFmt.format(t) : dateFmt.format(t));
}
const strategies = () => (ui.data && ui.data.strategies) || [];
/** Plain names on the page; the engine's names (and their jargon) live behind Details. */
const STRAT_NAMES = { trend: "Trend follower", meanrev: "Dip buyer", trend1d: "Trend follower", breakout1d: "Breakout buyer" };
/** The second robot's trades sit on the lower half of the timeline. */
const isLow = (id) => id === "meanrev" || id === "breakout1d";
const plainName = (s) => STRAT_NAMES[s.id] || s.name || s.id;
const coinName = (sym) => (sym === "GOLD" ? "Gold" : sym);
function setHtml(el, html) { if (el && el._h !== html) { el.innerHTML = html; el._h = html; return true; } return false; }
function setText(el, text) { if (el && el.textContent !== text) el.textContent = text; }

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
  setText($("mode-label"), info.label);
  chip.title = d && d.status
    ? (d.mode === "demo" ? "Demo: synthetic prices generated on this machine. " : "") + (d.status.message || "") + ". Paper money: no real money is ever used."
    : "Connecting to the fund";
  $("conn").hidden = !(ui.conn === "reconnecting" || ui.conn === "polling");
  updateClock();
}
function updateClock() {
  document.querySelectorAll("time[data-ago]").forEach((el) => setText(el, agoWords(el.dataset.ago)));
  renderFresh();
}
/** When the prices were last checked, beside the answer: amber once a live feed has gone quiet for over 2 minutes. */
function renderFresh() {
  const el = $("fresh"), st = ui.data && ui.data.status;
  if (!st) { el.hidden = true; return; }
  const demo = ui.data.mode === "demo", down = st.state === "error" || ui.conn === "offline", last = (st.state === "error" && st.last_good_update) || st.last_update || st.last_good_update;
  const age = last ? Date.now() - (toMs(last) || 0) : null;
  // a published record is refreshed by its scheduler, not every minute
  const late = age != null && age > (STATIC ? 3 * 3600e3 : Math.max(120e3, 2 * (st.poll_seconds || 60) * 1000));
  const a = last ? ago(last) : null, n = until(st.next_update);
  const words = (demo ? "Demo: synthetic prices" : STATIC ? "Published record" : down ? "Prices paused" : "Live prices") + (a ? (down ? ", last good update " : ", updated ") + (a === "now" ? "just now" : a + " ago") : ", no update yet") + (n && !late && !down ? ", next in " + n : "");
  el.hidden = false;
  el.className = "fresh num" + (late || down ? " late" : "");
  setText(el, words + (late && !down ? ". No fresh update." : ""));
  el.title = last ? "Prices updated " + fullTime(last) : "";
}
function sentence(text) { text = String(text || "").trim(); return text && !/[.!?]$/.test(text) ? text + "." : text; }
const BANNER_SVG = {
  info: '<path d="M10 9v5M10 6v.5"/><circle cx="10" cy="10" r="7.5"/>',
  warn: '<path d="M10 3L18 17H2zM10 8v4.5M10 14.5v.5"/>',
  err: '<path d="M7 7l6 6M13 7l-6 6"/><circle cx="10" cy="10" r="7.5"/>',
};
function renderBanners() {
  const d = ui.data;
  const out = [];
  const add = (cls, title, body) => out.push('<div class="banner ' + cls + '">' + '<svg viewBox="0 0 20 20" aria-hidden="true">' + BANNER_SVG[cls] + '</svg>' + "<div><strong>" + esc(title) + "</strong> " + esc(body) + "</div></div>");
  if (STATIC && d && d.account) {
    const since = new Date(toMs(d.account.inception)).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
    if (d.mode === "demo") add("info", "A saved demo.", "Made-up prices, saved on " + since + ", and nothing here updates. Paper money only: nothing here is advice. Run your own copy on real prices with one command.");
    else add("info", "A public track record.", "This paper fund has traded on its own since " + since +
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
  setHtml($("banners"), html);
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
function bigNumber(gap) {
  const dir = direction(gap, 2);
  return '<span class="sgn">' + (dir === "up" ? "+" : dir === "down" ? MINUS : "") + '</span><span class="val">' + esc(fmtNum(Math.abs(gap), 2, 2)) + '</span><span class="unit">%</span>';
}

// ---------- the answer and its chart: data ----------
// mode: "rest" shows the whole period, "scrub" reads one moment, "play" draws the period from its start
const hero = { pts: [], base: null, key: null, pos: 0, mode: "rest", raf: 0, solo: null, chips: [], geo: null };
const liveCount = (d) => (d.equity_curve || []).length;
const replayReady = (d) => !!d.backtest && (d.backtest.equity_curve || []).length >= 2;
function chooseDefaultView() {
  if (ui.viewChosen || !ui.data) return;
  // the chart shows what the verdict is based on: the replay until the live fund is old enough (liveMinDays)
  ui.view = liveIsMeaningful(ui.data) || (!replayReady(ui.data) && liveCount(ui.data) >= 2) || !replayReady(ui.data) ? "live" : "replay";
}
function seriesFor(view) {
  const d = ui.data;
  const raw = view === "live" ? d.equity_curve : d.backtest && d.backtest.equity_curve;
  const pts = (raw || []).map((p) => ({ t: toMs(p.t), f: p.equity, h: isNum(p.benchmark) ? p.benchmark : null }))
    .filter((p) => p.t != null && isNum(p.f)).sort((a, b) => a.t - b.t);
  const a = d.account || {};
  const base = view === "live" && isNum(a.starting_capital) ? a.starting_capital : (pts[0] ? pts[0].f : null);
  let last = base;
  for (const p of pts) { if (isNum(p.h)) last = p.h; else p.h = last; }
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
/** The recorded point nearest a moment: a reading is always one that was recorded, never a value between two. */
function indexAt(t) {
  const s = hero.pts;
  let a = 0, b = s.length - 1;
  while (b - a > 1) { const m = (a + b) >> 1; if (s[m].t <= t) a = m; else b = m; }
  return t - s[a].t <= s[b].t - t ? a : b;
}
const soloRobot = () => hero.chips.find((c) => c.s.id === hero.solo && isNum(c.ret)) || null;
const pctOf = (v) => (v / hero.base - 1) * 100;
const daily = () => ui.view === "replay" && (ui.data.backtest || {}).timeframe === "1d";
const longDate = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });
const momentWords = (t) => (daily() ? longDate : fullFmt).format(t);

// ---------- the answer and its chart: drawing ----------
function renderHero() {
  const d = ui.data;
  renderControls();
  const { pts, base } = seriesFor(ui.view);
  hero.chips = strategyResults(ui.view);
  if (hero.solo && !soloRobot()) hero.solo = null;
  const ready = pts.length >= 2 && isNum(base);
  $("stage").classList.toggle("waiting", !ready);
  $("chart-empty").hidden = ready;
  $("chart-svg").style.display = ready ? "" : "none";
  $("play").disabled = !ready;
  if (!ready) {
    stopPlay();
    hero.pts = []; hero.key = null; hero.geo = null; hero.mode = "rest";
    const outage = d.status && d.status.state === "error";
    const words = outage ? "Waiting for prices" : ui.view === "live" ? "Live history starts now" : "Replaying past prices";
    $("hero").className = "hero flat waiting";
    setText($("ov-h"), ui.view === "live" ? "Live paper fund against buy & hold" : "Fund against buy & hold");
    setHtml($("h-num"), '<span class="wait">' + words + "</span>");
    setHtml($("h-verb"), ""); setText($("h-say"), ""); setHtml($("h-usd"), ""); setHtml($("chart-key"), ""); setText($("h-note"), "");
    const why = outage ? "No prices yet, so the replay cannot run." : ui.view === "live" ? "The chart starts with the next price check." : "Replaying " + dataWord(d) + " past prices.";
    setText($("verdict-sr"), why);
    setText($("chart-empty"), why);
    $("readout").hidden = true;
    renderChips();
    renderPairs(false);
    setHtml($("mini-verdict"), ""); $("mini-verdict").hidden = true;
    return;
  }
  const last = pts[pts.length - 1];
  const key = ui.view + "|" + pts.length + "|" + pts[0].t + "|" + last.t + ":" + last.f + ":" + last.h + "|" + base;
  if (key !== hero.key) {
    const wasAt = hero.mode === "scrub" && hero.pts.length ? hero.pts[hero.pos].t : null;
    if (hero.mode === "play") stopPlay();
    hero.key = key; hero.pts = pts; hero.base = base;
    hero.pos = wasAt == null ? pts.length - 1 : indexAt(wasAt);
  }
  const fr = pctOf(last.f), hr = pctOf(last.h);
  setText($("verdict-sr"), verdictSentence(d, ui.view, fr, hr));
  setText($("chart-summary"), (ui.view === "live" ? "Live paper fund" : "Replay") + ": fund " + money(last.f) + " (" + signedPct(fr) + "), buy and hold " + money(last.h) + " (" + signedPct(hr) + ").");
  renderChips();
  renderAnswer();
  renderMini();
  renderPairs(true);
  drawMain();
}
/** Which result the headline is about: the replay and the live fund can point in opposite directions. */
const questionWords = (solo) => (ui.view === "live" ? (solo ? "Live, " + plainName(solo.s) : "Live paper fund") : replayTag() + ", " + (solo ? plainName(solo.s) : "fund")) + " against buy & hold";
const replayTag = () => (replayReady(ui.data) ? replaySpan(ui.data.backtest).replace(/ (\w+?)s?$/, "-$1") + " replay" : "Replay");
/** The headline: the whole period's result, for the fund or for one robot on its own. */
function renderAnswer() {
  const d = ui.data, last = hero.pts[hero.pts.length - 1], solo = soloRobot(), live = ui.view === "live";
  const value = solo ? hero.base * (1 + solo.ret / 100) : last.f;
  const gap = gapPct(value, last.h), cls = direction(gap, 2);
  $("hero").className = "hero " + cls;
  setText($("ov-h"), questionWords(solo));
  setHtml($("h-num"), bigNumber(gap));
  setHtml($("h-verb"), arrow(cls) + "<span>" + VERB_WORDS[cls] + "</span>" + "");
  // the figure is one value divided by the other, not one return minus the other: say so in money
  const who = solo ? plainName(solo.s) + " alone" : "The fund", more = cls === "up" ? "more" : "less";
  setText($("h-say"), who + (live ? (solo ? " would have " : " has ") : solo ? " would have ended with " : " ended with ") + (cls === "flat" ? "as much money as holding." : fmtNum(Math.abs(gap), 2, 2) + "% " + more + " money than holding.") +
    (live && !liveIsMeaningful(d) ? " Too early to tell: under " + youngWords(d) + " old, so this mostly measures entry fees." : ""));
  setHtml($("chart-key"), "<span>Return</span>" + '<span class="f"><i class="sw"></i>' + esc(solo ? plainName(solo.s) : "Fund") + '</span><span><i class="sw"></i>Buy &amp; hold</span><b class="' + cls + '">' + (cls === "flat" ? "Level" : "Gap " + esc(money(value - last.h, { sign: true, dp: 0 }))) + "</b>");
  const bt = d.backtest || {};
  const fall = live ? (solo ? null : (d.account || {}).max_drawdown_pct) : solo ? (solo.r || {}).max_drawdown_pct : (bt.account || {}).max_drawdown_pct;
  const holdFall = live ? null : bt.benchmark_max_drawdown_pct;
  const fallCell = (v) => '<td role="cell">' + (isNum(v) ? esc(signedPct(v)) : '<span title="Not recorded for the live fund">\u2013</span>') + "</td>";
  const row = (cls, name, v, f) => '<tr role="row" class="' + cls + '"><th scope="row" role="rowheader"><i class="sw" aria-hidden="true"></i>' + esc(name) + '</th><td role="cell">' + esc(money(v, { dp: 0 })) + '</td><td role="cell">' + delta(pctOf(v), signedPct(pctOf(v))) + "</td>" + fallCell(f) + "</tr>";
  setHtml($("h-usd"), '<table class="t sum num" role="table" aria-label="Fund and buy and hold over the period"><thead role="rowgroup"><tr role="row"><td role="cell"></td><th scope="col" role="columnheader">' + (live ? "Value now" : "Ends at") + '</th><th scope="col" role="columnheader">Return</th><th scope="col" role="columnheader">Worst fall</th></tr></thead><tbody role="rowgroup">' +
    row("f", solo ? plainName(solo.s) : "Fund", value, fall) + row("h", "Buy & hold", last.h, holdFall) + "</tbody></table>");
  setText($("h-note"), live
    ? "Live paper fund " + sinceWords(new Date(hero.pts[0].t).toISOString()) + ", fees and slippage included."
    : dataWord(d).replace(/^./, (c) => c.toUpperCase()) + " prices, " + longDate.format(hero.pts[0].t) + " to " + longDate.format(last.t) + ", from " + money(hero.base, { dp: 0 }) + ". Fees and slippage included.");
}
function drawMain() {
  const box = $("chart"), w = Math.floor(box.clientWidth), h = Math.floor(box.clientHeight);
  if (!hero.pts.length || w < 40 || h < 40) return;
  const last = hero.pts[hero.pts.length - 1], solo = soloRobot();
  const value = solo ? hero.base * (1 + solo.ret / 100) : last.f;
  const gap = value - last.h, cls = direction(gapPct(value, last.h), 2);
  const sig = [hero.key, w, h, hero.solo, solo && solo.ret].join("|");
  if (sig !== hero.sig) {
    hero.sig = sig;
    hero.geo = drawChart($("chart-svg"), {
      pts: hero.pts, base: hero.base, width: w, height: h, ticks: tickTimes, esc, pct: signedPct, solo: solo ? { ret: solo.ret } : null,
      axisTitle: "Return since the start, %",
      end: { name: solo ? plainName(solo.s) : "Fund", value: signedPct(pctOf(value)), holdName: "Buy & hold", holdValue: signedPct(pctOf(last.h)),
        gapText: cls === "flat" ? "Level" : "Gap " + money(gap, { sign: true, dp: 0 }), gapCls: cls },
    });
  }
  setText($("chart-hint"), solo ? "Only the end result of a robot on its own is recorded, so it is marked at the right edge without a line. The faint line is the whole fund." : "Point, drag or use the arrow keys to read any day.");
  showMoment();
}
/** Paint the current mode: at rest the whole period, else the crosshair and its reading. */
function showMoment() {
  const g = hero.geo;
  if (!g) return;
  const v = hero.pts[hero.pos], rest = hero.mode === "rest", box = $("chart"), out = $("readout");
  box.dataset.mode = hero.mode;
  if (rest) { g.reset(); out.hidden = true; } else {
    const x = g.moveTo(v, hero.mode === "play");
    const gap = gapPct(v.f, v.h);
    const line = (cls, name, val) => '<span class="' + cls + '"><i class="sw"></i>' + name + "</span><b>" + esc(money(val, { dp: 0 })) + "</b><b>" + esc(signedPct(pctOf(val))) + "</b>";
    setHtml(out, '<span class="d">' + esc(momentWords(v.t)) + "</span>" + line("f", "Fund", v.f) + line("h", "Hold", v.h) + "<span>Gap</span><b>" + esc(money(v.f - v.h, { sign: true, dp: 0 })) + "</b>" + delta(gap, signedPct(gap)));
    out.hidden = false;
    const w = out.offsetWidth, right = x + 14 + w <= g.x1 + 4 || x - 14 - w < 0;
    out.style.transform = "translate(" + Math.max(0, Math.min(box.clientWidth - w, right ? x + 14 : x - 14 - w)).toFixed(0) + "px," + (g.y0 + 4) + "px)";
  }
  const pct = String(Math.round(((v.t - hero.pts[0].t) / (hero.pts[hero.pts.length - 1].t - hero.pts[0].t || 1)) * 100));
  box.setAttribute("aria-valuenow", pct);
  box.setAttribute("aria-valuetext", momentWords(v.t) + ": fund " + signedPct(gapPct(v.f, v.h)) + " against buy and hold");
  updatePlayhead();
}
function renderMini() {
  const end = hero.pts[hero.pts.length - 1];
  const gap = gapPct(end.f, end.h), cls = direction(gap, 2);
  setHtml($("mini-verdict"), "<b>" + arrow(cls) + esc(signedNum(gap, 2)) + "%</b><span>vs hold, " + (ui.view === "live" ? "live" : "replay") + "</span>");
}
function renderControls() {
  const d = ui.data, live = $("view-live"), rep = $("view-replay"), span = replaySpan(d.backtest);
  live.disabled = liveCount(d) < 2;
  live.title = liveCount(d) < 2 ? "The live paper fund's history starts with the next update" : "The live paper fund since it started" + (liveIsMeaningful(d) ? "" : " (under " + youngWords(d) + " old: mostly entry fees so far)");
  rep.disabled = !replayReady(d);
  const tag = replayTag();
  setText($("act-replay"), tag);
  setText(rep, tag);
  $("act-replay").title = "Trades from the replay of the last " + span;
  rep.title = "The last " + span + " of " + dataWord(d) + " prices, replayed with the same code, fees and slippage";
  live.setAttribute("aria-pressed", String(ui.view === "live"));
  rep.setAttribute("aria-pressed", String(ui.view === "replay"));
}
/** What the chart compares with holding: the whole fund, or one robot on its own. */
function renderChips() {
  const btn = (id, name, vs, title) => '<button type="button" data-sid="' + esc(id) + '" aria-pressed="' + String((hero.solo || "") === id) + '" title="' + esc(title) + '"' + (id && !isNum(vs) ? " disabled" : "") + ">" + esc(name) +
    (isNum(vs) ? ' <span class="num ' + direction(vs, 2) + '">' + esc(signedPct(vs)) + "</span>" : "") + "</button>";
  const focus = document.activeElement && document.activeElement.closest("#chips button");
  const sid = focus && focus.dataset.sid;
  const changed = setHtml($("chips"), btn("", "Whole fund", hero.pts.length ? gapPct(hero.pts[hero.pts.length - 1].f, hero.pts[hero.pts.length - 1].h) : null, "Both robots together, as the fund runs them") + hero.chips.map((c) =>
    btn(c.s.id, plainName(c.s), c.vs, plainName(c.s) + " on its own, whole period: " + (isNum(c.ret) ? signedPct(c.ret) + " vs buy-and-hold " + signedPct(c.holdRet) : "no result yet"))).join(""));
  if (changed && focus) { const b = [...$("chips").children].find((x) => x.dataset.sid === sid); if (b) b.focus(); }
}

// ---------- the chart: direct handling ----------
function stopPlay() { cancelAnimationFrame(hero.raf); hero.raf = 0; playLabel(false); }
function playLabel(on) { $("play").querySelector("path").setAttribute("d", on ? "M4 4h8v8H4z" : "M4.5 2.8v10.4L13 8z"); setText($("play").querySelector("span"), on ? "Stop" : "Play from the start"); $("play").setAttribute("aria-pressed", String(on)); }
function play() {
  if (hero.mode === "play") { release(); return; }
  if (!hero.pts.length) return;
  if (hero.solo) setSolo(null);
  if (reduced) { toast("Motion is reduced on this device. Drag across the chart or use the arrow keys instead."); return; }
  hero.mode = "play"; playLabel(true);
  const n = hero.pts.length - 1, t0 = performance.now(), ms = 4000;
  const step = (now) => {
    if (hero.mode !== "play") return;
    const k = Math.min(1, Math.max(0, now - t0) / ms);
    hero.pos = Math.round(k * n);
    showMoment();
    if (k < 1) hero.raf = requestAnimationFrame(step); else release();
  };
  hero.raf = requestAnimationFrame(step);
}
/** Read one recorded point; used by the pointer, the keys and the trades timeline. */
function readAt(index) {
  if (!hero.pts.length) return;
  if (hero.mode === "play") stopPlay();
  hero.mode = "scrub";
  hero.pos = Math.max(0, Math.min(hero.pts.length - 1, index));
  showMoment();
}
function release() {
  stopPlay();
  if (hero.mode === "rest") return;
  hero.mode = "rest"; hero.pos = Math.max(0, hero.pts.length - 1);
  if (hero.pts.length) showMoment();
}
function setSolo(id) {
  release();
  pairs.open = false; renderPairs(true);
  hero.solo = id || null;
  renderChips();
  if (hero.pts.length) { renderAnswer(); drawMain(); }
}
function setView(view) {
  if (ui.view === view) return;
  release();
  ui.view = view; ui.viewChosen = true; hero.solo = null; hero.key = null;
  renderHero();
}
function bindHero() {
  const box = $("chart");
  let grab = null;
  const read = (e) => {
    if (!hero.geo) return;
    const g = hero.geo, x = e.clientX - box.getBoundingClientRect().left;
    const t0 = hero.pts[0].t, t1 = hero.pts[hero.pts.length - 1].t;
    readAt(indexAt(t0 + Math.max(0, Math.min(1, (x - g.x0) / (g.x1 - g.x0))) * (t1 - t0)));
  };
  box.addEventListener("pointerdown", (e) => { if (e.button) return; grab = e.pointerId; try { box.setPointerCapture(grab); } catch (err) { /* gone */ } read(e); });
  box.addEventListener("pointermove", (e) => { if (grab === e.pointerId || (e.pointerType === "mouse" && !e.buttons && hero.mode !== "play")) read(e); });
  const drop = (e) => { if (grab === e.pointerId) { grab = null; if (e.pointerType !== "mouse") release(); } };
  box.addEventListener("pointerup", drop);
  box.addEventListener("pointercancel", drop);
  box.addEventListener("pointerleave", (e) => { if (grab == null && e.pointerType === "mouse" && hero.mode === "scrub") release(); });
  box.addEventListener("keydown", (e) => {
    const n = hero.pts.length - 1, big = Math.max(1, Math.round(n / 20));
    if (n < 1) return;
    if (e.key === "Escape") { release(); return; }
    const next = { ArrowLeft: hero.pos - 1, ArrowRight: hero.pos + 1, ArrowDown: hero.pos - 1, ArrowUp: hero.pos + 1, PageUp: hero.pos + big, PageDown: hero.pos - big, Home: 0, End: n }[e.key];
    if (next == null) return;
    e.preventDefault();
    readAt(next);
    const v = hero.pts[hero.pos];
    setText($("chart-live"), momentWords(v.t) + ": fund " + money(v.f) + ", buy and hold " + money(v.h));
  });
  box.addEventListener("blur", () => { if (hero.mode === "scrub") release(); });
  $("play").addEventListener("click", play);
  $("live-show").addEventListener("click", () => { setView("live"); $("stage").scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" }); });
  $("view-live").addEventListener("click", () => setView("live"));
  $("view-replay").addEventListener("click", () => setView("replay"));
  $("chips").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (b && !b.disabled) setSolo(hero.solo === b.dataset.sid ? null : b.dataset.sid);
  });
  let pending = 0;
  new ResizeObserver(() => { if (!pending) pending = requestAnimationFrame(() => { pending = 0; drawMain(); }); }).observe(box);
}
/** Date labels: whole days on a week, round hours on a day. */
function tickTimes(t0, t1, max) {
  const H = 3600e3, span = t1 - t0;
  const steps = [H / 12, H / 6, H / 4, H / 2, H, 2 * H, 3 * H, 6 * H, 12 * H, 24 * H, 48 * H, 72 * H, 120 * H, 168 * H, 336 * H, 728 * H, 1456 * H, 2184 * H, 2912 * H, 4368 * H, 8736 * H];
  const off = new Date(t0).getTimezoneOffset() * 60e3;
  const pad = span * 0.04;
  const list = (step) => { const out = []; for (let t = Math.ceil((t0 + pad - off) / step) * step + off; t <= t1 - pad; t += step) out.push(t); return out; };
  let step = steps.find((s) => list(s).length <= max) || steps[steps.length - 1];
  // fewer than three dates do not make an axis: take the next finer step while it still nearly fits
  if (max >= 3 && list(step).length < 3) step = steps.slice().reverse().find((s) => list(s).length >= 3 && list(s).length <= max + 2) || step;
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

// ---------- any two dates: the same comparison as a surface, one step away from the chart ----------
const pairs = { open: false, view: null, model: null, key: null, i: 0, j: 1 };
async function togglePairs() {
  pairs.open = !pairs.open;
  if (pairs.open && !pairs.view) {
    try {
      const mod = await import("./surface.js");
      pairs.view = mod.createSurface($("pairs-canvas"), { font: "Barlow, 'Segoe UI', sans-serif", pct: signedPct, month: pairDate, onPick: (i, j) => setPair(i, j), onView: pairsMode });
    } catch (err) { pairs.open = false; toast("Couldn't load the map. The chart still has every figure."); }
  }
  if (pairs.open) { release(); hero.solo = null; }
  renderHero();
}
const pairDate = (t) => (hero.pts[hero.pts.length - 1].t - hero.pts[0].t > 300 * 864e5 ? monthFmt : dateFmt).format(t);
function renderPairs(ready) {
  const can = ready && hero.pts.length >= 12, btn = $("pairs-btn"), open = pairs.open && can && !!pairs.view;
  btn.disabled = !can;
  btn.title = can ? "" : "Needs at least 12 recorded values";
  btn.setAttribute("aria-expanded", String(open));
  setText(btn.querySelector("span"), open ? "Back to the chart" : "Any two dates");
  $("pairs").hidden = !open;
  $("stage").classList.toggle("in-3d", open);
  if (!open) return;
  if (pairs.key !== hero.key) {
    const n0 = pairs.model ? pairs.model.dates.length : 0, sameView = pairs.key && pairs.key.split("|")[0] === ui.view;
    pairs.key = hero.key; pairs.model = pairs.view.setData(hero.pts, hero.base);
    const n = pairs.model.dates.length, m = pairs.model;
    $("pairs-from").max = n - 2; $("pairs-to").max = n - 1;
    setText($("pairs-sum"), "The fund did better than holding in " + fmtNum(m.ahead, 0, 0) + " of " + fmtNum(m.pairs, 0, 0) + " pairs of dates (" + fmtNum((m.ahead / m.pairs) * 100, 0, 0) + "%), from " + n + " dates spread evenly over the period.");
    let lo = 0, hi = 0;
    for (const row of m.gap) for (const z of row) { lo = Math.min(lo, z); hi = Math.max(hi, z); }
    setText($("pairs-hi"), hi > 0 ? "up to " + signedPct(hi, 0) : ""); setText($("pairs-lo"), lo < 0 ? "down to " + signedPct(lo, 0) : "");
    if (!sameView || n0 !== n) { pairs.i = 0; pairs.j = n - 1; }
  }
  setPair(pairs.i, pairs.j);
}
function setPair(i, j) {
  const m = pairs.model, a = m.dates[i], b = m.dates[j], gap = m.gap[i][j];
  pairs.i = i; pairs.j = j;
  $("pairs-from").value = i; $("pairs-to").value = j;
  setText($("pairs-from-d"), momentWords(a.t)); setText($("pairs-to-d"), momentWords(b.t));
  $("pairs-from").setAttribute("aria-valuetext", momentWords(a.t)); $("pairs-to").setAttribute("aria-valuetext", momentWords(b.t));
  const f = (b.f / a.f - 1) * 100, h = (b.h / a.h - 1) * 100;
  setHtml($("pairs-out"), '<dl class="num"><dt>Fund</dt><dd>' + delta(f, signedPct(f)) + "</dd><dt>Buy &amp; hold</dt><dd>" + delta(h, signedPct(h)) + "</dd><dt>Fund against hold</dt><dd>" + delta(gap, signedPct(gap)) + "</dd></dl>");
  pairs.view.setPick(i, j);
}
/** Flat map or tilted view: which buttons apply, and what the arrow keys do. */
function pairsMode(flat) {
  setText($("pairs-tilt"), flat ? "Tilt to 3D" : "Flat map");
  document.querySelectorAll("#pairs [data-turn]").forEach((b) => { b.hidden = flat; });
  $("pairs-canvas").setAttribute("aria-label", flat ? "Map of the fund against buy and hold between any two dates. Left and right arrow keys move the first date, up and down the second."
    : "The same map tilted: height is the fund against buy and hold. Arrow keys turn it.");
  setText($("pairs-foot"), (flat ? "Tap a spot to pick two dates, drag to tilt. " : "Height is the gap: green stands on the zero sheet, red hangs under it. Drag to turn. ") +
    "Each value compares two recorded dates of the same run; it is not a fresh start on the first date.");
}
function bindPairs() {
  $("pairs-btn").addEventListener("click", togglePairs);
  $("pairs-from").addEventListener("input", (e) => { const i = +e.target.value; setPair(i, Math.max(i + 1, pairs.j)); });
  $("pairs-to").addEventListener("input", (e) => { const j = +e.target.value; setPair(Math.min(j - 1, pairs.i), j); });
  $("pairs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-turn]");
    if (b) pairs.view.turn(+b.dataset.turn, 0);
  });
  $("pairs-tilt").addEventListener("click", () => pairs.view.show(!pairs.view.isFlat()));
  $("pairs-canvas").addEventListener("keydown", (e) => {
    if (pairs.view.isFlat()) {
      const s = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[e.key], n = pairs.model.dates.length;
      if (!s) return;
      e.preventDefault();
      const i = Math.max(0, Math.min(n - 2, pairs.i + s[0])), j = Math.max(1, Math.min(n - 1, pairs.j + s[1]));
      if (i < j) setPair(i, j);
      return;
    }
    const t = { ArrowLeft: [-5, 0], ArrowRight: [5, 0], ArrowUp: [0, 5], ArrowDown: [0, -5] }[e.key];
    if (t) { e.preventDefault(); pairs.view.turn(t[0], t[1]); }
  });
  const redraw = () => { if (pairs.open && pairs.view) pairs.view.draw(); };
  new ResizeObserver(redraw).observe($("pairs-canvas"));
  $("theme-btn").addEventListener("click", redraw);
  matchMedia("(prefers-color-scheme: light)").addEventListener("change", redraw);
}

// ---------- the live paper fund: its own numbers, apart from the replay ----------
function renderLive() {
  const d = ui.data, a = d.account || {};
  const note = verdictSentence(d, "live", a.return_pct, a.benchmark_return_pct);
  const known = isNum(a.return_pct) && isNum(a.benchmark_return_pct), cut = note.indexOf("Too early to tell");
  setText($("live-lead"), !known ? "Waiting for the first prices." : cut > 0 ? note.slice(cut) : note);
  setText($("live-note"), known && cut > 0 ? note.slice(0, cut).trim() : "");
  setText($("live-from"), (liveIsMeaningful(d) || !d.backtest ? "The" : "Everything above replays past prices. This is the") + " paper fund trading forward" + (a.inception ? " " + sinceWords(a.inception) : "") + ".");
  $("live-show").disabled = liveCount(d) < 2;
  const fact = (name, value, title) => "<div" + (title ? ' title="' + esc(title) + '"' : "") + "><dt>" + esc(name) + "</dt><dd>" + value + "</dd></div>";
  setHtml($("live-facts"), [
    fact("Value now", esc(money(a.equity))),
    fact("Return", delta(a.return_pct, signedPct(a.return_pct))),
    fact("Buy & hold", delta(a.benchmark_return_pct, signedPct(a.benchmark_return_pct))),
    fact("In the market", isNum(a.exposure_pct) ? esc(fmtNum(a.exposure_pct, 0, 0)) + "%" : "\u2013", "The rest is in cash"),
    fact("Fees paid", esc(money(a.fees_paid))),
    a.split ? fact("Came from", delta(a.split.price_moves, money(a.split.price_moves, { sign: true })) + " prices, " + esc(money(a.split.fees + a.split.slippage, { sign: true })) + " costs",
      "Price moves, then fees plus slippage. Slippage is how much worse each fill was than the quoted price.") : "",
    spreadFact(a.spread),
    fact("Worst fall", esc(signedPct(a.max_drawdown_pct)), "The biggest drop from a high to a later low"),
    vsReplayFact(d.strategies || []),
    fact("Started", esc(a.inception ? fullTime(a.inception) : "\u2013")),
  ].join(""));
}

/** The bid-ask gap measured on each price check, against the slippage charged on every fill. */
const sigPct = (v) => new Intl.NumberFormat("en-US", { maximumSignificantDigits: 2 }).format(v) + "%";
function spreadFact(sp) {
  if (!sp || !sp.markets || !sp.markets.length) return "";
  const worst = sp.markets.find((m) => m.symbol === sp.worst);
  const title = "Half the gap between the best bid and ask on Kraken, which a trade crossing it pays. The median of the newest price checks (up to " + (sp.keep || 500) + "), for the market where it is widest, against the slippage charged on every fill. It is the quoted gap at check times only, not how deep the market is.";
  const wrap = (value) => "<div title=\"" + esc(title) + "\"><dt>Bid-ask gap</dt><dd>" + value + "</dd></div>";
  if (sp.verdict === "too_early" || !worst) {
    const fewest = Math.min(...sp.markets.map((m) => m.checks));
    return wrap("Measuring (" + esc(String(fewest)) + " of " + esc(String(sp.min_checks || 3)) + " checks)");
  }
  const text = esc(sigPct(worst.median_pct)) + (sp.verdict === "covered" ? " vs " : " vs only ") + esc(sigPct(sp.charged_pct)) + " charged";
  return wrap(sp.verdict === "covered" ? text : '<span class="warn">' + text + "</span>");
}

/** One line on whether each robot trades live the way its replay said it would. */
function vsReplayFact(list) {
  const WORDS = { as_expected: "as expected", worse: "worse than expected", better: "better than expected" };
  const rows = list.filter((s) => s.vs_replay && WORDS[s.vs_replay.verdict]);
  if (!list.some((s) => s.vs_replay)) return "";
  const value = rows.length ? rows.map((s) => esc(s.name) + " " + esc(WORDS[s.vs_replay.verdict])).join(", ") : "Too early: after one day";
  return "<div title=\"Each robot's live return against the range its replay expected over the same time, about 19 times in 20\"><dt>Against the replay</dt><dd>" + value + "</dd></div>";
}

// ---------- strategies: the same question for each robot, in one table ----------
/** A robot's closed trades in the period, oldest first. */
function closedTrades(kind, sid) {
  return periodTrades(kind).filter((t) => t.strategy === sid && t.side === "sell" && isNum(t.realized_pnl))
    .slice().sort((a, b) => (toMs(a.time) || 0) - (toMs(b.time) || 0));
}
const PARAM_NAMES = { fast: "Fast EMA", slow: "Slow EMA", atr_period: "ATR period", atr_stop: "Trailing stop (x ATR)", window: "Average window", entry_z: "Buy below z-score", exit_z: "Sell at z-score", stop_pct: "Stop-loss %", high_days: "Buy above the high of (days)", low_days: "Sell below the low of (days)", vol_target: "Full size up to yearly swings of", vol_window: "Swings measured over (days)" };
const PLAIN_HOW = {
  trend: "Buys when a market starts climbing and holds while it keeps going up. Sells when the climb fades.",
  trend1d: "Looks once a day. Buys when a market starts climbing and holds while it keeps going up. Puts in less money when prices swing hard.",
  breakout1d: "Looks once a day. Buys when a market closes at its highest in 55 days and sells at its lowest in 20. Puts in less money when prices swing hard.",
  meanrev: "Buys when a price drops well below its usual level and sells once it bounces back.",
};
const TB_MAX = 36;
/** A return as a bar from zero on a scale shared by every row. */
function returnBar(v, reach, hold) {
  if (!isNum(v)) return "";
  const w = (Math.abs(v) / reach) * 50;
  return '<i class="rb" aria-hidden="true"><i class="' + (hold ? "hold" : direction(v, 2)) + '" style="left:' + (v < 0 ? 50 - w : 50).toFixed(2) + "%;width:" + w.toFixed(2) + '%"></i></i>';
}
/** Closed trades as bars from a zero line, oldest at the left, on one dollar scale for every robot. */
function tradeBars(name, list, reach) {
  const shown = list.slice(-TB_MAX), n = shown.length;
  if (!n) return '<figure class="tb-f"><figcaption>' + esc(name) + '</figcaption><p class="muted">No closed trades yet</p></figure>';
  const a = toMs(shown[0].time), b = toMs(shown[n - 1].time), fmt = b - a > 300 * 864e5 || new Date(a).getFullYear() !== new Date(b).getFullYear() ? longDate : dateFmt;
  const first = fmt.format(a), last = fmt.format(b);
  const wins = shown.filter((t) => t.realized_pnl > 0).length;
  const bars = shown.map((t, i) => {
    const v = t.realized_pnl, h = Math.max(1, (Math.abs(v) / reach) * 50);
    return '<i class="' + direction(v, 2) + '" data-k="' + i + '" style="left:' + ((i / n) * 100).toFixed(2) + "%;width:" + (100 / n).toFixed(2) + "%;top:" + (v >= 0 ? 50 - h : 50).toFixed(1) + "%;height:" + h.toFixed(1) + '%"></i>';
  }).join("");
  return '<figure class="tb-f num"><figcaption>' + esc(name) + " <span>" + (list.length > n ? "latest " + n + " of " + list.length : n) + " closed trades, " + wins + " in profit</span></figcaption>" +
    '<div class="tb-w"><span class="tb-y"><b>' + esc(money(reach, { sign: true, dp: 0 })) + "</b><b>$0</b><b>" + esc(money(-reach, { dp: 0 })) + '</b></span><div class="tb" data-n="' + n + '" role="img" aria-label="' + esc(name + ": " + n + " closed trades from " + first + " to " + last + ", " + wins + " in profit") + '">' + bars + '</div></div><div class="tb-x"><span>' + esc(first) + "</span><span>" + esc(last) + "</span></div></figure>";
}
const DETAILS_SVG = '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 7.2V12M8 4.2v.6"/><circle cx="8" cy="8" r="6.3"/></svg>';
const CHART_SVG = '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 2.5v11h11M5 10l2.6-3 2 1.6L13 4.5"/></svg>';
function renderStrategies() {
  const d = ui.data, box = $("strategies"), bt = d.backtest || {};
  const live = liveIsMeaningful(d), kind = live ? "live" : "replay";
  const rows = strategyResults(kind).map((x) => Object.assign(x, {
    trades: live || !x.r ? x.s.trades : x.r.trades, winRate: live || !x.r ? x.s.win_rate : x.r.win_rate,
    fall: live || !x.r ? null : x.r.max_drawdown_pct, closed: closedTrades(kind, x.s.id),
  }));
  rows.sort((a, b) => (isNum(b.vs) ? b.vs : -Infinity) - (isNum(a.vs) ? a.vs : -Infinity));
  const scored = rows.filter((x) => isNum(x.vs)), behind = scored.filter((x) => x.vs < 0).length;
  const where = kind === "replay" ? " in the replay" : "";
  const all = scored.length === 2 ? "Both robots" : "All " + scored.length + " robots";
  setText($("strat-h"), !scored.length ? "Strategies" : behind === scored.length ? all + " trail buy-and-hold" + where : behind === 0 ? all + " beat buy-and-hold" + where :
    plainName(scored[0].s) + " beats buy-and-hold, " + (scored.length - behind === 1 ? "the rest trail" : behind + " trail"));
  setText($("strat-note"), !rows.length ? "" : !live && !d.backtest ? "Each robot's result appears once the replay has run." : "Each robot as if it had run the whole fund, over the " + (live ? "live paper fund's life" : "last " + replaySpan(d.backtest) + " of " + dataWord(d) + " prices") + ".");
  if (!rows.length) { setHtml(box, '<p class="empty">No strategies yet</p>'); return; }
  const holdRet = rows[0].holdRet, holdFall = live ? null : bt.benchmark_max_drawdown_pct;
  const reach = Math.max(0.5, ...rows.flatMap((x) => [x.ret, x.holdRet]).filter(isNum).map(Math.abs));
  const cell = (label, html, cls) => '<td role="cell"' + (cls ? ' class="' + cls + '"' : "") + ' data-l="' + label + '">' + html + "</td>";
  const pct0 = (v) => (isNum(v) ? esc(fmtNum(v, 0, 0)) + "%" : "\u2013");
  const head = ["Robot", "Against hold", "Return", "Worst fall", "Trades won", "Trades", "Invested now"];
  const html = '<table class="t robots num" role="table" aria-labelledby="strat-h"><thead role="rowgroup"><tr role="row">' + head.map((h) => '<th scope="col" role="columnheader">' + h + "</th>").join("") + '</tr></thead><tbody role="rowgroup">' +
    rows.map(({ s, ret, vs, trades, winRate, fall }) => '<tr role="row"><th scope="row" role="rowheader"><b>' + esc(plainName(s)) + "</b><p>" + esc(PLAIN_HOW[s.id] || s.description || "") + '</p><span class="btns">' +
      '<button type="button" class="link" popovertarget="pop-' + esc(s.id) + '" aria-label="How the ' + esc(plainName(s)) + ' works">' + DETAILS_SVG + "Details</button>" +
      '<button type="button" class="link" data-solo="' + esc(s.id) + '" aria-label="Show ' + esc(plainName(s)) + ' alone on the chart"' + (isNum(ret) ? "" : " disabled") + ">" + CHART_SVG + "Show on chart</button></span></th>" +
      cell("Against hold", isNum(vs) ? delta(vs, signedPct(vs)) : '<small>Waiting for its first signal</small>', "big") +
      cell("Return", (isNum(ret) ? esc(signedPct(ret)) : "\u2013") + returnBar(ret, reach), "ret") +
      cell("Worst fall", isNum(fall) ? esc(signedPct(fall)) : "\u2013") + cell("Trades won", pct0(winRate)) + cell("Trades", isNum(trades) ? esc(fmtNum(trades, 0, 0)) : "\u2013") +
      cell("Invested now", isNum(s.exposure_pct) && s.exposure_pct >= 0.5 ? pct0(s.exposure_pct) : "In cash") + "</tr>").join("") +
    '<tr role="row" class="bench"><th scope="row" role="rowheader"><b>Buy &amp; hold</b><p>Equal money in every market on day one, never touched.</p></th>' + cell("Against hold", "\u2013", "big") +
    cell("Return", (isNum(holdRet) ? esc(signedPct(holdRet)) : "\u2013") + returnBar(holdRet, reach, true), "ret") + cell("Worst fall", isNum(holdFall) ? esc(signedPct(holdFall)) : "\u2013") + cell("Trades won", "\u2013") + cell("Trades", "\u2013") + cell("Invested now", "100%") + "</tr></tbody></table>" +
    '<div class="tbs">' + (() => {
      const top = Math.max(1, ...rows.flatMap((x) => x.closed.slice(-TB_MAX).map((t) => Math.abs(t.realized_pnl))));
      return rows.map((x) => tradeBars(plainName(x.s), x.closed, top).replace('class="tb"', 'class="tb" data-sid="' + esc(x.s.id) + '"')).join("");
    })() + "</div>" + (kind === "replay" && bt.account && bt.account.trades > periodTrades(kind).length ? '<p class="foot">Closed trades among the latest ' + periodTrades(kind).length + " of " + bt.account.trades + " replay trades.</p>" : "");
  ui.stratClosed = Object.fromEntries(rows.map((x) => [x.s.id, x.closed.slice(-TB_MAX)]));
  if (!box._pops) { box.innerHTML = '<div class="tab-in"></div><div class="pops"></div>'; box._h = null; box._pops = true; }
  const focus = document.activeElement && document.activeElement.closest("#strategies .btns button");
  const target = (b) => b.dataset.solo || b.getAttribute("popovertarget");
  const changed = setHtml(box.firstChild, html); // the popovers live beside the table, so an open one survives an update
  if (changed && focus) { const b = [...box.querySelectorAll(".btns button")].find((x) => target(x) === target(focus)); if (b) b.focus({ preventScroll: true }); }
  const ids = rows.map((x) => x.s.id).sort().join(",");
  const pops = box.lastChild;
  if (pops._ids !== ids) { pops.innerHTML = rows.map(({ s }) => '<div class="pop" popover id="pop-' + esc(s.id) + '"></div>').join(""); pops._ids = ids; }
  rows.forEach(({ s, r }) => {
    const params = s.params || {};
    setHtml(document.getElementById("pop-" + s.id), "<h3>" + esc(plainName(s)) + " <small>(" + esc(s.name) + ")</small></h3><p>" + esc(PLAIN_HOW[s.id] || s.description || "") + '</p><dl class="num">' +
      Object.keys(params).map((k) => "<dt>" + esc(PARAM_NAMES[k] || k.replace(/_/g, " ")) + "</dt><dd>" + esc(params[k]) + "</dd>").join("") +
      "<dt>Sleeve</dt><dd>" + esc(money(s.allocation, { dp: 0 })) + " start, " + esc(money(s.equity)) + " now</dd>" +
      "<dt>Live return</dt><dd>" + esc(signedPct(s.return_pct)) + "</dd>" +
      (r ? "<dt>Replay return</dt><dd>" + esc(signedPct(r.return_pct)) + "</dd>" : "") +
      (r && isNum(r.max_drawdown_pct) ? "<dt>Replay max drawdown</dt><dd>" + esc(signedPct(r.max_drawdown_pct)) + "</dd>" : "") +
      "<dt>Live trades</dt><dd>" + esc(String(s.trades || 0)) + (isNum(s.closed_trades) ? " (" + s.closed_trades + " closed)" : "") + "</dd></dl>" +
      "<p>" + esc(s.description || "") + " Long or flat only. Fees and slippage included.</p>" +
      '<button type="button" class="btn" popovertarget="pop-' + esc(s.id) + '" popovertargetaction="hide">Close</button>');
  });
}
/** Point at a closed trade to read it; "Show on chart" puts one robot alone against holding on the main chart. */
function bindStrategies() {
  const box = $("strategies");
  const clear = (tb) => { tb.querySelectorAll(".on, .tb-flag").forEach((x) => (x.className === "tb-flag num" ? x.remove() : x.classList.remove("on"))); };
  const pick = (e) => {
    const tb = e.target.closest && e.target.closest(".tb");
    if (!tb) return;
    const list = (ui.stratClosed || {})[tb.dataset.sid] || [], n = +tb.dataset.n, r = tb.getBoundingClientRect();
    const k = Math.max(0, Math.min(n - 1, Math.floor(((e.clientX - r.left) / r.width) * n))), t = list[k];
    const bar = tb.querySelector('[data-k="' + k + '"]');
    if (!bar || !t || bar.classList.contains("on")) return;
    clear(tb);
    bar.classList.add("on");
    const x = ((k + 0.5) / n) * 100;
    tb.insertAdjacentHTML("beforeend", '<span class="tb-flag num" style="' + (x > 50 ? "right:" + (100 - x).toFixed(1) : "left:" + x.toFixed(1)) + '%">' + delta(t.realized_pnl, money(t.realized_pnl, { sign: true })) + " " + esc(coinName(t.symbol)) + ", " + esc(longDate.format(toMs(t.time))) + "</span>");
  };
  box.addEventListener("pointermove", pick);
  box.addEventListener("pointerdown", pick);
  box.addEventListener("pointerout", (e) => { const tb = e.target.closest && e.target.closest(".tb"); if (tb && !tb.contains(e.relatedTarget)) clear(tb); });
  box.addEventListener("click", (e) => {
    const b = e.target.closest("[data-solo]");
    if (!b || b.disabled) return;
    const kind = liveIsMeaningful(ui.data) ? "live" : "replay";
    if (ui.view !== kind) setView(kind);
    setSolo(b.dataset.solo);
    $("stage").scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
  });
}
// ---------- what the robots are waiting for ----------
/** The engine's line without its "Paper robot <name>, <market>: " start: the row already names both. */
function ruleWords(r) {
  const lead = "Paper robot " + r.name + ", " + coinName(r.symbol) + ": ", text = String(r.text || "");
  return (text.startsWith(lead) ? text.slice(lead.length) : text).replace(/^./, (c) => c.toUpperCase());
}
/** Every level on one scale, measured from the price now: above it to the right, below it to the left. */
function watchTrack(v, lo, hi, side) {
  if (!isNum(v)) return "";
  const at = (x) => ((x - lo) / (hi - lo)) * 100, a = at(Math.min(0, v)), b = at(Math.max(0, v));
  return '<span class="wt" aria-hidden="true"><i class="ln" style="left:' + a.toFixed(2) + "%;width:" + (b - a).toFixed(2) + '%"></i><i class="now" style="left:' + at(0).toFixed(2) + '%"></i><i class="lv ' + side + '" style="left:' + at(v).toFixed(2) + '%"></i></span>';
}
function renderWatch() {
  const rows = (ui.data && ui.data.watch) || [];
  $("watch").hidden = !rows.length;
  if (!rows.length) return;
  const closest = rows.find((r) => isNum(r.distance_pct));
  setText($("watch-h"), closest ? "Closest: " + coinName(closest.symbol) + ", " + fmtNum(Math.abs(closest.distance_pct), 1, 1) + "% from a paper " + closest.side : "What the robots are waiting for");
  const next = rows.find((r) => r.decides_at), robot = next && strategies().find((s) => s.id === next.strategy);
  setText($("watch-foot"), "Paper robots only. These lines are the robots' own rules, not advice." +
    (next ? " They decide at the next " + (robot && robot.timeframe < DAY_S ? "candle" : "daily") + " close, " + fullTime(next.decides_at) + "." : ""));
  const far = rows.map((r) => r.distance_pct).filter(isNum), span = Math.max(0.5, ...far, 0) - Math.min(0, ...far);
  const lo = Math.min(0, ...far) - span * 0.03, hi = Math.max(0.5, ...far) + span * 0.03;
  const has = (side) => rows.some((r) => r.side === side && isNum(r.distance_pct));
  setHtml($("watch-list"), (far.length ? '<p class="wt-key" aria-hidden="true"><span><i class="now"></i>Price now</span>' + (has("buy") ? '<span><i class="lv buy"></i>Buys above this level</span>' : "") + (has("sell") ? '<span><i class="lv sell"></i>Sells below this level</span>' : "") + "</p>" : "") +
    '<table class="t wl num" role="table" aria-labelledby="watch-h"><thead role="rowgroup"><tr role="row"><th scope="col" role="columnheader">Market</th><th scope="col" role="columnheader" class="l">Paper robot and its rule</th><th scope="col" role="columnheader" class="l">From the price now to its level</th><th scope="col" role="columnheader">Distance</th></tr></thead><tbody role="rowgroup">' +
    rows.map((r) => {
      const known = isNum(r.distance_pct), near = known && Math.abs(r.distance_pct) <= 1;
      return '<tr role="row"' + (near ? ' class="near"' : "") + '><th scope="row" role="rowheader"><b>' + esc(coinName(r.symbol)) + "</b><small>" + (isNum(r.price) ? esc(price(r.price)) + " now" : "") + "</small></th>" +
        '<td role="cell" class="l rl"><small>' + esc(STRAT_NAMES[r.strategy] || r.name) + "</small>" + esc(ruleWords(r)) + '</td><td role="cell" class="l tr">' + watchTrack(r.distance_pct, lo, hi, r.side === "sell" ? "sell" : "buy") + "</td>" +
        '<td role="cell" class="aw">' + (known ? "<b>" + esc(fmtNum(Math.abs(r.distance_pct), 1, 1)) + "%</b> away" : "no level yet") + "</td></tr>";
    }).join("") + "</tbody></table>");
}

// ---------- the strategy hunter (python fund.py --hunt, its own process) ----------
const HUNT_STATUS = { paper: "Paper trading", ready: "Ready for your approval", approved: "Approved by you (paper only)", dropped: "Dropped after paper trading", "too fast": "Better than its tests: check for a price error", replaced: "Replaced by a better version" };
function renderHunt() {
  const h = ui.data && ui.data.hunt;
  $("hunt").hidden = !h;
  if (!h) return;
  const n = (v) => Number(v || 0).toLocaleString("en-US");
  const living = (h.survivors || []).filter((s) => s.status !== "dropped" && s.status !== "replaced");
  setText($("hunt-h"), living.length ? "Strategy hunter: " + n(living.length) + " of " + n(h.tried) + " ideas still standing"
    : "Strategy hunter: " + n(h.tried) + " ideas tried, none survived");
  setText($("hunt-lede"), "Each idea is replayed with fees on " + h.search_prices + ". The few that do well, and survive a skeptic's attempts to break them, get one look at prices the hunter never chose from (" + h.held_back_prices +
    ") and must reach a Sharpe ratio of " + h.bar + " there, with the chance of luck adjusted for every look. Survivors then paper trade with their own $10,000 until their result has a Sharpe ratio of " + h.bar + " and under a 1% chance of luck. That rarely takes less than half a year, and only then can you approve them.");
  const reasons = Object.entries(h.kill_reasons || {}).map(([k, v]) => n(v) + " " + k).join(", ");
  setHtml($("hunt-facts"), [["Tried", n(h.tried)], ["Killed", n(h.killed)], ["Survived", n(h.survived)], ["Judged on unseen prices", n(h.looks)]]
    .map(([k, v]) => "<div><dt>" + esc(k) + "</dt><dd>" + esc(v) + "</dd></div>").join(""));
  const rows = h.survivors || [];
  setHtml($("hunt-list"), rows.length ? '<table class="t num" aria-labelledby="hunt-h"><thead><tr><th scope="col">Rule</th><th scope="col">Unseen Sharpe</th><th scope="col">Ideas tried by then</th><th scope="col">Paper since</th><th scope="col">Paper result</th><th scope="col" class="l">Status</th></tr></thead><tbody>' +
    rows.map((r) => {
      const p = r.paper || {};
      return '<tr><th scope="row" class="l"><b>' + esc(r.id.slice(0, 6)) + "</b><small>" + esc(r.rule) + "</small></th><td>" + esc(fmtNum(r.held_back_sharpe, 2, 2)) + "</td><td>" + esc(n(r.tries)) + "</td><td>" + esc(r.paper_since) +
        "</td><td>" + (p.days > 1 ? (p.return_pct >= 0 ? "+" : "") + esc(fmtNum(p.return_pct, 1, 1)) + "%<small>" + esc(n(p.days)) + " days" + (isNum(p.sharpe) ? ", Sharpe " + esc(fmtNum(p.sharpe, 2, 2)) : "") + (isNum(p.luck_pct) ? ", " + esc(fmtNum(p.luck_pct, 1, 1)) + "% chance of luck" : "") + "</small>" : "starts tomorrow") +
        '</td><td class="l">' + esc(HUNT_STATUS[r.status] || r.status) + "</td></tr>";
    }).join("") + "</tbody></table>" : "");
  setText($("hunt-foot"), (reasons ? "Why ideas were killed: " + reasons + ". " : "") + "Every idea is in hunt/ideas.jsonl, killed ones included. Paper money only: approving a rule records your decision and places no order." +
    (h.updated ? " Updated " + fullTime(h.updated) + "." : ""));
}

// ---------- does it hold up? (the long replays) ----------
const CANDLE_WORDS = { "15m": "15-minute candles", "1h": "hourly candles", "4h": "4-hour candles", "1d": "daily candles" };
/** Fund (teal) against buy-and-hold (grey) over one period, both from the same start. */
function huSpark(curve) {
  const pts = (curve || []).filter((p) => isNum(p.equity) && isNum(p.benchmark));
  if (pts.length < 2) return "";
  const all = pts.flatMap((p) => [p.equity, p.benchmark]);
  const lo = Math.min(...all), hi = Math.max(...all), span = hi - lo || 1, Y = (v) => (30 - ((v - lo) / span) * 28).toFixed(2);
  const line = (key) => pts.map((p, i) => (i / (pts.length - 1) * 100).toFixed(2) + "," + Y(p[key])).join(" ");
  const start = Y(pts[0].equity);
  return '<svg class="hu-sp" viewBox="0 0 100 32" preserveAspectRatio="none" aria-hidden="true"><line class="zero" x1="0" x2="100" y1="' + start + '" y2="' + start + '"/>' +
    '<polyline class="l-hold" points="' + line("benchmark") + '"/><polyline class="l-fund" points="' + line("equity") + '"/></svg>';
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
  setText($("hold-h"), heading);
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
  setText($("hu-lede"), lede);
  const head = '<tr role="row"><th scope="col" role="columnheader">Period</th><th scope="col" role="columnheader" class="l"><span class="k f">Fund</span> <span class="k h">Buy &amp; hold</span></th><th scope="col" role="columnheader">Buy &amp; hold</th>' +
    strategies.map((s) => '<th scope="col" role="columnheader">' + esc(plainName(s)) + "</th>").join("") + "</tr>";
  const rows = periods.map((p) => {
    const hold = p.benchmark_return_pct;
    const cells = strategies.map((s) => {
      const r = (p.strategies || []).find((x) => x.id === s.id);
      if (!r) return '<td role="cell">\u2013</td>';
      const gap = r.return_pct - hold, cls = r.beat_hold ? "up" : "down";
      return '<td role="cell" title="' + esc(plainName(s) + ": " + signedPct(r.return_pct) + " with " + r.trades + " trades, " + signedNum(gap, 1) + " points against holding") + '">' +
        "<b>" + esc(signedPct(r.return_pct)) + '</b><small class="' + cls + '">' + esc(fmtNum(Math.abs(gap), 1, 1)) + (r.beat_hold ? " pts ahead" : " pts behind") + "</small></td>";
    }).join("");
    const missing = p.missing ? " (without " + Object.keys(p.missing).join(", ") + ")" : "";
    return '<tr role="row"><th scope="row" role="rowheader"><b>' + esc(p.span) + "</b><small>" + esc((CANDLE_WORDS[p.timeframe] || p.timeframe) + missing) + '</small></th><td role="cell" class="l">' + huSpark(p.curve) + "</td>" +
      '<td role="cell"><b>' + esc(signedPct(hold)) + "</b></td>" + cells + "</tr>";
  }).join("");
  const waiting = rb.pending ? '<tr role="row"><td role="cell" class="l muted" colspan="' + (3 + strategies.length) + '">Downloading longer candles\u2026</td></tr>' : "";
  setHtml(grid, '<table class="t periods num" role="table" aria-labelledby="hold-h"><thead role="rowgroup">' + head + '</thead><tbody role="rowgroup">' + rows + waiting + "</tbody></table>");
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
const LAB_IDLE = '<p class="lab-idle">Change a setting, then replay. Nothing you try touches the paper fund.</p>';
/** "Fast average (days)" as its name and the words in brackets. */
const labWords = (label) => { const m = /^(.*?)\s*\((.*)\)$/.exec(label); return m ? [m[1], m[2]] : [label, ""]; };
function labFields(robot, values) {
  const fields = (lab.form && lab.form[robot]) || [];
  setHtml($("lab-fields"), "");
  setHtml($("lab-fields"), fields.map((f) => {
    const [name, unit] = labWords(f.label);
    return '<label class="lab-f"><span>' + esc(name) + "<small>" + esc(unit ? unit + "; " : "") + '<span class="nw">usual ' + esc(String(f.default)) + "</span>" + '</small></span><input type="number" inputmode="decimal" name="' + esc(f.key) +
      '" min="' + f.min + '" max="' + f.max + '" step="' + f.step + '" value="' + esc(String(values && f.key in values ? values[f.key] : f.default)) + '" required></label>';
  }).join(""));
}
async function openLab() {
  if (lab.form) return;
  setHtml($("lab-out"), LAB_IDLE);
  try {
    const res = await fetch("/api/lab", { cache: "no-store" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    lab.form = (await res.json()).robots || {};
  } catch (err) {
    setHtml($("lab-out"), '<p class="lab-idle error">' + esc("Couldn't reach the fund to load the settings.") + ' <button type="button" class="link" id="lab-retry">Try again</button></p>');
    $("lab-retry").addEventListener("click", openLab);
    return;
  }
  const robots = Object.keys(lab.form);
  setHtml($("lab-robot"), robots.map((id) => '<option value="' + esc(id) + '">' + esc(labName(id)) + "</option>").join(""));
  labFields(robots[0]);
  $("lab-run").disabled = $("lab-usual").disabled = false;
}
/** The engine writes "-7.7%"; the page sets a true minus sign everywhere. */
const minusSigns = (text) => String(text || "").replace(/(^|[\s(])-(?=\d)/g, "$1\u2212");
/** Which settings this result used: it stays true when the form is changed afterwards. */
function labUsed(r) {
  const changed = ((lab.form && lab.form[r.robot]) || []).filter((f) => r.settings[f.key] !== r.usual_settings[f.key])
    .map((f) => labWords(f.label)[0].replace(/^./, (c) => c.toLowerCase()) + " " + r.settings[f.key] + " instead of " + r.usual_settings[f.key]);
  return labName(r.robot) + ": " + (changed.length ? changed.join(", ") : "the usual settings") + ".";
}
function labCell(name, row, hold) {
  if (!row) return '<td role="cell" data-l="' + name + '">\u2013</td>';
  const gap = row.return_pct - hold, fall = "worst fall " + signedPct(row.max_drawdown_pct);
  return '<td role="cell" data-l="' + name + '" title="' + esc(row.trades + " trades, " + fall) + '"><b>' + esc(signedPct(row.return_pct)) + '</b><small class="' + (gap > 0 ? "up" : "down") + '">' +
    esc(fmtNum(Math.abs(gap), 1, 1)) + (gap > 0 ? " pts ahead" : " pts behind") + "</small><small>" + esc(row.trades + " trades") + '<span class="wf">' + esc(fall) + "</span></small></td>";
}
/** Yours, the usual settings and holding for one period, on the scale all three periods share. */
function labPlot(p, lo, hi) {
  const at = (x) => (((x - lo) / (hi - lo)) * 100).toFixed(2) + "%", mark = (cls, v) => (isNum(v) ? '<i class="' + cls + '" style="left:' + at(v) + '"></i>' : "");
  return '<span class="wt lp" aria-hidden="true"><i class="zero" style="left:' + at(0) + '"></i>' + mark("hold", p.hold_return_pct) + mark("lv buy", p.usual && p.usual.return_pct) + mark("lv sell", p.yours && p.yours.return_pct) + "</span>";
}
/** A period starts at the close of its first daily candle, the day the main chart starts on. */
function renderLab(r) {
  const all = r.periods.flatMap((p) => [p.hold_return_pct, p.yours && p.yours.return_pct, p.usual && p.usual.return_pct]).filter(isNum).concat(0);
  const pad = Math.max(0.5, (Math.max(...all) - Math.min(...all)) * 0.04), lo = Math.min(...all) - pad, hi = Math.max(...all) + pad;
  const th = (name, cls) => '<th scope="col" role="columnheader"' + (cls ? ' class="' + cls + '"' : "") + ">" + name + "</th>";
  setHtml($("lab-out"), '<p class="lab-verdict">' + esc(minusSigns(r.verdict)) + "</p>" +
    (r.luck_text ? '<p class="lab-luck' + (r.luck_pct >= 5 ? " warn" : "") + '">' + esc(r.luck_text) + "</p>" : "") +
    '<p class="lab-used">' + esc(labUsed(r)) + '</p><p class="wt-key" aria-hidden="true"><span><i class="lv sell"></i>Yours</span><span><i class="lv buy"></i>Usual</span><span><i class="hold"></i>Buy &amp; hold</span><span><i class="zero"></i>0%</span></p>' +
    '<table class="t lab-t num" role="table" aria-label="Your settings against the usual ones"><thead role="rowgroup"><tr role="row">' + th("Period") + th("Return", "l") + th("Yours") + th("Usual") + th("Buy &amp; hold") + '</tr></thead><tbody role="rowgroup">' +
    r.periods.map((p) => '<tr role="row"><th scope="row" role="rowheader"><b>' + esc(p.label) + "</b><small>" + esc(p.span + " from " + longDate.format(toMs(p.from) + 864e5)) + '</small></th><td role="cell" class="l lp-c">' + labPlot(p, lo, hi) + "</td>" +
      labCell("Yours", p.yours, p.hold_return_pct) + labCell("Usual", p.usual, p.hold_return_pct) + '<td role="cell" data-l="Buy &amp; hold"><b>' + esc(signedPct(p.hold_return_pct)) + "</b></td></tr>").join("") + "</tbody></table>" +
    '<p class="foot">' + esc(r.warning) + "</p>");
}
async function runLab(e) {
  e.preventDefault();
  if (lab.busy) return;
  const robot = $("lab-robot").value, params = new URLSearchParams({ robot });
  $("lab-fields").querySelectorAll("input").forEach((input) => params.set(input.name, input.value));
  lab.busy = true;
  $("lab-run").disabled = true;
  setHtml($("lab-out"), '<p class="lab-idle">Replaying\u2026</p>');
  try {
    const res = await fetch("/api/lab?" + params.toString(), { cache: "no-store" });
    const body = await res.json();
    if (!res.ok) throw new Error(body.error || "HTTP " + res.status);
    renderLab(body);
  } catch (err) {
    setHtml($("lab-out"), '<p class="lab-idle error">' + esc(sentence("Couldn't replay: " + (err && err.message && !(err instanceof TypeError) ? err.message : "the fund did not answer"))) + "</p>");
  } finally {
    lab.busy = false;
    $("lab-run").disabled = false;
  }
}
function bindLab() {
  const fresh = () => { labFields($("lab-robot").value); if (!lab.busy) setHtml($("lab-out"), LAB_IDLE); };
  $("lab").addEventListener("toggle", () => { if ($("lab").open) openLab(); });
  $("lab-robot").addEventListener("change", fresh);
  $("lab-usual").addEventListener("click", fresh);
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

// ---------- markets ----------
/** 24 hours of closes against the price 24 hours ago (dashed). */
function marketSpark(v) {
  if (v.length < 2) return '<p class="muted">No price history yet</p>';
  const lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
  const Y = (y) => 38 - ((y - lo) / span) * 36, base = Y(v[0]).toFixed(2);
  return '<svg class="ms" viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden="true"><line class="zero" x1="0" x2="100" y1="' + base + '" y2="' + base + '"/>' +
    '<polyline points="' + v.map((y, i) => (i / (v.length - 1) * 100).toFixed(2) + "," + Y(y).toFixed(2)).join(" ") + '"/></svg><i class="ms-cur" hidden></i><span class="ms-flag num" hidden></span>';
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
  for (const t of periodTrades(kind)) if (isNum(t.realized_pnl)) out[t.symbol] = (out[t.symbol] || 0) + t.realized_pnl;
  return out;
}
/**
 * The state of a market's quote. "Fetch failed" (the source did not answer) and "Stale" (an old quote, or a closed
 * market) are different facts and never share a label.
 */
function quoteStatus(mk) {
  const when = mk.updated ? agoTag(mk.updated) : "";
  const src = mk.source === "demo" ? "Demo" : sourceLabel(mk.source);
  const row = (cls, word, rest) => '<span class="qs ' + cls + '"><i class="dot" aria-hidden="true"></i>' + word + "</span><small>" + rest + "</small>";
  const warm = mk.warming_up ? "<small>Warming up: " + esc(fmtNum(mk.warming_up.have, 0, 0)) + " of " + esc(fmtNum(mk.warming_up.need, 0, 0)) + ' candles</small><i class="wb" aria-hidden="true"><i style="width:' + Math.max(0, Math.min(100, mk.warming_up.pct || 0)).toFixed(0) + '%"></i></i>' : "";
  if (mk.error && mk.stale) return row("err", "Fetch failed", esc(src) + (when ? ", last quote " + when : "")) + '<small class="why">' + esc(mk.error) + "</small>" + warm;
  if (mk.stale && !isNum(mk.price)) return row("late", "Waiting", esc(src) + ", no quote yet") + warm;
  if (mk.stale) return row("late", "Stale", esc(src) + (when ? ", last quote " + when : ", no quote yet")) + warm;
  return row(mk.source === "demo" ? "demo" : "ok", mk.source === "demo" ? "Demo price" : STATIC ? "Recorded" : "Live", (mk.source === "demo" ? "Synthetic" : esc(src)) + (when ? ", " + when : "")) + (mk.error ? '<small class="why">Candles unavailable: ' + esc(mk.error) + "</small>" : "") + warm;
}
/** The gold spot reference: shown beside the traded price, never traded. */
function referenceLine(ref) {
  if (!ref) return "";
  const label = esc(ref.label || "Spot") + " reference";
  if (ref.error) return '<small class="ref" title="' + esc(ref.error) + '">' + label + ": unavailable, fetch failed</small>";
  return '<small class="ref" title="' + esc(sourceLabel(ref.source)) + '">' + label + " " + esc(price(ref.price)) + ", basis " + esc(signedPct(ref.basis_pct)) + (ref.stale ? ", market closed" : "") + "</small>";
}
function renderMarkets() {
  const d = ui.data, box = $("markets"), kind = tradeKind(), nets = netBySymbol(kind), markets = d.markets || [];
  const syms = Object.keys(nets);
  const lost = syms.filter((k) => nets[k] < -0.005).length;
  const worst = syms.slice().sort((a, b) => nets[a] - nets[b])[0];
  setText($("mkt-h"), !syms.length ? "Markets" : lost === 0 ? "Robots gained on every market" : lost === syms.length ? "Robots lost on every market, most on " + coinName(worst) : "Robots lost on " + lost + " of " + syms.length + " markets");
  const partial = kind === "replay" && d.backtest && d.backtest.account && d.backtest.account.trades > periodTrades(kind).length;
  setText($("mkt-note"), "Robots' result: realized over the " + (kind === "live" ? "paper fund's life" : d.backtest ? "last " + replaySpan(d.backtest) + ", replayed" : "replay, once it has run") + (partial ? " (latest " + periodTrades(kind).length + " trades)" : "") + ".");
  if (!markets.length) { setHtml(box, '<p class="empty">Waiting for prices</p>'); return; }
  ui.sparks = Object.fromEntries(markets.map((m) => [m.symbol, (m.sparkline || []).filter(isNum)]));
  // a repeated notice is said once; as soon as one market differs, every row carries its own
  const calm = (m) => !m.stale && !m.error && !m.warming_up && isNum(m.price), same = markets.length > 1 && markets.every((m) => calm(m) && m.source === markets[0].source);
  const oldest = same ? markets.slice().sort((a, b) => (toMs(a.updated) || 0) - (toMs(b.updated) || 0))[0] : null;
  $("mkt-quote").hidden = !same;
  setHtml($("mkt-quote"), same ? quoteStatus(oldest).replace("<small>", "<span>All markets: ").replace("Synthetic", "synthetic").replace("</small>", "</span>") : "");
  const head = ["Market", "Robots' result", "Price", "24 hours", "Last 24 hours"].concat(same ? [] : ["Quote"]);
  const changed = setHtml(box, '<table class="t mkts num" role="table" aria-labelledby="mkt-h"><thead role="rowgroup"><tr role="row">' + head.map((h, i) => '<th scope="col" role="columnheader"' + (i > 3 ? ' class="l"' : "") + ">" + h + "</th>").join("") + '</tr></thead><tbody role="rowgroup">' +
    markets.map((mk) => {
      const net = nets[mk.symbol];
      return '<tr role="row" data-sym="' + esc(mk.symbol) + '"><th scope="row" role="rowheader"><b>' + esc(coinName(mk.symbol)) + "</b><small>" + esc(mk.display || mk.symbol) + "</small></th>" +
        '<td role="cell" class="rob" data-l="Robots\' result">' + (isNum(net) ? delta(net, money(net, { sign: true, dp: 0 }), 0) : '<span title="No closed trades on this market in the period">\u2013</span>') + "</td>" +
        '<td role="cell" class="pr"><b' + (mk.stale ? ' class="muted"' : "") + ">" + esc(price(mk.price)) + "</b>" + referenceLine(mk.reference) + "</td>" +
        '<td role="cell" class="ch">' + (isNum(mk.change_24h_pct) ? delta(mk.change_24h_pct, signedPct(mk.change_24h_pct)) : "\u2013") + "</td>" +
        '<td role="cell" class="l sp">' + marketSpark(ui.sparks[mk.symbol]) + "</td>" +
        (same ? "" : '<td role="cell" class="l qt">' + quoteStatus(mk) + "</td>") + "</tr>";
    }).join("") + "</tbody></table>");
  markets.forEach((mk) => {
    const prev = ui.lastPrices[mk.symbol];
    if (changed && isNum(prev) && isNum(mk.price) && prev !== mk.price && !reduced) {
      const el = box.querySelector('[data-sym="' + mk.symbol + '"] .pr b');
      if (el) el.classList.add(mk.price > prev ? "tick-up" : "tick-down");
    }
    ui.lastPrices[mk.symbol] = mk.price;
  });
}
/** Point along a market's line to read the price at that moment. */
function bindMarkets() {
  const box = $("markets");
  const pick = (e) => {
    const sp = e.target.closest && e.target.closest(".sp");
    if (!sp) return;
    const v = (ui.sparks || {})[sp.parentElement.dataset.sym] || [], cur = sp.querySelector(".ms-cur"), flag = sp.querySelector(".ms-flag"), svg = sp.querySelector("svg");
    if (v.length < 2 || !cur) return;
    const r = svg.getBoundingClientRect(), i = Math.round(Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * (v.length - 1));
    const x = svg.offsetLeft + (i / (v.length - 1)) * r.width, mins = (v.length - 1 - i) * 15;
    cur.hidden = false; flag.hidden = false;
    cur.style.left = x.toFixed(1) + "px";
    flag.textContent = price(v[i]) + ", " + (mins === 0 ? "now" : mins < 60 ? mins + "m ago" : Math.round(mins / 60) + "h ago");
    flag.style.left = Math.max(svg.offsetLeft, Math.min(svg.offsetLeft + r.width - flag.offsetWidth, x - flag.offsetWidth / 2)).toFixed(1) + "px";
  };
  box.addEventListener("pointermove", pick);
  box.addEventListener("pointerdown", pick);
  box.addEventListener("pointerout", (e) => {
    const sp = e.target.closest && e.target.closest(".sp");
    if (sp && !sp.contains(e.relatedTarget)) sp.querySelectorAll(".ms-cur, .ms-flag").forEach((x) => { x.hidden = true; });
  });
}

// ---------- trades: a timeline per market (buys, sells, time held); the table lives behind Log ----------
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
const MARK = { up: '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M6 1.5L11 10.5H1z"/></svg>', down: '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M6 10.5L11 1.5H1z"/></svg>' };
/** Width of a timeline track in pixels, for clustering markers that would overlap. */
function trackWidth(list, span) {
  const room = $("act-body").clientWidth || 1000;
  if (!phoneQuery.matches) return Math.max(160, room - 250);
  // on a phone the track is longer than the screen and scrolls: long enough to tell most neighbouring trades apart
  const last = {}, gaps = [];
  for (const t of list) { const k = t.symbol + "|" + isLow(t.strategy), ms = toMs(t.time); if (last[k] != null && ms > last[k]) gaps.push(ms - last[k]); last[k] = ms; }
  gaps.sort((a, b) => a - b);
  const need = gaps.length ? (20 / gaps[Math.floor(gaps.length / 5)]) * span : 0;
  return Math.round(Math.max(room - 18, Math.min(room * 4.5, need)));
}
function timeline(kind) {
  const d = ui.data, bt = d.backtest;
  const list = periodTrades(kind).slice().sort((a, b) => (toMs(a.time) || 0) - (toMs(b.time) || 0));
  let t0, t1;
  if (kind === "replay") { t0 = toMs(bt && bt.from); t1 = toMs(bt && bt.to); }
  else { t0 = toMs(d.account && d.account.inception); t1 = toMs(d.status && d.status.last_update) || Date.now(); }
  const times = list.map((t) => toMs(t.time)).filter((x) => x != null);
  ui.tlAxis = null; ui.tlMarks = {};
  if (t0 == null && times.length) t0 = Math.min(...times);
  if (t1 == null && times.length) t1 = Math.max(...times);
  if (!times.length || t0 == null || t1 == null || t1 <= t0) return '<p class="empty">No trades yet</p>';
  // the axis starts at the first trade shown, so no stretch of the track is empty by construction
  const first = Math.min(...times);
  t1 = Math.max(t1, ...times);
  t0 = Math.min(first, Math.max(t0, first - (t1 - first) * 0.03));
  const span = t1 - t0;
  ui.tlAxis = { kind, t0, t1 };
  const X = (t) => (((t - t0) / span) * 100).toFixed(3) + "%";
  const syms = (d.markets || []).map((m) => m.symbol);
  list.forEach((t) => { if (!syms.includes(t.symbol)) syms.push(t.symbol); });
  const openPos = new Set((d.positions || []).map((p) => p.strategy + "|" + p.symbol));
  // markers closer than this (in time) share one count
  const trackPx = trackWidth(list, span), minGap = (20 / trackPx) * span;
  // a sell's marker grows with what it realized (one scale for every row), so the trades that mattered stand out
  const maxPnl = Math.max(1, ...list.filter((t) => t.side === "sell" && isNum(t.realized_pnl)).map((t) => Math.abs(t.realized_pnl)));
  const sellSize = (v) => Math.round(12 + 7 * Math.sqrt(Math.min(1, Math.abs(v) / maxPnl)));
  const names = (low) => strategies().filter((s) => isLow(s.id) === low).map(plainName).join(", ");
  const lanes = "<span>" + esc(names(false)) + "</span><span>" + esc(names(true)) + "</span>";
  // names stand beside their lanes; on a phone, or when one is too long for that column, above them
  const stack = phoneQuery.matches || [false, true].some((low) => names(low).length > 19);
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
    let track = stack ? lanes : "";
    for (const sp of spans) track += '<i class="tl-span' + (sp.open ? " open" : "") + (isLow(sp.s) ? " lo" : "") + '" style="left:' + X(sp.a) + ";width:max(2px, calc(" + X(sp.b) + " - " + X(sp.a) + '))"></i>';
    // each robot has its own lane; within a lane, trades too close to tell apart become one mark
    const groups = [];
    for (const low of [false, true]) {
      const lane = [];
      for (const t of mine.filter((x) => isLow(x.strategy) === low)) {
        const ms = toMs(t.time), g = lane[lane.length - 1];
        if (g && ms - g.t0 < minGap) { g.items.push(t); g.t1 = ms; } else lane.push({ t0: ms, t1: ms, low, items: [t] });
      }
      groups.push(...lane);
    }
    groups.sort((a, b) => a.t0 + a.t1 - b.t0 - b.t1);
    // a lone result sits at its own moment, a group in the middle of its trades
    const when = (g) => { const s = g.items.filter((t) => t.side === "sell"); return s.length === 1 ? toMs(s[0].time) : (g.t0 + g.t1) / 2; };
    ui.tlMarks[sym] = groups.map((g) => ({ t: when(g), low: g.low, items: g.items }));
    groups.forEach((g, i) => {
      const at = '" data-g="' + i + '" style="left:' + X(when(g)), lo = g.low ? " lo" : "";
      // one round trip too short to draw apart shows its result; only several results share a count
      const sells = g.items.filter((t) => t.side === "sell");
      if (g.items.length > 1 && sells.length !== 1) { track += '<i class="tl-m grp' + lo + at + '">' + g.items.length + "</i>"; return; }
      const t = sells[0] || g.items[0], sell = t.side === "sell", res = sell && isNum(t.realized_pnl) ? direction(t.realized_pnl, 2) : "flat";
      track += '<i class="tl-m ' + (sell ? "sell " + res : "buy") + lo + at + (res !== "flat" ? ";--s:" + sellSize(t.realized_pnl) + "px" : "") + '">' + (MARK[res] || "") + "</i>";
    });
    const what = coinName(sym) + ": " + mine.length + (mine.length === 1 ? " trade" : " trades") + " shown" + (hasNet ? ", " + money(net, { sign: true, dp: 0 }) + " realized" : "");
    rows += '<div class="tl-row"><div class="tl-id"><b>' + esc(coinName(sym)) + '</b><span class="tl-net">' + (hasNet ? delta(net, money(net, { sign: true, dp: 0 }), 0) : "\u2013") + "</span></div>" + (stack ? "" : '<div class="tl-lanes">' + lanes + "</div>") + '<div class="tl-track" tabindex="0" role="group" data-sym="' + esc(sym) + '" aria-label="' + esc(what + ". Left and right arrow keys read each trade.") + '">' + track + "</div></div>";
  }
  const axis = '<div class="tl-axis"><div class="tl-ax">' + tickTimes(t0, t1, phoneQuery.matches ? Math.max(3, Math.round(trackPx / 120)) : 6).map((x) => '<span style="left:' + X(x.t) + '">' + esc(x.label) + "</span>").join("") +
    (kind === "live" ? '<span class="end" style="left:100%">Now</span>' : "") + "</div></div>";
  return '<div class="tl num' + (stack ? " stack" : "") + '"' + (phoneQuery.matches ? ' style="width:' + (trackPx + 18) + 'px"' : "") + ">" + rows + axis + '<div class="tl-play" hidden aria-hidden="true"></div></div>';
}
/** The main chart's moment, marked on the trades timeline while it is being read. */
function updatePlayhead() {
  const el = document.querySelector("#act-body .tl-play"), ax = ui.tlAxis;
  if (!el) return;
  const v = hero.pts[hero.pos];
  const f = ax && v ? (v.t - ax.t0) / (ax.t1 - ax.t0) : -1;
  el.hidden = hero.mode === "rest" || !ax || ax.kind !== (ui.view === "live" ? "live" : "replay") || f < 0 || f > 1.002;
  if (!el.hidden) el.style.setProperty("--f", Math.min(1, f).toFixed(4));
}
const sideWord = (t) => '<span class="side">' + (t.side === "sell" ? "Sell" : "Buy") + "</span>";
/** Read the trade (or the group of trades) nearest a point on a market's track. */
function readTrade(track, index) {
  const tip = $("tl-tip"), marks = track && (ui.tlMarks || {})[track.dataset.sym];
  document.querySelectorAll("#act-body .tl-m.on").forEach((m) => m.classList.remove("on"));
  ui.tlAt = null;
  if (!marks || !marks[index]) { tip.hidden = true; return; }
  ui.tlAt = { sym: track.dataset.sym, index };
  const mark = marks[index], el = track.querySelector('[data-g="' + index + '"]');
  if (el) el.classList.add("on");
  const pnl = (t) => (t.side === "sell" && isNum(t.realized_pnl) ? delta(t.realized_pnl, money(t.realized_pnl, { sign: true })) : "");
  const s = strategies().find((x) => x.id === mark.items[0].strategy), who = s ? plainName(s) : mark.items[0].strategy;
  if (mark.items.length > 1) {
    setHtml(tip, "<p><b>" + esc(coinName(track.dataset.sym)) + "</b> " + mark.items.length + " trades, " + esc(who) + "</p>" + mark.items.slice(0, 5).map((t) => "<p>" + sideWord(t) + " " + esc(tradeWhen(t.time)) + " " + pnl(t) + "</p>").join("") +
      (mark.items.length > 5 ? "<p>and " + (mark.items.length - 5) + " more in the Log</p>" : ""));
  } else {
    const t = mark.items[0];
    setHtml(tip, "<p>" + sideWord(t) + " <b>" + esc(coinName(t.symbol)) + "</b> " + pnl(t) + "</p><p>" + esc(who) + ": " + esc(signalTag(t.reason, t.side)) + "</p><p>" + esc(money(t.notional, { dp: 0 })) + " at " + esc(price(t.price)) + ", " + esc(tradeWhen(t.time)) + "</p>");
  }
  tip.hidden = false;
  const box = $("act-body"), bb = box.getBoundingClientRect(), eb = (el || track).getBoundingClientRect();
  if (el && (eb.left < bb.left || eb.right > bb.right)) box.scrollLeft += eb.left - bb.left - bb.width / 2;
  placeTip();
}
/** The reading sits above its mark, and follows it while the track scrolls. */
function placeTip() {
  const tip = $("tl-tip"), el = document.querySelector("#act-body .tl-m.on");
  if (tip.hidden || !el) return;
  const card = tip.parentElement.getBoundingClientRect(), b = el.getBoundingClientRect();
  const x = Math.max(0, Math.min(card.width - tip.offsetWidth, b.left - card.left + b.width / 2 - tip.offsetWidth / 2));
  const above = b.top - card.top - tip.offsetHeight - 10;
  tip.style.transform = "translate(" + x.toFixed(0) + "px," + (above < 0 ? b.bottom - card.top + 10 : above).toFixed(0) + "px)";
}
/** A daily replay's trades carry a date; live trades carry a time. */
const tradeWhen = (iso) => (toMs(iso) % 864e5 === 0 ? longDate.format(toMs(iso)) : fullTime(iso));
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
function tradeRow(t, isOpen) {
  const result = isNum(t.realized_pnl) ? '<span title="Realized on this sell, fees included">' + delta(t.realized_pnl, money(t.realized_pnl, { sign: true })) + "</span>"
    : isOpen ? '<span class="muted" title="Still held: the result is realized when it sells">open</span>' : '<span class="muted" title="Entry: the result shows on the sell that closed it">closed</span>';
  const s = strategies().find((x) => x.id === t.strategy), cell = (l, h, c) => '<td role="cell" data-l="' + l + '"' + (c ? ' class="' + c + '"' : "") + ">" + h + "</td>";
  return '<tr role="row"><th scope="row" role="rowheader">' + sideWord(t) + " <b>" + esc(coinName(t.symbol)) + "</b></th>" +
    cell("Size", '<span title="' + esc("Size (notional): " + qty(t.qty) + " at " + price(t.price) + ", fee " + money(t.fee)) + '">' + esc(money(t.notional, { dp: 0 })) + "</span>") +
    cell("Price", esc(price(t.price))) + cell("Result", result) + cell("Robot and rule", "<b>" + esc(s ? plainName(s) : t.strategy) + "</b> " + esc(t.reason || ""), "l why") +
    cell("When", '<time datetime="' + esc(t.time) + '" title="' + esc(fullTime(t.time)) + '">' + esc(tradeWhen(t.time)) + "</time>") + "</tr>";
}
function renderActivity() {
  const d = ui.data;
  const live = d.trades || [], rep = (d.backtest && d.backtest.trades) || [], ev = d.events || [];
  // the timeline follows the verdict: replay trades until the live fund is old enough
  if (!ui.tabChosen) ui.tab = (liveIsMeaningful(d) || !rep.length) && live.length ? "trades" : rep.length ? "replay" : "trades";
  if (ui.tab !== "log" || !ui.logKind) ui.logKind = ui.tab === "trades" ? "live" : "replay";
  document.querySelectorAll("#act-tabs button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.tab === ui.tab)));
  const kind = ui.logKind, log = ui.tab === "log", st = periodStats(kind), shown = periodTrades(kind).length;
  setText($("act-h"), st && isNum(st.win) ? fmtNum(st.win, 0, 0) + "% of trades made money" : "Trades");
  const where = kind === "live" ? "Paper fund" : "Replay";
  setText($("act-stats"), st && isNum(st.trades) ? where + ": " + (st.trades > shown && shown ? "the latest " + shown + " of " + fmtNum(st.trades, 0, 0) + " trades" : fmtNum(st.trades, 0, 0) + (st.trades === 1 ? " trade" : " trades")) + "." : "");
  let html = "", total = 0;
  if (log) {
    const list = kind === "live" ? live : rep;
    total = list.length;
    const open = openBuys(list, kind === "live" ? d.positions || [] : null);
    const lim = ui.showAll ? list : list.slice(0, ROWS);
    const sorted = ev.slice().sort((a, b) => (toMs(b.time) || 0) - (toMs(a.time) || 0)).slice(0, ui.showAll ? 200 : 6);
    const lv = { warning: "Warning", warn: "Warning", error: "Error" };
    html = "<h3>" + (kind === "live" ? "Paper fund trades" : "Replay trades") + "</h3>" +
      (list.length ? '<table class="t log num" role="table"><thead role="rowgroup"><tr role="row">' + ["Trade", "Size", "Price", "Result", "Robot and rule", "When"].map((h) => '<th scope="col" role="columnheader"' + (h === "Robot and rule" ? ' class="l"' : "") + ">" + h + "</th>").join("") + '</tr></thead><tbody role="rowgroup">' + lim.map((t) => tradeRow(t, open.has(t))).join("") + "</tbody></table>" : '<p class="empty">No trades yet</p>') +
      (sorted.length ? '<h3>Engine log</h3><ul class="ev num">' + sorted.map((e) => "<li>" + agoTag(e.time) + (lv[e.level] ? '<b class="' + (e.level === "error" ? "down" : "warn") + '">' + lv[e.level] + "</b>" : "") + "<span>" + esc(e.message) + "</span></li>").join("") + "</ul>" : "");
  } else html = timeline(kind);
  setHtml($("act-key"), log || !ui.tlAxis ? "" : '<span><i class="k up">' + MARK.up + '</i>Sold at a profit</span><span><i class="k down">' + MARK.down + '</i>Sold at a loss</span><span><i class="k buy"></i><i class="k held"></i>Bought and held</span>' +
    (html.includes("tl-m grp") ? '<span><i class="k grp">3</i>Several trades</span>' : "") + '<span class="swipe">Swipe sideways for earlier trades</span>');
  const body = $("act-body"), at = ui.tlAt, fromEnd = body.dataset.kind === ui.tab ? body.scrollWidth - body.scrollLeft : 0, focus = document.activeElement && document.activeElement.closest("#act-body .tl-track") ? document.activeElement.dataset.sym : null;
  if (setHtml(body, html)) {
    readTrade(null);
    // the newest trades first; an update keeps the place the reader scrolled to
    body.dataset.kind = ui.tab;
    body.scrollLeft = log ? 0 : body.scrollWidth - (fromEnd || body.clientWidth);
    if (focus) { const tr = body.querySelector('.tl-track[data-sym="' + focus + '"]'); if (tr) { tr.focus(); if (at) readTrade(tr, at.index); } }
    updatePlayhead();
  }
  const more = $("act-more");
  more.hidden = !log || total <= ROWS;
  setText(more, ui.showAll ? "Show fewer" : "Show all " + total);
}
function bindActivity() {
  $("act-tabs").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-tab]");
    if (!b) return;
    ui.tab = b.dataset.tab; ui.tabChosen = true; ui.showAll = false;
    renderActivity(); renderMarkets();
  });
  $("act-more").addEventListener("click", () => { ui.showAll = !ui.showAll; renderActivity(); });
  const body = $("act-body");
  // pointing along a track reads the nearest trade and moves the main chart to that moment
  const pick = (e) => {
    const tr = e.target.closest && e.target.closest(".tl-track"), ax = ui.tlAxis;
    if (!tr || !ax) return;
    const marks = ui.tlMarks[tr.dataset.sym] || [], r = tr.getBoundingClientRect();
    const t = ax.t0 + Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * (ax.t1 - ax.t0), low = e.clientY > r.top + r.height / 2;
    let best = -1, d = Infinity;
    marks.forEach((m, i) => { const x = Math.abs(m.t - t) + (m.low === low ? 0 : (ax.t1 - ax.t0) * 0.012); if (x < d) { d = x; best = i; } });
    if (!ui.tlAt || ui.tlAt.sym !== tr.dataset.sym || ui.tlAt.index !== best) readTrade(tr, best);
    if (hero.pts.length && ax.kind === (ui.view === "live" ? "live" : "replay")) { ui.tlScrub = true; readAt(indexAt(t)); }
  };
  const leave = () => { readTrade(null); if (ui.tlScrub) { ui.tlScrub = false; release(); } };
  body.addEventListener("pointermove", pick);
  body.addEventListener("pointerdown", pick);
  body.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") leave(); });
  body.addEventListener("keydown", (e) => {
    const tr = e.target.closest(".tl-track"), marks = tr && (ui.tlMarks || {})[tr.dataset.sym];
    if (!marks || !marks.length) return;
    if (e.key === "Escape") { leave(); return; }
    const cur = ui.tlAt && ui.tlAt.sym === tr.dataset.sym ? ui.tlAt.index : null, n = marks.length - 1;
    const next = { ArrowRight: cur == null ? 0 : cur + 1, ArrowLeft: cur == null ? n : cur - 1, Home: 0, End: n }[e.key];
    if (next == null) return;
    e.preventDefault();
    readTrade(tr, Math.max(0, Math.min(n, next)));
  });
  body.addEventListener("pointercancel", leave);
  body.addEventListener("scroll", placeTip, { passive: true });
  body.addEventListener("focusout", leave);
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
  $("reset-replay").textContent = "The replay of the last " + replaySpan(d.backtest) + " of " + dataWord(d) + " prices is kept.";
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
  chooseDefaultView();
  const sections = [renderHeader, renderBanners, renderHero, renderLive, renderStrategies, renderWatch, renderHunt, renderHoldsUp, renderMarkets, renderActivity, renderFooter];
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
      ui.viewChosen = false; ui.tabChosen = false; ui.lastPrices = {}; hero.key = null; hero.solo = null; release();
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
  });
  motionQuery.addEventListener("change", () => {
    reduced = motionQuery.matches;
    if (reduced && hero.mode === "play") release();
  });
}

bindHero();
bindPairs();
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
