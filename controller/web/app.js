// Tableau de bord RiskRouter – interroge l'API REST toutes les 2 s.
"use strict";
const API = "/api/v1";
const NS = "http://www.w3.org/2000/svg";
const POS = { s6: [450, 70], s2: [450, 185], s1: [210, 250], s3: [690, 250], s4: [330, 385], s5: [570, 385] };
const HOSTPOS = { h1: [70, 205], h2: [70, 300], h3: [210, 440], srv: [835, 250], web2: [690, 440],
                  a1: [330, 30], a2: [570, 30] };
const FLOWCOLOR = { "10.11.0.11": "var(--h1)", "10.11.0.12": "var(--h2)", "10.11.0.13": "var(--h3)" };
const FLOWOFF = { "10.11.0.11": -9, "10.11.0.12": 0, "10.11.0.13": 9 };
const history = [];
let selected = null;
let rmax = 0.8;

const $ = (s) => document.querySelector(s);
const fmt = (v, d = 2) => (v === null || v === undefined ? "∞" : Number(v).toFixed(d));
function el(tag, attrs = {}, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}
function riskColor(r) {
  if (r >= rmax) return "var(--bad)";
  if (r >= 0.2) return "var(--warn)";
  return "var(--ok)";
}
async function get(path) {
  const r = await fetch(API + path, { cache: "no-store" });
  if (!r.ok) throw new Error(path + " " + r.status);
  return r.json();
}

function drawTopology(topo, flows) {
  const svg = $("#topo");
  svg.replaceChildren();
  const pairs = {};
  for (const l of topo.links) {
    const key = [l.src, l.dst].sort().join("|");
    const p = pairs[key] || (pairs[key] = { a: l.src, b: l.dst, risk: 0, excluded: false, delay: [], ids: [] });
    p.risk = Math.max(p.risk, l.risk);
    p.excluded = p.excluded || l.excluded;
    p.delay.push(l.delay_ms);
    p.ids.push(l.id);
  }
  // liens hôtes
  for (const h of topo.hosts) {
    const hp = HOSTPOS[h.name], sp = POS[h.switch];
    if (hp && sp) el("line", { x1: hp[0], y1: hp[1], x2: sp[0], y2: sp[1], stroke: "#33404d", "stroke-width": 2 }, svg);
  }
  for (const p of Object.values(pairs)) {
    const A = POS[p.a], B = POS[p.b];
    if (!A || !B) continue;
    const line = el("line", { x1: A[0], y1: A[1], x2: B[0], y2: B[1], stroke: riskColor(p.risk),
      class: "link" + (p.excluded ? " excluded" : "") }, svg);
    const t = el("title", {}, line);
    t.textContent = `${p.a}–${p.b} · risque ${fmt(p.risk)} · délai ${fmt(Math.min(...p.delay), 1)} ms`;
    line.addEventListener("click", () => { selected = p.ids.find((i) => i.startsWith(p.a)) || p.ids[0]; explain(); });
    const mx = (A[0] + B[0]) / 2, my = (A[1] + B[1]) / 2;
    const lbl = el("text", { x: mx + 8, y: my - 8, class: "lbl" }, svg);
    lbl.textContent = `R ${fmt(p.risk)}`;
  }
  // chemins des flux légitimes vers srv
  for (const f of flows) {
    if (f.ip_dst !== "10.11.0.100" || !(f.ip_src in FLOWCOLOR)) continue;
    const off = FLOWOFF[f.ip_src];
    const pts = f.path.switches.map((s) => POS[s]).filter(Boolean).map(([x, y]) => `${x + off},${y + off}`);
    if (pts.length > 1) el("polyline", { points: pts.join(" "), class: "flow", stroke: FLOWCOLOR[f.ip_src] }, svg);
  }
  const nodeRisk = Object.fromEntries(topo.switches.map((s) => [s.name, s.risk]));
  for (const [name, [x, y]] of Object.entries(POS)) {
    const g = el("g", { class: "sw-node", transform: `translate(${x - 34},${y - 22})` }, svg);
    const r = nodeRisk[name];
    el("rect", { width: 68, height: 44, rx: 9, stroke: r === undefined ? "#3a4756" : riskColor(r) }, g);
    const t = el("text", { x: 34, y: 20, "text-anchor": "middle" }, g);
    t.textContent = name;
    const rt = el("text", { x: 34, y: 36, "text-anchor": "middle", class: "risk", fill: r === undefined ? "#8b98a5" : riskColor(r) }, g);
    rt.textContent = r === undefined ? "hors ligne" : `R=${fmt(r)}`;
  }
  for (const [name, [x, y]] of Object.entries(HOSTPOS)) {
    const g = el("g", { class: "host" + (name.startsWith("a") ? " attacker" : ""), transform: `translate(${x},${y})` }, svg);
    el("circle", { r: 15 }, g);
    const t = el("text", { y: 4, "text-anchor": "middle" }, g);
    t.textContent = name;
  }
}

function drawSpark() {
  const svg = $("#spark");
  svg.replaceChildren();
  const W = 400, H = 120;
  const y = (r) => H - 6 - r * (H - 12);
  el("line", { x1: 0, x2: W, y1: y(rmax), y2: y(rmax), stroke: "var(--bad)", "stroke-dasharray": "4 4", "stroke-width": 1 }, svg);
  el("line", { x1: 0, x2: W, y1: y(0.2), y2: y(0.2), stroke: "var(--warn)", "stroke-dasharray": "2 4", "stroke-width": 1 }, svg);
  if (history.length < 2) return;
  const now = Date.now() / 1000;
  const pts = history.map((h) => `${W - (now - h.t) * (W / 120)},${y(h.r)}`).join(" ");
  el("polyline", { points: pts, fill: "none", stroke: "var(--accent)", "stroke-width": 2 }, svg);
}

function kpis(health, topo, flows, decisions) {
  const s2 = (topo.switches.find((s) => s.name === "s2") || {}).risk || 0;
  const excluded = new Set(topo.links.filter((l) => l.excluded).map((l) => [l.src, l.dst].sort().join("-"))).size;
  const items = [
    ["Stratégie active", { hop: "S1 hop", perf: "S2 perf", risk: "S3 risque" }[health.strategy], ""],
    ["Risque nœud s2", fmt(s2), s2 >= rmax ? "bad" : s2 >= 0.2 ? "warn" : "ok"],
    ["Liens exclus", String(excluded), excluded ? "bad" : "ok"],
    ["Flux légitimes", String(flows.legit), ""],
    ["Reroutages (1 h)", String(decisions.length), ""],
    ["Commutateurs / liens", `${health.switches} / ${health.links / 2}`, health.switches === 6 ? "ok" : "warn"],
  ];
  $("#kpis").innerHTML = items.map(([k, v, c]) => `<div class="kpi"><div class="k">${k}</div><div class="v ${c}">${v}</div></div>`).join("");
}

function tables(links, flows, decisions) {
  $("#links tbody").innerHTML = links.links
    .sort((a, b) => a.id.localeCompare(b.id))
    .map((l) => `<tr data-id="${l.id}"><td>${l.src} → ${l.dst}</td><td class="num">${fmt(l.delay_ms, 1)}</td>
      <td class="num">${fmt(l.avail_mbps, 1)}</td><td class="num">${(100 * l.loss).toFixed(1)} %</td>
      <td class="num" style="color:${riskColor(l.risk)}">${fmt(l.risk)}</td><td class="num">${fmt(l.perf_cost)}</td>
      <td class="num">${l.cost === null ? "∞ (exclu)" : fmt(l.cost)}</td></tr>`).join("");
  $("#links-t").textContent = "mis à jour " + new Date().toLocaleTimeString("fr-FR");
  for (const tr of document.querySelectorAll("#links tbody tr")) tr.onclick = () => { selected = tr.dataset.id; explain(); };
  $("#flows-count").textContent = `${flows.legit} légitimes / ${flows.count} au total`;
  $("#flows tbody").innerHTML = flows.flows.map((f) =>
    `<tr><td>${f.ip_src} → ${f.ip_dst}</td><td>${f.path.label}</td><td class="num">${f.changes}</td></tr>`).join("");
  $("#decisions tbody").innerHTML = decisions.slice().reverse().slice(0, 60).map((d) =>
    `<tr><td>${new Date(d.t * 1000).toLocaleTimeString("fr-FR")}</td><td>${d.flow}</td><td>${d.new_path}</td>
     <td><span class="pill ${d.motif}">${d.motif}</span></td><td class="num">${d.gain === null ? "–" : Math.round(100 * d.gain) + " %"}</td></tr>`).join("");
}

async function explain() {
  if (!selected) return;
  try {
    const e = await get(`/links/${encodeURIComponent(selected)}/risk`);
    $("#explain-link").textContent = `${e.link} (port ${e.explained_port})`;
    const rows = Object.entries(e.contributions).map(([k, v]) => {
      const name = k === "isolation_forest" ? "Isolation Forest" : k === "bias" ? "biais" : `${k} = ${fmt(e.indicators[k])}`;
      return `<div class="explain-row"><span class="n">${name}</span><div class="bar"><span style="width:${Math.min(100, 100 * v)}%"></span></div><span>${fmt(v, 3)}</span></div>`;
    }).join("");
    $("#explain").innerHTML = rows + `<div class="explain-total">r<sub>brut</sub> = <b>${fmt(e.r_brut, 3)}</b> · R mémorisé = <b>${fmt(e.r_mem, 3)}</b> ·
      R<sub>eff</sub> = <b>${fmt(e.r_eff, 3)}</b> ${e.excluded ? '· <b style="color:var(--bad)">lien exclu</b>' : ""}${e.degraded ? " · mode dégradé" : ""}</div>`;
  } catch (err) {
    $("#explain").textContent = "indisponible : " + err.message;
  }
}

async function refresh() {
  try {
    const [health, topo, links, flows, dec] = await Promise.all([
      get("/health"), get("/topology"), get("/links"), get("/flows"),
      get(`/decisions?since=${Date.now() / 1000 - 3600}`)]);
    rmax = links.r_max;
    $("#status").innerHTML = `<b>●</b> contrôleur en ligne · ${health.switches} commutateurs · ${health.hosts} hôtes · IF ${health.isolation_forest ? "actif" : "dégradé"}`;
    if (document.activeElement !== $("#strategy")) $("#strategy").value = health.strategy;
    const s2 = topo.switches.find((s) => s.name === "s2");
    history.push({ t: Date.now() / 1000, r: s2 ? s2.risk : 0 });
    while (history.length && Date.now() / 1000 - history[0].t > 125) history.shift();
    if (!selected) { const l = links.links.find((x) => x.src === "s2" && x.dst === "s3"); if (l) selected = l.id; }
    drawTopology(topo, flows.flows);
    drawSpark();
    kpis(health, topo, flows, dec.decisions);
    tables(links, flows, dec.decisions);
    explain();
  } catch (err) {
    $("#status").textContent = "contrôleur injoignable (" + err.message + ")";
  }
}

$("#strategy-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const msg = $("#strategy-msg");
  const r = await fetch(API + "/strategy", {
    method: "PUT", headers: { "Content-Type": "application/json", Authorization: "Bearer " + $("#token").value },
    body: JSON.stringify({ strategy: $("#strategy").value }) });
  if (r.status === 204) { msg.textContent = "stratégie appliquée"; msg.className = "msg ok"; }
  else { const e = await r.json().catch(() => ({})); msg.textContent = `refusé (${r.status} ${e.error || ""})`; msg.className = "msg err"; }
  refresh();
});

refresh();
setInterval(refresh, 2000);
