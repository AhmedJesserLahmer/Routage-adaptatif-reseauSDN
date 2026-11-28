// Segment 1 – cartes de titre et plan (~20 s)
await goto(page, "http://127.0.0.1:8090/video/cards.html#title", 300);
const rec = await recorder(page, "01_intro");
await page.waitForTimeout(6500);
await goto(page, "http://127.0.0.1:8090/video/cards.html#plan", 10000);
await goto(page, "http://127.0.0.1:8090/video/cards.html#part1", 3500);
return await rec.stop();
