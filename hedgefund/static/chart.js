// The main chart: the fund and buy-and-hold as returns since the start of the period, on one axis with a zero line.
// The area between the lines is the gap, tinted by who leads; at the right edge a bracket measures it and both
// lines carry their own name and result, so the chart reads without a legend. Drawn as SVG at its true pixel size.
"use strict";

const f1 = (v) => v.toFixed(1);

/** Round axis steps in percent. */
function axisStep(range, maxTicks) {
  for (const s of [0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10, 20, 25, 50, 100, 200, 250, 500]) if (range / s <= maxTicks) return s;
  return 1000;
}

/** Runs of the area between two lines, split exactly where they cross: [{ up, top: [[x, y]...], bottom: [...] }]. */
export function gapRuns(points) {
  const runs = [];
  let run = null;
  const open = (up) => { run = { up, a: [], b: [] }; runs.push(run); };
  for (let i = 0; i < points.length; i++) {
    const p = points[i], d = p.f - p.h;
    if (i) {
      const q = points[i - 1], e = q.f - q.h;
      if (d * e < 0) {
        const k = e / (e - d), x = q.x + (p.x - q.x) * k, v = q.f + (p.f - q.f) * k;
        run.a.push([x, v]); run.b.push([x, v]);
        open(d > 0);
        run.a.push([x, v]); run.b.push([x, v]);
      } else if (!run || (d !== 0 && run.up !== d > 0)) { open(d > 0); run.a.push([q.x, q.f]); run.b.push([q.x, q.h]); }
    } else open(d > 0);
    run.a.push([p.x, p.f]); run.b.push([p.x, p.h]);
  }
  return runs;
}

/** Push labels apart so none overlap, keeping their order and staying inside [lo, hi]. */
export function spread(wanted, sizes, lo, hi) {
  const y = wanted.slice();
  for (let i = 1; i < y.length; i++) y[i] = Math.max(y[i], y[i - 1] + (sizes[i - 1] + sizes[i]) / 2);
  const n = y.length - 1;
  y[n] = Math.min(y[n], hi - sizes[n] / 2);
  for (let i = n - 1; i >= 0; i--) y[i] = Math.min(y[i], y[i + 1] - (sizes[i] + sizes[i + 1]) / 2);
  y[0] = Math.max(y[0], lo + sizes[0] / 2);
  for (let i = 1; i <= n; i++) y[i] = Math.max(y[i], y[i - 1] + (sizes[i - 1] + sizes[i]) / 2);
  return y;
}

/** Say what the tint means, once for each side, where its area is roomiest: "Fund ahead" and "Fund behind". */
function areaNotes(pts, xMax) {
  const best = { up: null, down: null }, half = 44;
  for (let i = 0; i < pts.length; i++) {
    const p = pts[i];
    if (p.x - half < pts[0].x || p.x + half > xMax) continue;
    // the free band under the whole width of the words
    let a = -Infinity, b = Infinity, side = 0;
    for (const q of pts) {
      if (q.x < p.x - half || q.x > p.x + half) continue;
      const s = Math.sign(q.h - q.f);
      if (!s || (side && s !== side)) { side = 0; break; }
      side = s; a = Math.max(a, Math.min(q.f, q.h)); b = Math.min(b, Math.max(q.f, q.h));
    }
    const k = side > 0 ? "up" : "down";
    if (side && b - a > 22 && (!best[k] || b - a > best[k].room)) best[k] = { room: b - a, x: p.x, y: (a + b) / 2 };
  }
  return ["up", "down"].map((k) => (best[k] ? '<text class="note ' + k + '" x="' + f1(best[k].x) + '" y="' + f1(best[k].y + 5) + '" text-anchor="middle">Fund ' + (k === "up" ? "ahead" : "behind") + "</text>" : "")).join("");
}

/**
 * Draw the chart into `svg` and return its geometry.
 * m: { pts: [{t, f, h}], base, width, height, ticks(t0, t1, max), axisTitle, pct(v, dp), esc,
 *      end: { name, value, holdName, holdValue, gapText, gapCls }, solo: { name, ret } | null }
 */
export function drawChart(svg, m) {
  const W = m.width, H = m.height, narrow = W < 560, esc = m.esc;
  const pad = narrow ? { l: 42, r: 16, t: 28, b: 28 } : { l: 56, r: 148, t: 30, b: 32 };
  const x0 = pad.l, x1 = W - pad.r, y0 = pad.t, y1 = H - pad.b;
  const t0 = m.pts[0].t, t1 = m.pts[m.pts.length - 1].t, span = t1 - t0 || 1;
  const pctOf = (v) => (v / m.base - 1) * 100;
  let lo = 0, hi = 0;
  for (const p of m.pts) { lo = Math.min(lo, pctOf(p.f), pctOf(p.h)); hi = Math.max(hi, pctOf(p.f), pctOf(p.h)); }
  if (m.solo) { lo = Math.min(lo, m.solo.ret); hi = Math.max(hi, m.solo.ret); }
  const range = Math.max(hi - lo, 0.2);
  lo -= range * (narrow ? 0.12 : 0.05); hi += range * 0.05;
  const X = (t) => x0 + ((t - t0) / span) * (x1 - x0);
  const Y = (p) => y0 + ((hi - p) / (hi - lo)) * (y1 - y0);
  const step = axisStep(hi - lo, Math.max(3, Math.floor((y1 - y0) / 40)));
  let grid = "";
  for (let k = Math.ceil(lo / step); k * step <= hi + 1e-9; k++) {
    const p = k * step, y = f1(Y(p)), zero = k === 0;
    grid += '<line class="' + (zero ? "zero" : "grid") + '" x1="' + x0 + '" x2="' + x1 + '" y1="' + y + '" y2="' + y + '"/>' +
      '<text class="ax' + (zero ? " z" : "") + '" x="' + (x0 - 8) + '" y="' + y + '" dy="0.35em" text-anchor="end">' + esc(m.pct(p, step < 1 ? (step * 10 % 1 ? 2 : 1) : step % 1 ? 1 : 0)) + "</text>";
  }
  for (const tick of m.ticks(t0, t1, Math.max(2, Math.floor((x1 - x0) / (narrow ? 72 : 92))))) {
    const x = f1(X(tick.t));
    grid += '<line class="tick" x1="' + x + '" x2="' + x + '" y1="' + y1 + '" y2="' + (y1 + 5) + '"/><text class="ax" x="' + x + '" y="' + (y1 + 20) + '" text-anchor="middle">' + esc(tick.label) + "</text>";
  }
  grid += '<line class="floor" x1="' + x0 + '" x2="' + x1 + '" y1="' + y1 + '" y2="' + y1 + '"/><text class="ax title" x="0" y="12">' + esc(m.axisTitle) + "</text>";

  const pts = m.pts.map((p) => ({ x: X(p.t), f: Y(pctOf(p.f)), h: Y(pctOf(p.h)) }));
  // screen y grows downwards: the fund leads where its y is smaller
  const area = gapRuns(pts).map((r) => '<path class="gap ' + (r.up ? "down" : "up") + '" d="M' + r.a.map((q) => f1(q[0]) + " " + f1(q[1])).join("L") + "L" +
    r.b.slice().reverse().map((q) => f1(q[0]) + " " + f1(q[1])).join("L") + 'Z"/>').join("");
  const line = (k, cls) => '<polyline class="' + cls + '" points="' + pts.map((p) => f1(p.x) + "," + f1(p[k])).join(" ") + '"/>';
  const lines = (m.solo ? "" : area) + line("h", "l-hold") + line("f", "l-fund" + (m.solo ? " dim" : ""));

  // the right edge: each line's name and result, and a bracket that measures the gap between them
  const last = pts[pts.length - 1], yf = m.solo ? Y(m.solo.ret) : last.f, yh = last.h, bx = x1 + (narrow ? 10 : 12), lx = bx + 12;
  const rows = [
    { y: yh, cls: "hold", a: m.end.holdName, b: m.end.holdValue },
    { y: (yf + yh) / 2, cls: "gap-l " + m.end.gapCls, a: m.end.gapText, b: "" },
    { y: yf, cls: "fund", a: m.end.name, b: m.end.value },
  ];
  if (yf < yh) rows.reverse();
  const at = spread(rows.map((r) => r.y), rows.map((r) => (r.b ? 38 : 24)), y0 - 14, y1 + 6);
  let end = "";
  if (Math.abs(yf - yh) > 3) {
    const a = f1(Math.min(yf, yh)), b = f1(Math.max(yf, yh));
    end += '<path class="bracket ' + m.end.gapCls + '" d="M' + (bx - 5) + " " + a + "H" + bx + "V" + b + "H" + (bx - 5) + '"/>';
  }
  if (narrow) {
    // no room beside the plot: the upper line is named above both lines, the lower one below, the gap between them
    const near = pts.filter((p) => p.x > x1 - 130), top = Math.min(yf, yh, ...near.map((p) => Math.min(p.f, p.h))), low = Math.max(yf, yh, ...near.map((p) => Math.max(p.f, p.h)));
    const yTop = Math.max(y0 + 4, top - 9), yLow = Math.min(y1 - 6, low + 18), split = Math.abs(yf - yh) > 46;
    const named = (r, y) => '<text class="in ' + r.cls + '" x="' + x1 + '" y="' + f1(y) + '" text-anchor="end">' + esc(r.a) + " <tspan>" + esc(r.b) + "</tspan></text>";
    end += named(rows[0], yTop) + named(rows[2], yLow);
    // two short lines beside the bracket cover less of the plot than one long one
    const words = esc(rows[1].a).split(" "), mid = (yf + yh) / 2, row = (s, y) => '<text class="in ' + rows[1].cls + '" x="' + (x1 - 5) + '" y="' + f1(y) + '" text-anchor="end"><tspan>' + s + "</tspan></text>";
    end += split && words[1] ? row(words[0], mid - 3) + row(words[1], mid + 14) : row(words.join(" "), yLow + 18 < y1 ? yLow + 18 : yTop - 18);
  } else rows.forEach((r, i) => {
    end += '<g class="lab ' + r.cls + '">' + (r.b
      ? '<text x="' + lx + '" y="' + f1(at[i] - 4) + '">' + esc(r.a) + '</text><text class="v" x="' + lx + '" y="' + f1(at[i] + 13) + '">' + esc(r.b) + "</text>"
      : '<text class="v" x="' + lx + '" y="' + f1(at[i] + 5) + '">' + esc(r.a) + "</text>") + "</g>";
  });
  if (!m.solo) end += areaNotes(pts, x1 - (narrow ? 140 : 0));
  end += '<circle class="d-hold" cx="' + f1(x1) + '" cy="' + f1(yh) + '" r="3.5"/>' +
    (m.solo ? '<path class="d-solo" d="M' + f1(x1) + " " + f1(yf - 6) + "l6 6-6 6-6-6z" + '"/>' : '<circle class="d-fund" cx="' + f1(x1) + '" cy="' + f1(yf) + '" r="4"/>');

  svg.setAttribute("viewBox", "0 0 " + W + " " + H);
  svg.setAttribute("width", W);
  svg.setAttribute("height", H);
  svg.innerHTML = '<defs><clipPath id="c-past"><rect id="c-past-r" x="0" y="0" width="' + W + '" height="' + H + '"/></clipPath></defs>' +
    grid + '<g class="ghost">' + lines + '</g><g clip-path="url(#c-past)">' + lines + '</g><g class="end">' + end + "</g>" +
    '<g class="cur"><line class="c-line" y1="' + y0 + '" y2="' + y1 + '"/><line class="c-gap"/><circle class="d-hold" r="4"/><circle class="d-fund" r="4.5"/></g>';
  const cur = svg.querySelector(".cur"), clip = svg.querySelector("#c-past-r");
  return {
    x0, x1, y0, y1, X, Y,
    /** Move the crosshair to a moment; `reveal` also hides the lines after it (the replay control). */
    moveTo(v, reveal) {
      const x = f1(X(v.t)), a = f1(Y(pctOf(v.f))), b = f1(Y(pctOf(v.h)));
      const [cl, cg, ch, cf] = cur.children;
      cl.setAttribute("x1", x); cl.setAttribute("x2", x);
      for (const [k, val] of [["x1", x], ["x2", x], ["y1", a], ["y2", b]]) cg.setAttribute(k, val);
      cg.setAttribute("class", "c-gap " + (v.f < v.h ? "down" : "up"));
      ch.setAttribute("cx", x); ch.setAttribute("cy", b);
      cf.setAttribute("cx", x); cf.setAttribute("cy", a);
      clip.setAttribute("width", reveal ? x : W);
      return X(v.t);
    },
    reset() { clip.setAttribute("width", W); },
  };
}
