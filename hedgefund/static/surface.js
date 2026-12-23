// The fund against buy-and-hold between any two dates, as a map: across is the first date, up is the second date, and
// the colour says whether the fund ended ahead of or behind holding between them, and by how much. Tilted, the same
// figure becomes the height above or below a flat sheet at zero. The main chart answers this for one pair of dates.
// Drawn on a 2D canvas with an orthographic projection: equal steps stay equal, and no library is needed.
"use strict";

const MAX_DATES = 33;
const FLAT = { yaw: 0, pitch: 90 }, TILT = { yaw: -34, pitch: 52 };
const RAD = Math.PI / 180;
const CX = -1 / 6, CY = 1 / 6; // the ground triangle's centre: the view turns around it

/** Evenly spread recorded points, and for every pair the fund's growth against holding's, in percent. */
export function pairGaps(pts, base) {
  const n = Math.min(pts.length, MAX_DATES), step = (pts.length - 1) / (n - 1);
  // both start from the same money, before entry fees, so the whole period here is the headline's figure
  const dates = Array.from({ length: n }, (_, k) => (k ? pts[Math.round(k * step)] : { t: pts[0].t, f: base, h: base }));
  const gap = dates.map((a, i) => dates.map((b, j) => (j <= i ? 0 : ((b.f / a.f) / (b.h / a.h) - 1) * 100)));
  let ahead = 0, pairs = 0;
  for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) { pairs++; if (gap[i][j] > 0) ahead++; }
  return { dates, gap, ahead, pairs };
}

/** The part of a polygon on one side of zero height (side 1: above, side -1: below). */
function clipZero(poly, side) {
  const out = [];
  poly.forEach((p, i) => {
    const q = poly[(i + 1) % poly.length], a = p[2] * side, b = q[2] * side;
    if (a >= 0) out.push(p);
    if (a * b < 0) { const k = a / (a - b); out.push([p[0] + (q[0] - p[0]) * k, p[1] + (q[1] - p[1]) * k, 0]); }
  });
  return out.length > 2 ? out : null;
}
const hex = (s) => { const n = parseInt(s.trim().slice(1), 16); return [n >> 16, (n >> 8) & 255, n & 255]; };
const mix = (a, b, k) => "rgb(" + a.map((v, i) => Math.round(v + (b[i] - v) * k)).join(",") + ")";

/** opts: { font, pct(v, dp), month(t), onPick(i, j), onView(flat) } */
export function createSurface(canvas, opts) {
  const ctx = canvas.getContext("2d");
  let model = null, pick = [0, 1], yaw = FLAT.yaw, pitch = FLAT.pitch, spots = [];
  const isFlat = () => pitch > 75;

  function draw() {
    const W = canvas.clientWidth, H = canvas.clientHeight, dpr = Math.min(2, window.devicePixelRatio || 1);
    if (!model || W < 40 || H < 40) return;
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const cs = getComputedStyle(canvas), v = (name) => cs.getPropertyValue(name);
    const page = hex(v("--page")), up = hex(v("--up-fill")), down = hex(v("--down-fill")), text = v("--text"), text2 = v("--text-2"), line = v("--line-2");
    const { gap, dates } = model, n = dates.length, g = (k) => k / (n - 1) - 0.5;
    let lo = 0, hi = 0;
    for (const row of gap) for (const z of row) { lo = Math.min(lo, z); hi = Math.max(hi, z); }
    const zs = 0.42 / Math.max(hi - lo, 0.1);
    const ca = Math.cos(yaw * RAD), sa = Math.sin(yaw * RAD), cp = Math.cos(pitch * RAD), sp = Math.sin(pitch * RAD);
    // the largest size that fits the opening view; a turn only ever makes it smaller, so it does not pump
    const box = (yawDeg, pitchDeg) => {
      const c = Math.cos(yawDeg * RAD), s = Math.sin(yawDeg * RAD), k = Math.cos(pitchDeg * RAD), q = Math.sin(pitchDeg * RAD);
      const xs = [], ys = [];
      for (const [x, y, zz] of [[-0.5, -0.5, [0]], [-0.5, 0.5, [lo, hi]], [0.5, 0.5, [0]], [0, 0, [lo, 0]]]) for (const z of zz) {
        xs.push((x - CX) * c - (y - CY) * s); ys.push(((x - CX) * s + (y - CY) * c) * q + z * zs * k);
      }
      return { x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) };
    };
    const fit = (b) => Math.min((W - (W < 480 ? 96 : 176)) / (b.x1 - b.x0), (H - 72) / (b.y1 - b.y0));
    const now = box(yaw, pitch), S = Math.min(fit(box(FLAT.yaw, FLAT.pitch)), fit(now)), flat = isFlat();
    const ox = W / 2 - ((now.x0 + now.x1) / 2) * S, oy = H / 2 + ((now.y0 + now.y1) / 2) * S;
    const far = (x, y) => (x - CX) * sa + (y - CY) * ca;
    const P = (x, y, z) => [ox + ((x - CX) * ca - (y - CY) * sa) * S, oy - (far(x, y) * sp + z * zs * cp) * S];
    const path = (pts, close) => { ctx.beginPath(); pts.forEach((p, i) => { const q = P(p[0], p[1], p[2]); if (i) ctx.lineTo(q[0], q[1]); else ctx.moveTo(q[0], q[1]); }); if (close) ctx.closePath(); };

    // cells, farthest first; a cell that crosses zero is cut there, so the zero plane sits exactly between both parts
    const cells = [];
    for (let i = 0; i < n - 1; i++) for (let j = i; j < n - 1; j++) {
      const at = (a, b) => [g(a), g(b), gap[a][b]];
      const poly = i === j ? [at(i, i), at(i, i + 1), at(i + 1, i + 1)] : [at(i, j), at(i, j + 1), at(i + 1, j + 1), at(i + 1, j)];
      cells.push({ poly, d: far((g(i) + g(i + 1)) / 2, (g(j) + g(j + 1)) / 2) });
    }
    cells.sort((a, b) => b.d - a.d);
    // one neutral light from the viewer's upper left
    const lx = -0.5 * ca - 0.35 * sa, ly = 0.5 * sa - 0.35 * ca, lz = 0.79;
    const most = Math.max(-lo, hi, 0.1);
    const paint = (side) => {
      for (const c of cells) {
        const poly = clipZero(c.poly, side);
        if (!poly) continue;
        const [a, b, d] = c.poly, e1 = [b[0] - a[0], b[1] - a[1], (b[2] - a[2]) * zs], e2 = [d[0] - a[0], d[1] - a[1], (d[2] - a[2]) * zs];
        const nx = e1[1] * e2[2] - e1[2] * e2[1], ny = e1[2] * e2[0] - e1[0] * e2[2], nz = e1[0] * e2[1] - e1[1] * e2[0];
        const s = (nz < 0 ? -1 : 1) / (Math.hypot(nx, ny, nz) || 1);
        const lit = flat ? 0.5 : Math.max(0, (nx * lx + ny * ly + nz * lz) * s);
        // the colour's strength is the size of the gap, on one scale for both signs
        const size = Math.sqrt(Math.abs(c.poly.reduce((t, p) => t + p[2], 0) / c.poly.length) / most);
        const fill = mix(page, side > 0 ? up : down, Math.min(0.85, (0.2 + 0.5 * size) * (1.3 - 0.6 * lit)));
        path(poly, true);
        ctx.fillStyle = fill; ctx.fill();
        ctx.strokeStyle = fill; ctx.lineWidth = 0.7; ctx.lineJoin = "round"; ctx.stroke();
        if (side < 0) continue;
        // where the surface passes through zero
        const cross = [];
        c.poly.forEach((p, i) => { const q = c.poly[(i + 1) % c.poly.length]; if (p[2] * q[2] < 0) { const k = p[2] / (p[2] - q[2]); cross.push([p[0] + (q[0] - p[0]) * k, p[1] + (q[1] - p[1]) * k, 0]); } });
        if (cross.length === 2) { path(cross); ctx.strokeStyle = text; ctx.lineWidth = 1.25; ctx.stroke(); }
      }
    };
    // from above, whatever lies under the sheet can never cover what stands on it: under, sheet, over
    const corner = [[-0.5, -0.5, 0], [-0.5, 0.5, 0], [0.5, 0.5, 0]];
    paint(-1);
    path(corner, true);
    if (!flat) {
      ctx.globalAlpha = 0.3; ctx.fillStyle = mix(page, page, 0); ctx.fill(); ctx.globalAlpha = 0.45;
      ctx.strokeStyle = text2; ctx.lineWidth = 0.8;
      for (let k = 2; k < n - 1; k += 2) { path([[-0.5, g(k), 0], [g(k), g(k), 0], [g(k), 0.5, 0]]); ctx.stroke(); }
      ctx.globalAlpha = 1; path(corner, true);
    }
    ctx.strokeStyle = text2; ctx.lineWidth = flat ? 1 : 1.75; ctx.stroke();
    const thirds = [Math.round((n - 1) / 3), Math.round((2 * (n - 1)) / 3)];
    paint(1);
    // on the map the sign is written as well, so it does not rest on colour
    if (flat) {
      ctx.font = "600 14px " + opts.font; ctx.fillStyle = text; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      for (let i = 1; i < n; i += 4) for (let j = i + 2; j < n; j += 4) {
        if (Math.abs(gap[i][j]) < 0.5 || Math.hypot(i - pick[0], j - pick[1]) < 2) continue;
        const q = P(g(i), g(j), 0); ctx.fillText(gap[i][j] > 0 ? "+" : "\u2212", q[0], q[1]);
      }
    }

    // axes: the second date along one edge, the first date along the other, the height scale at their corner
    ctx.font = "400 13px " + opts.font; ctx.fillStyle = text2; ctx.textBaseline = "middle";
    const mid = P(CX, CY, 0);
    const label = (p, str, off, color) => {
      const q = P(p[0], p[1], p[2]), len = Math.hypot(q[0] - mid[0], q[1] - mid[1]) || 1, ux = (q[0] - mid[0]) / len, uy = (q[1] - mid[1]) / len;
      ctx.textAlign = ux > 0.35 ? "left" : ux < -0.35 ? "right" : "center";
      const w = ctx.measureText(str).width, pad = ctx.textAlign === "left" ? w : ctx.textAlign === "right" ? 0 : w / 2;
      const x = Math.max(w - pad + 2, Math.min(W - pad - 2, q[0] + ux * off));
      ctx.lineWidth = 4; ctx.strokeStyle = mix(page, page, 0); ctx.strokeText(str, x, q[1] + uy * off * 0.8);
      ctx.fillStyle = color || text2; ctx.fillText(str, x, q[1] + uy * off * 0.8);
    };
    label([-0.5, -0.5, 0], opts.month(dates[0].t), 14); label([0.5, 0.5, 0], opts.month(dates[n - 1].t), 14);
    if (W >= 480) for (const k of thirds) { label([-0.5, g(k), 0], opts.month(dates[k].t), 14); label([g(k), 0.5, 0], opts.month(dates[k].t), 14); }
    ctx.font = "600 13px " + opts.font;
    label([-0.5, 0, 0], "To", W < 480 ? 18 : 30, text); label([0, 0.5, 0], "From", W < 480 ? 18 : 30, text);

    const range = hi - lo, st = [0.5, 1, 2, 5, 10, 20, 25, 50, 100].find((x) => range / x <= 5) || 200;
    if (!flat) { path([[-0.5, 0.5, lo], [-0.5, 0.5, hi]]); ctx.strokeStyle = line; ctx.lineWidth = 1; ctx.stroke(); }

    // the chosen pair: a pin from the zero plane to the surface, with guides to both dates
    const [i, j] = pick, x = g(i), y = g(j), z = gap[i][j];
    ctx.strokeStyle = text; ctx.lineWidth = 1; ctx.setLineDash([3, 3]);
    path([[-0.5, y, 0], [x, y, 0], [x, 0.5, 0]]); ctx.stroke(); ctx.setLineDash([]);
    path([[x, y, 0], [x, y, z]]); ctx.lineWidth = 2; ctx.stroke();
    const e = P(x, y, z);
    ctx.beginPath(); ctx.arc(e[0], e[1], 5, 0, 7); ctx.fillStyle = text; ctx.fill(); ctx.strokeStyle = mix(page, page, 0); ctx.lineWidth = 2; ctx.stroke();
    // the height scale, last so its figures stay readable
    ctx.font = "400 13px " + opts.font;
    for (let k = Math.ceil(lo / st); !flat && k * st <= hi + 1e-9; k++) {
      const q = P(-0.5, 0.5, k * st);
      ctx.beginPath(); ctx.moveTo(q[0] - 4, q[1]); ctx.lineTo(q[0] + 4, q[1]); ctx.strokeStyle = text2; ctx.lineWidth = 1; ctx.stroke();
      ctx.textAlign = "right"; const str = opts.pct(k * st, st < 1 ? 1 : 0);
      ctx.lineWidth = 4; ctx.strokeStyle = mix(page, page, 0); ctx.strokeText(str, q[0] - 8, q[1]);
      ctx.fillStyle = k ? text2 : text; ctx.fillText(str, q[0] - 8, q[1]);
    }
    const top = P(-0.5, 0.5, flat ? 0 : hi);
    ctx.textAlign = "center"; ctx.font = "500 13px " + opts.font; ctx.fillStyle = text; ctx.fillText("Whole period", Math.max(44, Math.min(W - 44, top[0])), top[1] - 14);
    spots = [];
    for (let a = 0; a < n; a++) for (let b = a + 1; b < n; b++) spots.push([a, b, ...P(g(a), g(b), gap[a][b]), far(g(a), g(b))]);
  }
  const clampView = () => { if (pitch < 90) pitch = Math.max(30, Math.min(74, pitch)); yaw = ((yaw + 540) % 360) - 180; };

  let drag = null;
  canvas.addEventListener("pointerdown", (e) => { if (e.button) return; drag = { id: e.pointerId, x: e.clientX, y: e.clientY, yaw, pitch, moved: false }; try { canvas.setPointerCapture(e.pointerId); } catch (err) { /* gone */ } });
  canvas.addEventListener("pointermove", (e) => {
    if (!drag || drag.id !== e.pointerId) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 5) return;
    drag.moved = true;
    // a drag lifts the flat map into the tilted view; from there it turns
    if (drag.pitch === 90) { yaw = -Math.min(34, Math.hypot(dx, dy) * 0.3); pitch = 74 - Math.min(22, Math.hypot(dx, dy) * 0.2); }
    else { yaw = drag.yaw - dx * 0.35; pitch = drag.pitch + dy * 0.25; }
    clampView(); draw(); opts.onView(false);
  });
  canvas.addEventListener("pointerup", (e) => {
    if (!drag || drag.id !== e.pointerId) return;
    const tap = !drag.moved, r = canvas.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
    drag = null;
    if (!tap) return;
    // the nearest pair under the pointer; of several at the same spot, the one in front
    let best = null, score = 28;
    for (const s of spots) { const d = Math.hypot(s[2] - x, s[3] - y) + s[4] * 6; if (d < score) { score = d; best = s; } }
    if (best) opts.onPick(best[0], best[1]);
  });
  canvas.addEventListener("pointercancel", () => { drag = null; });

  return {
    draw,
    setData(pts, base) { model = pairGaps(pts, base); return model; },
    setPick(i, j) { pick = [i, j]; draw(); },
    isFlat,
    turn(dYaw, dPitch) { yaw += dYaw; pitch += dPitch; clampView(); draw(); },
    show(flat) { ({ yaw, pitch } = flat ? FLAT : TILT); draw(); opts.onView(flat); },
  };
}
