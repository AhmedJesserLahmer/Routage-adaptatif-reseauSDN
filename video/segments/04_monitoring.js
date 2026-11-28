// Segment 4 – supervision Prometheus et Grafana (~1 min 30)
await goto(page, "http://127.0.0.1:8090/video/cards.html#part3", 300);
const rec = recorder(page, "04_monitoring");
await page.waitForTimeout(4000);
await goto(page, "http://localhost:9090/targets", 1500);
await caption(page, "Prometheus collecte /metrics du contrôleur toutes les 2 s", "cible risk-router : UP");
await page.waitForTimeout(7000);
await page.context().clearCookies();
await goto(page, "http://localhost:3000/login", 1500);
await caption(page, "Grafana : comptes nominatifs, rôle Viewer par défaut", "");
if (await page.locator("input[name=user]").count()) {
  await page.fill("input[name=user]", "admin");
  await page.fill("input[name=password]", "admin-sdn");
  await page.click("button[type=submit]");
}
await page.waitForTimeout(2500);
await goto(page, "http://localhost:3000/d/risk-map?orgId=1&refresh=5s&from=now-10m&to=now&kiosk", 6000);
await caption(page, "Tableau de bord 1 – carte des risques", "pic de risque de s2, s3 et s6 pendant le flooding puis décroissance ; liens exclus ; indicateurs de s2");
await page.waitForTimeout(16000);
await goto(page, "http://localhost:3000/d/flow-perf?orgId=1&from=now-10m&to=now&kiosk", 6000);
await caption(page, "Tableau de bord 2 – performance des liens", "délai, bande passante disponible, débit et pertes mesurés par sondes et compteurs OpenFlow");
await page.waitForTimeout(13000);
await goto(page, "http://localhost:3000/d/decisions?orgId=1&from=now-10m&to=now&kiosk", 6000);
await caption(page, "Tableau de bord 3 – décisions et surcharge de contrôle", "reroutages par motif · messages OpenFlow/s · canal de contrôle utilisé ≈ 1 % (cible < 5 %)");
await page.waitForTimeout(15000);
await hideCaption(page);
return await rec.stop();
