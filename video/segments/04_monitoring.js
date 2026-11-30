// Segment 4 – supervision Prometheus et Grafana (~1 min 40)
// Fenêtre fixe des tableaux de bord : TO = fin de la démonstration de flooding
// (GRAFANA_TO peut être défini avant ce segment ; sinon l'heure du tournage).
const DEMO_TO = typeof GRAFANA_TO !== "undefined" ? GRAFANA_TO : Date.now();
await goto(page, "http://127.0.0.1:8090/video/cards.html#part3", 300);
const rec = await recorder(page, "04_monitoring");
await page.waitForTimeout(3500);

// ---- Prometheus
await goto(page, "http://localhost:9090/targets", 600);
await showCursor(page);
await caption(page, "Prometheus collecte /metrics du contrôleur toutes les 2 s", "page Status › Targets : la cible risk-router est UP");
await moveTo(page, page.getByText("UP", { exact: true }).first(), { after: 200 });
await spotlight(page, page.getByText("UP", { exact: true }).first(), "cible UP", 3000, "#c6f36a");
await page.waitForTimeout(3000);
await caption(page, "Requête PromQL : risque mémorisé de chaque commutateur", "clic sur Graph › saisie de node_risk › Entrée");
await click(page, page.locator("nav a", { hasText: "Graph" }).first(), { after: 900 });
await click(page, page.locator(".cm-content"), { after: 300 });
await typeText(page, "node_risk", 85);
await page.keyboard.press("Escape");             // ferme la liste d'autocomplétion
await page.waitForTimeout(300);
await press(page, "Enter");
await page.waitForTimeout(900);
await spotlight(page, page.locator("table").first(), "6 séries : une par commutateur", 3000);
await page.waitForTimeout(3000);
await click(page, page.locator(".nav-tabs a", { hasText: "Graph" }), { after: 1500 });
await spotlight(page, page.locator(".graph-chart, .graph, canvas").first(), "un pic par scénario lancé dans l'heure", 4000, "#ff6f61");
await moveTo(page, page.locator(".graph-chart, .graph, canvas").first(), { after: 4000 });

// ---- Grafana : connexion par le formulaire
await page.context().clearCookies();
await goto(page, "http://localhost:3000/login", 500);
await caption(page, "Grafana : comptes nominatifs, rôle Viewer par défaut", "connexion au compte administrateur");
await click(page, page.locator("input[name=user]"), { after: 200 });
await typeText(page, "admin", 80);
await click(page, page.locator("input[name=password]"), { after: 200 });
await typeText(page, "admin-sdn", 70);
await page.waitForTimeout(250);
await press(page, "Enter");
const ok = await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 8000 }).then(() => true).catch(() => false);
if (!ok) await page.request.post("http://localhost:3000/login", { data: { user: "admin", password: "admin-sdn" }, timeout: 10000 }).catch(() => {});

// fenêtre temporelle de la démonstration appliquée aux tableaux de bord ouverts par clic
await page.route("**/api/dashboards/uid/**", async (route) => {
  const r = await route.fetch();
  const j = await r.json();
  if (j.dashboard) {
    j.dashboard.time = { from: new Date(DEMO_TO - 600000).toISOString(), to: new Date(DEMO_TO).toISOString() };
    j.dashboard.refresh = "";
  }
  await route.fulfill({ response: r, json: j });
});

async function openDashboard(title, cap, sub) {
  await goto(page, "http://localhost:3000/dashboards", 300);
  await caption(page, cap, sub);
  await click(page, page.getByRole("link", { name: "SDN sensible au risque" }).first(), { after: 1200 });
  const l = page.getByRole("link", { name: title }).first();
  await click(page, l, { after: 0, real: false });
  if (REC) { await fadeOut(page); REC.pause(); }
  await l.click({ noWaitAfter: true }).catch(() => {});
  await page.waitForTimeout(3500);                // chargement des panneaux hors vidéo
  await cover(page, 1);
  await showCursor(page);
  await REC.resume();
  await fadeIn(page);
}
const panel = (t) => page.locator(`[data-testid="data-testid Panel header ${t}"]`).first();

await openDashboard("1 · Carte des risques par lien", "Tableau de bord 1 – carte des risques",
  "pic de risque de s2, s3 et s6 pendant le flooding puis décroissance ; survol : valeurs à chaque instant");
await sweep(page, panel("Risque des nœuds R_v"), 0.08, 0.6, 6500);
await spotlight(page, panel("Liens exclus"), "liens exclus", 3000, "#ff6f61");
await moveTo(page, panel("Liens exclus"), { after: 2500 });
await caption(page, "Alertes no_safe_path : compteur cumulé depuis le démarrage du contrôleur",
  "une alerte par décision de repli pour le trafic d'attaque (aucun chemin sûr) – ce n'est pas une panne");
await spotlight(page, panel("Alertes no_safe_path (cumul)"), "compteur cumulé", 3500, "#9aa7b4");
await moveTo(page, panel("Alertes no_safe_path (cumul)"), { after: 3500 });

await openDashboard("2 · Performance des liens et flux légitimes", "Tableau de bord 2 – performance des liens",
  "délai, bande passante disponible, débit et pertes mesurés par sondes et compteurs OpenFlow");
await sweep(page, panel("Débit émis par lien"), 0.08, 0.6, 6000);
await moveTo(page, panel("Délai mesuré par lien"), { after: 2500 });

await openDashboard("3 · Décisions de routage et surcharge de contrôle", "Tableau de bord 3 – décisions et surcharge de contrôle",
  "reroutages par motif · messages OpenFlow/s · canal de contrôle (cible < 5 %) · les tuiles du haut montrent la dernière valeur (scénario terminé)");
await spotlight(page, panel("Canal de contrôle utilisé"), "bien sous la cible de 5 %", 3500, "#c6f36a");
await moveTo(page, panel("Canal de contrôle utilisé"), { after: 3000 });
await sweep(page, panel("Reroutages par motif"), 0.08, 0.6, 5500);
await page.waitForTimeout(1500);
await page.unroute("**/api/dashboards/uid/**");
await hideCaption(page);
await hideCursor(page);
return await rec.stop();
