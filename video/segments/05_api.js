// Segment 5 – API REST sécurisée (~1 min 15)
// Un réseau actif est nécessaire pour interroger les liens : on relance le scénario E2 en arrière-plan.
await goto(page, "http://127.0.0.1:8090/video/cards.html#part4", 300);
const rec = await recorder(page, "05_api");
await page.waitForTimeout(3500);
await goto(page, "http://127.0.0.1:7681/", 1000);
await caption(page, "Un réseau actif est nécessaire : on relance le scénario E2 en arrière-plan",
  "sans topologie Mininet en cours, le contrôleur ne connaît aucun lien et répond 404 not_found");
await term(page, "clear; setsid make demo > /tmp/demo2.log 2>&1 < /dev/null & sleep 1; echo 'Scénario E2 lancé'", 1500);
await skipUntil(page, async () => (await apiGet(page, "/health")).switches === 6, 60000);

await caption(page, "Lecture libre (sans jeton) : état du contrôleur", "GET /api/v1/health – 6 commutateurs découverts, stratégie S3");
await term(page, "clear; curl -s localhost:8080/api/v1/health; echo", 3500, { delay: 40 });
await skipUntil(page, async () => {
  const t = await apiGet(page, "/topology");
  return (t.switches.find((s) => s.name === "s2") || {}).risk >= 0.85;
}, 90000);
await caption(page, "Lecture libre : explication du score du lien s2 → s3 pendant l'attaque",
  "part de chaque indicateur (z1…z5, Isolation Forest) · risque brut, mémorisé, effectif · lien exclu car R_eff ≥ R_max = 0,8");
await term(page, "curl -s localhost:8080/api/v1/links/s2:2-s3:1/risk | python3 -m json.tool | head -26", 9000, { delay: 40 });

await caption(page, "Écriture sans jeton → 401 : refusée et journalisée", "PUT /api/v1/strategy sans en-tête Authorization");
await term(page, "clear; curl -s -w ' -> HTTP %{http_code}\\n' -X PUT -d '{\"strategy\":\"hop\"}' localhost:8080/api/v1/strategy", 4500, { delay: 40 });
await caption(page, "Écriture avec le jeton et une valeur valide → 204 : acceptée", "κ = 4 (valeur par défaut, poids du risque dans le coût) : rien ne change dans le routage");
await term(page, "curl -s -w 'HTTP %{http_code}\\n' -X PUT -H 'Authorization: Bearer changeme-token' -d '{\"kappa\":4}' localhost:8080/api/v1/params", 4000, { delay: 40 });
await caption(page, "Jeton valide mais valeur invalide → 400 : refusée, paramètres inchangés",
  "κ doit être ≥ 0 (un κ négatif rendrait les liens à risque moins chers) : le jeton ne dispense pas de la validation");
await term(page, "curl -s -w ' -> HTTP %{http_code}\\n' -X PUT -H 'Authorization: Bearer changeme-token' -d '{\"kappa\":-1}' localhost:8080/api/v1/params", 5000, { delay: 40 });
await caption(page, "Vérification : κ vaut toujours 4", "GET /api/v1/params");
await term(page, "curl -s localhost:8080/api/v1/params; echo", 5000, { delay: 40 });
await hideCaption(page);
return await rec.stop();
