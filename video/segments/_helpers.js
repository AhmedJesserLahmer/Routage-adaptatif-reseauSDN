// Fonctions communes des segments vidéo (concaténées en tête de chaque segment par build_segments.py).
// Chaque segment est une fonction `async (page) => {...}` exécutée par l'outil Playwright MCP.
// Capture : screencast Chrome (CDP, jusqu'à 60 i/s, images envoyées à video/frame_server.py), puis
// assemblage par ffmpeg (make_video.sh). Les changements de page passent par un fondu au noir ;
// le temps de chargement est retiré de la vidéo (enregistrement en pause pendant la navigation).
const API = "http://localhost:8080/api/v1";
const TOKEN = "changeme-token";
const FRAMES = "http://127.0.0.1:8099";
const Z = 2147483646;
let REC = null;                       // enregistreur actif
let CUR = { x: 1180, y: 640 };        // dernière position du curseur (conservée entre les pages)
let CURSOR_ON = false;

const sleep = (page, ms) => page.waitForTimeout(ms);
const rnd = (a, b) => a + Math.random() * (b - a);

// ---------------------------------------------------------------- enregistrement
async function recorder(page, name) {
  const cdp = await page.context().newCDPSession(page);
  let i = 0, paused = true, pausedAt = Date.now(), offset = 0, inflight = 0;
  const post = (b64) => {
    const idx = i++, t = Date.now() - offset;
    inflight++;
    page.request.post(`${FRAMES}/frame?seg=${name}&i=${idx}&t=${t}`,
      { data: b64, headers: { "content-type": "text/plain" }, timeout: 10000 })
      .catch(() => {}).finally(() => inflight--);
  };
  cdp.on("Page.screencastFrame", (f) => {
    cdp.send("Page.screencastFrameAck", { sessionId: f.sessionId }).catch(() => {});
    if (!paused) post(f.data);
  });
  const opts = { format: "jpeg", quality: 80, maxWidth: 1280, maxHeight: 720, everyNthFrame: 1 };
  const snap = async () => {           // image fixe (le screencast n'émet rien si l'écran est immobile)
    try { post((await page.screenshot({ type: "jpeg", quality: 85 })).toString("base64")); } catch (e) {}
  };
  const rec = {
    pause() { if (!paused) { paused = true; pausedAt = Date.now(); } },
    async resume() {
      await cdp.send("Page.stopScreencast").catch(() => {});
      await cdp.send("Page.startScreencast", opts).catch(() => {});
      if (paused) { offset += Date.now() - pausedAt; paused = false; }
      await snap();
    },
    snap,
    async stop() {
      await fadeOut(page);
      await snap();
      paused = true;
      await cdp.send("Page.stopScreencast").catch(() => {});
      const t0 = Date.now();
      while (inflight > 0 && Date.now() - t0 < 15000) await sleep(page, 100);
      await cdp.detach().catch(() => {});
      REC = null;
      return i;
    },
  };
  await cover(page, 1);
  REC = rec;
  await rec.resume();
  await fadeIn(page);
  return rec;
}

// ---------------------------------------------------------------- transitions
async function cover(page, opacity) {
  await page.evaluate(([o, Z]) => {
    let c = document.getElementById("__cover");
    if (!c) {
      c = document.createElement("div");
      c.id = "__cover";
      c.style.cssText = `position:fixed;inset:0;background:#0c0d0e;z-index:${Z + 1};pointer-events:none;` +
        "transition:opacity .45s ease;opacity:" + o;
      document.documentElement.appendChild(c);
    }
    c.style.opacity = String(o);
  }, [opacity, Z]).catch(() => {});
}
async function fadeOut(page) { await cover(page, 1); await sleep(page, 480); }
async function fadeIn(page) { await sleep(page, 60); await cover(page, 0); await sleep(page, 480); }

async function goto(page, url, wait = 800) {
  if (REC) { await fadeOut(page); REC.pause(); }
  await page.goto(url, { waitUntil: "domcontentloaded" });
  if (REC) {
    await page.waitForLoadState("load", { timeout: 8000 }).catch(() => {});
    await sleep(page, 500);                       // rendu initial hors vidéo
    await cover(page, 1);
    if (CURSOR_ON) await showCursor(page);
    await REC.resume();
    await fadeIn(page);
  }
  await sleep(page, wait);
}

// ---------------------------------------------------------------- sous-titres
async function caption(page, text, sub) {
  const had = await page.evaluate(() => {
    const el = document.getElementById("__cap");
    return !!(el && el.style.opacity === "1");
  }).catch(() => false);
  if (had) {                                       // fondu enchaîné entre deux sous-titres
    await page.evaluate(() => { const el = document.getElementById("__cap");
      el.style.opacity = "0"; el.style.transform = "translate(-50%,8px)"; }).catch(() => {});
    await sleep(page, 260);
  }
  await page.evaluate(([text, sub, Z]) => {
    let el = document.getElementById("__cap");
    if (!el) {
      el = document.createElement("div");
      el.id = "__cap";
      el.style.cssText = `position:fixed;left:50%;bottom:26px;transform:translate(-50%,8px);z-index:${Z};` +
        "max-width:86%;background:rgba(12,13,14,.92);color:#fff;border-left:4px solid #c6f36a;border-radius:8px;" +
        "padding:12px 20px;font:600 20px/1.35 'Inter','Segoe UI',system-ui,sans-serif;box-shadow:0 6px 24px rgba(0,0,0,.45);" +
        "pointer-events:none;opacity:0;transition:opacity .28s ease,transform .28s ease";
      document.documentElement.appendChild(el);
    }
    el.innerHTML = text + (sub ? `<div style="font-weight:400;font-size:16px;color:#c9d1d9;margin-top:4px">${sub}</div>` : "");
    void el.offsetWidth;
    el.style.opacity = text ? "1" : "0";
    el.style.transform = text ? "translate(-50%,0)" : "translate(-50%,8px)";
  }, [text, sub || "", Z]).catch(() => {});
  if (text) await sleep(page, 300);
}
async function hideCaption(page) { await caption(page, "", ""); }

// ---------------------------------------------------------------- curseur
async function showCursor(page) {
  CURSOR_ON = true;
  await page.evaluate(([x, y, Z]) => {
    if (document.getElementById("__cur")) return;
    const st = document.createElement("style");
    st.textContent = "@keyframes __rip{from{transform:translate(-50%,-50%) scale(.2);opacity:.9}" +
      "to{transform:translate(-50%,-50%) scale(1);opacity:0}}" +
      "@keyframes __spot{from{opacity:0;transform:scale(1.04)}to{opacity:1;transform:scale(1)}}";
    document.documentElement.appendChild(st);
    const c = document.createElement("div");
    c.id = "__cur";
    c.style.cssText = `position:fixed;left:0;top:0;width:22px;height:22px;z-index:${Z};pointer-events:none;will-change:transform;` +
      `transform:translate(${x}px,${y}px);transition:none;filter:drop-shadow(0 2px 4px rgba(0,0,0,.55))`;
    c.innerHTML = '<svg width="22" height="22" viewBox="0 0 24 24"><path d="M3 2 L3 19 L7.6 14.8 L10.6 21.6 L13.6 20.3 ' +
      'L10.7 13.6 L17 13.6 Z" fill="#fff" stroke="#111" stroke-width="1.4" stroke-linejoin="round"/></svg>';
    document.documentElement.appendChild(c);
  }, [CUR.x, CUR.y, Z]).catch(() => {});
}
async function hideCursor(page) {
  CURSOR_ON = false;
  await page.evaluate(() => { const c = document.getElementById("__cur"); if (c) c.remove(); }).catch(() => {});
}

async function pointOf(page, target, dx = 0, dy = 0) {
  if (target && typeof target.x === "number") return { x: target.x + dx, y: target.y + dy };
  await target.scrollIntoViewIfNeeded({ timeout: 5000 }).catch(() => {});
  const b = await target.boundingBox();
  if (!b) throw new Error("élément introuvable");
  return { x: b.x + b.width / 2 + dx, y: b.y + b.height / 2 + dy };
}

// déplacement animé du curseur visible : transition CSS (rendue à 60 i/s par le navigateur) ;
// la souris réelle suit le même trajet par étapes (survol, infobulles)
const ease = (u) => (u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2);
async function glide(page, x, y, ms, curve) {
  await page.evaluate(([x, y, ms, curve]) => { const c = document.getElementById("__cur");
    if (c) { c.style.transition = `transform ${ms}ms ${curve}`; c.style.transform = `translate(${x}px,${y}px)`; } },
    [x, y, ms, curve]).catch(() => {});
}
async function moveTo(page, target, opts = {}) {
  if (!CURSOR_ON) await showCursor(page);
  const p = await pointOf(page, target, opts.dx || 0, opts.dy || 0);
  const from = { ...CUR }, dist = Math.hypot(p.x - from.x, p.y - from.y);
  const ms = Math.round(opts.ms || Math.max(380, Math.min(1100, dist * 1.3)));
  await glide(page, p.x, p.y, ms, "cubic-bezier(.65,0,.35,1)");
  const steps = Math.max(4, Math.round(ms / 90)), t0 = Date.now();
  for (let k = 1; k <= steps; k++) {
    const e = ease(k / steps);
    await page.mouse.move(from.x + (p.x - from.x) * e, from.y + (p.y - from.y) * e).catch(() => {});
    const wait = t0 + (ms * k) / steps - Date.now();
    if (wait > 0) await sleep(page, wait);
  }
  CUR = p;
  await sleep(page, opts.after ?? 150);
  return p;
}

// balayage horizontal lent (infobulles Grafana qui suivent la souris)
async function sweep(page, target, fromFrac, toFrac, ms, yFrac = 0.55) {
  const b = await target.boundingBox();
  if (!b) return;
  await moveTo(page, { x: b.x + b.width * fromFrac, y: b.y + b.height * yFrac });
  const y = b.y + b.height * yFrac, x1 = b.x + b.width * toFrac, x0 = CUR.x;
  await glide(page, x1, y, ms, "linear");
  const steps = Math.round(ms / 50), t0 = Date.now();
  for (let k = 1; k <= steps; k++) {
    await page.mouse.move(x0 + (x1 - x0) * k / steps, y).catch(() => {});
    const wait = t0 + (ms * k) / steps - Date.now();
    if (wait > 0) await sleep(page, wait);
  }
  CUR = { x: x1, y };
}

async function ripple(page, p, color = "#c6f36a") {
  await page.evaluate(([x, y, color, Z]) => {
    const r = document.createElement("div");
    r.style.cssText = `position:fixed;left:${x}px;top:${y}px;width:40px;height:40px;border-radius:50%;` +
      `border:2.5px solid ${color};background:${color}33;z-index:${Z};pointer-events:none;animation:__rip .6s ease-out forwards`;
    document.documentElement.appendChild(r);
    setTimeout(() => r.remove(), 700);
    const c = document.getElementById("__cur");
    if (c) { c.firstChild.style.transition = "transform .12s"; c.firstChild.style.transform = "scale(.82)";
      setTimeout(() => { c.firstChild.style.transform = "scale(1)"; }, 140); }
  }, [p.x, p.y, color, Z]).catch(() => {});
}

// clic visible : déplacement, onde de clic, puis clic réel à la même position
async function click(page, target, opts = {}) {
  const p = await moveTo(page, target, opts);
  await ripple(page, p);
  await sleep(page, 140);
  if (opts.real !== false) await page.mouse.click(p.x, p.y).catch(() => {});
  await sleep(page, opts.after ?? 450);
  return p;
}

// encadré lumineux autour d'un élément (« ce qui se passe après le clic ») ; non bloquant
async function spotlight(page, target, label = "", ms = 3500, color = "#c6f36a") {
  const b = await target.boundingBox().catch(() => null);
  if (!b) return;
  await page.evaluate(([b, label, ms, color, Z]) => {
    const s = document.createElement("div"), pad = 6;
    s.style.cssText = `position:fixed;left:${b.x - pad}px;top:${b.y - pad}px;width:${b.width + 2 * pad}px;` +
      `height:${b.height + 2 * pad}px;border:3px solid ${color};border-radius:10px;z-index:${Z - 1};pointer-events:none;` +
      `box-shadow:0 0 0 3px ${color}26;animation:__spot .35s ease-out;transition:opacity .4s`;
    if (label) {
      const t = document.createElement("div");
      t.textContent = label;
      t.style.cssText = `position:absolute;${b.y > 40 ? "top:-34px" : "bottom:-34px"};left:-3px;background:${color};color:#111;` +
        "font:700 14px/1 'Inter','Segoe UI',system-ui,sans-serif;padding:7px 10px;border-radius:6px;white-space:nowrap";
      s.appendChild(t);
    }
    document.documentElement.appendChild(s);
    setTimeout(() => { s.style.opacity = "0"; setTimeout(() => s.remove(), 450); }, ms);
  }, [b, label, ms, color, Z]).catch(() => {});
}

// défilement doux jusqu'à un élément
async function scrollTo(page, target, block = "center") {
  await target.evaluate((el, block) => el.scrollIntoView({ behavior: "smooth", block }), block).catch(() => {});
  await sleep(page, 900);
}
async function scrollTop(page) {
  await page.evaluate(() => window.scrollTo({ top: 0, behavior: "smooth" })).catch(() => {});
  await sleep(page, 900);
}

// ---------------------------------------------------------------- clavier
// badge de touche affiché à l'écran (Entrée, Échap…)
async function keyBadge(page, label) {
  await page.evaluate(([label, Z]) => {
    const k = document.createElement("div");
    k.textContent = label;
    k.style.cssText = `position:fixed;right:34px;top:30px;z-index:${Z};pointer-events:none;background:#f4f6f8;color:#111;` +
      "font:700 18px/1 'Inter','Segoe UI',system-ui,sans-serif;padding:10px 16px;border-radius:8px;" +
      "border-bottom:4px solid #9aa5b1;box-shadow:0 6px 18px rgba(0,0,0,.45);transition:transform .12s,opacity .4s";
    document.documentElement.appendChild(k);
    setTimeout(() => { k.style.transform = "translateY(3px)"; k.style.borderBottomWidth = "1px"; }, 160);
    setTimeout(() => { k.style.opacity = "0"; setTimeout(() => k.remove(), 450); }, 1100);
  }, [label, Z]).catch(() => {});
}
async function press(page, key = "Enter", label = "Entrée ⏎") {
  await keyBadge(page, label);
  await sleep(page, 220);
  await page.keyboard.press(key);
}

// frappe caractère par caractère, rythme irrégulier (pauses aux espaces et à la ponctuation)
async function typeText(page, text, base = 48) {
  for (const ch of text) {
    await page.keyboard.type(ch);
    let d = rnd(base * 0.6, base * 1.4);
    if (ch === " ") d += base * 0.9;
    else if (";|&>".includes(ch)) d += base * 0.6;
    await sleep(page, d);
  }
}

// Terminal web (ttyd) : saisie lisible d'une commande, touche Entrée affichée, puis attente
async function term(page, cmd, waitMs, opts = {}) {
  await page.locator(".xterm-helper-textarea, textarea").first().focus().catch(() => {});
  await typeText(page, cmd, opts.delay || 48);
  await sleep(page, 380);
  await press(page, "Enter");
  await sleep(page, waitMs);
}

// ---------------------------------------------------------------- API du contrôleur
async function apiGet(page, path) {
  const r = await page.request.get(API + path);   // contexte de requête Playwright : pas de CORS
  return r.json();
}

// attente coupée au montage : l'enregistrement est en pause pendant que la condition se réalise
async function skipUntil(page, fn, timeoutMs, stepMs = 500) {
  if (REC) { await REC.snap(); REC.pause(); }
  await waitUntil(page, fn, timeoutMs, stepMs);
  if (REC) await REC.resume();
}

async function waitUntil(page, fn, timeoutMs, stepMs = 1000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    try { if (await fn()) return true; } catch (e) { /* réessai */ }
    await page.waitForTimeout(stepMs);
  }
  return false;
}
