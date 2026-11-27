"""Risk Engine (§5.2 – §5.4).

Indicateurs par port, normalisés dans [0, 1] (le risque d'un nœud est le max de ses ports) :
  z1  débit en paquets/s du port rapporté à sa ligne de base (EWMA)
  z2  ratio SYN entrants par le port / SYN-ACK vus par le commutateur (règles de comptage)
  z3  taux de Packet-In reçus par le port
  z4  nouvelles entrées de flux par seconde traversant le port
  z5  entropie normalisée des adresses sources des nouveaux flux traversant le port

Score brut : r = w_rule·σ(Σ w_i z~_i − b) + w_IF·r_IF        (éq. 5.2)
Mémoire    : R(t) = max(r(t), R(t−Δt)·e^{−λΔt})              (éq. 5.3)
Nœud       : R_v = max des risques de ses ports ; lien : R_eff = max(R_ℓ, R_u, R_v).
"""
import logging
import math
import os
from collections import Counter

import numpy as np

from .cost import decay

LOG = logging.getLogger("riskrouter.risk")

INDICATORS = ("z1", "z2", "z3", "z4", "z5")

# Échelles de normalisation (publiées pour l'explicabilité)
Z1_RATIO_SAT = 20.0      # 20x la ligne de base -> z~1 = 1
Z1_PPS_FLOOR = 1000.0    # ligne de base minimale (trafic applicatif nominal)
Z1_EWMA = 0.05           # facteur de lissage de la ligne de base
Z2_MIN_SYN = 20          # nombre minimal de SYN par période pour juger le ratio
Z2_RATIO_SAT = 10.0      # ratio SYN/SYN-ACK de 10 -> z~2 = 1
Z3_SAT_PPS = 50.0        # Packet-In/s -> z~3 = 1
Z4_SAT_FPS = 50.0        # nouveaux flux/s -> z~4 = 1
Z5_MIN_FLOWS = 8         # nombre minimal de nouveaux flux pour calculer l'entropie
Z5_LOG_BASE = 64         # entropie de 64 sources équiprobables -> z~5 = 1


def sigmoid(x):
    return 1.0 / (1.0 + math.exp(-x))


def clip01(x):
    return 0.0 if x < 0 else (1.0 if x > 1 else float(x))


def norm_z1(pps, baseline):
    ratio = pps / max(baseline, Z1_PPS_FLOOR)
    if ratio <= 1.0:
        return 0.0
    return clip01(math.log(ratio) / math.log(Z1_RATIO_SAT))


def norm_z2(syn, synack):
    if syn < Z2_MIN_SYN:
        return 0.0
    ratio = syn / (synack + 1.0)
    return clip01((ratio - 1.0) / (Z2_RATIO_SAT - 1.0))


def norm_z3(packet_in_rate):
    return clip01(packet_in_rate / Z3_SAT_PPS)


def norm_z4(new_flow_rate):
    return clip01(new_flow_rate / Z4_SAT_FPS)


def source_entropy(sources):
    """Entropie de Shannon (bits) d'une liste d'adresses sources."""
    n = len(sources)
    if n == 0:
        return 0.0
    h = 0.0
    for c in Counter(sources).values():
        p = c / n
        h -= p * math.log2(p)
    return h


def norm_z5(sources):
    if len(sources) < Z5_MIN_FLOWS:
        return 0.0
    return clip01(source_entropy(sources) / math.log2(Z5_LOG_BASE))


class PortCounters:
    """Compteurs d'un port accumulés pendant une période Δt (z3, z4, z5, SYN entrants)."""

    __slots__ = ("packet_in", "new_flows", "sources", "syn")

    def __init__(self):
        self.packet_in = 0
        self.new_flows = 0
        self.sources = []
        self.syn = 0

    def reset(self):
        self.packet_in = 0
        self.new_flows = 0
        self.sources = []
        self.syn = 0


class IsolationForestScorer:
    """Détecteur d'anomalies non supervisé entraîné sur le trafic nominal.

    En cas d'échec (bibliothèque ou modèle indisponible), `available` vaut False
    et le Risk Engine passe en mode dégradé r = r_règle (table 6.3).
    """

    def __init__(self, model_path=None, seed=7):
        self.available = False
        self.model = None
        self.threshold = 0.5
        self.span = 0.25
        try:
            from sklearn.ensemble import IsolationForest
            import joblib
            if model_path and os.path.exists(model_path):
                bundle = joblib.load(model_path)
                self.model, self.threshold, self.span = bundle["model"], bundle["thr"], bundle["span"]
            else:
                self.fit(self.synthetic_nominal(seed), IsolationForest, seed)
            self.available = True
        except Exception as exc:  # pragma: no cover - dépend de l'environnement
            LOG.warning("Isolation Forest indisponible, mode dégradé : %s", exc)

    @staticmethod
    def synthetic_nominal(seed=7, n=3000):
        """Échantillons nominaux : trafic applicatif variable, peu de SYN, peu de nouveaux flux."""
        rng = np.random.default_rng(seed)
        z1 = np.clip(rng.gamma(2.0, 0.12, n), 0, 0.75)
        z2 = np.clip(rng.exponential(0.02, n), 0, 0.2)
        z3 = np.clip(rng.exponential(0.03, n), 0, 0.3)
        z4 = np.clip(rng.exponential(0.03, n), 0, 0.3)
        z5 = np.where(rng.random(n) < 0.85, 0.0, rng.uniform(0, 0.5, n))
        return np.column_stack([z1, z2, z3, z4, z5])

    def fit(self, X, cls=None, seed=7):
        if cls is None:
            from sklearn.ensemble import IsolationForest as cls
        self.model = cls(n_estimators=100, contamination="auto", random_state=seed)
        self.model.fit(X)
        s = -self.model.score_samples(X)
        self.threshold = float(np.quantile(s, 0.97))
        self.span = max(0.05, float(s.max() + 0.15 - self.threshold))
        self.available = True

    def save(self, path):
        import joblib
        joblib.dump({"model": self.model, "thr": self.threshold, "span": self.span}, path)

    def score(self, z):
        """Score d'anomalie dans [0, 1] (0 = nominal)."""
        if not self.available:
            raise RuntimeError("isolation forest unavailable")
        s = float(-self.model.score_samples(np.asarray(z, dtype=float).reshape(1, -1))[0])
        return clip01((s - self.threshold) / self.span)


class RiskEngine:
    """Calcule et mémorise le risque des ports, nœuds et liens."""

    def __init__(self, params, scorer=None):
        self.params = params
        self.scorer = scorer if scorer is not None else IsolationForestScorer(
            os.environ.get("RISK_IF_MODEL"))
        self.baseline = {}         # (dpid, port) -> pps EWMA
        self.port_pps = {}         # (dpid, port) -> pps courant
        self.counters = {}         # (dpid, port) -> PortCounters
        self.synack = {}           # dpid -> SYN-ACK observés sur la période
        self.port_z = {}           # (dpid, port) -> vecteur z~ (5)
        self.port_raw = {}         # (dpid, port) -> (r, r_rule, r_if)
        self.port_risk = {}        # (dpid, port) -> R mémorisé
        self.last_t = None

    # --- alimentation par le Stats Collector et le contrôleur -----------------
    def counter(self, dpid, port):
        key = (dpid, port)
        c = self.counters.get(key)
        if c is None:
            c = self.counters[key] = PortCounters()
        return c

    def on_packet_in(self, dpid, port):
        self.counter(dpid, port).packet_in += 1

    def on_new_flow(self, dpid, port, ip_src):
        c = self.counter(dpid, port)
        c.new_flows += 1
        c.sources.append(ip_src)

    def set_syn_in(self, dpid, port, syn_delta):
        """SYN entrés par le port pendant la période (règle de comptage in_port + tcp_flags)."""
        self.counter(dpid, port).syn = max(0, syn_delta)

    def set_synack(self, dpid, synack_delta):
        self.synack[dpid] = max(0, synack_delta)

    def set_port_pps(self, dpid, port, pps):
        key = (dpid, port)
        if pps < 0:
            return  # compteurs incohérents : échantillon ignoré
        self.port_pps[key] = pps
        base = self.baseline.get(key)
        if base is None:
            self.baseline[key] = pps
            return
        # la ligne de base n'apprend que du trafic non suspect (borne anti-empoisonnement)
        if pps <= 5.0 * max(base, Z1_PPS_FLOOR):
            self.baseline[key] = (1 - Z1_EWMA) * base + Z1_EWMA * pps

    def forget_port(self, dpid, port):
        for d in (self.baseline, self.port_pps, self.counters, self.port_z, self.port_raw,
                  self.port_risk):
            d.pop((dpid, port), None)

    # --- calcul -----------------------------------------------------------------
    def features(self, dpid, port, dt):
        """Vecteur z~ = (z1..z5) d'un port, normalisé dans [0, 1]."""
        dt = max(1e-3, float(dt))
        c = self.counters.get((dpid, port)) or PortCounters()
        z1 = norm_z1(self.port_pps.get((dpid, port), 0.0), self.baseline.get((dpid, port), 0.0))
        z2 = norm_z2(c.syn, self.synack.get(dpid, 0))
        z3 = norm_z3(c.packet_in / dt)
        z4 = norm_z4(c.new_flows / dt)
        z5 = norm_z5(c.sources)
        return np.array([z1, z2, z3, z4, z5])

    def rule_score(self, z):
        w = self.params.weights
        return sigmoid(sum(wi * zi for wi, zi in zip(w, z)) - self.params.bias)

    def raw_score(self, z):
        """Éq. 5.2 : r = 0,6 r_règle + 0,4 r_IF (r_règle seul en mode dégradé)."""
        r_rule = self.rule_score(z)
        r_if = None
        if self.scorer is not None and getattr(self.scorer, "available", False):
            try:
                r_if = self.scorer.score(z)
            except Exception as exc:
                LOG.warning("Isolation Forest en échec, mode dégradé : %s", exc)
        if r_if is None:
            return r_rule, r_rule, None
        r = self.params.rule_weight * r_rule + self.params.if_weight * r_if
        return clip01(r), r_rule, r_if

    def update(self, dt, ports):
        """Recalcule le risque mémorisé de chaque port ; renvoie {(dpid, port): R}."""
        dt = max(1e-3, float(dt))
        for key in set(ports) | set(self.counters):
            z = self.features(key[0], key[1], dt)
            r, r_rule, r_if = self.raw_score(z)
            self.port_z[key] = z
            self.port_raw[key] = (r, r_rule, r_if)
            self.port_risk[key] = decay(self.port_risk.get(key, 0.0), r, dt,
                                        self.params.half_life_s)
        for c in self.counters.values():
            c.reset()
        self.synack.clear()
        return dict(self.port_risk)

    def port_r(self, dpid, port):
        return self.port_risk.get((dpid, port), 0.0)

    def node_risk(self, dpid):
        vals = [r for (d, _), r in self.port_risk.items() if d == dpid]
        return max(vals) if vals else 0.0

    def all_node_risks(self):
        out = {}
        for (d, _), r in self.port_risk.items():
            out[d] = max(out.get(d, 0.0), r)
        return out

    def link_risk(self, src_dpid, src_port, dst_dpid, dst_port):
        """Risque propre du lien : max des risques des deux ports qui le bordent."""
        return max(self.port_r(src_dpid, src_port), self.port_r(dst_dpid, dst_port))

    def effective_risk(self, src_dpid, src_port, dst_dpid, dst_port, node_risks=None,
                       endpoints=()):
        """R_eff(u,v) = max(R_(u,v), R_u, R_v).

        Les commutateurs d'extrémité d'un flux (`endpoints`) sont inévitables : leur risque
        nœud n'est pas imputé au lien (seul le risque propre du lien compte).
        """
        nr = node_risks if node_risks is not None else self.all_node_risks()
        r = self.link_risk(src_dpid, src_port, dst_dpid, dst_port)
        if src_dpid not in endpoints:
            r = max(r, nr.get(src_dpid, 0.0))
        if dst_dpid not in endpoints:
            r = max(r, nr.get(dst_dpid, 0.0))
        return r

    def explain(self, dpid, port):
        """Décompose le score brut en contributions d'indicateurs (somme = r_brut)."""
        z = self.port_z.get((dpid, port), np.zeros(5))
        r, r_rule, r_if = self.port_raw.get((dpid, port), (0.0, 0.0, None))
        w = self.params.weights
        terms = [wi * zi for wi, zi in zip(w, z)]
        total = sum(terms)
        rule_part = r_rule * (self.params.rule_weight if r_if is not None else 1.0)
        contrib = {}
        for name, t in zip(INDICATORS, terms):
            contrib[name] = round(rule_part * t / total, 4) if total > 0 else 0.0
        if total <= 0:
            contrib["bias"] = round(rule_part, 4)
        contrib["isolation_forest"] = round(self.params.if_weight * r_if, 4) if r_if is not None else 0.0
        return {
            "r_brut": round(r, 4),
            "r_rule": round(r_rule, 4),
            "r_if": None if r_if is None else round(r_if, 4),
            "r_mem": round(self.port_r(dpid, port), 4),
            "indicators": {k: round(float(v), 4) for k, v in zip(INDICATORS, z)},
            "weights": dict(zip(INDICATORS, w)),
            "bias": self.params.bias,
            "contributions": contrib,
            "degraded": r_if is None,
        }

    def reset(self):
        self.baseline.clear()
        self.port_pps.clear()
        self.counters.clear()
        self.synack.clear()
        self.port_z.clear()
        self.port_raw.clear()
        self.port_risk.clear()
