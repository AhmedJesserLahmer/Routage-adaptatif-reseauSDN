// Segment 4 – supervision Prometheus et Grafana (~1 min 15)
// Fenêtre fixe : TO = fin de la démonstration de flooding (fixer DEMO_TO pour une nouvelle prise).
const DEMO_TO = typeof GRAFANA_TO !== "undefined" ? GRAFANA_TO : 1795833706000;
const WIN = `from=${DEMO_TO - 600000}&to=${DEMO_TO}`;
await goto(page, "http://127.0.0.1:8090/video/cards.html#part3", 300);
const rec = recorder(page, "04_monitoring");
await page.waitForTimeout(4000);
await goto(page, "http://localhost:9090/targets", 1500);
await caption(page, "Prometheus collecte /metrics du contrôleur toutes les 2 s", "cible risk-router : UP");
await page.waitForTimeout(7000);
await page.context().clearCookies();
await goto(page, "http://localhost:3000/login", 1000);
await caption(page, "Grafana : comptes nominatifs, rôle Viewer par défaut", "");
await page.waitForTimeout(2500);
// connexion par l'API (cookie partagé avec la page) : pas d'attente bloquante sur le formulaire
await page.request.post("http://localhost:3000/login", { data: { user: "admin", password: "admin-sdn" }, timeout: 10000 }).catch(() => {});
await goto(page, `http://localhost:3000/d/risk-map?orgId=1&${WIN}&kiosk`, 6000);
await caption(page, "Tableau de bord 1 – carte des risques", "pic de risque de s2, s3 et s6 pendant le flooding puis décroissance ; liens exclus ; indicateurs de s2");
await page.waitForTimeout(16000);
await goto(page, `http://localhost:3000/d/flow-perf?orgId=1&${WIN}&kiosk`, 6000);
await caption(page, "Tableau de bord 2 – performance des liens", "délai, bande passante disponible, débit et pertes mesurés par sondes et compteurs OpenFlow");
await page.waitForTimeout(13000);
await goto(page, `http://localhost:3000/d/decisions?orgId=1&${WIN}&kiosk`, 6000);
await caption(page, "Tableau de bord 3 – décisions et surcharge de contrôle", "reroutages par motif · messages OpenFlow/s · canal de contrôle utilisé ≈ 1 % (cible < 5 %)");
await page.waitForTimeout(15000);
await hideCaption(page);
return await rec.stop();
