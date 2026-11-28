// Fonctions communes des segments vidéo (concaténées en tête de chaque segment par build_segments.py).
// Chaque segment est une fonction `async (page) => {...}` exécutée par l'outil Playwright MCP :
// les images sont capturées en continu (JPEG horodatés), puis assemblées par ffmpeg (make_video.sh).
const ROOT = "/home/jesser/Bureau/workspace storage/Reseau-adaptatif-SDN/video/work";
const API = "http://localhost:8080/api/v1";
const TOKEN = "changeme-token";

function recorder(page, name) {
  const dir = `${ROOT}/${name}`;
  let on = true, i = 0;
  const loop = (async () => {
    while (on) {
      const t = Date.now();
      try {
        await page.screenshot({ path: `${dir}/f${String(i).padStart(5, "0")}_${t}.jpg`, type: "jpeg", quality: 82 });
        i++;
      } catch (e) { /* navigation en cours : image sautée */ }
      const dt = Date.now() - t;
      if (dt < 160) await page.waitForTimeout(160 - dt);
    }
  })();
  return { stop: async () => { on = false; await loop; return i; } };
}

async function caption(page, text, sub) {
  await page.evaluate(([text, sub]) => {
    let el = document.getElementById("__cap");
    if (!el) {
      el = document.createElement("div");
      el.id = "__cap";
      el.style.cssText = "position:fixed;left:50%;bottom:26px;transform:translateX(-50%);z-index:2147483647;" +
        "max-width:86%;background:rgba(10,14,19,.88);color:#fff;border-left:4px solid #4c9aff;border-radius:8px;" +
        "padding:12px 20px;font:600 20px/1.35 'Inter','Segoe UI',system-ui,sans-serif;box-shadow:0 6px 24px rgba(0,0,0,.45);" +
        "pointer-events:none;transition:opacity .25s";
      document.documentElement.appendChild(el);
    }
    el.innerHTML = text + (sub ? `<div style="font-weight:400;font-size:16px;color:#c9d1d9;margin-top:4px">${sub}</div>` : "");
    el.style.opacity = text ? "1" : "0";
  }, [text, sub || ""]);
}

async function hideCaption(page) { await caption(page, "", ""); }

async function goto(page, url, wait = 800) {
  await page.goto(url, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(wait);
}

// Terminal web (ttyd) : saisie lisible d'une commande puis attente
async function term(page, cmd, waitMs, opts = {}) {
  await page.locator(".xterm-helper-textarea, textarea").first().focus().catch(() => {});
  await page.keyboard.type(cmd, { delay: opts.delay || 38 });
  await page.waitForTimeout(350);
  await page.keyboard.press("Enter");
  await page.waitForTimeout(waitMs);
}

async function apiGet(page, path) {
  const r = await page.request.get(API + path);   // contexte de requête Playwright : pas de CORS
  return r.json();
}

async function waitUntil(page, fn, timeoutMs, stepMs = 1000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    try { if (await fn()) return true; } catch (e) { /* réessai */ }
    await page.waitForTimeout(stepMs);
  }
  return false;
}
