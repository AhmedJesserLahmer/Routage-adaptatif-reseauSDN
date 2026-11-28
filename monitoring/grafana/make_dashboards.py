#!/usr/bin/env python3
"""Génère les trois tableaux de bord Grafana du chapitre 7 (fichiers JSON provisionnés)."""
import json
import os

DS = {"type": "prometheus", "uid": "prometheus"}
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboards")


def ts(title, exprs, x, y, w=12, h=8, unit=None, max_=None, thresholds=None, legend="{{src}}→{{dst}}"):
    p = {
        "type": "timeseries", "title": title, "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": [{"refId": chr(65 + i), "expr": e, "legendFormat": l or legend, "datasource": DS}
                    for i, (e, l) in enumerate(exprs)],
        "fieldConfig": {"defaults": {"custom": {"lineWidth": 2, "fillOpacity": 8, "spanNulls": True},
                                     "color": {"mode": "palette-classic"}}, "overrides": []},
        "options": {"legend": {"displayMode": "table", "placement": "right", "calcs": ["lastNotNull", "max"]},
                    "tooltip": {"mode": "multi"}},
    }
    d = p["fieldConfig"]["defaults"]
    if unit:
        d["unit"] = unit
    if max_ is not None:
        d["max"], d["min"] = max_, 0
    if thresholds:
        d["thresholds"] = {"mode": "absolute", "steps": thresholds}
        d["custom"]["thresholdsStyle"] = {"mode": "dashed"}
    return p


def stat(title, expr, x, y, w=4, h=4, unit=None, thresholds=None, decimals=2):
    p = {"type": "stat", "title": title, "datasource": DS, "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "targets": [{"refId": "A", "expr": expr, "datasource": DS}],
         "options": {"colorMode": "background", "graphMode": "area", "reduceOptions": {"calcs": ["lastNotNull"]}},
         "fieldConfig": {"defaults": {"decimals": decimals}, "overrides": []}}
    if unit:
        p["fieldConfig"]["defaults"]["unit"] = unit
    if thresholds:
        p["fieldConfig"]["defaults"]["thresholds"] = {"mode": "absolute", "steps": thresholds}
    return p


RISK_STEPS = [{"color": "green", "value": None}, {"color": "orange", "value": 0.2}, {"color": "red", "value": 0.8}]


def dashboard(uid, title, panels, tags):
    return {"uid": uid, "title": title, "tags": tags, "timezone": "browser", "schemaVersion": 39,
            "refresh": "2s", "time": {"from": "now-10m", "to": "now"}, "editable": True,
            "panels": [dict(p, id=i + 1) for i, p in enumerate(panels)]}


def main():
    os.makedirs(OUT, exist_ok=True)
    risk = dashboard("risk-map", "1 · Carte des risques par lien", [
        stat("Risque s2", 'node_risk{switch="s2"}', 0, 0, thresholds=RISK_STEPS),
        stat("Risque s6", 'node_risk{switch="s6"}', 4, 0, thresholds=RISK_STEPS),
        stat("Risque s5", 'node_risk{switch="s5"}', 8, 0, thresholds=RISK_STEPS),
        stat("Liens exclus", "sum(link_excluded)", 12, 0, decimals=0,
             thresholds=[{"color": "green", "value": None}, {"color": "red", "value": 1}]),
        stat("Stratégie (1=risk)", 'routing_strategy{strategy="risk"}', 16, 0, decimals=0),
        stat("Alertes no_safe_path (cumul)", "no_safe_path_total", 20, 0, decimals=0),
        ts("Risque des nœuds R_v", [("node_risk", "{{switch}}")], 0, 4, 12, 9, max_=1, thresholds=RISK_STEPS),
        ts("Risque effectif des liens R_eff", [("link_risk", None)], 12, 4, 12, 9, max_=1, thresholds=RISK_STEPS),
        ts("Indicateurs normalisés de s2", [('risk_indicator{switch="s2"}', "{{indicator}}")], 0, 13, 12, 8, max_=1),
        ts("Coût total C(ℓ) (∞ = exclu)", [("link_cost", None)], 12, 13, 12, 8),
    ], ["sdn", "risque"])
    perf = dashboard("flow-perf", "2 · Performance des liens et flux légitimes", [
        ts("Délai mesuré par lien", [("link_delay_ms", None)], 0, 0, 12, 9, unit="ms"),
        ts("Bande passante disponible", [("link_avail_mbps", None)], 12, 0, 12, 9, unit="Mbits"),
        ts("Débit émis par lien", [("link_tx_mbps", None)], 0, 9, 12, 9, unit="Mbits"),
        ts("Taux de pertes (sondes)", [("link_loss_ratio", None)], 12, 9, 12, 9, unit="percentunit"),
        ts("Coût de performance C_perf", [("link_perf_cost", None)], 0, 18, 24, 8),
    ], ["sdn", "performance"])
    dec = dashboard("decisions", "3 · Décisions de routage et surcharge de contrôle", [
        stat("Changements de chemin", "sum(path_changes_total)", 0, 0, decimals=0),
        stat("Flux légitimes actifs", 'flows_active{kind="legit"}', 4, 0, decimals=0),
        stat("Flux suspects actifs", 'flows_active{kind="other"}', 8, 0, decimals=0),
        stat("Canal de contrôle utilisé", "sum(rate(of_bytes_total[30s])) * 8 / 1e6 / 100", 12, 0,
             unit="percentunit", thresholds=[{"color": "green", "value": None}, {"color": "red", "value": 0.05}]),
        stat("Requêtes API refusées", "api_auth_failures_total", 16, 0, decimals=0),
        stat("Durée de la boucle", "controller_loop_seconds", 20, 0, unit="s", decimals=3),
        ts("Reroutages par motif", [("sum by (motif) (increase(path_changes_total[1m]))", "{{motif}}")], 0, 4, 12, 9),
        ts("Messages OpenFlow / s", [("sum by (type) (rate(of_messages_total[30s]))", "{{type}}")], 12, 4, 12, 9),
        ts("Débit OpenFlow (Mbit/s)", [("sum by (direction) (rate(of_bytes_total[30s])) * 8 / 1e6", "{{direction}}")],
           0, 13, 12, 8, unit="Mbits"),
        ts("Flux actifs", [("flows_active", "{{kind}}")], 12, 13, 12, 8),
    ], ["sdn", "contrôle"])
    for d in (risk, perf, dec):
        with open(os.path.join(OUT, d["uid"] + ".json"), "w") as fh:
            json.dump(d, fh, indent=1, ensure_ascii=False)
    print("tableaux de bord écrits dans", OUT)


if __name__ == "__main__":
    main()
