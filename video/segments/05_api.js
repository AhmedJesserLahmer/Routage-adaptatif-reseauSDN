// Segment 5 – API REST sécurisée (~1 min)
await goto(page, "http://127.0.0.1:8090/video/cards.html#part4", 300);
const rec = await recorder(page, "05_api");
await page.waitForTimeout(4000);
await goto(page, "http://127.0.0.1:7681/", 1200);
await caption(page, "Lecture libre : état du contrôleur et explication d'un score", "GET /api/v1/health · GET /api/v1/links/{id}/risk");
await term(page, "clear; curl -s localhost:8080/api/v1/health; echo", 3500, { delay: 40 });
await term(page, "curl -s localhost:8080/api/v1/links/s2:2-s3:1/risk | python3 -m json.tool | head -22", 7000, { delay: 40 });
await caption(page, "Écriture protégée : sans jeton → 401, tentative journalisée", "PUT /api/v1/strategy");
await term(page, "clear; curl -s -w ' -> HTTP %{http_code}\\n' -X PUT -d '{\"strategy\":\"hop\"}' localhost:8080/api/v1/strategy", 5000, { delay: 40 });
await caption(page, "Avec le jeton porteur : changement de stratégie (204) et validation des paramètres (400)", "Authorization: Bearer &lt;jeton&gt;");
await term(page, "curl -s -w 'HTTP %{http_code}\\n' -X PUT -H 'Authorization: Bearer changeme-token' -d '{\"strategy\":\"perf\"}' localhost:8080/api/v1/strategy", 4500, { delay: 40 });
await term(page, "curl -s -w ' -> HTTP %{http_code}\\n' -X PUT -H 'Authorization: Bearer changeme-token' -d '{\"kappa\":-1}' localhost:8080/api/v1/params", 5000, { delay: 40 });
await term(page, "curl -s -X PUT -H 'Authorization: Bearer changeme-token' -d '{\"strategy\":\"risk\"}' localhost:8080/api/v1/strategy; curl -s localhost:8080/api/v1/strategy; echo", 6000, { delay: 40 });
await hideCaption(page);
return await rec.stop();
