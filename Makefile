# Routage adaptatif sensible au risque – commandes usuelles (une commande par étape)
SHELL := /bin/bash
COMPOSE := COMPOSE_PARALLEL_LIMIT=1 docker compose
REPS ?= 5
SCENARIO ?= all
STRATEGY ?= all
DEMO_STRATEGY ?= risk

.PHONY: help check build up down status logs cli smoke test campaign demo analyze report clean

help:            ## Affiche cette aide
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-10s %s\n", $$1, $$2}'

check:           ## Vérifie les prérequis (Docker, compose, module openvswitch)
	@./scripts/check_prereqs.sh

build:           ## Construit les images (un service à la fois)
	$(COMPOSE) build controller
	$(COMPOSE) build lab

up:              ## Démarre contrôleur, laboratoire, Prometheus et Grafana
	@mkdir -p data results
	$(COMPOSE) up -d
	@echo "Tableau de bord : http://localhost:8080/ui/   Grafana : http://localhost:3000   Prometheus : http://localhost:9090"

down:            ## Arrête et supprime les conteneurs
	$(COMPOSE) down

status:          ## État des conteneurs et du contrôleur
	$(COMPOSE) ps
	@curl -s localhost:8080/api/v1/health && echo

logs:            ## Journaux du contrôleur
	docker logs -f --tail 100 risk-controller

cli:             ## Topologie Mininet interactive (CLI)
	docker exec -it risk-lab python3 /lab/topo.py

smoke:           ## Test de fumée : découverte + connectivité
	docker exec risk-lab python3 /lab/smoke_test.py

test:            ## Tests unitaires et couverture
	docker exec -w /app risk-controller python -m pytest --cov=riskrouter --cov-report=term-missing -p no:cacheprovider

demo:            ## Démonstration courte : E2 (DEMO_STRATEGY=risk par défaut, hop pour partir de S1)
	docker exec risk-lab sh -c 'rm -rf /results/demo && python3 /lab/campaign.py --scenario E2 --strategy $(DEMO_STRATEGY) --out /results/demo'

campaign:        ## Campagne complète (SCENARIO=all STRATEGY=all REPS=5)
	docker exec risk-lab python3 /lab/campaign.py --scenario $(SCENARIO) --strategy $(STRATEGY) --reps $(REPS) --out /results/raw

analyze:         ## Indicateurs, IC à 95 %, tables LaTeX et figures (results/)
	docker exec risk-lab python3 /lab/analyze.py --raw /results/raw --out /results

report:          ## Compile le rapport LaTeX (report/rapport.pdf)
	cd report && pdflatex -interaction=nonstopmode rapport.tex >/dev/null && bibtex rapport >/dev/null && pdflatex -interaction=nonstopmode rapport.tex >/dev/null && pdflatex -interaction=nonstopmode rapport.tex >/dev/null && echo "report/rapport.pdf"

clean:           ## Nettoie Mininet et l'état local (journal, résultats bruts conservés)
	-docker exec risk-lab mn -c
	rm -f data/journal.db*
