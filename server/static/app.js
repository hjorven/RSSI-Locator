"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const STATUS_TEXT = {
  ok: "located",
  single: "seen by one node",
  too_far: "out of range",
  conflict: "readings disagree",
  uncertain: "too uncertain",
  stale: "not seen recently",
};
const STATUS_HELP = {
  ok: "Position inside the configured uncertainty limit.",
  single: "Only one node sees this device. One distance gives no direction.",
  too_far: "Weaker than Max. distance at all but one node.",
  conflict: "The distances do not fit the node layout (circles do not meet). Check RSSI at 1 m and n.",
  uncertain: "The 95 % ellipse is larger than Max. uncertainty, usually near the line between two nodes.",
  stale: "No reading within the stale limit. The device is dropped later.",
};
const TRAIL_LENGTH = 120;

const ui = {
  state: null,
  selected: null,
  kind: "all",
  search: "",
  showHidden: false,
  showUncertain: false,
  trails: new Map(),
  view: { cx: 1, cy: 1, scale: 60 },
  viewSet: false,
};
window.state = null; // read by tools/check_page.py

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

function setText(el, text) {
  if (el.textContent !== text) el.textContent = text;
}

function fmt(v, digits = 1) {
  return v === null || v === undefined || !isFinite(v) ? "-" : Number(v).toFixed(digits);
}

function ago(s) {
  if (s === null || s === undefined) return "never";
  if (s < 2) return "now";
  if (s < 90) return `${Math.round(s)} s ago`;
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  return `${Math.round(s / 3600)} h ago`;
}

async function api(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  if (!res.ok) throw new Error(`${path}: HTTP ${res.status}`);
  return res.json();
}

function css(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

// ---------------------------------------------------------------------------
// Map
// ---------------------------------------------------------------------------

const canvas = $("#canvas");
const ctx = canvas.getContext("2d");
let colors = {};

function readColors() {
  for (const k of ["map-bg", "grid", "grid-label", "text", "muted", "ble", "wifi", "node", "node-off", "warn", "accent"]) {
    colors[k] = css(`--${k}`);
  }
}
readColors();
window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => { readColors(); draw(); });

function resize() {
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(canvas.clientWidth * dpr);
  canvas.height = Math.round(canvas.clientHeight * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  draw();
}
new ResizeObserver(resize).observe(canvas);

function toPx(x, y) {
  const v = ui.view;
  return [canvas.clientWidth / 2 + (x - v.cx) * v.scale, canvas.clientHeight / 2 - (y - v.cy) * v.scale];
}

function toWorld(px, py) {
  const v = ui.view;
  return [v.cx + (px - canvas.clientWidth / 2) / v.scale, v.cy - (py - canvas.clientHeight / 2) / v.scale];
}

function visibleDevices() {
  if (!ui.state) return [];
  return ui.state.devices.filter(d => d.x !== null && (ui.showHidden || !d.hidden) &&
    (d.ok || ui.showUncertain || d.key === ui.selected));
}

function fitView() {
  if (!ui.state) return;
  const pts = ui.state.nodes.map(n => [n.x, n.y]);
  for (const d of ui.state.devices) {
    if (d.ok && (ui.showHidden || !d.hidden)) pts.push([d.x, d.y]);
  }
  if (!pts.length) return;
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (const [x, y] of pts) {
    minX = Math.min(minX, x); maxX = Math.max(maxX, x);
    minY = Math.min(minY, y); maxY = Math.max(maxY, y);
  }
  const margin = 1.0;
  const w = Math.max(2, maxX - minX + 2 * margin);
  const hgt = Math.max(2, maxY - minY + 2 * margin);
  ui.view.cx = (minX + maxX) / 2;
  ui.view.cy = (minY + maxY) / 2;
  ui.view.scale = Math.min(canvas.clientWidth / w, canvas.clientHeight / hgt);
  draw();
}

function zoom(factor, px, py) {
  const v = ui.view;
  px = px ?? canvas.clientWidth / 2;
  py = py ?? canvas.clientHeight / 2;
  const [wx, wy] = toWorld(px, py);
  v.scale = Math.min(2000, Math.max(4, v.scale * factor));
  // Keep the world point under the cursor in place.
  v.cx = wx - (px - canvas.clientWidth / 2) / v.scale;
  v.cy = wy + (py - canvas.clientHeight / 2) / v.scale;
  draw();
}

function gridStep() {
  for (const step of [0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 50, 100]) {
    if (step * ui.view.scale >= 56) return step;
  }
  return 200;
}

function draw() {
  const w = canvas.clientWidth, hgt = canvas.clientHeight;
  ctx.fillStyle = colors["map-bg"];
  ctx.fillRect(0, 0, w, hgt);
  if (!ui.state) return;
  drawGrid(w, hgt);
  drawNodeLines();
  const devices = visibleDevices();
  const selected = devices.find(d => d.key === ui.selected);
  for (const d of devices) if (d !== selected) drawDevice(d, false);
  if (selected) { drawTrail(selected); drawDevice(selected, true); }
  for (const n of ui.state.nodes) drawNode(n);
  drawScale(w, hgt);
}

function drawGrid(w, hgt) {
  const step = gridStep();
  const [x0, y1] = toWorld(0, 0);
  const [x1, y0] = toWorld(w, hgt);
  const digits = step < 1 ? (step < 0.5 ? 2 : 1) : 0;
  ctx.lineWidth = 1;
  ctx.strokeStyle = colors.grid;
  ctx.fillStyle = colors["grid-label"];
  ctx.font = "11px system-ui, sans-serif";
  ctx.textAlign = "left";
  ctx.textBaseline = "alphabetic";
  const labelLimit = w - step * ui.view.scale - 60;  // keep clear of the scale bar
  for (let x = Math.ceil(x0 / step) * step; x <= x1; x += step) {
    const [px] = toPx(x, 0);
    ctx.beginPath(); ctx.moveTo(Math.round(px) + 0.5, 0); ctx.lineTo(Math.round(px) + 0.5, hgt); ctx.stroke();
    if (px < labelLimit) ctx.fillText(`${x.toFixed(digits)} m`, px + 3, hgt - 6);
  }
  for (let y = Math.ceil(y0 / step) * step; y <= y1; y += step) {
    const [, py] = toPx(0, y);
    ctx.beginPath(); ctx.moveTo(0, Math.round(py) + 0.5); ctx.lineTo(w, Math.round(py) + 0.5); ctx.stroke();
    ctx.fillText(`${y.toFixed(digits)} m`, 4, py - 4);
  }
}

function drawNodeLines() {
  const nodes = ui.state.nodes;
  if (nodes.length < 2) return;
  ctx.save();
  ctx.strokeStyle = colors["node-off"];
  ctx.globalAlpha = 0.5;
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  nodes.forEach((n, i) => {
    const [px, py] = toPx(n.x, n.y);
    if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
  });
  if (nodes.length > 2) ctx.closePath();
  ctx.stroke();
  ctx.restore();
}

function kindColor(d) {
  return d.kind === "ble" ? colors.ble : colors.wifi;
}

function drawDevice(d, selected) {
  const [px, py] = toPx(d.x, d.y);
  const color = kindColor(d);
  ctx.save();
  if (d.a !== null && d.b !== null) {
    ctx.translate(px, py);
    ctx.rotate(-d.angle);  // canvas y points down
    ctx.beginPath();
    ctx.ellipse(0, 0, Math.max(3, d.a * ui.view.scale), Math.max(3, d.b * ui.view.scale), 0, 0, Math.PI * 2);
    if (selected) {
      ctx.fillStyle = color;
      ctx.globalAlpha = 0.14;
      ctx.fill();
    }
    ctx.globalAlpha = selected ? 0.9 : 0.28;
    ctx.strokeStyle = color;
    ctx.lineWidth = selected ? 1.6 : 1;
    if (d.mirrored) ctx.setLineDash([5, 4]);
    ctx.stroke();
  }
  ctx.restore();

  ctx.save();
  ctx.globalAlpha = d.ok ? 1 : 0.55;
  ctx.fillStyle = color;
  ctx.beginPath();
  ctx.arc(px, py, selected ? 6 : 4.5, 0, Math.PI * 2);
  ctx.fill();
  if (selected) {
    ctx.strokeStyle = colors.text;
    ctx.lineWidth = 2;
    ctx.stroke();
  }
  ctx.fillStyle = colors.text;
  ctx.font = `${selected ? "600 " : ""}12px system-ui, sans-serif`;
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  ctx.fillText(d.label, px + 9, py);
  ctx.restore();
}

function drawTrail(d) {
  const trail = ui.trails.get(d.key);
  if (!trail || trail.length < 2) return;
  ctx.save();
  ctx.strokeStyle = kindColor(d);
  ctx.lineWidth = 1.5;
  ctx.lineJoin = "round";
  for (let i = 1; i < trail.length; i++) {
    ctx.globalAlpha = 0.1 + 0.6 * (i / trail.length);
    const [ax, ay] = toPx(trail[i - 1][0], trail[i - 1][1]);
    const [bx, by] = toPx(trail[i][0], trail[i][1]);
    ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(bx, by); ctx.stroke();
  }
  ctx.restore();
}

function drawNode(n) {
  const [px, py] = toPx(n.x, n.y);
  ctx.save();
  ctx.fillStyle = n.online ? colors.node : colors["node-off"];
  ctx.strokeStyle = colors["map-bg"];
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(px, py - 9); ctx.lineTo(px + 8, py); ctx.lineTo(px, py + 9); ctx.lineTo(px - 8, py);
  ctx.closePath();
  ctx.fill(); ctx.stroke();
  ctx.fillStyle = colors.text;
  ctx.font = "600 12px system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "bottom";
  ctx.fillText(n.id, px, py - 12);
  ctx.restore();
}

function drawScale(w, hgt) {
  const step = gridStep();
  const len = step * ui.view.scale;
  const x1 = w - 16, x0 = x1 - len, y = hgt - 18;
  ctx.save();
  ctx.strokeStyle = colors.muted;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(x0, y); ctx.lineTo(x1, y);
  ctx.moveTo(x0, y - 4); ctx.lineTo(x0, y + 4);
  ctx.moveTo(x1, y - 4); ctx.lineTo(x1, y + 4);
  ctx.stroke();
  ctx.fillStyle = colors.muted;
  ctx.font = "12px system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "bottom";
  ctx.fillText(`${step} m`, (x0 + x1) / 2, y - 6);
  ctx.restore();
}

// Pan with one pointer, pinch with two, click to select.
const pointers = new Map();
let drag = null;

canvas.addEventListener("pointerdown", e => {
  canvas.setPointerCapture(e.pointerId);
  pointers.set(e.pointerId, [e.offsetX, e.offsetY]);
  drag = { x: e.offsetX, y: e.offsetY, moved: false, pinch: pointers.size > 1 ? pinchState() : null };
});

canvas.addEventListener("pointermove", e => {
  if (!pointers.has(e.pointerId) || !drag) return;
  const prev = pointers.get(e.pointerId);
  pointers.set(e.pointerId, [e.offsetX, e.offsetY]);
  if (pointers.size === 2 && drag.pinch) {
    const now = pinchState();
    zoom(now.dist / drag.pinch.dist, now.cx, now.cy);
    drag.pinch = now;
    drag.moved = true;
    return;
  }
  const dx = e.offsetX - prev[0], dy = e.offsetY - prev[1];
  if (Math.hypot(e.offsetX - drag.x, e.offsetY - drag.y) > 4) {
    drag.moved = true;
    canvas.classList.add("dragging");
  }
  if (drag.moved) {
    ui.view.cx -= dx / ui.view.scale;
    ui.view.cy += dy / ui.view.scale;
    draw();
  }
});

function endPointer(e) {
  if (!pointers.has(e.pointerId)) return;
  pointers.delete(e.pointerId);
  canvas.classList.remove("dragging");
  if (drag && !drag.moved && e.type === "pointerup") pick(e.offsetX, e.offsetY);
  drag = pointers.size ? { ...drag, pinch: null } : null;
}
canvas.addEventListener("pointerup", endPointer);
canvas.addEventListener("pointercancel", endPointer);

function pinchState() {
  const [[ax, ay], [bx, by]] = [...pointers.values()];
  return { dist: Math.max(1, Math.hypot(bx - ax, by - ay)), cx: (ax + bx) / 2, cy: (ay + by) / 2 };
}

canvas.addEventListener("wheel", e => {
  e.preventDefault();
  zoom(Math.exp(-e.deltaY * 0.0015), e.offsetX, e.offsetY);
}, { passive: false });

function pick(px, py) {
  let best = null, bestDist = 16;
  for (const d of visibleDevices()) {
    const [dx, dy] = toPx(d.x, d.y);
    const dist = Math.hypot(dx - px, dy - py);
    if (dist < bestDist) { best = d; bestDist = dist; }
  }
  select(best ? best.key : null);
}

$("#zoom-in").addEventListener("click", () => zoom(1.3));
$("#zoom-out").addEventListener("click", () => zoom(1 / 1.3));
$("#fit").addEventListener("click", fitView);
document.addEventListener("keydown", e => {
  if (e.target.closest("input, select, textarea")) return;
  if (e.key === "f" || e.key === "F") fitView();
  if (e.key === "Escape") select(null);
});
$("#show-uncertain").addEventListener("change", e => { ui.showUncertain = e.target.checked; draw(); });

// ---------------------------------------------------------------------------
// Tabs
// ---------------------------------------------------------------------------

for (const btn of $$(".tabs button")) {
  btn.addEventListener("click", () => {
    $$(".tabs button").forEach(b => b.classList.toggle("active", b === btn));
    $$(".tab").forEach(t => t.classList.toggle("active", t.id === `tab-${btn.dataset.tab}`));
  });
}

// ---------------------------------------------------------------------------
// Device list
// ---------------------------------------------------------------------------

const devRows = new Map();

$("#search").addEventListener("input", e => { ui.search = e.target.value.trim().toLowerCase(); renderDevices(); });
$("#show-hidden").addEventListener("change", e => { ui.showHidden = e.target.checked; renderDevices(); draw(); });
for (const btn of $$("#kind-filter button")) {
  btn.addEventListener("click", () => {
    ui.kind = btn.dataset.kind;
    $$("#kind-filter button").forEach(b => b.classList.toggle("active", b === btn));
    renderDevices();
  });
}

function matches(d) {
  if (!ui.showHidden && d.hidden) return false;
  if (ui.kind !== "all" && d.kind !== ui.kind) return false;
  if (!ui.search) return true;
  return d.label.toLowerCase().includes(ui.search) || d.key.toLowerCase().includes(ui.search) ||
    (d.name || "").toLowerCase().includes(ui.search);
}

function makeRow(key) {
  const row = h("div", { class: "dev", "data-key": key, role: "button", tabindex: "0" },
    h("span", { class: "bar-kind" }),
    h("div", { class: "main" }, h("div", { class: "name" }), h("div", { class: "sub" })),
    h("div", { class: "rssi" }));
  row.addEventListener("click", () => select(ui.selected === key ? null : key));
  row.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); row.click(); } });
  return row;
}

function renderDevices() {
  const list = $("#devlist");
  const s = ui.state;
  const devices = s ? s.devices.filter(matches) : [];
  const nodeIds = s ? s.nodes.map(n => n.id) : [];
  const seen = new Set();
  devices.forEach((d, i) => {
    seen.add(d.key);
    let row = devRows.get(d.key);
    if (!row) { row = makeRow(d.key); devRows.set(d.key, row); }
    row.classList.toggle("wifi", d.kind === "wifi");
    row.classList.toggle("selected", d.key === ui.selected);
    row.classList.toggle("dim", d.status === "stale" || d.hidden);
    setText($(".name", row), d.label);
    const sub = $(".sub", row);
    const cls = d.ok ? "st-ok" : (d.status === "conflict" || d.status === "uncertain" ? "st-warn" : "");
    const pos = d.ok ? ` at ${fmt(d.x)}, ${fmt(d.y)} m` : "";
    const html = `<span class="${cls}">${STATUS_TEXT[d.status] || d.status}</span>${pos}`;
    if (sub.innerHTML !== html) sub.innerHTML = html;
    const chips = $(".rssi", row);
    const bySource = Object.fromEntries(d.sources.map(src => [src.node, src]));
    const sig = nodeIds.map(id => bySource[id] ? `${id}:${Math.round(bySource[id].rssi)}` : `${id}:-`).join("|");
    if (chips.dataset.sig !== sig) {
      chips.dataset.sig = sig;
      chips.replaceChildren(...nodeIds.map(id => {
        const src = bySource[id];
        return h("span", { class: `chip${src && src.age <= s.settings.stale_after ? "" : " off"}`, title: `Node ${id}` },
          `${id} `, h("b", { text: src ? String(Math.round(src.rssi)) : "-" }));
      }));
    }
    if (list.children[i] !== row) list.insertBefore(row, list.children[i] || null);
  });
  for (const [key, row] of devRows) {
    if (!seen.has(key)) { row.remove(); devRows.delete(key); }
  }
  $("#devempty").hidden = devices.length > 0;
  setText($("#devempty"), s && s.devices.length ? "No device matches the filter." : "No devices yet.");
}

// ---------------------------------------------------------------------------
// Device detail
// ---------------------------------------------------------------------------

function select(key) {
  ui.selected = key;
  buildDetail();
  renderDevices();
  draw();
}

function buildDetail() {
  const box = $("#detail");
  const d = ui.state && ui.state.devices.find(x => x.key === ui.selected);
  if (!d) { box.hidden = true; box.replaceChildren(); box.dataset.key = ""; return; }
  box.hidden = false;
  box.dataset.key = d.key;
  const nodeOptions = d.sources.map(src => h("option", { value: src.node, text: `Node ${src.node}` }));
  const nameInput = h("input", { type: "text", value: ui.state.settings.aliases[d.key] || "", placeholder: d.name || "Name", maxlength: "40" });
  const distInput = h("input", { type: "number", value: "1", step: "0.1", min: "0.1", title: "Distance in metres" });
  const nodeSelect = h("select", {}, nodeOptions);
  box.replaceChildren(
    h("div", { class: "head" },
      h("div", {}, h("div", { class: "title", "data-f": "label" }), h("div", { class: "key", text: `${d.kind.toUpperCase()}  ${d.key.split(":").slice(1).join(":")}` })),
      h("button", { type: "button", class: "close", title: "Close", onclick: () => select(null) }, "x")),
    h("div", { class: "facts" }, h("div", { "data-f": "status" }), h("div", { class: "muted small", "data-f": "help" })),
    h("table", {}, h("thead", {}, h("tr", {}, ...["Node", "RSSI", "sigma", "dist", "n", "age"].map(t => h("th", { text: t })))), h("tbody", { "data-f": "rows" })),
    h("h3", { text: "Name" }),
    h("form", { class: "inline", onsubmit: async e => {
      e.preventDefault();
      const aliases = { ...ui.state.settings.aliases };
      const v = nameInput.value.trim();
      if (v) aliases[d.key] = v; else delete aliases[d.key];
      await api("/api/settings", { aliases });
    } }, nameInput, h("button", { type: "submit" }, "Save")),
    h("h3", { text: "Calibrate" }),
    h("form", { class: "calib", onsubmit: async e => {
      e.preventDefault();
      const r = await api("/api/calibrate", { key: d.key, node: nodeSelect.value, distance: parseFloat(distInput.value) });
      const [k, v] = Object.entries(r.settings)[0];
      setText($("[data-f=calib]", box), `${k} set to ${v} dBm.`);
    } }, h("span", { text: "Device is" }), distInput, nodeSelect,
      h("span", {}), h("button", { type: "submit", style: "grid-column: span 2" }, "Set RSSI at 1 m")),
    h("p", { class: "hint", "data-f": "calib", text: "Place the device at a measured distance from one node and wait about 10 s first." }),
    h("div", { class: "row" },
      h("button", { type: "button", "data-f": "hide", onclick: async () => {
        const hidden = new Set(ui.state.settings.hidden);
        if (hidden.has(d.key)) hidden.delete(d.key); else hidden.add(d.key);
        await api("/api/settings", { hidden: [...hidden] });
      } })));
  updateDetail();
}

function updateDetail() {
  const box = $("#detail");
  if (box.hidden) return;
  const d = ui.state.devices.find(x => x.key === box.dataset.key);
  if (!d) {
    setText($("[data-f=status]", box), "Device dropped (not seen for too long).");
    return;
  }
  setText($("[data-f=label]", box), d.label);
  let status = STATUS_TEXT[d.status] || d.status;
  if (d.x !== null) {
    status += ` at x ${fmt(d.x, 2)} m, y ${fmt(d.y, 2)} m`;
    if (d.a !== null) status += `, 95 % ellipse ${fmt(d.a)} x ${fmt(d.b)} m`;
    if (d.mirrored) status += ", mirror ambiguity";
  }
  setText($("[data-f=status]", box), status);
  setText($("[data-f=help]", box), STATUS_HELP[d.status] || "");
  const rows = d.sources.map(src => `<tr><td>${src.node}</td><td>${fmt(src.rssi)}</td><td>${fmt(src.sigma)}</td>` +
    `<td>${fmt(src.dist, 2)} m</td><td>${src.n}</td><td>${ago(src.age)}</td></tr>`).join("");
  const tbody = $("[data-f=rows]", box);
  if (tbody.innerHTML !== rows) tbody.innerHTML = rows;
  setText($("[data-f=hide]", box), d.hidden ? "Show in list and map" : "Hide device");
}

// ---------------------------------------------------------------------------
// Nodes
// ---------------------------------------------------------------------------

const nodeCards = new Map();
const dirtyNodes = new Set();

function renderNodes() {
  const s = ui.state;
  const list = $("#nodelist");
  const seen = new Set();
  for (const n of s.nodes) {
    seen.add(n.id);
    let card = nodeCards.get(n.id);
    if (!card) {
      const x = h("input", { type: "number", step: "0.05", "data-axis": "x" });
      const y = h("input", { type: "number", step: "0.05", "data-axis": "y" });
      for (const inp of [x, y]) inp.addEventListener("input", () => dirtyNodes.add(n.id));
      card = h("div", { class: "node", "data-id": n.id },
        h("div", { class: "head" }, h("span", { class: "id", text: `Node ${n.id}` }), h("span", { class: "state" })),
        h("div", { class: "meta" }),
        h("div", { class: "xy" }, "x", x, "y", y));
      nodeCards.set(n.id, card);
      list.append(card);
    }
    const st = $(".state", card);
    st.className = `state ${n.online ? "on" : "off"}`;
    setText(st, n.online ? "online" : (n.age === null ? "never seen" : `offline, ${ago(n.age)}`));
    const meta = [n.fw ? `fw ${n.fw}` : null, `${n.ble} BLE`, `${n.wifi} Wi-Fi`, n.configured ? "saved position" : "auto position"];
    setText($(".meta", card), meta.filter(Boolean).join("  |  "));
    if (!dirtyNodes.has(n.id)) {
      for (const inp of $$("input", card)) {
        const v = String(inp.dataset.axis === "x" ? n.x : n.y);
        if (document.activeElement !== inp && inp.value !== v) inp.value = v;
      }
    }
  }
  for (const [id, card] of nodeCards) if (!seen.has(id)) { card.remove(); nodeCards.delete(id); }
  renderLinks();
}

$("#save-nodes").addEventListener("click", async () => {
  const nodes = { ...ui.state.settings.nodes };
  for (const [id, card] of nodeCards) {
    const x = parseFloat($("[data-axis=x]", card).value);
    const y = parseFloat($("[data-axis=y]", card).value);
    if (isFinite(x) && isFinite(y)) nodes[id] = [x, y];
  }
  await api("/api/settings", { nodes });
  dirtyNodes.clear();
});

function renderLinks() {
  const box = $("#links");
  const links = ui.state.links;
  if (!links.length) return;
  const sig = JSON.stringify(links.map(l => [l.observer, l.target, Math.round(l.rssi), l.configured]));
  if (box.dataset.sig === sig) return;
  box.dataset.sig = sig;
  const s = ui.state.settings;
  box.replaceChildren(...links.map(l => {
    const pos = Object.fromEntries(ui.state.nodes.map(n => [n.id, n]));
    const text = `${l.observer} hears ${l.target} at ${fmt(l.rssi)} dBm, about ${fmt(l.measured, 2)} m` +
      (l.configured !== null ? ` (layout: ${fmt(l.configured, 2)} m)` : "") + `, ${l.samples} samples.`;
    const useSpacing = async () => {
      const a = pos[l.observer], b = pos[l.target];
      const len = Math.hypot(b.x - a.x, b.y - a.y) || 1;
      const nodes = { ...s.nodes };
      nodes[l.observer] = [a.x, a.y];
      nodes[l.target] = [+(a.x + (b.x - a.x) / len * l.measured).toFixed(3), +(a.y + (b.y - a.y) / len * l.measured).toFixed(3)];
      await api("/api/settings", { nodes });
    };
    const calibrate = async () => {
      const value = l.rssi + 10 * s.path_loss_ble * Math.log10(l.configured);
      await api("/api/settings", { rssi_1m_ble: Math.round(value * 10) / 10 });
    };
    return h("div", { class: "link" }, text,
      h("div", { class: "row" },
        h("button", { type: "button", onclick: useSpacing, title: `Move ${l.target} along the line from ${l.observer}` }, "Use measured spacing"),
        l.configured ? h("button", { type: "button", onclick: calibrate, title: "Trust the layout, fit the BLE model" }, "Calibrate BLE from layout") : null));
  }));
}

// ---------------------------------------------------------------------------
// Settings
// ---------------------------------------------------------------------------

const form = $("#settings-form");
let settingsDirty = false;

function fillSettings(force = false) {
  if (settingsDirty && !force) return;
  const s = ui.state.settings;
  for (const el of form.elements) {
    if (!el.name || !(el.name in s)) continue;
    const v = String(s[el.name]);
    if (el.value !== v) el.value = v;
  }
  settingsDirty = false;
  setStatus("");
}

function setStatus(text, dirty = false) {
  const el = $("#settings-status");
  el.classList.toggle("dirty", dirty);
  setText(el, text);
}

form.addEventListener("input", () => { settingsDirty = true; setStatus("Unsaved changes.", true); });

form.addEventListener("submit", async e => {
  e.preventDefault();
  const values = {};
  for (const el of form.elements) {
    if (!el.name) continue;
    const v = parseFloat(el.value);
    if (isFinite(v)) values[el.name] = v;
  }
  try {
    const r = await api("/api/settings", values);
    settingsDirty = false;
    ui.state.settings = r.settings;
    fillSettings(true);
    setStatus(r.changed.length ? `Saved: ${r.changed.join(", ")}.` : "Nothing changed.");
  } catch (err) {
    setStatus(`Could not save: ${err.message}`, true);
  }
});

$("#revert").addEventListener("click", () => fillSettings(true));

$("#reset").addEventListener("click", async () => {
  if (!confirm("Drop all measurements? Settings and node positions stay.")) return;
  await api("/api/reset");
  ui.trails.clear();
});

// ---------------------------------------------------------------------------
// Live data
// ---------------------------------------------------------------------------

function onState(s) {
  ui.state = s;
  window.state = s;
  for (const d of s.devices) {
    if (!d.ok) continue;
    let trail = ui.trails.get(d.key);
    if (!trail) ui.trails.set(d.key, trail = []);
    const last = trail[trail.length - 1];
    if (!last || Math.hypot(last[0] - d.x, last[1] - d.y) > 0.02) trail.push([d.x, d.y]);
    if (trail.length > TRAIL_LENGTH) trail.shift();
  }
  const keys = new Set(s.devices.map(d => d.key));
  for (const key of ui.trails.keys()) if (!keys.has(key)) ui.trails.delete(key);

  const online = s.nodes.filter(n => n.online).length;
  setText($("#nodecount"), `Nodes ${online}/${s.nodes.length}`);
  const located = s.devices.filter(d => d.ok && !d.hidden).length;
  setText($("#devcount"), `${located} of ${s.devices.length} located`);
  setText($("#uptime"), `up ${Math.round(s.uptime / 60)} min`);
  $("#empty").hidden = s.nodes.length > 0;

  if (!ui.viewSet && s.nodes.length) { fitView(); ui.viewSet = true; }
  if ($("#detail").dataset.key !== (ui.selected || "")) buildDetail(); else updateDetail();
  renderDevices();
  renderNodes();
  fillSettings();
  draw();
}

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  const conn = $("#conn");
  ws.onopen = () => { conn.classList.add("online"); setText($(".txt", conn), "live"); };
  ws.onclose = () => {
    conn.classList.remove("online");
    setText($(".txt", conn), "reconnecting");
    setTimeout(connect, 2000);
  };
  ws.onmessage = ev => onState(JSON.parse(ev.data));
}

connect();
