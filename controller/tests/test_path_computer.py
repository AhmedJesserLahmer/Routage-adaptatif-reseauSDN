import math

import pytest

from riskrouter.model import FlowEntry, LinkState, Path
from riskrouter.path_computer import NoPathError

HOST_PORT = 9


def flow_on(path, last_change=0.0):
    return FlowEntry("f", "10.11.0.11", "10.11.0.100", 6, path.dpids[0], path.dpids[-1],
                     HOST_PORT, path, 100, 0.0, last_change)


@pytest.mark.parametrize("strategy", ["hop", "perf", "risk"])
def test_nominal_shortest_path_is_s1_s2_s3(pc, params, strategy):
    params.set_strategy(strategy)
    p = pc.best_path(1, 3, HOST_PORT)
    assert p.dpids == [1, 2, 3]
    assert p.hops[-1] == (3, HOST_PORT)
    assert p.links == ["s1:1-s2:1", "s2:2-s3:1"]


def test_same_switch_path(pc):
    p = pc.best_path(1, 1, 4)
    assert p.hops == [(1, 4)] and p.cost == 0.0


def test_risk_on_s2_excludes_it(pc, engine, params):
    engine.port_risk[(2, 4)] = 0.95
    pc.refresh_risk()
    p = pc.best_path(1, 3, HOST_PORT)
    assert p.dpids == [1, 4, 5, 3]
    assert not pc.last_no_safe_path
    assert math.isinf(pc.link_cost("s1:1-s2:1"))


def test_moderate_risk_raises_cost_progressively(pc, engine, params):
    base = pc.link_cost("s2:2-s3:1")
    engine.port_risk[(2, 2)] = 0.5
    pc.refresh_risk()
    assert pc.link_cost("s2:2-s3:1") == pytest.approx(base * (1 + 4 * 0.5))
    assert pc.link_cost("s2:2-s3:1", "perf") == pytest.approx(base)


def test_perf_strategy_avoids_degraded_link(pc, params):
    params.set_strategy("perf")
    st = pc.links["s2:2-s3:1"]
    st.delay_ms, st.loss = 25.0, 0.02
    assert "s2:2-s3:1" not in pc.best_path(1, 3, HOST_PORT).links
    params.set_strategy("hop")
    assert pc.best_path(1, 3, HOST_PORT).dpids == [1, 2, 3]


def test_no_safe_path_fallback_keeps_shortest(pc, engine):
    # s6 n'a qu'un voisin (s2) : tous les chemins depuis s6 traversent la zone à risque
    engine.port_risk[(2, 4)] = 0.95
    engine.port_risk[(2, 2)] = 0.95
    pc.refresh_risk()
    p = pc.best_path(6, 3, HOST_PORT)
    assert pc.last_no_safe_path
    assert p.dpids == [6, 2, 3]   # confiné sur le chemin court, pas sur s5-s3


def test_disconnected_raises(pc):
    pc.remove_link(6, 2)
    with pytest.raises(NoPathError):
        pc.best_path(6, 3, HOST_PORT)
    with pytest.raises(NoPathError):
        pc.best_path(42, 3, HOST_PORT)


def test_link_failure_changes_path(pc):
    pc.remove_link(2, 3)
    assert pc.best_path(1, 3, HOST_PORT).dpids == [1, 2, 5, 3]


def test_remove_switch(pc):
    removed = pc.remove_switch(2)
    assert "s1:1-s2:1" in removed and "s2:1-s1:1" in removed
    assert pc.best_path(1, 3, HOST_PORT).dpids == [1, 4, 5, 3]
    assert pc.remove_switch(2) == []
    assert pc.remove_link(2, 3) is None


def test_k_paths(pc):
    ps = pc.k_paths(1, 3, HOST_PORT, k=3)
    assert [p.dpids for p in ps][:2] == [[1, 2, 3], [1, 2, 5, 3]]
    assert len(ps) == 3
    assert ps[0].cost <= ps[1].cost <= ps[2].cost
    assert pc.k_paths(1, 1, HOST_PORT) == []


def test_path_cost_inf_when_link_missing(pc):
    p = pc.best_path(1, 3, HOST_PORT)
    pc.remove_link(2, 3)
    assert math.isinf(pc.path_cost(p))
    assert pc.path_uses_missing_link(p)
    assert math.isinf(pc.path_cost(None))


def test_should_reroute_with_hysteresis(pc, engine, params):
    cur = pc.best_path(1, 3, HOST_PORT)
    engine.port_risk[(2, 4)] = 0.95
    pc.refresh_risk()
    cand = pc.best_path(1, 3, HOST_PORT)
    assert pc.should_reroute(flow_on(cur, last_change=0.0), cand, now=100.0)
    assert not pc.should_reroute(flow_on(cur, last_change=95.0), cand, now=100.0)
    assert not pc.should_reroute(flow_on(cand), cand, now=100.0)


def test_endpoint_node_risk_not_penalised(pc, engine):
    # le commutateur du serveur (s3) est à risque à cause d'un port inutilisé par le flux
    engine.port_risk[(3, 7)] = 0.99
    pc.refresh_risk()
    p = pc.best_path(1, 3, HOST_PORT)
    assert p.dpids == [1, 2, 3] and not pc.last_no_safe_path
    assert math.isfinite(p.cost)


def test_hop_cost_and_edge(pc):
    assert pc.link_cost("s1:1-s2:1", "hop") == 1.0
    assert pc.link_cost("unknown", "hop") == math.inf
    assert pc.edge(1, 2) == "s1:1-s2:1"
    pc.links["s1:1-s2:1"].up = False
    assert pc.link_cost("s1:1-s2:1") == math.inf


def test_path_to_dict():
    p = Path(hops=[(1, 1), (2, 2), (3, 9)], links=["a", "b"], cost=math.inf)
    d = p.to_dict()
    assert d["label"] == "s1-s2-s3" and d["cost"] is None


def test_load_aware_evaluation_prevents_herding(pc, params):
    """Sans projection, le flux quitterait le chemin chargé pour saturer l'alternative."""
    params.set_strategy("perf")
    for lid in ("s1:1-s2:1", "s2:2-s3:1"):
        pc.links[lid].avail_mbps = 5.0
        pc.links[lid].delay_ms = 9.0
    cur = Path(hops=[(1, 1), (2, 2), (3, HOST_PORT)], links=["s1:1-s2:1", "s2:2-s3:1"])
    pc.links["s5:2-s3:2"].avail_mbps = 70.0          # h3 occupe déjà 30 Mbit/s sur s5-s3
    flow = flow_on(cur)
    flow.rate_mbps = 60.0
    naive = pc.best_path(1, 3, HOST_PORT)
    projected = pc.best_path(1, 3, HOST_PORT, extra=pc.projected_load(flow))
    assert naive.dpids == [1, 4, 5, 3]
    assert projected.dpids == [1, 2, 3]
    assert not pc.should_reroute(flow, projected, now=100.0)


def test_projected_load_and_move_load(pc):
    p_old = pc.best_path(1, 3, HOST_PORT)
    pc.remove_link(2, 3)
    p_new = pc.best_path(1, 3, HOST_PORT)
    pc.add_link(LinkState(src=(2, 2), dst=(3, 1), capacity_mbps=100, avail_mbps=70, delay_ms=5))
    f = flow_on(p_old)
    assert pc.projected_load(f) is None
    f.rate_mbps = 30.0
    extra = pc.projected_load(f)
    assert "s1:1-s2:1" not in extra and extra["s2:3-s5:3"] == 30.0
    pc.move_load(p_old, p_new, 30.0)
    assert pc.links["s2:3-s5:3"].avail_mbps == 20.0
    assert pc.links["s2:2-s3:1"].avail_mbps == 100.0
    pc.move_load(p_old, p_new, 0.0)
