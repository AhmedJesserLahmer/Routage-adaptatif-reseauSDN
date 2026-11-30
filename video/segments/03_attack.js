// Segment 3 – flooding sur le tableau de bord : départ en S1, l'opérateur active S3 avec le jeton (~3 min)
await goto(page, "http://127.0.0.1:8090/video/cards.html#part2", 300);
const rec = await recorder(page, "03_attack");
await page.waitForTimeout(3500);
await goto(page, "http://127.0.0.1:7681/", 1000);
await caption(page, "Lancement du scénario E2 en partant de la stratégie S1 (hop-count)", "trafic légitime h1 TCP 30 Mbit/s, h2 UDP 20 Mbit/s, h3 TCP 30 Mbit/s → srv ; attaque à t = 20 s");
await term(page, "clear; setsid make demo DEMO_STRATEGY=hop > /tmp/demo.log 2>&1 < /dev/null & sleep 1; echo 'Scénario E2 lancé (S1)'", 2200);

await goto(page, "http://localhost:8080/ui/", 800);
await showCursor(page);
const node = (n) => page.locator("#topo g.sw-node", { hasText: new RegExp(`^${n}`) });
const link = (a, b) => page.locator("#topo line.link", { has: page.locator("title", { hasText: new RegExp(`^(${a}–${b}|${b}–${a}) `) }) });
const seg = (s) => page.locator(`.seg-b[data-s="${s}"]`);
const pathOf = async (src) => ((await apiGet(page, "/flows")).flows.find((f) => f.ip_src === src && f.ip_dst === "10.11.0.100") || { path: {} }).path.label || "";

await caption(page, "Tableau de bord RiskRouter : la bannière affiche la stratégie active et sa règle", "S1 · hop-count = plus court chemin en nombre de sauts ; il ignore le risque et la performance");
await waitUntil(page, async () => (await apiGet(page, "/health")).strategy === "hop", 20000, 500);
await moveTo(page, page.locator("#banner-t"), { after: 200 });
await spotlight(page, page.locator(".banner-body"), "stratégie active : S1", 4000, "#9aa7b4");
await page.waitForTimeout(3500);
await waitUntil(page, async () => (await apiGet(page, "/flows")).legit >= 4, 60000);

await caption(page, "Régime nominal : h1 et h2 empruntent le chemin court s1 – s2 – s3", "tous les liens sont verts (R < 0,2) ; flux animés : h1 (bleu), h2 (violet), h3 (blanc)");
for (const n of ["s1", "s2", "s3"]) await moveTo(page, node(n), { after: 500 });
await moveTo(page, page.locator("#kpis"), { after: 400 });

await waitUntil(page, async () => {
  const t = await apiGet(page, "/topology");
  return (t.switches.find((s) => s.name === "s2") || {}).risk >= 0.8;
}, 60000, 500);
await caption(page, "Flooding UDP (a1) + SYN usurpé (a2) : le risque de s2 dépasse R_max = 0,8",
  "le risque est calculé quelle que soit la stratégie (liens marqués exclus), mais S1 l'ignore : h1 et h2 restent sur s1 – s2 – s3, aucun reroutage");
await moveTo(page, node("s2"), { after: 200 });
await spotlight(page, node("s2"), "s2 attaqué : R ≥ R_max", 4000, "#ff6f61");
await page.waitForTimeout(2500);
for (const n of ["s1", "s2", "s3"]) await moveTo(page, node(n), { after: 400 });
await spotlight(page, page.locator("#kpis .kpi").nth(4), "aucun nouveau reroutage", 3000, "#ff6f61");
await moveTo(page, page.locator("#kpis .kpi").nth(4), { after: 3000 });

await caption(page, "L'opérateur active S3 (risque) depuis la bannière", "1) choix de S3 puis clic sur « Appliquer » sans jeton → refus 401, tentative journalisée");
await click(page, seg("risk"), { after: 600 });
await click(page, page.getByRole("button", { name: "Appliquer" }), { after: 900 });
await spotlight(page, page.locator("#strategy-msg"), "refusé", 2800, "#ff6f61");
await page.waitForTimeout(2800);
await caption(page, "L'opérateur active S3 (risque) depuis la bannière", "2) saisie du jeton porteur puis Entrée → stratégie appliquée (204)");
await click(page, page.locator("#token"), { after: 300 });
await typeText(page, TOKEN, 70);
await page.waitForTimeout(300);
await press(page, "Enter");
await waitUntil(page, async () => (await apiGet(page, "/health")).strategy === "risk", 5000, 300);
await page.waitForTimeout(1500);
await spotlight(page, page.locator(".banner-body"), "S3 active", 3500, "#c6f36a");
await moveTo(page, page.locator("#banner-t"), { after: 1500 });

await waitUntil(page, async () => (await pathOf("10.11.0.11")).includes("s4"), 15000, 500);
await caption(page, "S3 exclut s2 : h1 et h2 sont reroutés par s1 – s4 – s5 – s3 en quelques secondes",
  "reroutage automatique make-before-break (2,2 s en moyenne sur la campagne, S3 active dès le départ)");
for (const n of ["s1", "s4", "s5", "s3"]) await moveTo(page, node(n), { after: 450 });
await spotlight(page, page.locator("#kpis .kpi").nth(4), "nouveaux reroutages", 3000, "#c6f36a");
await page.waitForTimeout(3000);

await caption(page, "Clic sur un lien : explication de son score", "contribution de chaque indicateur : débit z1, SYN/SYN-ACK z2, nouveaux flux z4, entropie des sources z5, Isolation Forest");
await click(page, link("s2", "s3"), { after: 700 });
await scrollTo(page, page.locator("#explain").locator(".."), "center");
await spotlight(page, page.locator("#explain"), "explication du lien s2 → s3", 6000);
await moveTo(page, page.locator("#explain"), { dx: 60, after: 6000 });

await caption(page, "Journal des reroutages (make-before-break)", "chaque décision est horodatée, motivée (risque / performance / panne) et persistée dans SQLite");
await moveTo(page, page.locator("#decisions tbody tr").first(), { after: 300 });
await spotlight(page, page.locator("#decisions tbody tr").first(), "dernière décision : motif risque", 4500);
await page.waitForTimeout(2500);
await moveTo(page, page.locator("#flows tbody"), { after: 300 });
await spotlight(page, page.locator("#flows"), "chemins actuels des flux", 4500);
await page.waitForTimeout(4000);
await scrollTop(page);

await caption(page, "Le trafic légitime est préservé pendant l'attaque", "a1 et a2 n'ont aucun chemin sûr vers srv : leur trafic garde le chemin de moindre risque s6 – s2 – s3 (alerte no_safe_path) sans toucher h1, h2");
await moveTo(page, node("s6"), { after: 400 });
await moveTo(page, node("s2"), { after: 400 });
await moveTo(page, node("s3"), { after: 400 });
await waitUntil(page, async () => {
  const d = await apiGet(page, "/topology");
  return (d.switches.find((s) => s.name === "s2") || {}).risk < 0.86;
}, 70000, 1000);
await caption(page, "Fin de l'attaque : le risque décroît exponentiellement (T½ = 60 s)", "R(t) = max(r, R·e^(−λΔt)) – une alerte ponctuelle ne pénalise pas indéfiniment un chemin");
await moveTo(page, page.locator("#spark"), { after: 300 });
await spotlight(page, page.locator("#spark"), "risque de s2 : décroissance", 7000);
await page.waitForTimeout(14000);
await hideCaption(page);
await hideCursor(page);
return await rec.stop();
