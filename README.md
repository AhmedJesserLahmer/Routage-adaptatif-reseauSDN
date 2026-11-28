# Routage adaptatif sensible au risque dans un réseau SDN

**Projet n° 11 – GL3 Réseaux et Ingénierie des Protocoles – 2026/2027**
Mininet · Open vSwitch · Ryu · scikit-learn · Prometheus · Grafana

Ce dépôt contient l'implémentation complète du dossier de conception
(`Routage adaptatif réseau SDN.pdf`) : un contrôleur SDN Ryu qui calcule les chemins
selon le délai, la bande passante disponible et les pertes, estime un **score de risque
explicable** pour chaque lien et chaque commutateur, l'intègre au coût de routage avec une
**décroissance exponentielle**, et évite progressivement les zones attaquées par un flooding
contrôlé, tout en restant comparable au routage classique.

Ce document explique **pas à pas** comment installer, déployer, exécuter et tester la solution.

## Livrables

| Livrable | Emplacement |
|----------|-------------|
| Readme d'installation et d'exécution | ce fichier (`README.md`) |
| Vidéo d'installation et de démonstration (9 min, MP4 1280×720) | `video/demo.mp4` |
| Implémentation | `controller/`, `lab/`, `monitoring/`, `docker-compose.yml`, `Makefile` |
| Rapport scientifique (article IEEE deux colonnes, 12 pages, texte en noir, LaTeX + PDF) | `report/rapport.pdf` (sources : `report/rapport.tex`, `report/sections/`) |
| Données de la campagne (75 exécutions) | `results/summary.json`, `results/runs.csv`, `results/raw_runs.tar.xz` |

### Résultats principaux (stratégie S3, scénario E2 – flooding, 5 répétitions)

| Indicateur | Cible du dossier | Mesure |
|------------|------------------|--------|
| Débit des flux légitimes | ≥ 80 % du nominal | 105,9 ± 1,8 % |
| Pertes UDP | < 2 % | 0,00 % |
| Disponibilité HTTP | ≥ 99 % | 99,8 % |
| Détection (R_s2 ≥ R_max) | < 6 s | 4,2 ± 1,0 s |
| Réaction (premier reroutage) | < 5 s | 2,2 ± 1,5 s |
| Récupération (R < 0,2, scénario E4) | ≈ 140 s | 140,8 ± 8,5 s |
| Surcharge de contrôle | < 5 % du canal | 0,82 % |
| Latence | ≤ +30 % | +162 % (non atteint : le seul chemin sain est 2,4 fois plus long) |

En comparaison, le routage au nombre de sauts (S1) ne conserve que 60 % du débit du client exposé h1,
et le routage de performance seul (S2) réagit en 15 s avec deux fois plus de reroutages.

---

## Sommaire

1. [Architecture](#1-architecture)
2. [Prérequis](#2-prérequis)
3. [Installation pas à pas](#3-installation-pas-à-pas)
4. [Vérifier le déploiement](#4-vérifier-le-déploiement)
5. [Utiliser le système](#5-utiliser-le-système)
6. [Scénarios d'attaque et campagnes d'évaluation](#6-scénarios-dattaque-et-campagnes-dévaluation)
7. [Tests unitaires](#7-tests-unitaires)
8. [Paramètres](#8-paramètres)
9. [API REST](#9-api-rest)
10. [Dépannage](#10-dépannage)
11. [Arrêt et nettoyage](#11-arrêt-et-nettoyage)
12. [Régénérer la vidéo de démonstration](#12-régénérer-la-vidéo-de-démonstration)
13. [Arborescence du dépôt](#13-arborescence-du-dépôt)

---

## 1. Architecture

Quatre conteneurs Docker reliés par un **réseau de gestion isolé** `192.168.11.0/24`
(hors bande : le plan de données Mininet `10.11.0.0/24` ne le traverse jamais).

| Conteneur         | Adresse            | Rôle                                                         | Ports publiés         |
|-------------------|--------------------|--------------------------------------------------------------|-----------------------|
| `risk-controller` | 192.168.11.10      | Ryu 4.34 + application `RiskRouter` (Python 3.9)             | 8080 (API + UI), 8000 (/metrics) |
| `risk-lab`        | 192.168.11.40      | Mininet 2.3 + Open vSwitch 2.17 (privilégié), iperf3, hping3 | –                     |
| `risk-prometheus` | 192.168.11.20      | Collecte des métriques toutes les 2 s                        | 9090                  |
| `risk-grafana`    | 192.168.11.30      | Trois tableaux de bord provisionnés                          | 3000                  |

Topologie émulée (figure 4.1 du dossier) : six commutateurs OpenFlow 1.3, sept hôtes.

```
                 a1     a2
                   \   /
                    s6
                    | 100M/2ms
        h1 \        s2         
            s1 ----/  \---- s3 -- srv
        h2 /  100M/5ms  100M/5ms
            |      \ 50M/10ms   |
    100M/8ms|        \          |100M/8ms
            s4 -------------- s5 -- web2
            |      100M/8ms
            h3
```

Le chemin court `s1-s2-s3` est exposé aux attaquants (`a1`, `a2` sur `s6` → `s2`) ;
le chemin `s1-s4-s5-s3` reste sain.

Modules du contrôleur (`controller/`) :

| Module (fichier)                     | Rôle |
|--------------------------------------|------|
| `apps/risk_router_app.py`            | Application Ryu : Topology Discovery (LLDP), proxy ARP, Stats Collector (PORT/FLOW_STATS toutes les 2 s, sondes de délai et de pertes calibrées), Flow Manager (make-before-break), boucle périodique |
| `apps/rest_api.py`                   | API REST `/api/v1` (jeton porteur sur les écritures) et tableau de bord `/ui/` |
| `riskrouter/risk_engine.py`          | Indicateurs z1…z5, score `r = 0,6·r_règle + 0,4·r_IF` (Isolation Forest), décroissance `R ← max(r, R·e^(−λΔt))`, explications |
| `riskrouter/path_computer.py`        | Coûts par stratégie (hop / perf / risk), Dijkstra, exclusion `R_eff ≥ R_max`, repli de risque minimal, hystérésis |
| `riskrouter/cost.py`                 | Équations 5.1, 5.3, 5.4 et 5.5 (fonctions pures) |
| `riskrouter/journal.py`              | Persistance SQLite (MLD/MPD : lien, mesure, score_risque, chemin, flux, décision, événement) |
| `riskrouter/metrics.py`              | Exporter Prometheus (`link_risk`, `link_cost`, `node_risk`, `path_changes_total`, `of_messages_total`…) |

---

## 2. Prérequis

| Élément                     | Version / valeur                                                                      |
|-----------------------------|---------------------------------------------------------------------------------------|
| Système                     | Linux 64 bits (testé : Ubuntu 26.04 avec Docker Desktop 4.x ; Ubuntu 22.04 avec Docker Engine) |
| Docker                      | ≥ 24, avec **Docker Compose v2** (`docker compose version`)                           |
| Mémoire allouée à Docker    | 3 Go recommandés pour la construction des images ; 2 Go suffisent à l'exécution (environ 700 Mo utilisés) |
| Processeur                  | 4 cœurs recommandés                                                                   |
| Module noyau                | `openvswitch` (intégré au noyau de Docker Desktop ; `sudo modprobe openvswitch` sous Docker Engine natif) |
| Ports libres sur l'hôte     | 8080, 8000, 9090, 3000                                                                |
| Accès Internet              | uniquement pendant la construction des images (paquets Debian/Ubuntu et PyPI)        |

Aucune installation de Mininet, d'Open vSwitch ou de Ryu n'est nécessaire sur l'hôte : tout est
dans les images.

---

## 3. Installation pas à pas

### Étape 1 – Récupérer le projet

```bash
git clone <url-du-dépôt> Reseau-adaptatif-SDN
cd Reseau-adaptatif-SDN
```

(ou décompresser l'archive remise, puis `cd Reseau-adaptatif-SDN`).

### Étape 2 – Démarrer Docker et vérifier les prérequis

Avec Docker Desktop : lancer l'application (ou `systemctl --user start docker-desktop`) et,
dans *Settings → Resources*, allouer au moins 3 Go de mémoire.
Avec Docker Engine natif : `sudo systemctl start docker` puis `sudo modprobe openvswitch`.

```bash
make check
```

Toutes les lignes doivent être au vert ; « Module noyau openvswitch : oui » est indispensable.

### Étape 3 – Choisir le jeton de l'API (recommandé)

Les routes d'écriture de l'API (changement de stratégie, de paramètres, remise à zéro) exigent un
jeton porteur. Créez un fichier `.env` à la racine (il n'est pas versionné) :

```bash
cat > .env <<'EOF'
RISK_API_TOKEN=mon-jeton-secret
GRAFANA_ADMIN_USER=admin
GRAFANA_ADMIN_PASSWORD=mon-mot-de-passe
EOF
```

Sans `.env`, les valeurs par défaut sont `changeme-token` et `admin` / `admin-sdn`.

### Étape 4 – Construire les images

```bash
make build
```

Construit successivement `risk-sdn/controller:1.0` (Ryu, scikit-learn, networkx…) puis
`risk-sdn/lab:1.0` (Mininet, Open vSwitch, iperf3, hping3). Durée : 3 à 6 minutes selon la
connexion. Les images Prometheus et Grafana sont téléchargées à l'étape suivante.

### Étape 5 – Démarrer la plateforme

```bash
make up
```

Les quatre conteneurs démarrent : le contrôleur écoute OpenFlow sur `192.168.11.10:6653`,
Open vSwitch est lancé dans `risk-lab`, Prometheus collecte `:8000/metrics` et Grafana charge
ses trois tableaux de bord.

### Étape 6 – Lancer la topologie et vérifier la connectivité

```bash
make smoke
```

Ce test démarre la topologie Mininet, attend la découverte LLDP (6 commutateurs, 14 liens
orientés), vérifie les pings `h1, h2, h3, a1 → srv` et affiche l'état mesuré des liens, puis
arrête la topologie. Il doit se terminer par `SMOKE OK`.

Pour une topologie interactive (CLI Mininet, `exit` pour quitter) :

```bash
make cli
mininet> pingall
mininet> h1 ping -c 3 srv
```

---

## 4. Vérifier le déploiement

| Vérification            | Commande / URL                                          | Résultat attendu                        |
|-------------------------|---------------------------------------------------------|-----------------------------------------|
| Conteneurs              | `make status`                                           | 4 conteneurs `running`, JSON `"status": "ok"` |
| Tableau de bord web     | <http://localhost:8080/ui/>                             | Carte de la topologie (pendant `make cli` ou une campagne) |
| Métriques               | `curl -s localhost:8000/metrics \| grep link_risk`     | Une série par lien                      |
| Prometheus              | <http://localhost:9090/targets>                         | Cible `risk-router` à l'état **UP**     |
| Grafana                 | <http://localhost:3000> (admin / mot de passe de `.env`) | Dossier « SDN sensible au risque » avec 3 tableaux de bord |
| Tests unitaires         | `make test`                                             | 59 tests réussis, couverture ≥ 70 %     |

---

## 5. Utiliser le système

### 5.1 Tableau de bord web (`http://localhost:8080/ui/`)

Thème sombre « Graphite & lime » (un seul accent néon), logo « Sonde » (`controller/web/logo.svg` :
arcs de mesure du risque et route active), animations discrètes (flux qui circulent, commutateurs
exclus qui pulsent).

* **Bannière** : stratégie active, son icône et sa règle (S1 hop-count : plus court chemin en sauts,
  ignore le risque ; S2 performance : délai, bande passante, pertes ; S3 risque : coût de performance
  pondéré par le risque, lien exclu si R ≥ R_max).
* **Topologie et risque** : couleur des liens selon `R_eff` (vert < 0,2 ; orange ; rouge ≥ `R_max`,
  pointillés = lien exclu), risque de chaque commutateur, chemins courants des flux h1, h2, h3.
* **Indicateurs clés** : stratégie active, risque de s2, liens exclus, reroutages.
* **Explication du score** : cliquer un lien affiche la contribution de chaque indicateur
  (z1…z5, Isolation Forest) au score brut.
* **Journal des reroutages** : heure, flux, nouveau chemin, motif (`risque`, `performance`,
  `panne`) et gain de coût.
* **Changer de stratégie** : dans la bannière, choisir S1/S2/S3, saisir le jeton API, « Appliquer »
  ou Entrée (sans jeton : refus 401, tentative journalisée).

### 5.2 Grafana (`http://localhost:3000`)

1. *Carte des risques par lien* : risque des nœuds et liens, indicateurs de s2, coûts.
2. *Performance des liens et flux légitimes* : délai, bande passante disponible, débit, pertes.
3. *Décisions de routage et surcharge de contrôle* : reroutages par motif, messages OpenFlow/s,
   part du canal de contrôle (< 5 % attendu).

### 5.3 Générer du trafic à la main (CLI Mininet)

```bash
make cli
mininet> srv iperf3 -s -D
mininet> h1 iperf3 -c 10.11.0.100 -b 30M -t 60 &
mininet> a1 hping3 --udp -p 9 -d 1000 -i u100 10.11.0.100 &      # flooding UDP borné
mininet> a2 hping3 -S -p 80 --rand-source -i u1000 10.11.0.100 & # SYN flood usurpé
```

Observer le tableau de bord : le risque de s2 dépasse 0,8 en quelques secondes et h1 est
rerouté par `s1-s4-s5-s3`. Arrêter l'attaque (`a1 pkill hping3`, `a2 pkill hping3`) :
le risque décroît avec une demi-vie de 60 s.

> Le flooding est **confiné** au réseau émulé 10.11.0.0/24 : les hôtes Mininet n'ont aucune
> route vers l'extérieur. Ne jamais diriger ces outils vers un réseau réel.

---

## 6. Scénarios d'attaque et campagnes d'évaluation

| Scénario | Description (table 8.1)                                                       | Durée  |
|----------|--------------------------------------------------------------------------------|--------|
| E0       | Nominal : h1 TCP 30 Mbit/s, h2 UDP 20 Mbit/s, h3 TCP 30 Mbit/s → srv          | 60 s   |
| E1       | Dégradation Netem sur s2–s3 : +20 ms, 2 % de pertes à t = 20 s                 | 80 s   |
| E2       | Flooding UDP (a1, ~80 Mbit/s) + SYN flood à sources usurpées (a2) de 20 à 80 s | 100 s  |
| E3       | E2 + coupure du lien s4–s5 à t = 45 s                                          | 100 s  |
| E4       | E2 puis observation de la décroissance du risque jusqu'à 240 s                 | 240 s  |

Mesures relevées : débit iperf3 côté serveur (par seconde), RTT ping h1 → srv (5 Hz),
disponibilité HTTP (h2 → srv, 2 Hz), risque des nœuds et chemins (1 Hz), décisions de
reroutage, volume OpenFlow.

```bash
# démonstration rapide (≈ 2 min) : E2 avec la stratégie sensible au risque
make demo
# même scénario en partant de S1 (hop-count), pour activer S3 à la main depuis le tableau de bord
make demo DEMO_STRATEGY=hop

# campagne complète : 5 scénarios × 3 stratégies × 5 répétitions (≈ 3 h)
make campaign
# sous-ensemble : make campaign SCENARIO=E2,E4 STRATEGY=hop,risk REPS=3

# indicateurs (moyenne ± IC 95 %), tables LaTeX et figures dans results/
make analyze
```

Chaque exécution écrit `results/raw/<scénario>_<stratégie>_<répétition>.json` ; une campagne
interrompue reprend où elle s'était arrêtée (les fichiers existants sont conservés).

---

## 7. Tests unitaires

```bash
make test
```

59 tests `pytest` couvrent le modèle de coût, le Risk Engine (normalisation, décroissance,
explicabilité, mode dégradé de l'Isolation Forest), le Path Computer (stratégies, exclusion,
repli, pannes, hystérésis), la validation des paramètres, le journal SQLite et l'exporter.
Couverture mesurée : 98 % du paquet `riskrouter` (Risk Engine 99 %, Path Computer 96 %).

---

## 8. Paramètres

Fichier `controller/config/params.json` (rechargé au démarrage du contrôleur) ; les paramètres
marqués « API » sont modifiables à chaud par `PUT /api/v1/params`.

| Paramètre       | Valeur | Rôle                                         | API |
|-----------------|--------|----------------------------------------------|-----|
| `period_s`      | 2 s    | Période de collecte Δt                        |     |
| `alpha/beta/gamma` | 0,5 / 0,3 / 0,2 | Pondération du coût de performance | oui |
| `kappa`         | 4      | Poids du risque dans le coût                  | oui |
| `r_max`         | 0,8    | Seuil d'exclusion                             | oui |
| `half_life_s`   | 60 s   | Demi-vie du risque                            | oui |
| `theta`         | 0,15   | Gain minimal de reroutage                     | oui |
| `t_dwell_s`     | 10 s   | Délai minimal entre deux changements          | oui |
| `weights`, `bias` | [3,3,2,2,2], 4 | Poids publiés du score par règle   |     |
| `strategy`      | `risk` | Stratégie initiale (ou variable `RISK_STRATEGY`) |  |

---

## 9. API REST

Base : `http://localhost:8080/api/v1` (depuis le réseau de gestion : `http://192.168.11.10:8080/api/v1`).

```bash
TOKEN=changeme-token     # ou la valeur de RISK_API_TOKEN
curl -s localhost:8080/api/v1/topology | python3 -m json.tool
curl -s localhost:8080/api/v1/links
curl -s localhost:8080/api/v1/links/s2:2-s3:1/risk          # score et contributions
curl -s "localhost:8080/api/v1/decisions?since=0"
curl -s "localhost:8080/api/v1/paths?src=10.11.0.11&dst=10.11.0.100"   # k = 3 chemins
curl -s -X PUT -H "Authorization: Bearer $TOKEN" -d '{"strategy":"hop"}' localhost:8080/api/v1/strategy
curl -s -X PUT -H "Authorization: Bearer $TOKEN" -d '{"kappa":6,"half_life_s":30}' localhost:8080/api/v1/params
curl -s -X PUT -d '{"strategy":"hop"}' localhost:8080/api/v1/strategy      # -> 401, tentative journalisée
```

| Méthode | Route                 | Codes          |
|---------|-----------------------|----------------|
| GET     | `/health`, `/topology`, `/links`, `/nodes`, `/flows`, `/strategy`, `/params`, `/events` | 200 |
| GET     | `/links/{id}/risk`    | 200, 404       |
| GET     | `/decisions?since=t`, `/paths?src=&dst=` | 200, 400 |
| PUT     | `/strategy`, `/params` | 204, 400, 401 |
| POST    | `/reset`              | 204, 401       |

Erreurs : `{"error": "invalid_param", "detail": "kappa must be in [0, 100]"}`.

---

## 10. Dépannage

| Symptôme | Cause probable | Solution |
|----------|----------------|----------|
| `make check` : module openvswitch « non » | Docker Engine natif sans module | `sudo modprobe openvswitch` |
| `risk-lab` redémarre en boucle | conteneur non privilégié ou `/lib/modules` absent | vérifier `privileged: true` dans `docker-compose.yml` |
| `SMOKE ECHEC`, `links: 0` | contrôleur injoignable | `make logs`, vérifier que `risk-controller` écoute sur 6653 |
| Ports 8080/3000 occupés | autre service local | arrêter le service ou modifier `ports:` |
| Mininet refuse de démarrer (« File exists ») | session précédente non nettoyée | `make clean` |
| Grafana « No data » | aucune topologie active | lancer `make cli` ou `make demo` |
| Avertissements `sch_htb: quantum ... is big` | message normal de `tc` avec TCLink | à ignorer |

---

## 11. Arrêt et nettoyage

```bash
make down              # arrête et supprime les conteneurs (les images restent)
make clean             # nettoie Mininet et le journal SQLite local
docker image rm risk-sdn/controller:1.0 risk-sdn/lab:1.0   # supprime les images
```

---

## 12. Régénérer la vidéo de démonstration

La vidéo est produite par des segments Playwright (`video/segments/*.js`) exécutés par l'outil
`browser_run_code` du serveur Playwright MCP. Le screencast de Chrome (jusqu'à 60 i/s) est envoyé à
`video/frame_server.py`, qui écrit les images horodatées dans `video/work/` ; ffmpeg les assemble
ensuite en MP4 à 60 i/s. Les fonctions communes (`_helpers.js`) ajoutent les fondus entre les pages, la frappe
caractère par caractère, le badge de la touche Entrée, le curseur animé (onde au clic) et
l'encadré qui montre le résultat de chaque action.

```bash
python3 video/build_segments.py      # assemble chaque segment avec les fonctions communes
python3 video/frame_server.py &      # réception des images sur 127.0.0.1:8099
# ttyd sur 127.0.0.1:7681 et un serveur statique sur 127.0.0.1:8090 à la racine du dépôt,
# puis exécuter video/work/01_intro.js … 06_results.js avec browser_run_code (fenêtre 1280×720)
./video/make_video.sh                # -> video/demo.mp4
```

## 13. Arborescence du dépôt

```
.
├── Routage adaptatif réseau SDN.pdf   dossier de conception
├── docker-compose.yml                 plateforme (réseau de gestion 192.168.11.0/24)
├── Makefile                           une commande par étape
├── scripts/check_prereqs.sh           vérification des prérequis
├── controller/                        contrôleur Ryu (image risk-sdn/controller)
│   ├── apps/                          application RiskRouter et API REST
│   ├── riskrouter/                    Risk Engine, Path Computer, coût, journal, exporter
│   ├── web/                           tableau de bord web (/ui/)
│   ├── config/params.json             paramètres de conception
│   └── tests/                         tests unitaires pytest
├── lab/                               laboratoire Mininet (image risk-sdn/lab)
│   ├── topo.py                        topologie RiskTopo
│   ├── smoke_test.py                  test de fumée
│   ├── campaign.py                    scénarios E0–E4
│   └── analyze.py                     indicateurs, IC 95 %, figures
├── monitoring/                        Prometheus et Grafana (provisionnement)
├── results/                           synthèse de campagne (summary.json, runs.csv, tables, figures, raw_runs.tar.xz)
├── report/                            rapport scientifique LaTeX, gabarit IEEEtran fourni (rapport.pdf)
└── video/                             démonstration (demo.mp4) et scripts d'enregistrement
```
