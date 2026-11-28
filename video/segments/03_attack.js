// Segment 3 – démonstration du flooding sur le tableau de bord (~2 min 45)
await goto(page, "http://127.0.0.1:8090/video/cards.html#part2", 300);
const rec = recorder(page, "03_attack");
await page.waitForTimeout(4000);
await goto(page, "http://127.0.0.1:7681/", 1200);
await caption(page, "Lancement du scénario E2 (stratégie S3 – risque)", "trafic légitime h1 TCP 30 Mbit/s, h2 UDP 20 Mbit/s, h3 TCP 30 Mbit/s → srv ; attaque à t = 20 s");
await term(page, "clear; setsid make demo > /tmp/demo.log 2>&1 < /dev/null & sleep 1; echo 'Scénario E2 lancé en arrière-plan'", 2500);
await goto(page, "http://localhost:8080/ui/", 1500);
await caption(page, "Tableau de bord RiskRouter", "carte des risques en temps réel · flux légitimes h1 (bleu), h2 (violet), h3 (cyan)");
await waitUntil(page, async () => (await apiGet(page, "/flows")).legit >= 4, 60000);
await caption(page, "Régime nominal : h1 et h2 empruntent le chemin court s1 – s2 – s3", "tous les liens sont verts (R < 0,2) ; les trois stratégies choisissent le même chemin");
const t0 = Date.now();
await waitUntil(page, async () => {
  const t = await apiGet(page, "/topology");
  return (t.switches.find(s => s.name === "s2") || {}).risk >= 0.8;
}, 60000, 500);
await caption(page, "Flooding UDP (a1) + SYN usurpé (a2) : le risque de s2 dépasse R_max = 0,8",
  "s2 et ses liens sont exclus (rouge, pointillés) · h1 et h2 sont reroutés par s1 – s4 – s5 – s3 en quelques secondes (2,2 s en moyenne sur la campagne)");
await page.waitForTimeout(14000);
await caption(page, "Explication du score du lien s2 → s3", "contribution de chaque indicateur : débit z1, SYN/SYN-ACK z2, nouveaux flux z4, entropie des sources z5, Isolation Forest");
await page.locator("#explain").scrollIntoViewIfNeeded();
await page.waitForTimeout(13000);
await caption(page, "Journal des reroutages (make-before-break)", "chaque décision est horodatée, motivée (risque / performance / panne) et persistée dans SQLite");
await page.locator("#decisions").scrollIntoViewIfNeeded();
await page.waitForTimeout(11000);
await page.evaluate(() => window.scrollTo(0, 0));
await caption(page, "Le trafic légitime est préservé pendant l'attaque", "le trafic suspect reste confiné sur s6 – s2 – s3 (repli de risque minimal, alerte no_safe_path)");
await waitUntil(page, async () => {
  const d = await apiGet(page, "/topology");
  return (d.switches.find(s => s.name === "s2") || {}).risk < 0.86;
}, 70000, 1000);
await caption(page, "Fin de l'attaque : le risque décroît exponentiellement (T½ = 60 s)", "R(t) = max(r, R·e^(−λΔt)) – une alerte ponctuelle ne pénalise pas indéfiniment un chemin");
await page.waitForTimeout(16000);
await hideCaption(page);
return await rec.stop();
