// Segment 2 – installation pas à pas dans un terminal web (~2 min 20)
await goto(page, "http://127.0.0.1:7681/", 1500);
const rec = await recorder(page, "02_install");
await caption(page, "Étape 1 – Vérifier les prérequis", "Docker, Docker Compose v2, module noyau openvswitch, ports libres");
await term(page, "make check", 9000);
await caption(page, "Étape 2 – Les commandes disponibles", "une commande par étape (exigence FC5 : campagne lancée en 1 commande)");
await term(page, "clear; make help", 6000);
await caption(page, "Étape 3 – Construire les images : make build", "controller (Ryu 4.34, scikit-learn) puis lab (Mininet, OVS 2.17) – sortie réelle enregistrée avant le tournage, rejouée en accéléré ×5 (114 s)");
await term(page, "clear; LC_ALL=C scriptreplay -d 5 --timing video/build.timing video/build.log", 26000);
await caption(page, "Étape 4 – Démarrer la plateforme", "contrôleur 192.168.11.10 · laboratoire · Prometheus .20 · Grafana .30 · « 0 commutateur » est normal ici : la topologie Mininet démarre à l'étape suivante");
await term(page, "clear; make up && sleep 8 && make status", 17000);
await caption(page, "Étape 5 – Topologie Mininet et test de fumée", "découverte LLDP : 6 commutateurs, 14 liens orientés · ping vers srv · « Error setting resource limits » est un simple avertissement de Mininet en conteneur");
await term(page, "clear; make smoke 2>&1 | grep -v htb", 50000);
await caption(page, "Étape 6 – Tests unitaires", "59 tests pytest · couverture 98 % (Risk Engine 99 %, Path Computer 96 %)");
await term(page, "clear; make test 2>&1 | tail -16", 14000);
await hideCaption(page);
return await rec.stop();
