// Segment 1 – cartes de titre et plan (~20 s)
const rec = recorder(page, "01_intro");
await goto(page, "http://127.0.0.1:8090/video/cards.html#title", 7000);
await goto(page, "http://127.0.0.1:8090/video/cards.html#plan", 10000);
await goto(page, "http://127.0.0.1:8090/video/cards.html#part1", 4000);
return await rec.stop();
