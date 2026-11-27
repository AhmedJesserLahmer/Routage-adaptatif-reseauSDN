"""Path Computer (§5.5, §6.2) : pondération du graphe et Dijkstra.

Trois stratégies (EF9, §8.1) :
  hop  – S1 : nombre de sauts (référence statique)
  perf – S2 : coût de performance seul (éq. 5.1)
  risk – S3 : coût sensible au risque avec décroissance (éq. 5.4)
"""
import itertools
import math

import networkx as nx

from .cost import perf_cost, total_cost, should_reroute as _should_reroute
from .model import Path, link_id


class NoPathError(Exception):
    """Graphe non connexe entre la source et la destination."""


class PathComputer:
    def __init__(self, params, risk_engine=None):
        self.params = params
        self.risk = risk_engine
        self.graph = nx.DiGraph()
        self.links = {}          # link_id -> LinkState
        self._node_risk = {}
        self.last_no_safe_path = False

    # --- topologie ---------------------------------------------------------------
    def add_link(self, state):
        s, sp = state.src
        d, dp = state.dst
        self.graph.add_edge(s, d, link=state.id, src_port=sp, dst_port=dp)
        self.links[state.id] = state

    def remove_link(self, src_dpid, dst_dpid):
        if self.graph.has_edge(src_dpid, dst_dpid):
            lid = self.graph[src_dpid][dst_dpid]["link"]
            self.graph.remove_edge(src_dpid, dst_dpid)
            st = self.links.pop(lid, None)
            return st
        return None

    def add_switch(self, dpid):
        self.graph.add_node(dpid)

    def remove_switch(self, dpid):
        removed = []
        if dpid in self.graph:
            for u, v, data in list(self.graph.in_edges(dpid, data=True)) + \
                    list(self.graph.out_edges(dpid, data=True)):
                removed.append(data["link"])
                self.links.pop(data["link"], None)
            self.graph.remove_node(dpid)
        return removed

    # --- coûts ------------------------------------------------------------------
    def refresh_risk(self):
        self._node_risk = self.risk.all_node_risks() if self.risk else {}

    def perf(self, lid, extra=None):
        """C_perf ; `extra` = charge supplémentaire projetée (Mbit/s) par lien."""
        st = self.links[lid]
        p = self.params
        avail = st.avail_mbps - (extra.get(lid, 0.0) if extra else 0.0)
        return perf_cost(st.delay_ms, avail, st.capacity_mbps, st.loss,
                         p.alpha, p.beta, p.gamma, p.d_ref_ms, p.p_ref)

    def r_eff(self, lid, endpoints=()):
        if not self.risk:
            return 0.0
        st = self.links[lid]
        return self.risk.effective_risk(st.src[0], st.src[1], st.dst[0], st.dst[1],
                                        self._node_risk, endpoints)

    def link_cost(self, lid, strategy=None, endpoints=(), extra=None):
        """Coût du lien pour la stratégie ; +inf si exclu (éq. 5.4)."""
        strategy = strategy or self.params.strategy
        st = self.links.get(lid)
        if st is None or not st.up:
            return math.inf
        if strategy == "hop":
            return 1.0
        c = self.perf(lid, extra)
        if strategy == "perf":
            return c
        return total_cost(c, self.r_eff(lid, endpoints), self.params.kappa, self.params.r_max)

    def _weight(self, strategy, endpoints=(), extra=None):
        def w(u, v, data):
            c = self.link_cost(data["link"], strategy, endpoints, extra)
            return None if math.isinf(c) else c + 1e-6  # None = arête masquée
        return w

    HOP_PENALTY = 0.05  # repli : à risque égal, le chemin le plus court confine le trafic suspect

    def _risk_weight(self, endpoints=()):
        def w(u, v, data):
            return self.r_eff(data["link"], endpoints) + self.HOP_PENALTY + 1e-4 * self.perf(data["link"])
        return w

    # --- chemins ----------------------------------------------------------------
    def _to_path(self, nodes, dst_port, strategy, extra=None):
        hops, links = [], []
        for u, v in zip(nodes, nodes[1:]):
            e = self.graph[u][v]
            hops.append((u, e["src_port"]))
            links.append(e["link"])
        hops.append((nodes[-1], dst_port))
        p = Path(hops=hops, links=links)
        p.cost = self.path_cost(p, strategy, extra)
        return p

    def path_cost(self, path, strategy=None, extra=None):
        strategy = strategy or self.params.strategy
        if path is None:
            return math.inf
        ends = (path.dpids[0], path.dpids[-1]) if path.hops else ()
        total = 0.0
        for lid in path.links:
            c = self.link_cost(lid, strategy, ends, extra)
            if math.isinf(c):
                return math.inf
            total += c
        return total

    def best_path(self, src, dst, dst_port, strategy=None, extra=None):
        """Dijkstra(G, C) ; repli sur le chemin de risque minimal si aucun chemin < R_max.

        `extra` projette la charge du flux évalué sur les liens qu'il n'emprunte pas encore
        (évaluation prédictive : évite l'oscillation grégaire des flux)."""
        strategy = strategy or self.params.strategy
        self.last_no_safe_path = False
        if src not in self.graph or dst not in self.graph:
            if src == dst:
                return Path(hops=[(src, dst_port)], links=[], cost=0.0)
            raise NoPathError("unknown switch")
        if src == dst:
            return Path(hops=[(src, dst_port)], links=[], cost=0.0)
        try:
            nodes = nx.dijkstra_path(self.graph, src, dst,
                                     weight=self._weight(strategy, (src, dst), extra))
            return self._to_path(nodes, dst_port, strategy, extra)
        except nx.NetworkXNoPath:
            pass
        if not nx.has_path(self.graph, src, dst):
            raise NoPathError("graph not connected between s%d and s%d" % (src, dst))
        # tous les chemins traversent une zone exclue : chemin de risque minimal
        self.last_no_safe_path = True
        nodes = nx.dijkstra_path(self.graph, src, dst, weight=self._risk_weight((src, dst)))
        p = self._to_path(nodes, dst_port, strategy)
        return p

    def k_paths(self, src, dst, dst_port, k=None, strategy=None):
        """k plus courts chemins (alternatives affichées par l'API)."""
        strategy = strategy or self.params.strategy
        k = k or self.params.k_paths
        if src == dst or src not in self.graph or dst not in self.graph:
            return []
        g = nx.DiGraph()
        for u, v, data in self.graph.edges(data=True):
            c = self.link_cost(data["link"], strategy, (src, dst))
            if not math.isinf(c):
                g.add_edge(u, v, w=c + 1e-6)
        if src not in g or dst not in g:
            return []
        try:
            gen = nx.shortest_simple_paths(g, src, dst, weight="w")
            return [self._to_path(n, dst_port, strategy) for n in itertools.islice(gen, k)]
        except nx.NetworkXNoPath:
            return []

    def should_reroute(self, flow, cand, now, force=False):
        """Éq. 5.5 avec hystérésis θ et T_dwell."""
        if cand.same_route(flow.path):
            return False
        cur = self.path_cost(flow.path)
        return _should_reroute(cand.cost, cur, now, flow.last_change,
                               self.params.theta, self.params.t_dwell_s, force)

    def projected_load(self, flow):
        """Charge du flux projetée sur les liens hors de son chemin courant."""
        rate = getattr(flow, "rate_mbps", 0.0) or 0.0
        if rate <= 0:
            return None
        own = set(flow.path.links)
        return {lid: rate for lid in self.links if lid not in own}

    def move_load(self, old, new, rate):
        """Met à jour les estimations de charge après un reroutage (décisions séquentielles)."""
        if rate <= 0:
            return
        for lid in set(new.links) - set(old.links):
            st = self.links.get(lid)
            if st:
                st.avail_mbps = max(0.0, st.avail_mbps - rate)
        for lid in set(old.links) - set(new.links):
            st = self.links.get(lid)
            if st:
                st.avail_mbps = min(st.capacity_mbps, st.avail_mbps + rate)

    def path_uses_missing_link(self, path):
        return any(lid not in self.links or not self.links[lid].up for lid in path.links)

    def edge(self, u, v):
        e = self.graph[u][v]
        return link_id(u, e["src_port"], v, e["dst_port"])
